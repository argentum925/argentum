#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""submitpackage must succeed on a -dandelion=1 node (the default outside regtest).

submitpackage accepts the package into the mempool via ProcessNewPackage, then
reannounces each transaction through BroadcastTransaction. With Dandelion on (the
default), BroadcastTransaction used to put a transaction that was ALREADY in the
mempool through the embargo/stem path; with no stem destination it fell back to
re-submitting via ProcessTransaction, which returned txn-already-in-mempool, so a
successful submission was reported to the caller as a failure (RPC -26). A
transaction already in the mempool is public and must be reannounced, not
re-embargoed.

1. DANDELION ON (the default outside regtest) -- submitpackage of a parent+child
   package succeeds with -dandelion=1 and both transactions are in the mempool.
2. CONTROL -- the same package shape succeeds with -dandelion=0. If this failed
   too, case 1 would not show the failure was Dandelion-specific.
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet


class SubmitPackageDandelionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # Dandelion is ON by default outside regtest, but regtest defaults it off, so it
        # is enabled explicitly. No peers, so no stem destination -- exactly the state
        # that took the failing fallback.
        self.extra_args = [["-dandelion=1"]]

    def submit_and_check(self, node, label):
        wallet = MiniWallet(node)
        self.generate(wallet, 200)
        parent = wallet.create_self_transfer_multi(num_outputs=2)
        child = wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][0])
        # Must not raise. Before the fix this raised JSONRPCException -26
        # "txn-already-in-mempool" even though the package WAS accepted.
        res = node.submitpackage([parent["hex"], child["hex"]])
        self.log.info("[%s] submitpackage returned %s", label, res)
        mempool = set(node.getrawmempool())
        assert parent["txid"] in mempool, f"[{label}] parent not in mempool"
        assert child["txid"] in mempool, f"[{label}] child not in mempool"
        return parent["txid"], child["txid"]

    def run_test(self):
        node = self.nodes[0]
        self.log.info("Case 1: submitpackage on the -dandelion=1 node, the default outside regtest")
        self.submit_and_check(node, "dandelion=1")

        self.log.info("Control: submitpackage on -dandelion=0")
        self.restart_node(0, extra_args=["-dandelion=0"])
        self.submit_and_check(self.nodes[0], "control dandelion=0")


if __name__ == "__main__":
    SubmitPackageDandelionTest().main()
