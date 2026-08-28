#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a stem transaction is served only to the peers allowed to ask for it.

A stem transaction may be handed to a peer this node chose to connect to, never to
one that dialled in. The serve path checked only whether the transaction had been
advertised to the requester, and any peer -- inbound included -- could then put a hash
in its own advertised set just by sending a Dandelion inv for it (the INV handler now
records announcements in a separate received set). So an inbound peer could send an
inv followed by a getdata and be served a stem transaction it was never entitled to.

The embargo covers the rest of this: while a transaction is embargoed the request is
answered with notfound, on this path and on the plain one alike. The gap is a
stempool transaction whose embargo has already ended, which is the state this test
builds.

1. REJECT -- an inbound peer that advertises a stem transaction to us and then asks
   for it is answered notfound, not with the transaction.
2. ACCEPT -- the outbound stem destination, which was legitimately sent the same
   transaction, is still served it. The rule is about direction, not a blanket
   refusal.
3. Discovery is unaffected -- an inbound peer can still identify itself as
   Dandelion-capable, which is a request to be recognised, not for a transaction.
"""

from test_framework.messages import CInv, msg_getdata, msg_inv, msg_dandeliontx
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# protocol.h: MSG_DANDELION_TX
MSG_DANDELION_TX = 6
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# Short enough that the test does not wait long for the embargo to lift.
EMBARGO_SECONDS = 5


class DandelionPeer(P2PInterface):
    """Records stem transactions and notfounds; never auto-requests a dandelion inv."""

    def __init__(self):
        super().__init__()
        self.dandelion_txs = {}
        self.notfound_hashes = []

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def advertise(self, txid_int):
        """Announce a hash to the node by inv. The node records it as received from this
        peer; that does not put it in the advertised set its serve rule reads."""
        msg = msg_inv()
        msg.inv.append(CInv(MSG_DANDELION_TX, txid_int))
        self.send_message(msg)

    def request(self, txid_int):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, txid_int))
        self.send_message(msg)

    def on_dandeliontx(self, message):
        # on_message already holds p2p_lock; taking it here deadlocks the net thread.
        self.dandelion_txs[message.tx.rehash()] = self.dandelion_txs.get(message.tx.rehash(), 0) + 1

    def on_notfound(self, message):
        for i in message.vec:
            self.notfound_hashes.append(i.hash)

    def on_inv(self, message):
        # Do not auto-request dandelion announcements; the requests here are the thing under test.
        pass

    def tx_count(self, txid):
        with p2p_lock:
            return self.dandelion_txs.get(txid, 0)

    def got_notfound(self, txid_int):
        with p2p_lock:
            return txid_int in self.notfound_hashes


class DandelionInboundServeTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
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

        self.log.info("Attach the outbound stem destination and an inbound peer")
        dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(self.stemming, timeout=20)

        inbound = node.add_p2p_connection(DandelionPeer())
        # Case 3: an inbound peer may still identify itself as Dandelion-capable.
        inbound.request_dandelion_discovery()
        inbound.sync_with_ping()
        assert self.stemming(), "the outbound destination must still be the stem destination"

        self.log.info("Feed a stem transaction in and let its embargo lift")
        tx = self.wallet.create_self_transfer()
        txid = tx["txid"]
        txid_int = int(txid, 16)
        inbound.send_and_ping(msg_dandeliontx(tx["tx"]))
        # It is stemmed to the outbound destination...
        self.wait_until(lambda: dest.tx_count(txid) >= 1, timeout=20)
        # ...and promoted into the mempool when the embargo expires, which clears the embargo
        # while leaving the stempool copy in place until the transaction is mined.
        self.wait_until(lambda: txid in node.getrawmempool(), timeout=4 * EMBARGO_SECONDS)

        self.log.info("An inbound peer asking for the stem transaction is refused")
        inbound.advertise(txid_int)
        inbound.sync_with_ping()
        before = inbound.tx_count(txid)
        inbound.request(txid_int)
        inbound.sync_with_ping()
        assert_equal(inbound.tx_count(txid), before)
        assert inbound.got_notfound(txid_int), "the inbound peer must be answered notfound"

        self.log.info("The outbound stem destination asking for the same transaction is served")
        served_before = dest.tx_count(txid)
        dest.request(txid_int)
        dest.sync_with_ping()
        assert_equal(dest.tx_count(txid), served_before + 1)


if __name__ == '__main__':
    DandelionInboundServeTest().main()
