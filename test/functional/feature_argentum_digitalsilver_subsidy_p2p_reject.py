#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum DigitalSilver economics — P2P REJECTION of a rogue's over-claiming coinbase (regtest, 2 nodes).

arg: the acceptance test (feature_argentum_digitalsilver_subsidy_p2p.py) proves a peer ACCEPTS valid
DigitalSilver-subsidy blocks. This proves the adversarial half: an honest node REJECTS a block whose
coinbase claims MORE than the schedule allows (bad-cb-amount), received from a rogue peer, and marks the
peer misbehaving -- never adopting it.

An honest miner cannot be made to over-claim (its own coinbase uses GetBlockSubsidy). So the rogue is a
node whose OWN consensus considers 3.0 ARG valid past the honest node's fork: it runs a regtest-only
-digitalsilverheight HIGHER than the honest node's, so above the honest fork it still mines the legacy
flat-3. Setup: rogue -digitalsilverheight=1000 (legacy flat-3 to 1000), honest -digitalsilverheight=20
(boot=4, halving=2 -> step1 = 2.0 ARG from height 24). The rogue mines scrypt to 24; heights 1..23 match
(legacy/bootstrap are both 3.0), but the rogue's height-24 coinbase (3.0) EXCEEDS the honest node's step-1
subsidy (2.0). The honest node accepts the 1..23 prefix and REJECTS block 24 with bad-cb-amount, marking
the rogue misbehaving.

Unlike the algo-swap reject (which fails at the HEADER, so nothing is downloaded), the subsidy is a
ConnectBlock check -- so the honest node accepts the valid prefix and rejects only the over-claim block
(honest tip = 23). This is the receive-path proof that the subsidy is enforced on peers, not just mined
correctly locally.
"""

from decimal import Decimal

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

HONEST_H = 20      # honest fork: bootstrap [20,24), step1 (2.0 ARG) from height 24
ROGUE_H = 1000     # rogue's (stale) fork: still mines legacy flat-3 (3.0 ARG) far past HONEST_H
BAD_HEIGHT = 24    # first height where honest (2.0) < rogue legacy (3.0) -> over-claim
MAX_TRIES = 100_000_000


class DigitalSilverSubsidyP2PRejectTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        # node0 = ROGUE (stale high fork -> mines legacy 3.0); node1 = HONEST (fork at 20).
        self.extra_args = [[f"-digitalsilverheight={ROGUE_H}"], [f"-digitalsilverheight={HONEST_H}"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        if node == 0:
            self.nodes[node].createwallet(
                wallet_name=self.default_wallet_name,
                descriptors=self.options.descriptors,
                load_on_startup=True)

    def setup_network(self):
        # Start DISCONNECTED so the rogue builds its (locally-valid) chain alone; then peer them.
        self.setup_nodes()

    def run_test(self):
        rogue, honest = self.nodes
        addr = rogue.getnewaddress()

        # Rogue builds its chain to BAD_HEIGHT: 1..BAD_HEIGHT-1 match the honest node (legacy/bootstrap
        # both 3.0), then a height-BAD_HEIGHT block whose coinbase is the legacy 3.0 (valid for the rogue).
        self.log.info(f"rogue (-digitalsilverheight={ROGUE_H}): mine legacy flat-3 to height {BAD_HEIGHT}")
        rogue.generatetoaddress(BAD_HEIGHT, addr, MAX_TRIES, "scrypt", invalid_call=False)
        assert_equal(rogue.getblockcount(), BAD_HEIGHT)
        bad = rogue.getblockhash(BAD_HEIGHT)
        cb = rogue.getblock(bad, 2)["tx"][0]
        assert_equal(sum(o["value"] for o in cb["vout"]), Decimal("3"))   # rogue over-claims (honest allows 2.0)

        # Honest (fork@20) peers the rogue and IBDs: accepts the 1..BAD_HEIGHT-1 prefix (3.0 == its
        # bootstrap) but REJECTS block BAD_HEIGHT (bad-cb-amount: 3.0 > 2.0), marking the rogue misbehaving.
        assert_equal(honest.getblockcount(), 0)
        self.log.info(f"honest (-digitalsilverheight={HONEST_H}): peer the rogue; accept prefix, REJECT block {BAD_HEIGHT} (bad-cb-amount)")
        # wait_for_connect=False: we wait on the rejection itself (the bad-cb-amount log), not on a stable peer.
        self.connect_nodes(0, 1, wait_for_connect=False)
        self.wait_until(lambda: "bad-cb-amount" in honest.debug_log_path.read_text(encoding="utf-8"), timeout=30)
        # the honest node connects the prefix then fails on block BAD_HEIGHT; let its tip settle at the prefix.
        self.wait_until(lambda: honest.getblockcount() == BAD_HEIGHT - 1, timeout=30)

        # Honest accepted only the valid prefix; it never adopted the over-claim block. (The subsidy
        # fails at ConnectBlock, not the header, so block BAD_HEIGHT is KNOWN-but-INVALID: no block at
        # that height on the active chain, and the stored block has confirmations -1.)
        assert_equal(honest.getblockcount(), BAD_HEIGHT - 1)                  # accepted 1..23, rejected 24
        assert_raises_rpc_error(-8, "Block height out of range", honest.getblockhash, BAD_HEIGHT)
        assert_equal(honest.getblock(bad)["confirmations"], -1)              # block 24 known but off the active chain
        assert_equal(rogue.getblockcount(), BAD_HEIGHT)                       # rogue keeps its own (locally-valid) chain

        # A7 (P2P-both-ways REJECT leg): prove the peer was PUNISHED, not merely that the block was
        # dropped. bad-cb-amount is a BLOCK_CONSENSUS failure, so the honest node marks the rogue
        # misbehaving and disconnects it -- assert the connection is gone.
        self.wait_until(lambda: len(honest.getpeerinfo()) == 0, timeout=30)

        self.log.info("P2P REJECTION OK: honest rejected the over-claiming coinbase (bad-cb-amount), kept the valid prefix, and disconnected the rogue")


if __name__ == "__main__":
    DigitalSilverSubsidyP2PRejectTest().main()
