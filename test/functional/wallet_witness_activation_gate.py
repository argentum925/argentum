#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""arg: witness address-type activation gate.

argentum activates SegWit by BIP9 miner signaling, so before the deployment is
ACTIVE a witness output is anyone-can-spend. The wallet must therefore refuse to
hand out P2SH-SegWit / Bech32 (and Bech32m) receive AND change addresses until
activation, and only vend legacy -- otherwise a deposit to such an address is
stealable. Once SegWit activates the gate auto-clears.

Regtest normally has SegWit always active, so this test stages the deployment
with -vbparams=segwit:0:<no_timeout> and walks the real BIP9 ladder:
DEFINED [0,144) -> STARTED [144,288) (miner auto-signals bit 3) -> LOCKED_IN
[288,432) -> ACTIVE for block 432. The wallet gate reads next-block semantics
(isSegwitActive = DeploymentActiveAfter(tip)), so it must keep refusing up to
and including tip 430 (the next block, 431, is still LOCKED_IN -- an output
mined there would be anyone-can-spend) and flip exactly at tip 431, where any
transaction it funds can only ever confirm in block >= 432 under active rules.

node1 additionally sets -addresstype=bech32 to exercise the operator config
path (the sharp edge: a bech32 DEFAULT would poison every deposit
address).
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

NO_TIMEOUT = 9223372036854775807
VBPARAMS = f"-vbparams=segwit:0:{NO_TIMEOUT}"
# BIP9 on regtest: window 144, segwit per-deployment threshold 137 (95%). With
# the miner auto-signalling every block: DEFINED [0,144) -> STARTED [144,288)
# -> LOCKED_IN [288,432) -> ACTIVE for block 432 onward.
ACTIVATION_HEIGHT = 432


class WitnessActivationGateTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [
            [VBPARAMS],
            [VBPARAMS, "-addresstype=bech32"],
        ]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # The inherited framework imports a DigiByte-prefixed deterministic WIF
        # that Argentum rejects; we only need a wallet, so just create one.
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def assert_witness_refused(self, node):
        for t in ("bech32", "p2sh-segwit"):
            assert_raises_rpc_error(-12, "SegWit is not active", node.getnewaddress, "", t)
            assert_raises_rpc_error(-12, "SegWit is not active", node.getrawchangeaddress, t)

    def segwit_info(self, node):
        return node.getdeploymentinfo()["deployments"]["segwit"]

    def run_test(self):
        node = self.nodes[0]
        mineto = node.getnewaddress("", "legacy")

        self.log.info("DEFINED: legacy works, witness types refused (receive + change)")
        info = self.segwit_info(node)
        assert_equal(info["active"], False)
        assert_equal(info["bip9"]["status"], "defined")
        node.getnewaddress("", "legacy")     # allowed
        node.getrawchangeaddress("legacy")   # allowed
        self.assert_witness_refused(node)

        self.log.info("Operator -addresstype=bech32 default is refused too (no stealable deposit addr)")
        # node1's wallet default address type is bech32; getnewaddress with no
        # explicit type resolves to that default and must still be refused.
        assert_raises_rpc_error(-12, "SegWit is not active", self.nodes[1].getnewaddress)

        self.log.info("STARTED: signaling underway, per-deployment 95%% threshold live, still refused")
        self.generatetoaddress(node, 200, mineto, 1000000, "sha256d")
        self.sync_all()
        info = self.segwit_info(node)
        assert_equal(info["active"], False)
        assert_equal(info["bip9"]["status"], "started")
        # arg: segwit demands its own 95% supermajority (137/144), not the
        # chain-wide 75% (108/144) -- the per-deployment threshold override.
        assert_equal(info["bip9"]["statistics"]["threshold"], 137)
        assert_equal(info["bip9"]["statistics"]["period"], 144)
        self.assert_witness_refused(node)

        self.log.info("LOCKED_IN (tip %d): next block still LOCKED_IN -- must still refuse" % (ACTIVATION_HEIGHT - 2))
        self.generatetoaddress(node, ACTIVATION_HEIGHT - 2 - 200, mineto, 1000000, "sha256d")
        self.sync_all()
        assert_equal(node.getblockcount(), ACTIVATION_HEIGHT - 2)
        info = self.segwit_info(node)
        assert_equal(info["active"], False)
        assert_equal(info["bip9"]["status"], "locked_in")
        assert_equal(info["bip9"]["status_next"], "locked_in")
        self.assert_witness_refused(node)
        assert_raises_rpc_error(-12, "SegWit is not active", self.nodes[1].getnewaddress)

        self.log.info("FLIP (tip %d): next block is ACTIVE -- witness types auto-enable" % (ACTIVATION_HEIGHT - 1))
        # isSegwitActive() reads DeploymentActiveAfter(tip): at tip 431 any funded
        # transaction can only confirm in block >= 432, which enforces witness rules,
        # so vending witness addresses becomes safe exactly here.
        self.generatetoaddress(node, 1, mineto, 1000000, "sha256d")
        self.sync_all()
        assert_equal(node.getblockcount(), ACTIVATION_HEIGHT - 1)
        info = self.segwit_info(node)
        assert_equal(info["active"], True)
        assert_equal(info["bip9"]["status"], "locked_in")
        assert_equal(info["bip9"]["status_next"], "active")
        addr = node.getnewaddress("", "bech32")
        assert addr.startswith("agrt1"), f"expected regtest bech32 (agrt1...), got {addr}"

        self.log.info("ACTIVE (tip %d): deployment fully active, still enabled" % ACTIVATION_HEIGHT)
        self.generatetoaddress(node, 1, mineto, 1000000, "sha256d")
        self.sync_all()
        assert_equal(node.getblockcount(), ACTIVATION_HEIGHT)
        info = self.segwit_info(node)
        assert_equal(info["active"], True)
        assert_equal(info["bip9"]["status"], "active")
        assert_equal(info["bip9"]["since"], ACTIVATION_HEIGHT)
        node.getrawchangeaddress("bech32")      # now allowed
        node.getnewaddress("", "p2sh-segwit")   # now allowed
        self.nodes[1].getnewaddress()           # operator bech32 default now allowed


if __name__ == "__main__":
    WitnessActivationGateTest().main()
