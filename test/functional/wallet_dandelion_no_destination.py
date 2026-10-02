#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a node with no stem destination still delivers, via the embargo.

When a node has Dandelion enabled and no peer to stem to, it keeps the transaction it originated in
the stempool and lets the embargo timer fluff it into the mempool. It does NOT announce immediately:
BIP 156 says such a node's behaviour "naturally decays to that of a Bitcoin node without Dandelion
support due to the Dandelion transaction embargoes", and the reference implementation has no
immediate-broadcast branch at all.

What must not be lost is delivery. A transaction held forever, or dropped, would mean a
Dandelion-enabled node on a network with no Dandelion peers could never transact -- and that is
argentum's live network today, so this path is taken for every transaction such a node originates.
This test pins the delivery half: the transaction is not in the mempool at once, it arrives when the
embargo expires, it is spendable and mines normally, and the same holds for many transactions at
once.

(This file previously asserted the opposite -- that the node moved the transaction to the mempool
and announced it immediately. That behaviour was removed as a divergence from both the
specification and the reference; the coverage it provided is preserved here against the corrected
premise.)

Run under --enable-debug to additionally assert the locking is correct.
"""

import time
from decimal import Decimal

from test_framework.messages import CInv, MSG_DANDELION, msg_getdata
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_greater_than

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1


class StemDestination(P2PInterface):
    """Answers the discovery probe and records the stem transactions it is given."""

    def __init__(self):
        super().__init__()
        self.seen = set()

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_dandeliontx(self, message):
        self.seen.add(message.tx.rehash())

    def on_inv(self, message):
        pass

    def got(self, txid):
        with p2p_lock:
            return txid in self.seen


class DandelionNoDestinationDeliveryTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        # Dandelion ON, but the node is given no peers at all, so it can never
        # acquire a stem destination -- the fallback is the only reachable path.
        # A short embargo: the point is the delivery, not the wait.
        self.extra_args = [["-dandelion=1", "-dandelionembargo=2"]]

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

        # Embargoed first -- the node must not have announced it or moved it to the mempool yet.
        assert txid not in node.getrawmempool(), "transaction was not embargoed"
        # ... and delivered when the timer expires. Holding it forever, or dropping it, would mean
        # a Dandelion-enabled node on a non-Dandelion network could never transact.
        self.wait_until(lambda: txid in node.getrawmempool(), timeout=60)

        self.log.info("Transaction is spendable and mines normally")
        self.generate(node, 1, sync_fun=self.no_op)
        assert txid not in node.getrawmempool(), "transaction did not leave the mempool"
        assert_equal(node.gettransaction(txid)["confirmations"], 1)

        # The fallback runs per broadcast, so exercise it repeatedly: the locking
        # defects it carried were unsynchronised access, which a single pass through
        # a quiet node can miss entirely.
        self.log.info("Repeating it to exercise the path under load")
        txids = [node.sendtoaddress(addr, Decimal("0.1")) for _ in range(10)]
        # Every one of them must arrive once its own embargo expires; none may be stranded.
        self.wait_until(lambda: all(t in node.getrawmempool() for t in txids), timeout=90)
        assert_greater_than(len(node.getrawmempool()), 9)

        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getrawmempool(), [])

        # A payment often spends the change of the previous one, and during the embargo that
        # change's parent lives only in the stempool. The broadcast pre-checks must judge such a
        # child against the pool it will actually enter -- checked against the mempool alone its
        # inputs look missing, the transaction is refused everywhere, and the wallet is left
        # holding a stranded transaction it believes it sent. Force the situation: one confirmed
        # coin, so every send after the first can only spend embargoed change.
        self.log.info("Chained spends during the embargo")
        node.sendall(recipients=[node.getnewaddress()])
        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getrawmempool(), [])
        chain_txids = [node.sendtoaddress(addr, Decimal("0.1")) for _ in range(4)]
        # Embargoed, not announced...
        assert_equal(node.getrawmempool(), [])
        # ... and none stranded: every link fluffs into the mempool on its timer.
        self.wait_until(lambda: all(t in node.getrawmempool() for t in chain_txids), timeout=90)

        # The same pre-check serves sendrawtransaction, whose default maxfeerate also arms it.
        # A raw child of a still-embargoed parent must be accepted, not returned missing-inputs.
        self.log.info("Raw child of an embargoed parent via sendrawtransaction")
        parent_txid = node.sendtoaddress(addr, Decimal("0.1"))
        assert parent_txid not in node.getrawmempool(), "parent was not embargoed"
        parent = node.gettransaction(parent_txid, True, True)["decoded"]
        change_n, change_value = next((v["n"], v["value"]) for v in parent["vout"]
                                      if v["value"] > Decimal("0.1"))
        raw = node.createrawtransaction(
            [{"txid": parent_txid, "vout": change_n}],
            {node.getnewaddress(): change_value - Decimal("0.01")})
        # The parent is only in the stempool, which the signer's UTXO lookup does not see, so the
        # prevout is supplied explicitly -- the raw API's own mechanism for spending an output the
        # node cannot resolve.
        prevtx = {"txid": parent_txid, "vout": change_n, "amount": change_value,
                  "scriptPubKey": parent["vout"][change_n]["scriptPubKey"]["hex"]}
        signed = node.signrawtransactionwithwallet(raw, [prevtx])
        assert_equal(signed["complete"], True)
        child_txid = node.sendrawtransaction(signed["hex"])
        self.wait_until(lambda: child_txid in node.getrawmempool(), timeout=90)

        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getrawmempool(), [])

        # A child's embargo can expire while its parent is still embargoed -- stem relay assigns
        # every hop an independent random timer, so nothing orders them. Such a child is early,
        # not invalid: it must wait for its parent and fluff after it, not be dropped. Reproduce
        # it deterministically: resubmitting a transaction already in the stempool re-arms its
        # embargo, so the parent's timer can be pushed past the child's after the child is sent.
        self.log.info("A child whose embargo expires before its parent's waits for the parent")
        self.restart_node(0, extra_args=["-dandelion=1", "-dandelionembargo=6",
                                         "-debug=dandelion"])
        # One spendable coin, so the child can only be a spend of the parent's change.
        node.sendall(recipients=[node.getnewaddress()])
        parent_txid = node.sendtoaddress(addr, Decimal("0.1"))
        parent_hex = node.gettransaction(parent_txid)["hex"]
        child_txid = node.sendtoaddress(addr, Decimal("0.1"))
        assert_equal(node.getrawmempool(), [])
        # Push the parent's embargo past the child's. The child now expires first.
        time.sleep(2)
        with node.assert_debug_log(["deferring its fluff until after the parent's"], timeout=30):
            assert_equal(node.sendrawtransaction(parent_hex), parent_txid)
        # Both arrive: the parent on its (renewed) timer, the child on the round after it.
        self.wait_until(lambda: parent_txid in node.getrawmempool(), timeout=90)
        self.wait_until(lambda: child_txid in node.getrawmempool(), timeout=90)

        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getrawmempool(), [])

        # The wallet's own resubmit, which CWallet::postInitProcess makes when a wallet holding an
        # unconfirmed transaction is loaded, calls BroadcastTransaction with relay=false. That relays
        # nothing: no new embargo, no stem push and no broadcast, so the embargo the transaction got
        # when it was sent is what delivers it.
        self.log.info("The wallet's no-relay resubmit leaves the transaction's embargo as it was")
        self.restart_node(0, extra_args=["-dandelion=1", "-dandelionembargo=30",
                                         "-debug=dandelion"])
        held = node.sendtoaddress(addr, Decimal("0.1"))
        assert held not in node.getrawmempool(), "transaction was not embargoed"
        with node.assert_debug_log(
                expected_msgs=[f"Submitting wtx {held} to mempool for relay",
                               f"Transaction {held} already in stempool"],
                unexpected_msgs=[f"dandeliontx {held} embargoed",
                                 "(relay=false)",
                                 "No Dandelion-capable peers available",
                                 "remains in stempool awaiting Dandelion peers",
                                 "will fallback to regular broadcast"],
                timeout=30):
            node.unloadwallet(self.default_wallet_name)
            node.loadwallet(self.default_wallet_name)

        # That embargo is testable: give the node the stem destination it never had, and the
        # embargoed transaction is still not handed to it. Nothing re-routes a transaction once
        # it is embargoed, so its timer stays the only delivery.
        self.log.info("A destination arriving mid-embargo is not given the embargoed transaction")
        dest = node.add_outbound_p2p_connection(StemDestination(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)
        assert held not in node.getrawmempool(), "the embargo expired before the destination arrived"
        assert not dest.got(held), "an embargoed transaction was re-routed to a new destination"
        self.wait_until(lambda: held in node.getrawmempool(), timeout=120)
        assert not dest.got(held), "the transaction was stemmed instead of fluffing on its timer"

        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getrawmempool(), [])

        # Negative control: with Dandelion OFF there is no embargo, so the same broadcast reaches
        # the mempool immediately. It is what makes the assertions above mean something -- they
        # describe the embargo, not some general property of broadcasting.
        self.log.info("Negative control: -dandelion=0 reaches the mempool at once, no embargo")
        self.restart_node(0, extra_args=["-dandelion=0"])
        txid_off = self.nodes[0].sendtoaddress(addr, Decimal("1.0"))
        assert txid_off in self.nodes[0].getrawmempool(), "non-Dandelion broadcast failed"


if __name__ == "__main__":
    DandelionNoDestinationDeliveryTest().main()
