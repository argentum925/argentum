#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a stem transaction reaches its destination unless this node already sent it there.

BIP 156: "If the outcome is "Dandelion transaction," then the node MUST transmit the
transaction to the appropriate Dandelion destination." It makes no exception for a
destination that may already have the transaction. The send check also skipped the
destination when one of two filters held the hash: what that peer announced to us,
and ordinary relay. A filter can match a hash it never held, and a skipped transaction
can fluff from this node when its embargo expires.

A false match cannot be made on demand, so cases 1, 2, 4 and 5 put the hash in a
filter honestly: the destination announces the transaction before the node sends it.

0. CONTROL -- no announcement; the destination receives the transaction.
1. STEM ANNOUNCEMENT -- the destination announced the txid as a Dandelion inv.
2. ORDINARY ANNOUNCEMENT -- the destination announced the txid as an ordinary inv.
3. ALREADY SENT -- the transaction is submitted again after it reached the
   destination, while it is still in its stem phase; the node does not hand it to a
   destination again, so no second copy is sent.
4. RELAYED, STEM ANNOUNCEMENT -- as case 1, for a transaction an inbound peer stems
   to the node.
5. RELAYED, ORDINARY ANNOUNCEMENT -- as case 2, for a relayed transaction.
Each time the destination must receive exactly one copy while the transaction is
still embargoed.
"""

from test_framework.messages import CInv, MSG_DANDELION, MSG_TX, msg_dandeliontx, msg_getdata, msg_inv
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# Long enough that each transaction is still embargoed when it is checked.
EMBARGO_SECONDS = 60


class StemDestination(P2PInterface):
    """A Dandelion-capable peer that counts the stem transactions sent to it. It never
    answers a getdata."""

    def __init__(self):
        # Without wtxid relay the node records an ordinary inv under the txid, the hash
        # the stem send check looks up.
        super().__init__(wtxidrelay=False)
        self.dandelion_txs = {}

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_dandeliontx(self, message):
        # on_message already holds p2p_lock; taking it here deadlocks the net thread.
        txid = message.tx.rehash()
        self.dandelion_txs[txid] = self.dandelion_txs.get(txid, 0) + 1

    def tx_count(self, txid):
        with p2p_lock:
            return self.dandelion_txs.get(txid, 0)


class DandelionStemSendTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        # A long fixed embargo keeps each transaction in the stem phase while it is
        # checked; -dandelionfluff=0 stops the relay path's dice fluffing the relayed
        # transactions of cases 4 and 5.
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
        ]]

    def stemming(self):
        return self.nodes[0].getnetworkinfo()["dandelion"]["stemming"]

    def check_one_copy(self, dest, txid):
        self.wait_until(lambda: dest.tx_count(txid) >= 1, timeout=20)
        dest.sync_with_ping()
        assert_equal(dest.tx_count(txid), 1)
        assert txid not in self.nodes[0].getrawmempool(), "transaction should still be embargoed"

    def send_and_check(self, dest, tx):
        self.nodes[0].sendrawtransaction(tx["hex"])
        self.check_one_copy(dest, tx["txid"])

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 120)

        self.log.info("Attach an outbound Dandelion-capable peer as the stem destination")
        dest = node.add_outbound_p2p_connection(StemDestination(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(self.stemming, timeout=20)

        self.log.info("Control: with no announcement, the destination receives the transaction")
        self.send_and_check(dest, self.wallet.create_self_transfer())

        self.log.info("A destination that announced the txid as a Dandelion inv still receives the transaction")
        tx = self.wallet.create_self_transfer()
        dest.send_and_ping(msg_inv([CInv(MSG_DANDELION, int(tx["txid"], 16))]))
        self.send_and_check(dest, tx)

        self.log.info("A destination that announced the txid as an ordinary inv still receives the transaction")
        tx = self.wallet.create_self_transfer()
        dest.send_and_ping(msg_inv([CInv(MSG_TX, int(tx["txid"], 16))]))
        self.send_and_check(dest, tx)

        self.log.info("A transaction already sent to the destination is not sent again")
        tx = self.wallet.create_self_transfer()
        self.send_and_check(dest, tx)
        # A second submission during the stem phase is not handed to a destination again.
        with node.assert_debug_log(expected_msgs=["BroadcastTransaction: {} is already in its stem phase; not handing it to a destination again".format(tx["txid"])]):
            node.sendrawtransaction(tx["hex"])
        # The stem queue is flushed on every send pass, so after two round trips a
        # second copy would have arrived.
        dest.sync_with_ping()
        dest.sync_with_ping()
        assert_equal(dest.tx_count(tx["txid"]), 1)
        assert tx["txid"] not in node.getrawmempool(), "transaction should still be embargoed"

        self.log.info("Attach an inbound peer that stems transactions to the node")
        source = node.add_p2p_connection(P2PInterface())

        self.log.info("A relayed transaction reaches a destination that announced it as a Dandelion inv")
        tx = self.wallet.create_self_transfer()
        dest.send_and_ping(msg_inv([CInv(MSG_DANDELION, int(tx["txid"], 16))]))
        source.send_and_ping(msg_dandeliontx(tx["tx"]))
        self.check_one_copy(dest, tx["txid"])

        self.log.info("A relayed transaction reaches a destination that announced it as an ordinary inv")
        tx = self.wallet.create_self_transfer()
        dest.send_and_ping(msg_inv([CInv(MSG_TX, int(tx["txid"], 16))]))
        source.send_and_ping(msg_dandeliontx(tx["tx"]))
        self.check_one_copy(dest, tx["txid"])


if __name__ == '__main__':
    DandelionStemSendTest().main()
