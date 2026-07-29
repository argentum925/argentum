#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the Dandelion fallback: broadcasting with no stem destination available.

When a node has Dandelion enabled but no Dandelion-capable peer to stem to,
BroadcastTransaction takes a fallback branch that moves the transaction out of the
stempool and submits it to the main mempool for ordinary diffusion. BIP156 requires
the transaction to reach the network either way -- a node with no stem successor
must still relay, not silently hold or drop.

This branch matters more here than upstream. argentum's live network does not speak
Dandelion, so a node with the feature enabled finds no destination and takes this
path for EVERY transaction it originates, where a network whose peers all support
Dandelion would take it only transiently. It had no test: the two missing locks it
carried (removeRecursive without the stempool's cs, ProcessTransaction without
cs_main) were invisible on a release build, because AssertLockHeld compiles to an
empty function unless DEBUG_LOCKORDER is defined (sync.h). Only a debug build
surfaced them. This test pins the behaviour so the branch is exercised by the
ordinary suite as well.

Run under --enable-debug to additionally assert the locking is correct.
"""

from decimal import Decimal

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_greater_than


class DandelionFallbackTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        # Dandelion ON, but the node is given no peers at all, so it can never
        # acquire a stem destination -- the fallback is the only reachable path.
        self.extra_args = [["-dandelion=1"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def run_test(self):
        node = self.nodes[0]
        self.generate(node, 101, sync_fun=self.no_op)

        # Precondition: no peers, therefore no Dandelion destination. If this ever
        # becomes false the test is no longer exercising the fallback.
        assert_equal(node.getconnectioncount(), 0)

        self.log.info("Broadcasting with Dandelion enabled and no stem destination")
        addr = node.getnewaddress()
        txid = node.sendtoaddress(addr, Decimal("1.0"))

        # The fallback must place the transaction in the MAIN mempool. Holding it in
        # the stempool forever, or dropping it, would mean a Dandelion-enabled node
        # on a non-Dandelion network could never transact.
        assert txid in node.getrawmempool(), "fallback did not reach the main mempool"

        self.log.info("Transaction is spendable and mines normally")
        self.generate(node, 1, sync_fun=self.no_op)
        assert txid not in node.getrawmempool(), "transaction did not leave the mempool"
        assert_equal(node.gettransaction(txid)["confirmations"], 1)

        # The fallback runs per broadcast, so exercise it repeatedly: the locking
        # defects it carried were unsynchronised access, which a single pass through
        # a quiet node can miss entirely.
        self.log.info("Repeating the fallback to exercise it under load")
        txids = [node.sendtoaddress(addr, Decimal("0.1")) for _ in range(10)]
        mempool = node.getrawmempool()
        for t in txids:
            assert t in mempool, f"fallback dropped {t}"
        assert_greater_than(len(mempool), 9)

        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getrawmempool(), [])

        # Negative control: with Dandelion OFF the same broadcast must behave
        # identically. If this diverged, the assertions above would be describing
        # Dandelion's behaviour rather than the fallback's equivalence to plain
        # relay, and the test would prove much less than it appears to.
        self.log.info("Negative control: -dandelion=0 reaches the mempool the same way")
        self.restart_node(0, extra_args=["-dandelion=0"])
        txid_off = self.nodes[0].sendtoaddress(addr, Decimal("1.0"))
        assert txid_off in self.nodes[0].getrawmempool(), "non-Dandelion broadcast failed"


if __name__ == "__main__":
    DandelionFallbackTest().main()
