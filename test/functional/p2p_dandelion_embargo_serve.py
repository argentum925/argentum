#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a stem transaction is never served over a plain transaction getdata.

BIP 156 states exactly one serve rule -- "Receive GETDATA for Dandelion TX: If the peer
is not inbound and the Dandelion transaction has been advertised to this peer, then reply
with the Dandelion transaction". A plain getdata is answered from the relay path alone,
never from the stempool. A stem destination that has not answered the discovery probe is
pushed the transaction itself as an ordinary transaction, so no peer needs the plain path
to reach one. (The reference instead announces it to such a destination and serves that
getdata from the stempool, d043e36bb net_processing.cpp:3618-3619 and :1306-1311.)

Both destination slots are filled with Dandelion-capable peers before the peer that never
answers the probe connects, so that peer holds no slot and is handed nothing.

1. REFUSED WHILE EMBARGOED -- an embargoed stem transaction is answered notfound over
   BOTH message types. This is the only window in which a stem transaction is held by the
   stempool and not the mempool, so it is the window the removed serve could act in. The
   Dandelion path refusing is what proves the embargo was in force at all, so the
   plain-path refusal is not vacuous.
1b. THE DESTINATION IS REFUSED TOO -- the embargo refusal must hold even for the one peer
   that passes the serve rule's other two conditions: the stem destination, which is not
   inbound and was advertised the transaction by the stem delivery itself. BIP 156's serve
   rule carries no embargo condition, so this refusal is a deliberate hardening on top of
   it: without the embargo check, a request for an embargoed transaction is answered by
   whoever holds it, which identifies stem-path nodes to anyone who can get on the
   advertised list. Today the advertised list only ever names peers that were handed the
   transaction, so the check is redundant armor -- but that redundancy is a property of the
   send path, not of this handler, and this case is what notices if the armor is removed.
2. STILL REACHABLE ONCE PUBLIC -- after the embargo lifts the transaction is an ordinary
   mempool transaction, announced and served by the ordinary relay path. Removing the
   stempool serve therefore costs nothing: everything it could have reached is reachable
   here. The announcement is waited for rather than assumed, because a plain getdata is
   permitted by mempool sequence ("in the mempool prior to the last INV for this peer"),
   not by the Dandelion advertised set -- asking before that point is a race, and asserting
   either answer at that moment would be asserting a race.
3. THE DANDELION SERVE WORKS WHERE THE BIP SAYS IT MUST -- once the embargo lifts, the
   destination's own Dandelion getdata is served ("If the peer is not inbound and the
   Dandelion transaction has been advertised to this peer, then reply with the Dandelion
   transaction"). This is also case 1b's control: the same peer, the same request, the
   embargo the only difference -- so case 1b's notfound was the embargo refusing, not a
   broken serve path.
4. ANNOUNCING IS NOT BEING ADVERTISED -- a peer that announced the transaction TO us, and
   was never advertised it BY us, is refused on the Dandelion path even after the embargo
   lifts, when the embargo check no longer masks the advertised check. The reference
   implementation recorded a peer's own announcement into the set its serve rule consults,
   so any peer could authorise its own fetch by announcing a hash and asking for it back;
   our split into an advertised set (written only by the send path) and a received filter
   (never authorising) is what closes that, and this case is what notices if the sets are
   ever merged back.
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
        """Announce a hash to the node by inv. The node records it as received from this
        peer; that does not put it in the advertised set its serve rule reads."""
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

    def notfound_count(self, txid_int):
        """Occurrences, not membership: a later case's refusal must not be satisfied by
        an earlier case's notfound for the same hash."""
        with p2p_lock:
            return self.notfound_hashes.count(txid_int)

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

        # A manual or full-relay outbound peer takes a free destination slot as it connects, so
        # both slots are filled first, with peers that answer the probe.
        self.log.info("Attach the two outbound stem destinations")
        dests = []
        for p2p_idx in (0, 1):
            dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=p2p_idx)
            dest.request_dandelion_discovery()
            dest.sync_with_ping()
            dests.append(dest)
        self.wait_until(self.stemming, timeout=20)

        # Dialled by us, so not an inbound peer, and it never answers the probe: this is
        # the peer the removed stempool serve was written for. Both slots are taken, so it
        # is not a destination and is handed nothing.
        self.log.info("Attach a third outbound peer that does not speak Dandelion")
        asker = node.add_outbound_p2p_connection(SilentPeer(wtxidrelay=False), p2p_idx=2)
        asker.sync_with_ping()

        self.log.info("Feed in a stem transaction; it is embargoed and stemmed onward")
        feeder = node.add_p2p_connection(DandelionPeer())
        tx = self.wallet.create_self_transfer()
        txid = tx["txid"]
        txid_int = int(txid, 16)
        feeder.send_and_ping(msg_dandeliontx(tx["tx"]))
        self.wait_until(lambda: sum(d.dandelion_tx_count(txid) for d in dests) >= 1, timeout=20)
        # A copy sent to a second peer would have arrived by the time each one's ping is
        # answered, so the counts below are final rather than a race.
        for d in dests:
            d.sync_with_ping()
        asker.sync_with_ping()
        # The feeder's route is one of the two destinations; that one is "dest" from here on.
        dest = next(d for d in dests if d.dandelion_tx_count(txid) >= 1)
        assert_equal(sum(d.dandelion_tx_count(txid) for d in dests), 1)
        assert_equal(asker.tx_count(txid), 0)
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

        self.log.info("Case 1b: while embargoed, even the stem destination is refused")
        # dest already holds the transaction (the stem delivery above) and is the one
        # peer that is both not inbound and advertised it, so the embargo check is the
        # only thing between this request and a serve.
        assert_equal(dest.dandelion_tx_count(txid), 1)
        dest.request(txid_int, MSG_DANDELION_TX)
        dest.sync_with_ping()
        assert_equal(dest.dandelion_tx_count(txid), 1)
        assert_equal(dest.notfound_count(txid_int), 1)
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

        self.log.info("Case 3: once public, the destination's Dandelion request is served")
        # Same peer, same request as case 1b; the embargo is the only thing that changed.
        # BIP 156: "If the peer is not inbound and the Dandelion transaction has been
        # advertised to this peer, then reply with the Dandelion transaction."
        dest.request(txid_int, MSG_DANDELION_TX)
        dest.sync_with_ping()
        assert_equal(dest.dandelion_tx_count(txid), 2)
        assert_equal(dest.notfound_count(txid_int), 1)

        self.log.info("Case 4: a peer never advertised it is refused even once public")
        # asker announced this hash to us in case 1, and announcements must never enter
        # the advertised set. With the embargo over, the advertised check is the only
        # thing refusing. Earlier cases also answered asker notfound for this hash, so
        # only the delta across this one request means anything.
        refusals_before = asker.notfound_count(txid_int)
        asker.request(txid_int, MSG_DANDELION_TX)
        asker.sync_with_ping()
        assert_equal(asker.dandelion_tx_count(txid), 0)
        assert_equal(asker.notfound_count(txid_int), refusals_before + 1)


if __name__ == '__main__':
    DandelionEmbargoServeTest().main()
