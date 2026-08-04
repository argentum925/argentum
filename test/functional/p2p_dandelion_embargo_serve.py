#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a stem transaction is never served over a plain transaction getdata.

BIP 156 states exactly one serve rule -- "Receive GETDATA for Dandelion TX: If the peer
is not inbound and the Dandelion transaction has been advertised to this peer, then reply
with the Dandelion transaction" -- and the reference implementation answers a plain
getdata from the relay path alone, never from the stempool. Serving a stem transaction on
the plain path would also contradict the compatibility rule, under which a node with no
Dandelion peers decays to ordinary relay by letting the embargo expire rather than by
handing the transaction over.

1. REFUSED WHILE EMBARGOED -- an embargoed stem transaction is answered notfound over
   BOTH message types. This is the only window in which a stem transaction is held by the
   stempool and not the mempool, so it is the window the removed serve could act in. The
   Dandelion path refusing is what proves the embargo was in force at all, so the
   plain-path refusal is not vacuous.
2. STILL REACHABLE ONCE PUBLIC -- after the embargo lifts the transaction is an ordinary
   mempool transaction, announced and served by the ordinary relay path. Removing the
   stempool serve therefore costs nothing: everything it could have reached is reachable
   here. The announcement is waited for rather than assumed, because a plain getdata is
   permitted by mempool sequence ("in the mempool prior to the last INV for this peer"),
   not by the Dandelion advertised set -- asking before that point is a race, and asserting
   either answer at that moment would be asserting a race.
"""

from test_framework.messages import CInv, msg_getdata, msg_inv, msg_dandeliontx, msg_tx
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

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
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

    def announced(self, txid_int):
        with p2p_lock:
            inv = self.last_message.get("inv")
            return bool(inv) and any(i.hash == txid_int for i in inv.inv)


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
        # the peer the removed stempool serve was written for.
        self.log.info("Attach a second outbound peer that does not speak Dandelion")
        asker = node.add_outbound_p2p_connection(SilentPeer(wtxidrelay=False), p2p_idx=1)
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

        self.log.info("Case 2: once public it is served by the ordinary relay path")
        self.wait_until(lambda: txid in node.getrawmempool(), timeout=4 * EMBARGO_SECONDS)

        # A plain getdata is permitted once the transaction predates this peer's last INV
        # round, which the node advances on its own inventory timer. Ask until it is
        # permitted rather than guessing when that happens: asserting either answer at a
        # single moment would be asserting a race, not a behaviour.
        def fetched():
            asker.request(txid_int, MSG_TX)
            asker.sync_with_ping()
            return asker.tx_count(txid) >= 1

        self.wait_until(fetched, timeout=60)


if __name__ == '__main__':
    DandelionEmbargoServeTest().main()
