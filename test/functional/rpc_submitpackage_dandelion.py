#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""submitpackage must succeed on a -dandelion=1 node (the default outside regtest).

submitpackage accepts the package into the mempool via ProcessNewPackage, then
reannounces each transaction through BroadcastTransaction. With Dandelion on,
BroadcastTransaction used to put a transaction that was ALREADY in the
mempool through the embargo/stem path; with no stem destination it fell back to
re-submitting via ProcessTransaction, which returned txn-already-in-mempool, so a
successful submission was reported to the caller as a failure (RPC -26). A
transaction already in the mempool is public and must be reannounced, not
re-embargoed.

That fallback is gone, so the same mistake no longer raises. On this node, which
has no stem destination, the transaction is embargoed, the embargo pass drops the
entry once it finds the transaction in the mempool, and nothing announces it. A successful RPC with both transactions in the
mempool cannot show that, so each case also has a connected peer wait for an inv of
both transactions.

1. DANDELION ON (the default outside regtest) -- submitpackage of a parent+child
   package succeeds with -dandelion=1, both transactions are in the mempool, and
   the peer is told of both.
2. STEM-PHASE PARENT -- a package gets no stem phase, as in Bitcoin Core, and that
   includes a parent this node still holds in the stem phase: a parent sent with
   sendrawtransaction and then submitted again with a child is announced before
   its embargo would have ended. doc/DANDELION_INFO.md and the RPC help say so;
   the help is checked here too.
3. CONTROL -- the same package shape succeeds with -dandelion=0, with the same
   checks as case 1. If this failed too, case 1 would not show the failure was
   Dandelion-specific.
"""

import time

from test_framework.p2p import P2PTxInvStore
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 60


class SubmitPackageDandelionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # Dandelion is ON by default outside regtest, but regtest defaults it off, so it
        # is enabled explicitly. No peers, so no stem destination -- exactly the state
        # that took the failing fallback. A fixed embargo gives case 2 a known window.
        self.extra_args = [["-dandelion=1", f"-dandelionembargo={EMBARGO_SECONDS}"]]

    def submit_and_check(self, node, label):
        wallet = MiniWallet(node)
        self.generate(wallet, 200)
        parent = wallet.create_self_transfer_multi(num_outputs=2)
        child = wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][0])
        peer = node.add_p2p_connection(P2PTxInvStore())
        # Must not raise. Before the fix this raised JSONRPCException -26
        # "txn-already-in-mempool" even though the package WAS accepted.
        res = node.submitpackage([parent["hex"], child["hex"]])
        self.log.info("[%s] submitpackage returned %s", label, res)
        mempool = set(node.getrawmempool())
        assert parent["txid"] in mempool, f"[{label}] parent not in mempool"
        assert child["txid"] in mempool, f"[{label}] child not in mempool"
        # Reannounced, not re-embargoed: the peer hears of both.
        peer.wait_for_broadcast([parent["wtxid"], child["wtxid"]])
        return parent["txid"], child["txid"]

    def stem_parent_then_package(self, node):
        wallet = MiniWallet(node)
        self.generate(wallet, 200)
        parent = wallet.create_self_transfer_multi(num_outputs=2)
        child = wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][0])
        node.disconnect_p2ps()
        peer = node.add_p2p_connection(P2PTxInvStore())
        sent = time.time()
        node.sendrawtransaction(parent["hex"])
        # No stem destination, so the parent waits out its embargo in the stempool.
        assert parent["txid"] not in node.getrawmempool(), "parent should be in the stem phase"
        node.submitpackage([parent["hex"], child["hex"]])
        peer.wait_for_broadcast([parent["wtxid"], child["wtxid"]])
        elapsed = time.time() - sent
        assert elapsed < EMBARGO_SECONDS, f"parent announced after {elapsed:.1f}s, not before its embargo ended"
        self.log.info("Parent announced %.1fs after sendrawtransaction, inside its %ds embargo", elapsed, EMBARGO_SECONDS)

    def run_test(self):
        node = self.nodes[0]
        self.log.info("Case 1: submitpackage on the -dandelion=1 node, the default outside regtest")
        self.submit_and_check(node, "dandelion=1")

        self.log.info("Case 2: a package gets no stem phase, even for a parent still in it")
        assert "no stem phase" in node.help("submitpackage"), "submitpackage help does not say it skips the stem phase"
        self.stem_parent_then_package(node)

        self.log.info("Control: submitpackage on -dandelion=0")
        self.restart_node(0, extra_args=["-dandelion=0"])
        self.submit_and_check(self.nodes[0], "control dandelion=0")


if __name__ == "__main__":
    SubmitPackageDandelionTest().main()
