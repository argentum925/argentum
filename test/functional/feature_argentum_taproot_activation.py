#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Taproot activates alongside SegWit via BIP9 (bit 4, 95%) and never before it (regtest).

argentum arms Taproot as its OWN BIP9 versionbits deployment (bit 4) with its own
95% threshold (137 of 144) and no timeout, signalling together with SegWit (bit 3).
The default block template signals every started bit (ComputeBlockVersion), so a
daemon miner signals BOTH bits by default. This test proves, on a real BIP9 walk
(the regtest default is ALWAYS_ACTIVE, replaced here via -vbparams):

  * both deployments walk DEFINED -> STARTED -> LOCKED_IN -> ACTIVE in lock-step;
  * Taproot carries its own 95% threshold (137), like SegWit (not the chain-wide 75%);
  * SegWit and Taproot become ACTIVE at the SAME height (co-activation).

GetBlockScriptFlags sets SCRIPT_VERIFY_TAPROOT on DEPLOYMENT_TAPROOT alone; it does not gate it on
SegWit. Taproot still never takes effect before SegWit: the interpreter only reaches taproot rules inside
VerifyWitnessProgram, which itself requires SCRIPT_VERIFY_WITNESS, so taproot cannot be
enforced without SegWit regardless. Co-activation is the behavioural change under test.
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

PERIOD = 144            # regtest nMinerConfirmationWindow
THRESHOLD = 137         # 95% of 144 — per-deployment BIP9Deployment::threshold (both segwit + taproot)
NEVER = 9223372036854775807


class TaprootActivationTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # Turn both into real BIP9 walks (regtest default = ALWAYS_ACTIVE): start at
        # time 0, never time out. -vbparams replaces only start/timeout/min_activation;
        # each deployment's own 95% threshold stays in force.
        self.extra_args = [["-vbparams=segwit:0:%d" % NEVER,
                            "-vbparams=taproot:0:%d" % NEVER]]

    def _dep(self, node, name):
        return node.getdeploymentinfo()["deployments"][name]

    def run_test(self):
        node = self.nodes[0]
        DEPS = ("segwit", "taproot")

        self.log.info("DEFINED [0,143]: both defined, next started")
        self.generate(node, PERIOD - 1)  # tip 143
        assert_equal(node.getblockcount(), PERIOD - 1)
        for name in DEPS:
            d = self._dep(node, name)
            assert_equal(d["active"], False)
            assert_equal(d["bip9"]["status"], "defined")
            assert_equal(d["bip9"]["status_next"], "started")

        self.log.info("STARTED [144,287]: daemon auto-signals BOTH bits -> 144 >= 137 -> locked_in next")
        self.generate(node, PERIOD)  # tip 287
        for name in DEPS:
            b = self._dep(node, name)["bip9"]
            assert_equal(b["status"], "started")
            assert_equal(b["status_next"], "locked_in")
            assert_equal(b["bit"], 3 if name == "segwit" else 4) # own signalling bit
            assert_equal(b["statistics"]["count"], PERIOD)        # every block signalled
            assert_equal(b["statistics"]["threshold"], THRESHOLD) # 95% for BOTH (not the 75% global)

        self.log.info("LOCKED_IN [288,431] -> ACTIVE at 432; SegWit and Taproot together")
        self.generate(node, PERIOD)  # tip 431
        heights = {}
        for name in DEPS:
            d = self._dep(node, name)
            assert_equal(d["bip9"]["status"], "locked_in")
            assert_equal(d["active"], True)          # next-block active flips at tip 431
            heights[name] = d["height"]
        # THE co-activation proof: identical first-active height for both deployments.
        assert_equal(heights["segwit"], heights["taproot"])
        assert_equal(heights["segwit"], 3 * PERIOD)  # 432

        self.generate(node, 1)  # 432 — first ACTIVE block for both
        for name in DEPS:
            d = self._dep(node, name)
            assert_equal(d["bip9"]["status"], "active")
            assert_equal(d["active"], True)
            assert_equal(d["height"], 3 * PERIOD)

        self.log.info("PASS: SegWit + Taproot co-signalled (bits 3+4, own 95%) and activated together at 432")


if __name__ == "__main__":
    TaprootActivationTest().main()
