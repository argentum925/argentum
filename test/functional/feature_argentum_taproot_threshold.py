#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Taproot's per-deployment 95% BIP9 threshold — the 136-vs-137 boundary proof (regtest).

Taproot activates via BIP9 versionbits (bit 4) with its OWN 95% threshold
(BIP9Deployment::threshold, regtest 137 of 144) instead of the chain-wide 75%
nRuleChangeActivationThreshold (regtest 108 of 144) that every deployment without
an override inherits. feature_argentum_taproot_activation.py proves SegWit and
Taproot CO-ACTIVATE when a daemon miner signals both bits, but its periods carry
144 of 144 signals — which clears 137 and 108 alike, so it can only assert the
threshold that getdeploymentinfo REPORTS, never the one the node ENFORCES.
This test supplies the missing behavioural half:

  * period [144,287] gets EXACTLY 136 bit-4 signals — 136 >= 108, so the chain-wide
    75% would have locked Taproot in; under the 95% rule the state must stay STARTED.
    That single period separates the two thresholds.
  * period [288,431] gets EXACTLY 137 bit-4 signals — the minimum meeting 95% — and
    must lock in.
  * SegWit (bit 3) is read in the SAME run as the bit-independence control: the
    crafted blocks never set bit 3, so SegWit must sit at count 0 and stay STARTED
    while Taproot advances. The two deployments are independent state machines, and
    GetBlockScriptFlags sets SCRIPT_VERIFY_TAPROOT from DEPLOYMENT_TAPROOT alone.
  * testdummy (regtest bit 6, no override) is the inheritance control: its
    statistics.threshold must resolve to the chain-wide 108.

Signalling periods are crafted deterministically (submitblock, empty sha256d
blocks — the only algo with a pure-Python PoW) so the signal count per period is
exact; a daemon miner would auto-signal every started bit.
"""

from test_framework.blocktools import create_block, create_coinbase
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

PERIOD = 144             # regtest nMinerConfirmationWindow
TAPROOT_THRESHOLD = 137  # 95% of 144 — per-deployment BIP9Deployment::threshold
GLOBAL_THRESHOLD = 108   # 75% of 144 — chain-wide nRuleChangeActivationThreshold
NEVER = 9223372036854775807

VB_TOP_BITS = 0x20000000        # (nVersion & 0xE0000000) == 0x20000000 => BIP9-counting block
ALGO_SHA256D = 1 << 9           # nVersion algo field (bits 9-11): sha256d = value 1
LEGBIT = 0x4                    # bit 2 (non-consensus, set on real Argentum blocks)
TAPROOT_BIT = 1 << 4            # Taproot signals on bit 4
SEGWIT_BIT = 1 << 3             # SegWit signals on bit 3 — never set by this test

VERSION_NOSIGNAL = VB_TOP_BITS | ALGO_SHA256D | LEGBIT   # 0x20000204
VERSION_SIGNAL = VERSION_NOSIGNAL | TAPROOT_BIT          # 0x20000214


class TaprootThresholdBoundaryTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # Stage real BIP9 walks (the regtest default is ALWAYS_ACTIVE): start at
        # time 0, never time out. -vbparams only replaces start/timeout/
        # min_activation_height — each deployment's 95% threshold stays in force.
        self.extra_args = [["-vbparams=taproot:0:%d" % NEVER,
                            "-vbparams=segwit:0:%d" % NEVER]]

    def _dep(self, node, name):
        return node.getdeploymentinfo()["deployments"][name]

    def _submit_period(self, node, n_signal):
        """Craft one full 144-block period: n_signal bit-4 blocks, then non-signalling.

        Empty deterministic blocks: coinbase-only, nTime = tip mediantime + 1,
        default regtest nBits, solved as sha256d (pure-Python PoW)."""
        for i in range(PERIOD):
            tip = node.getbestblockhash()
            hdr = node.getblockheader(tip)
            version = VERSION_SIGNAL if i < n_signal else VERSION_NOSIGNAL
            assert_equal(version & SEGWIT_BIT, 0)  # this test never signals segwit
            block = create_block(int(tip, 16), create_coinbase(hdr["height"] + 1),
                                 hdr["mediantime"] + 1, version=version)
            block.solve()
            assert_equal(node.submitblock(block.serialize().hex()), None)

    def run_test(self):
        node = self.nodes[0]

        self.log.info("DEFINED period [0,143]: mine to height 143 (signalling irrelevant here)")
        self.generate(node, PERIOD - 1)
        assert_equal(node.getblockcount(), PERIOD - 1)
        dep = self._dep(node, "taproot")
        assert_equal(dep["active"], False)
        assert_equal(dep["bip9"]["status"], "defined")
        assert_equal(dep["bip9"]["status_next"], "started")

        self.log.info("period [144,287]: EXACTLY 136 bit-4 signals — >= the 75% global 108, < the 95% taproot 137")
        self._submit_period(node, TAPROOT_THRESHOLD - 1)
        assert_equal(node.getblockcount(), 2 * PERIOD - 1)  # tip 287

        dep = self._dep(node, "taproot")
        bip9 = dep["bip9"]
        stats = bip9["statistics"]
        # THE boundary proof: 136 signals would have locked in under the chain-wide
        # 75% (108); under Taproot's own 95% (137) the deployment must stay STARTED.
        assert_equal(bip9["status"], "started")
        assert_equal(bip9["status_next"], "started")
        assert_equal(bip9["since"], PERIOD)
        assert_equal(bip9["bit"], 4)
        assert_equal(dep["active"], False)
        assert_equal(stats["period"], PERIOD)
        assert_equal(stats["elapsed"], PERIOD)
        assert_equal(stats["count"], TAPROOT_THRESHOLD - 1)
        assert_equal(stats["threshold"], TAPROOT_THRESHOLD)
        assert_equal(stats["possible"], False)  # the full period elapsed with 136 < 137
        assert stats["count"] >= GLOBAL_THRESHOLD  # non-vacuity: the 75% rule WOULD have passed
        assert_equal(bip9["signalling"], "#" * (TAPROOT_THRESHOLD - 1) + "-" * (PERIOD - TAPROOT_THRESHOLD + 1))

        # Bit-independence control in the SAME run: the crafted blocks set bit 4 only,
        # so SegWit (bit 3) must have counted nothing and must not have advanced.
        seg9 = self._dep(node, "segwit")["bip9"]
        assert_equal(seg9["bit"], 3)
        assert_equal(seg9["status"], "started")
        assert_equal(seg9["status_next"], "started")
        assert_equal(seg9["statistics"]["count"], 0)
        assert_equal(seg9["statistics"]["threshold"], TAPROOT_THRESHOLD)  # segwit owns 95% too

        # Global-inheritance control: testdummy (regtest bit 6, start time 0, no
        # per-deployment override) resolves to the chain-wide 108.
        dummy9 = self._dep(node, "testdummy")["bip9"]
        assert_equal(dummy9["statistics"]["period"], PERIOD)
        assert_equal(dummy9["statistics"]["threshold"], GLOBAL_THRESHOLD)
        assert_equal(dummy9["statistics"]["count"], 0)  # crafted blocks never set bit 6

        self.log.info("period [288,431]: EXACTLY 137 bit-4 signals — meets the 95% -> LOCKED_IN")
        self._submit_period(node, TAPROOT_THRESHOLD)
        assert_equal(node.getblockcount(), 3 * PERIOD - 1)  # tip 431

        dep = self._dep(node, "taproot")
        bip9 = dep["bip9"]
        stats = bip9["statistics"]
        assert_equal(bip9["status"], "started")          # tip 431 itself is still in the STARTED period
        assert_equal(bip9["status_next"], "locked_in")   # 137 >= 137: the next period locks in
        assert_equal(stats["count"], TAPROOT_THRESHOLD)
        assert_equal(stats["threshold"], TAPROOT_THRESHOLD)
        assert_equal(stats["possible"], True)
        assert_equal(bip9["signalling"], "#" * TAPROOT_THRESHOLD + "-" * (PERIOD - TAPROOT_THRESHOLD))
        assert_equal(dep["active"], False)

        # SegWit still parked at zero after two full periods — the bits never bled.
        assert_equal(self._dep(node, "segwit")["bip9"]["status_next"], "started")

        self.log.info("LOCKED_IN period [432,575] -> ACTIVE for block 576 (next-block semantics at tip 575)")
        self.generate(node, PERIOD)
        assert_equal(node.getblockcount(), 4 * PERIOD - 1)  # tip 575
        dep = self._dep(node, "taproot")
        assert_equal(dep["bip9"]["status"], "locked_in")
        assert_equal(dep["active"], True)                # next-block active flips at tip 575
        assert_equal(dep["height"], 4 * PERIOD)          # 576

        self.generate(node, 1)  # 576 — first ACTIVE block
        dep = self._dep(node, "taproot")
        assert_equal(dep["bip9"]["status"], "active")
        assert_equal(dep["active"], True)
        assert_equal(dep["height"], 4 * PERIOD)

        self.log.info("PASS: Taproot's own 95% (137) enforced at the 136-vs-137 boundary; "
                      "bit 3 never signalled and SegWit never advanced")


if __name__ == "__main__":
    TaprootThresholdBoundaryTest().main()
