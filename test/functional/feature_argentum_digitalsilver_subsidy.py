#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum DigitalSilver economics — block-subsidy boundary (regtest, 1 node).

arg: the DigitalSilver hard fork switches the block subsidy at nDigitalSilverHeight from the legacy
schedule (premine, ramp, MT-random, then flat 3) to a forward schedule -- a 1-year flat-3 miner
bootstrap, 5 explicit steps, then a perpetual 0.047 floor (element-47 tail). On regtest the economics
fork is PARKED (0x7FFFFFFF) by default; this test activates it low via -digitalsilverheight and relies on
the tiny regtest regime lengths (nDsBootstrapBlocks=4, nDsStepBlocks=2, src/kernel/chainparams.cpp) so
a few blocks walk the whole curve. Mining is daemon-side (the coinbase carries GetBlockSubsidy) and below
nVerusSwapHeight (250) so the algo-swap is inert -- every block is mined with scrypt.

What this exercises end-to-end: GetBlockSubsidy's gate -> GetDigitalSilverSubsidy across the fork
(continuity with the legacy flat-3, each of the 5 steps, the perpetual floor), the miner using the new
value (node/miner.cpp coinbase = nFees + GetBlockSubsidy), and grandfathering on -reindex (every block,
pre- and post-fork, re-validates -- ConnectBlock re-checks bad-cb-amount at each block's OWN height).
"""

from decimal import Decimal

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

H = 20            # -digitalsilverheight override (economics activation height)
BOOT = 4          # regtest nDsBootstrapBlocks (src/kernel/chainparams.cpp)
STEP = 2          # regtest nDsStepBlocks
MAX_TRIES = 100_000_000

PREMINE = Decimal("200000")  # regtest h1 premine
BOOTSTRAP = Decimal("3")     # bootstrap year (== legacy regtest flat-3, so the boundary is continuous)
STEPS = [Decimal("2"), Decimal("0.75"), Decimal("0.25"), Decimal("0.125"), Decimal("0.0625")]
FLOOR = Decimal("0.047")     # perpetual tail (element 47)


class DigitalSilverSubsidyTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[f"-digitalsilverheight={H}"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Fresh descriptor wallet (valid agrt1... regtest keys); the inherited deterministic coinbase WIF
        # uses DigiByte's prefix, which Argentum rejects.
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def coinbase_value(self, node, blockhash):
        # subsidy + fees; empty regtest mempool -> fees 0 -> total coinbase out == subsidy.
        cb = node.getblock(blockhash, 2)["tx"][0]
        return sum(o["value"] for o in cb["vout"])

    def expected_post_fork(self, height):
        n = height - H                         # only called for height >= H
        if n < BOOT:
            return BOOTSTRAP
        s = (n - BOOT) // STEP
        return STEPS[s] if s < len(STEPS) else FLOOR

    def mine_one(self, node, addr):
        return self.generatetoaddress(node, 1, addr, MAX_TRIES, "scrypt")[0]

    def run_test(self):
        node = self.nodes[0]
        addr = node.getnewaddress()

        # --- Below the fork: legacy regtest schedule (premine at h1, flat 3 thereafter). ---
        self.log.info("below fork: premine at h1, flat 3 ARG up to H-1")
        assert_equal(self.coinbase_value(node, self.mine_one(node, addr)), PREMINE)   # height 1
        while node.getblockcount() < H - 1:
            assert_equal(self.coinbase_value(node, self.mine_one(node, addr)), BOOTSTRAP)
        assert_equal(node.getblockcount(), H - 1)   # last legacy block (3.0) -- continuous with bootstrap

        # --- Across the fork: bootstrap (3.0), 5 steps, then the perpetual floor. ---
        self.log.info("across fork: bootstrap 3.0 -> 2.0/0.75/0.25/0.125/0.0625 -> 0.047 floor")
        while node.getblockcount() < H + 20:        # H+14 is the floor start; mine well past it
            nxt = node.getblockcount() + 1
            val = self.coinbase_value(node, self.mine_one(node, addr))
            assert_equal(node.getblockcount(), nxt)
            assert_equal(val, self.expected_post_fork(nxt))

        # Document the boundary heights the loop asserted:
        #   H..H+3 = 3.0 | H+4,5 = 2.0 | H+6,7 = 0.75 | H+8,9 = 0.25 | H+10,11 = 0.125 |
        #   H+12,13 = 0.0625 | H+14.. = 0.047
        top = node.getblockcount()
        best = node.getbestblockhash()

        # --- Grandfather: a full -reindex re-validates every block at its own height (subsidy re-checked). ---
        self.log.info("grandfather: -reindex re-accepts the whole chain (pre- and post-fork subsidies OK)")
        self.restart_node(0, extra_args=[f"-digitalsilverheight={H}", "-reindex"])
        node = self.nodes[0]
        assert_equal(node.getblockcount(), top)
        assert_equal(node.getbestblockhash(), best)

        self.log.info("DigitalSilver subsidy boundary checks passed")


if __name__ == "__main__":
    DigitalSilverSubsidyTest().main()
