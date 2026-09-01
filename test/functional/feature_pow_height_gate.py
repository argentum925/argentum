#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum PoW rule -- positive 'high-hash' rejection (regtest).

The Argentum PoW rule (validation.cpp CheckArgentumHeaderPoW, called from
ContextualCheckBlockHeader) enforces hash<=target under the declared algorithm at EVERY
height. Inside the empirically-measured PoW window [nPowWindowStart ..
nPowWindowEnd] (mainnet [1,796,711 .. 2,387,742]) it ALSO accepts a block whose
sha256d meets target or whose exact (height,hash) is pinned -- so those historical blocks
are VALIDATED with real work (or a pin), not skipped. On regtest that window is EMPTY
(nPowWindowStart=1 > nPowWindowEnd=0) and there are no pins, so only the declared
arm applies: a block whose PoW hash exceeds target MUST be rejected with 'high-hash'.

The full mainnet IBD proves the rule never *falsely* rejects a valid historical block
(0 high-hash across genesis..tip). This test proves the other direction -- that it *does*
reject an above-target block. It uses a sha256d block: sha256d is the only algo with a
pure-Python PoW, so the framework can craft an above-target hash without the daemon's miner.
"""
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.blocktools import create_block
from test_framework.messages import (
    BLOCK_VERSION_ALGO,
    BLOCK_VERSION_SHA256D,
    uint256_from_compact,
)

MAX_TRIES = 100_000_000


class PowHeightGateTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Fresh wallet instead of importing the inherited deterministic coinbase key;
        # we only need a payout address.
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors, load_on_startup=True)

    def _sha256d_block(self, node):
        # Build on the current tip from a real template (correct coinbase value).
        # Force the sha256d algo (bits 9-11) via the version arg so create_block's
        # internal PoW hashing is pure-Python: sha256d is hashlib only, while scrypt
        # goes through the optional digibyte_scrypt extension.
        tmpl = node.getblocktemplate({"rules": ["segwit"]})
        version = (tmpl["version"] & ~BLOCK_VERSION_ALGO) | BLOCK_VERSION_SHA256D
        return create_block(tmpl=tmpl, version=version)

    def _pow(self, block):
        block.rehash()              # recompute sha256 + algo-aware powHash
        return block.powHash

    def run_test(self):
        node = self.nodes[0]
        addr = node.getnewaddress()

        self.log.info("control: valid PoW mines accepted blocks")
        self.generatetoaddress(node, 3, addr, MAX_TRIES, "sha256d")
        height = node.getblockcount()
        assert_equal(height, 3)

        block = self._sha256d_block(node)
        target = uint256_from_compact(block.nBits)

        self.log.info("craft an above-gate block whose PoW hash > target")
        block.nNonce = 0
        while self._pow(block) <= target:        # ~50% of nonces fail at regtest's ~2**255 target
            block.nNonce += 1
        assert self._pow(block) > target

        self.log.info("the always-on regtest gate REJECTS it with 'high-hash'")
        assert_equal(node.submitblock(block.serialize().hex()), "high-hash")
        assert_equal(node.getblockcount(), height)   # rejected, not added

        self.log.info("the SAME block with valid PoW is not gated (proves the gate keys on the hash)")
        block.solve()                                # grind to powHash <= target
        assert self._pow(block) <= target
        res = node.submitblock(block.serialize().hex())
        assert res != "high-hash", f"valid-PoW block wrongly rejected as high-hash: {res!r}"

        self.log.info("chain still advances under valid PoW")
        h = node.getblockcount()
        self.generatetoaddress(node, 1, addr, MAX_TRIES, "sha256d")
        assert_equal(node.getblockcount(), h + 1)

        self.log.info("PoW height-gate positive 'high-hash' rejection test passed")


if __name__ == "__main__":
    PowHeightGateTest().main()
