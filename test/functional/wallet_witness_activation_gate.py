#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""arg: witness address-type activation gate.

argentum defers SegWit/Taproot to an upgrade height, so before activation a
witness output is anyone-can-spend. The wallet must therefore refuse to hand out
P2SH-SegWit / Bech32 (and Bech32m) receive AND change addresses until the
deployment is active, and only vend legacy -- otherwise a deposit to such an
address is stealable. Once SegWit activates the gate auto-clears.

Regtest normally has SegWit active from genesis, so this test defers it with
-testactivationheight=segwit@<H>. node1 additionally sets -addresstype=bech32 to
exercise the operator config path (the sharp edge: a bech32
DEFAULT would poison every deposit address).
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_raises_rpc_error

SEGWIT_H = 20


class WitnessActivationGateTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [
            [f"-testactivationheight=segwit@{SEGWIT_H}"],
            [f"-testactivationheight=segwit@{SEGWIT_H}", "-addresstype=bech32"],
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

    def run_test(self):
        node = self.nodes[0]
        assert node.getblockcount() < SEGWIT_H  # SegWit not active yet

        self.log.info("SegWit inactive: legacy works, witness types refused (receive + change)")
        node.getnewaddress("", "legacy")     # allowed
        node.getrawchangeaddress("legacy")   # allowed
        for t in ("bech32", "p2sh-segwit"):
            assert_raises_rpc_error(-12, "SegWit is not active", node.getnewaddress, "", t)
            assert_raises_rpc_error(-12, "SegWit is not active", node.getrawchangeaddress, t)

        self.log.info("Operator -addresstype=bech32 default is refused too (no stealable deposit addr)")
        # node1's wallet default address type is bech32; getnewaddress with no
        # explicit type resolves to that default and must still be refused.
        assert_raises_rpc_error(-12, "SegWit is not active", self.nodes[1].getnewaddress)

        self.log.info("Mine past activation: witness types auto-enable")
        self.generatetoaddress(node, SEGWIT_H, node.getnewaddress("", "legacy"), 1000000, "sha256d")
        assert node.getblockcount() >= SEGWIT_H
        addr = node.getnewaddress("", "bech32")
        assert addr.startswith("agrt1"), f"expected regtest bech32 (agrt1...), got {addr}"
        node.getrawchangeaddress("bech32")      # now allowed
        node.getnewaddress("", "p2sh-segwit")   # now allowed


if __name__ == "__main__":
    WitnessActivationGateTest().main()
