#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a stem transaction is sent to its destination exactly once.

The stem send path announced a transaction twice: it pushed the full DANDELIONTX
and also queued an inventory entry for the same transaction. The receiving peer
treats a Dandelion inv as new whenever the hash is absent from that peer's own
setDandelionInventoryReceived -- it does not consult its stempool -- so it
answers with a getdata even though the full transaction has already arrived.

Serving that getdata sends the transaction a second time. The embargo is meant to
refuse it, but mDandelionEmbargo is keyed by txid while a wtxid-relay peer asks by
wtxid, so for a segwit transaction the embargo lookup misses and the stem
transaction goes out twice on every hop.

1. NO REDUNDANT INV -- the destination is sent the transaction and nothing else.
2. NO DOUBLE SERVE -- a peer that asks for the wtxid anyway is not served the
   embargoed transaction a second time.
"""

from test_framework.messages import CInv, msg_getdata
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# protocol.h: MSG_DANDELION_TX, MSG_WITNESS_FLAG
MSG_DANDELION_TX = 6
MSG_WITNESS_FLAG = 1 << 30
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# Long enough that the transaction is still embargoed while we probe it.
EMBARGO_SECONDS = 60


class StemDestination(P2PInterface):
    """A Dandelion-capable peer that records what the stem path actually sends it."""

    def __init__(self):
        super().__init__()
        self.dandelion_txs = {}
        self.dandelion_invs = []

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_dandeliontx(self, message):
        # on_message already holds p2p_lock; taking it here deadlocks the net thread.
        txid = message.tx.rehash()
        self.dandelion_txs[txid] = self.dandelion_txs.get(txid, 0) + 1

    def on_inv(self, message):
        # Record Dandelion announcements and do NOT auto-request them; case 2
        # issues the getdata explicitly so the probe is the thing under test.
        for i in message.inv:
            if (i.type & ~MSG_WITNESS_FLAG) == MSG_DANDELION_TX and i.hash != DANDELION_DISCOVERYHASH:
                self.dandelion_invs.append(i)

    def tx_count(self, txid):
        with p2p_lock:
            return self.dandelion_txs.get(txid, 0)

    def inv_count(self):
        with p2p_lock:
            return len(self.dandelion_invs)


class DandelionRelayDedupTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        # A long fixed embargo keeps the transaction in the stem phase for the whole
        # test; -dandelionfluff=0 stops the per-hop dice ending it early.
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            "-debug=net",
        ]]

    def stemming(self):
        return self.nodes[0].getnetworkinfo()["dandelion"]["stemming"]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 120)

        self.log.info("Attach an outbound Dandelion-capable peer as the stem destination")
        dest = node.add_outbound_p2p_connection(StemDestination(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(self.stemming, timeout=20)

        tx = self.wallet.create_self_transfer()
        txid = tx["txid"]
        wtxid = tx["tx"].getwtxid()
        # MiniWallet spends a witness output, so the two hashes differ -- which is
        # what makes the txid-keyed embargo miss a wtxid lookup.
        assert wtxid != txid, "test needs a segwit transaction to exercise the wtxid path"

        node.sendrawtransaction(tx["hex"])
        self.wait_until(lambda: dest.tx_count(txid) >= 1, timeout=20)
        dest.sync_with_ping()

        self.log.info("The stem destination is sent the transaction and no redundant inv")
        assert_equal(dest.tx_count(txid), 1)
        assert_equal(dest.inv_count(), 0)

        self.log.info("A getdata for the wtxid must not be served while the transaction is embargoed")
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX | MSG_WITNESS_FLAG, int(wtxid, 16)))
        dest.send_and_ping(msg)
        # Still embargoed, so the count must not have moved.
        assert_equal(dest.tx_count(txid), 1)
        assert txid not in node.getrawmempool(), "transaction should still be embargoed"


if __name__ == '__main__':
    DandelionRelayDedupTest().main()
