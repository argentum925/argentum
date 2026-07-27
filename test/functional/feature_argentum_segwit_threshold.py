#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""SegWit's per-deployment 95% BIP9 threshold — the 136-vs-137 boundary proof (regtest).

SegWit activates via BIP9 versionbits (bit 3) with its OWN 95% threshold
(BIP9Deployment::threshold, regtest 137 of 144) instead of the chain-wide 75%
nRuleChangeActivationThreshold (regtest 108 of 144) that every deployment without
an override inherits. This test proves the override is ENFORCED, not just set:

  * period [144,287] gets EXACTLY 136 signalling blocks — 136 >= 108, so the
    chain-wide 75% would have locked SegWit in; under the 95% rule the state must
    stay STARTED. That single period separates the two thresholds.
  * period [288,431] gets EXACTLY 137 signalling blocks — the minimum that meets
    95% — and must lock in.
  * testdummy (regtest bit 6, no override) is read in the SAME run as the inheritance
    control: its statistics.threshold must resolve to the chain-wide 108.
  * the LOCKED_IN period then walks to ACTIVE for block 576, with the RPC's
    next-block semantics (deployments.segwit.active flips at tip 575).

Signalling periods are crafted deterministically (submitblock, empty sha256d
blocks — the only algo with a pure-Python PoW) so the signal count per period is
exact; a daemon miner would auto-signal every block.
"""

from test_framework.blocktools import create_block, create_coinbase
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

PERIOD = 144            # regtest nMinerConfirmationWindow
SEGWIT_THRESHOLD = 137  # 95% of 144 — per-deployment BIP9Deployment::threshold
GLOBAL_THRESHOLD = 108  # 75% of 144 — chain-wide nRuleChangeActivationThreshold

VB_TOP_BITS = 0x20000000        # (nVersion & 0xE0000000) == 0x20000000 => BIP9-counting block
ALGO_SHA256D = 1 << 9           # nVersion algo field (bits 9-11): sha256d = value 1
LEGBIT = 0x4                    # bit 2 (non-consensus, set on real Argentum blocks)
SEGWIT_BIT = 1 << 3             # SegWit signals on bit 3

VERSION_NOSIGNAL = VB_TOP_BITS | ALGO_SHA256D | LEGBIT   # 0x20000204
VERSION_SIGNAL = VERSION_NOSIGNAL | SEGWIT_BIT           # 0x2000020c


class SegwitThresholdBoundaryTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # Stage a real BIP9 walk (the regtest default is ALWAYS_ACTIVE):
        # start at time 0, never time out. -vbparams only replaces
        # start/timeout/min_activation_height — the 95% threshold stays in force.
        self.extra_args = [["-vbparams=segwit:0:9223372036854775807"]]

    def _segwit(self, node):
        return node.getdeploymentinfo()["deployments"]["segwit"]

    def _submit_period(self, node, n_signal):
        """Craft one full 144-block period: n_signal signalling blocks, then non-signalling.

        Empty deterministic blocks: coinbase-only, nTime = tip mediantime + 1,
        default regtest nBits, solved as sha256d (pure-Python PoW)."""
        for i in range(PERIOD):
            tip = node.getbestblockhash()
            hdr = node.getblockheader(tip)
            version = VERSION_SIGNAL if i < n_signal else VERSION_NOSIGNAL
            block = create_block(int(tip, 16), create_coinbase(hdr["height"] + 1),
                                 hdr["mediantime"] + 1, version=version)
            block.solve()
            assert_equal(node.submitblock(block.serialize().hex()), None)

    def run_test(self):
        node = self.nodes[0]

        self.log.info("DEFINED period [0,143]: mine to height 143 (signalling irrelevant here)")
        self.generate(node, PERIOD - 1)
        assert_equal(node.getblockcount(), PERIOD - 1)
        dep = self._segwit(node)
        assert_equal(dep["active"], False)
        assert_equal(dep["bip9"]["status"], "defined")
        assert_equal(dep["bip9"]["status_next"], "started")

        self.log.info("period [144,287]: EXACTLY 136 signalling — >= the 75% global 108, < the 95% segwit 137")
        self._submit_period(node, SEGWIT_THRESHOLD - 1)
        assert_equal(node.getblockcount(), 2 * PERIOD - 1)  # tip 287

        dep = self._segwit(node)
        bip9 = dep["bip9"]
        stats = bip9["statistics"]
        # THE boundary proof: 136 signals would have locked in under the chain-wide
        # 75% (108); under SegWit's own 95% (137) the deployment must stay STARTED.
        assert_equal(bip9["status"], "started")
        assert_equal(bip9["status_next"], "started")
        assert_equal(bip9["since"], PERIOD)
        assert_equal(bip9["bit"], 3)
        assert_equal(dep["active"], False)
        assert_equal(stats["period"], PERIOD)
        assert_equal(stats["elapsed"], PERIOD)
        assert_equal(stats["count"], SEGWIT_THRESHOLD - 1)
        assert_equal(stats["threshold"], SEGWIT_THRESHOLD)
        assert_equal(stats["possible"], False)  # the full period elapsed with 136 < 137
        assert stats["count"] >= GLOBAL_THRESHOLD  # non-vacuity: the 75% rule WOULD have passed
        assert_equal(bip9["signalling"], "#" * (SEGWIT_THRESHOLD - 1) + "-" * (PERIOD - SEGWIT_THRESHOLD + 1))

        # Global-inheritance control in the SAME run: testdummy (regtest bit 6,
        # start time 0, no per-deployment override) resolves to the chain-wide 108.
        dummy9 = node.getdeploymentinfo()["deployments"]["testdummy"]["bip9"]
        assert_equal(dummy9["status"], "started")
        assert_equal(dummy9["statistics"]["period"], PERIOD)
        assert_equal(dummy9["statistics"]["threshold"], GLOBAL_THRESHOLD)
        assert_equal(dummy9["statistics"]["count"], 0)  # crafted blocks never set bit 6

        self.log.info("period [288,431]: EXACTLY 137 signalling — meets the 95% -> LOCKED_IN")
        self._submit_period(node, SEGWIT_THRESHOLD)
        assert_equal(node.getblockcount(), 3 * PERIOD - 1)  # tip 431

        dep = self._segwit(node)
        bip9 = dep["bip9"]
        stats = bip9["statistics"]
        assert_equal(bip9["status"], "started")          # tip 431 itself is still in the STARTED period
        assert_equal(bip9["status_next"], "locked_in")   # 137 >= 137: the next period locks in
        assert_equal(stats["count"], SEGWIT_THRESHOLD)
        assert_equal(stats["threshold"], SEGWIT_THRESHOLD)
        assert_equal(stats["possible"], True)
        assert_equal(bip9["signalling"], "#" * SEGWIT_THRESHOLD + "-" * (PERIOD - SEGWIT_THRESHOLD))
        assert_equal(dep["active"], False)

        self.log.info("LOCKED_IN period [432,575] -> ACTIVE for block 576 (next-block semantics at tip 575)")
        self.generate(node, PERIOD)
        assert_equal(node.getblockcount(), 4 * PERIOD - 1)  # tip 575

        dep = self._segwit(node)
        bip9 = dep["bip9"]
        assert_equal(bip9["status"], "locked_in")
        assert_equal(bip9["since"], 3 * PERIOD)          # LOCKED_IN since 432
        assert_equal(bip9["status_next"], "active")
        assert_equal(dep["active"], True)                # active == next-block-ACTIVE: flips AT tip 575
        assert_equal(dep["height"], 4 * PERIOD)          # rules enforced from 576
        assert "threshold" not in bip9["statistics"]     # locked_in: threshold/possible omitted

        self.generate(node, 1)                           # block 576 — the first ACTIVE block
        dep = self._segwit(node)
        bip9 = dep["bip9"]
        assert_equal(bip9["status"], "active")
        assert_equal(bip9["since"], 4 * PERIOD)
        assert_equal(bip9["status_next"], "active")
        assert_equal(dep["active"], True)
        assert_equal(dep["height"], 4 * PERIOD)

        self.log.info("PASS: 136 signals (>=75% global) did NOT lock in, 137 (95%) did; "
                      "testdummy inherited the global 108 in the same run; ACTIVE from 576")


if __name__ == "__main__":
    SegwitThresholdBoundaryTest().main()
