#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum PoW rule -- P2P acceptance + forged-high-hash rejection, incl. IN-WINDOW (regtest, 2 nodes).

The PoW rule (validation.cpp CheckArgentumHeaderPoW) is applied both at block acceptance and in
headers-sync presync. A header is valid iff its PoW meets target under the declared algorithm; or,
INSIDE the PoW window [nPowWindowStart..nPowWindowEnd], under sha256d, or by an exact
(height,hash) pin. The in-window arms are validation, not exemption: a forged in-window header with no
valid work matches neither arm and is REJECTED. This test drives an in-window range on regtest via the
-powwindowstart/-powwindowend knob and exercises, over the wire:

  ACCEPT -- node0 mines valid-PoW blocks (sha256d AND scrypt, exercising the non-default algo decode)
            crossing into the window; node1 accepts them over P2P (headers-first + relay) to node0's tip.
  REJECT (below window) -- a rogue peer force-sends node1 a below-window block whose PoW hash EXCEEDS
            target. node1 rejects 'high-hash' and disconnects the peer (normal enforcement).
  REJECT (IN window)   -- the same forgery at an IN-WINDOW height. node1 STILL rejects it 'high-hash'
            + disconnects (a no-work in-window header meets neither the sha256d recovery arm nor a pin).
            This is the key property the in-window validation provides.

sha256d is used for the forgery: it is the only algo with a pure-Python PoW, and for a sha256d-labeled
block the declared arm and the sha256d recovery arm are the same hash, so grinding it above target makes
the block fail BOTH arms deterministically (no scrypt binding needed). The sha256d-recovery and pin
accept arms (declared!=sha256d, or a work-less pinned block) cannot be constructed in pure Python; they
are covered by the C++ unit test headers_sync_pow_height_gate (accept/reject/pin + window-scoping
negative controls) and by the full mainnet -reindex replay through the real window.
"""
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.blocktools import create_block
from test_framework.messages import (
    BLOCK_VERSION_ALGO,
    BLOCK_VERSION_SHA256D,
    uint256_from_compact,
)
from test_framework.p2p import P2PDataStore

MAX_TRIES = 100_000_000
# Regtest PoW window for this test. Heights < START are enforced normally; heights in
# [START, END] are the validated window. Chosen so the chain crosses START during the test.
WIN_START = 5
WIN_END = 1000


class PowHeightGateP2PTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        win = [f"-powwindowstart={WIN_START}", f"-powwindowend={WIN_END}"]
        self.extra_args = [win, win]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Only node0 mines / needs a payout address; node1 is a pure receiver.
        if node == 0:
            self.nodes[node].createwallet(
                wallet_name=self.default_wallet_name,
                descriptors=self.options.descriptors, load_on_startup=True)

    def _forged_high_hash_block(self, node):
        # Otherwise-valid block on node's current tip, forced to sha256d (pure-Python PoW), then ground
        # until its PoW hash EXCEEDS target (no real work). For a sha256d block the declared arm and the
        # sha256d recovery arm are the same hash, so this fails both arms.
        tmpl = node.getblocktemplate({"rules": ["segwit"]})
        version = (tmpl["version"] & ~BLOCK_VERSION_ALGO) | BLOCK_VERSION_SHA256D
        block = create_block(tmpl=tmpl, version=version)
        target = uint256_from_compact(block.nBits)
        block.nNonce = 0
        block.rehash()
        while block.powHash <= target:      # ~50% of nonces exceed regtest's ~2**255 target
            block.nNonce += 1
            block.rehash()
        assert block.powHash > target
        return block

    def _reject(self, honest, tip_hash, region):
        peer = honest.add_p2p_connection(P2PDataStore())
        block = self._forged_high_hash_block(self.nodes[0])
        pre = honest.getblockcount()
        self.log.info(f"  REJECT ({region}): rogue force-sends a forged high-hash block -> 'high-hash' + disconnect")
        peer.send_blocks_and_test(
            [block], honest, force_send=True, success=False,
            reject_reason="high-hash", expect_disconnect=True)
        assert_equal(honest.getblockcount(), pre)          # chain did not advance
        assert_equal(honest.getbestblockhash(), tip_hash)  # tip unchanged

    def run_test(self):
        miner, honest = self.nodes
        addr = miner.getnewaddress()
        self.connect_nodes(0, 1)

        # ---------------- ACCEPT (below window): valid PoW propagates over P2P ----------------
        self.log.info("ACCEPT: node0 mines valid sha256d+scrypt blocks below the window; node1 accepts them")
        self.generatetoaddress(miner, 2, addr, MAX_TRIES, "sha256d")
        self.generatetoaddress(miner, 1, addr, MAX_TRIES, "scrypt")   # non-default algo -> exercises decode
        self.sync_blocks()
        assert_equal(honest.getblockcount(), 3)            # heights 1..3, all < WIN_START
        tip3 = miner.getbestblockhash()
        assert_equal(honest.getbestblockhash(), tip3)

        # ---------------- REJECT (below the window): normal enforcement over the wire ----------------
        self._reject(honest, tip3, f"below window, height 4 < {WIN_START}")

        # ---------------- ACCEPT (into the window): valid in-window blocks propagate ----------------
        # node0<->node1 stays connected throughout (only the rogue P2P peer is disconnected on reject).
        self.log.info(f"ACCEPT: node0 mines valid blocks into the window [{WIN_START},{WIN_END}]; node1 accepts them")
        self.generatetoaddress(miner, 3, addr, MAX_TRIES, "sha256d")   # heights 4,5,6 -> 5,6 in-window
        self.sync_blocks()
        assert_equal(honest.getblockcount(), 6)
        tip6 = miner.getbestblockhash()
        assert_equal(honest.getbestblockhash(), tip6)

        # ---------------- REJECT (IN the window): in-window headers are validated, not exempt ----------------
        # Height 7 is inside [WIN_START, WIN_END]. A forged no-work block meets neither recovery arm
        # (no valid sha256d work, no pin), so it is REJECTED, over the wire.
        self._reject(honest, tip6, f"IN window, height 7 in [{WIN_START},{WIN_END}]")

        # ---------------- not wedged: valid PoW still advances after both rejections ----------------
        self.log.info("sanity: honest node still accepts valid PoW after the rejections")
        self.generatetoaddress(miner, 1, addr, MAX_TRIES, "sha256d")
        self.sync_blocks()
        assert_equal(honest.getblockcount(), 7)

        self.log.info("PoW rule P2P accept + below/in-window forged-high-hash reject test passed")


if __name__ == "__main__":
    PowHeightGateP2PTest().main()
