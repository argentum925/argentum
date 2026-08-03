#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the embargo covers a stem transaction however it is asked for.

A stem transaction may be served from the stempool to a peer this node dialled, so that
a peer which does not speak Dandelion can still fetch what it was offered. That serve
answers an ordinary getdata, and the embargo has to apply to it exactly as it applies to
a getdata for a Dandelion transaction: while a transaction is embargoed, the fact that
this node holds it is the thing being hidden. A peer needs no privileged position to
ask -- sending a Dandelion inv is enough to put the hash in its own advertised set, and
simply never answering the discovery probe keeps it outside the Dandelion serve path.

1. REFUSED -- an embargoed stem transaction is answered notfound when asked for with a
   plain getdata, the same answer the Dandelion path gives.
2. SERVED -- once the embargo has lifted the same peer asking the same way IS served.
   The rule is about the embargo, not a blanket refusal of the plain path.

The control for case 1 is case 1 itself: the peer asks over both message types at the
same moment, and both must be refused. If the Dandelion path were to serve it, the
embargo would not have been in force and the test would prove nothing.
"""

from test_framework.messages import CInv, msg_getdata, msg_inv, msg_dandeliontx
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# protocol.h: MSG_TX, MSG_DANDELION_TX
MSG_TX = 1
MSG_DANDELION_TX = 6
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# Long enough that both requests in case 1 land inside the embargo, short enough that
# case 2 does not wait long for it to lift.
EMBARGO_SECONDS = 10


class SilentPeer(P2PInterface):
    """A peer that never answers the discovery probe, so it is not Dandelion-capable."""

    def __init__(self):
        super().__init__()
        self.txs = {}
        self.dandelion_txs = {}
        self.notfound_hashes = []

    def advertise(self, txid_int, kind):
        """Put a hash in this peer's advertised set the way any peer can -- by inv."""
        msg = msg_inv()
        msg.inv.append(CInv(kind, txid_int))
        self.send_message(msg)

    def request(self, txid_int, kind):
        msg = msg_getdata()
        msg.inv.append(CInv(kind, txid_int))
        self.send_message(msg)

    def on_tx(self, message):
        # on_message already holds p2p_lock; taking it here deadlocks the net thread.
        self.txs[message.tx.rehash()] = self.txs.get(message.tx.rehash(), 0) + 1

    def on_dandeliontx(self, message):
        self.dandelion_txs[message.tx.rehash()] = self.dandelion_txs.get(message.tx.rehash(), 0) + 1

    def on_notfound(self, message):
        for i in message.vec:
            self.notfound_hashes.append(i.hash)

    def on_inv(self, message):
        # Do not auto-request announcements; the requests here are the thing under test.
        pass

    def tx_count(self, txid):
        with p2p_lock:
            return self.txs.get(txid, 0)

    def dandelion_tx_count(self, txid):
        with p2p_lock:
            return self.dandelion_txs.get(txid, 0)

    def got_notfound(self, txid_int):
        with p2p_lock:
            return txid_int in self.notfound_hashes


class DandelionPeer(SilentPeer):
    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)


class DandelionEmbargoServeTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            # No fluff dice: the transaction stays embargoed for exactly its embargo.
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

        self.log.info("Attach the outbound stem destination")
        dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(self.stemming, timeout=20)

        # Dialled by us, so not an inbound peer, and it never answers the probe: this is
        # the peer the stempool serve is meant for.
        self.log.info("Attach a second outbound peer that does not speak Dandelion")
        asker = node.add_outbound_p2p_connection(SilentPeer(), p2p_idx=1)
        asker.sync_with_ping()

        self.log.info("Feed in a stem transaction; it is embargoed and stemmed onward")
        feeder = node.add_p2p_connection(DandelionPeer())
        tx = self.wallet.create_self_transfer()
        txid = tx["txid"]
        txid_int = int(txid, 16)
        feeder.send_and_ping(msg_dandeliontx(tx["tx"]))
        self.wait_until(lambda: dest.dandelion_tx_count(txid) >= 1, timeout=20)
        assert txid not in node.getrawmempool(), "an embargoed transaction is not in the mempool"

        self.log.info("Case 1: while embargoed, both message types are refused")
        asker.advertise(txid_int, MSG_DANDELION_TX)
        asker.advertise(txid_int, MSG_TX)
        asker.sync_with_ping()
        asker.request(txid_int, MSG_DANDELION_TX)
        asker.request(txid_int, MSG_TX)
        asker.sync_with_ping()
        # The Dandelion path refusing is what proves the embargo was in force at all.
        assert_equal(asker.dandelion_tx_count(txid), 0)
        assert_equal(asker.tx_count(txid), 0)
        assert asker.got_notfound(txid_int), "an embargoed request is answered notfound"
        assert txid not in node.getrawmempool(), "the embargo must not have lifted mid-case"

        self.log.info("Case 2: once the embargo lifts, the same request IS served")
        self.wait_until(lambda: txid in node.getrawmempool(), timeout=4 * EMBARGO_SECONDS)
        asker.advertise(txid_int, MSG_TX)
        asker.sync_with_ping()
        asker.request(txid_int, MSG_TX)
        asker.sync_with_ping()
        assert_equal(asker.tx_count(txid), 1)


if __name__ == '__main__':
    DandelionEmbargoServeTest().main()
