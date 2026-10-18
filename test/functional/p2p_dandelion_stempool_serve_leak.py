#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A transaction held only by the stempool is never served over a plain transaction getdata.

BIP 156 states one serve rule -- "Receive GETDATA for Dandelion TX: If the peer is not
inbound and the Dandelion transaction has been advertised to this peer, then reply with
the Dandelion transaction" -- and this node answers a plain getdata from the relay path
alone, as the reference implementation's fifteen-commit branch does. Its squashed branch
also answers one from the stempool, for a peer without Dandelion support that it
announced the transaction to. Answering one from the stempool hands out a transaction this
node holds but never accepted into its mempool.

The stempool-only state used here is a stem transaction under its embargo, held long
enough to outlast the test. The plain path does not consult the embargo: it answers from
the mempool relay record and the most recent block, so its refusal below is a property of
that serve path, not of the embargo timer. The Dandelion path refuses an embargoed
transaction before it reads the record of what WE advertised to the peer, so its refusal
below holds for the embargo as well as for that record; p2p_dandelion_embargo_serve.py
case 4 checks the advertised-set rule after the embargo lifts.

(An earlier version of this file reached a stronger-looking state -- in the stempool with
no embargo entry at all -- by arranging a chain whose child fluffed before its parent and
was left stranded. That stranded chain was itself a defect: the fluff pass now lands a
chain in dependency order and defers a child whose parent is still embargoed, so it
cannot be built that way any more. The state itself now exists on purpose -- a wallet
resubmit without relay holds a transaction in the stempool with no embargo entry -- and
the serve paths under test are unchanged.)

1. STATE REACHED -- the transaction is in the stempool and absent from the mempool.
   Asserted, because every later assertion is vacuous without it.
2. NOT SERVED, EITHER WAY -- an outbound peer that announces the transaction to the node
   and then asks for it back is refused over a plain transaction getdata AND over a
   Dandelion getdata. The Dandelion serve rule authorises a reply only when the
   transaction "has been advertised to this peer"; a hash the peer announced to US is
   not that, and recording both in one set let a peer authorise its own fetch.
3. CONTROL -- the same peer, asking the same way, IS served an ordinary mempool
   transaction. Without this, case 2 also passes against a broken getdata path.
"""

from test_framework.messages import CInv, msg_getdata, msg_inv, msg_dandeliontx, msg_tx
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# protocol.h: MSG_TX, MSG_DANDELION_TX
MSG_TX = 1
MSG_DANDELION_TX = 6
# Longer than the test can run: the transaction stays stempool-only throughout.
EMBARGO_SECONDS = 600


class Asker(P2PInterface):
    """Outbound, never answers the discovery probe: the peer the removed serve was for."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.txs = {}
        self.dandelion_txs = {}

    def on_tx(self, message):
        # on_message already holds p2p_lock; taking it here deadlocks the net thread.
        self.txs[message.tx.rehash()] = self.txs.get(message.tx.rehash(), 0) + 1

    def on_dandeliontx(self, message):
        self.dandelion_txs[message.tx.rehash()] = self.dandelion_txs.get(message.tx.rehash(), 0) + 1

    def on_inv(self, message):
        # Do not auto-request; the requests here are the thing under test.
        pass

    def advertise(self, hash_int, kind):
        msg = msg_inv()
        msg.inv.append(CInv(kind, hash_int))
        self.send_message(msg)

    def request(self, hash_int, kind):
        msg = msg_getdata()
        msg.inv.append(CInv(kind, hash_int))
        self.send_message(msg)

    def count(self, txid):
        with p2p_lock:
            return self.txs.get(txid, 0)

    def dandelion_count(self, txid):
        with p2p_lock:
            return self.dandelion_txs.get(txid, 0)


class DandelionStempoolServeLeakTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            "-debug=mempool",
        ]]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)
        feeder = node.add_p2p_connection(P2PInterface())

        held = self.wallet.create_self_transfer()

        self.log.info("Feed a transaction in on the stem path; it is embargoed")
        feeder.send_and_ping(msg_dandeliontx(held["tx"]))

        self.log.info("Case 1: the transaction is stempool-only")
        assert held["txid"] not in node.getrawmempool(), \
            "the transaction reached the mempool -- the state under test was not reached"
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
            log = dl.read()
        assert "AcceptToStemPool" in log and held["txid"] in log, \
            "the transaction never reached the stempool -- nothing is being withheld"

        self.log.info("Case 2: refused over BOTH message types")
        # The asker connects after the feed on purpose. It takes the node's free stem
        # destination slot as it connects, and a destination is pushed the stem transactions
        # routed to it; connected before the feed it would have been handed this one, and the
        # assertions below would see that push instead of the serve paths. Nothing re-routes a
        # transaction once it is embargoed, so connecting now hands it nothing.
        asker = node.add_outbound_p2p_connection(Asker(wtxidrelay=False), p2p_idx=0)
        asker.sync_with_ping()
        # Announce it to the node. That records only that this peer HAS it; it must not be
        # mistaken for the node having advertised it, which is what authorises a serve.
        asker.advertise(int(held["txid"], 16), MSG_DANDELION_TX)
        asker.sync_with_ping()
        # (a) the plain transaction path, which must not consult the stempool at all
        asker.request(int(held["txid"], 16), MSG_TX)
        asker.sync_with_ping()
        assert_equal(asker.count(held["txid"]), 0)
        # (b) the Dandelion path, whose serve rule requires that WE advertised it
        asker.request(int(held["txid"], 16), MSG_DANDELION_TX)
        asker.sync_with_ping()
        assert_equal(asker.dandelion_count(held["txid"]), 0)

        self.log.info("Case 3 (control): the same peer IS served an ordinary mempool transaction")
        ordinary = self.wallet.create_self_transfer()
        feeder.send_and_ping(msg_tx(ordinary["tx"]))
        assert ordinary["txid"] in node.getrawmempool()

        # Permitted once the transaction predates this peer's last inventory round, which the
        # node advances on its own timer; ask until then rather than racing it.
        def fetched():
            asker.request(int(ordinary["txid"], 16), MSG_TX)
            asker.sync_with_ping()
            return asker.count(ordinary["txid"]) >= 1

        self.wait_until(fetched, timeout=60)


if __name__ == '__main__':
    DandelionStempoolServeLeakTest().main()
