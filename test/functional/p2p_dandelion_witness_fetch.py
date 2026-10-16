#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the witness flag on Dandelion requests, in both directions.

A getdata without MSG_WITNESS_FLAG is answered without the witness, as Bitcoin Core
answers an ordinary one. So the node asks for an announced Dandelion transaction with the
flag when the peer serves witnesses, as it asks for an ordinary transaction
(GetFetchFlags), and a SegWit stem transaction fetched that way arrives whole. The
discovery probe keeps its plain type. A stripped copy sent in answer is still refused. A
transaction without a witness, such as one paying from a legacy output, is fetched and stemmed
as before.

On the serving side the flag selects the serialization, so a flagged request is found by
txid as well as by wtxid. That serves nothing a peer could not get before: the serve still
refuses while the embargo runs, refuses a peer that connected to this node, and refuses a
peer this node did not push the transaction to. The cases check the embargo and the push
record with the flagged request by txid that the serve now resolves. A peer that connected to
this node is never pushed a stem transaction, so the push record refuses it before the
direction test is reached.
"""

import copy

from test_framework.messages import (
    CInv,
    CTxWitness,
    MSG_DANDELION,
    MSG_WITNESS_FLAG,
    NODE_NETWORK,
    msg_dandeliontx,
    msg_getdata,
    msg_inv,
)
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet, MiniWalletMode

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
WITNESS_DANDELION = MSG_DANDELION | MSG_WITNESS_FLAG
EMBARGO_SECONDS = 10


class DandelionPeer(P2PInterface):
    """Records the node's Dandelion requests and transactions; answers requests as Core
    answers an ordinary one: the whole transaction to a flagged request, a stripped copy to
    one without the flag."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.requests = []
        self.received = []
        self.notfound = []
        self.serve = {}
        self.strip_flagged = False

    def on_inv(self, message):
        # Do not request the node's announcements; every request here is the test's own.
        pass

    def on_getdata(self, message):
        for inv in message.inv:
            if (inv.type & ~MSG_WITNESS_FLAG) != MSG_DANDELION:
                continue
            self.requests.append((inv.type, inv.hash))
            tx = self.serve.get(inv.hash)
            if tx is None:
                continue
            if not (inv.type & MSG_WITNESS_FLAG) or self.strip_flagged:
                tx = copy.deepcopy(tx)
                tx.wit = CTxWitness()
            self.send_message(msg_dandeliontx(tx))

    def on_dandeliontx(self, message):
        self.received.append(message.tx.getwtxid())

    def on_notfound(self, message):
        self.notfound.extend(i.hash for i in message.vec)

    def announce(self, h):
        self.send_message(msg_inv([CInv(MSG_DANDELION, h)]))

    def request(self, kind, h):
        self.send_message(msg_getdata([CInv(kind, h)]))

    def request_discovery(self):
        self.request(MSG_DANDELION, DANDELION_DISCOVERYHASH)

    def got(self):
        with p2p_lock:
            return list(self.received)

    def asked(self):
        with p2p_lock:
            return list(self.requests)

    def refused(self, h):
        with p2p_lock:
            return self.notfound.count(h)


class DandelionWitnessFetchTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            # No fluff dice: a stem transaction stays embargoed for exactly its embargo.
            "-dandelionfluff=0",
            "-debug=dandelion",
            "-debug=mempoolrej",
        ]]

    def run_test(self):
        node = self.nodes[0]
        # A wallet that pays from a legacy (P2PK) output, so its spends carry no witness, and
        # the default one, whose spends do; the later blocks mature the legacy coinbases.
        self.legacy = MiniWallet(node, mode=MiniWalletMode.RAW_P2PK)
        self.generate(self.legacy, 10)
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 120)

        # A manual or full-relay outbound peer takes a free destination slot as it connects;
        # these two answer the probe, so stem transactions go to them as Dandelion ones.
        self.log.info("Attach the two outbound stem destinations")
        self.dests = []
        for p2p_idx in (0, 1):
            dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=p2p_idx)
            dest.request_discovery()
            dest.sync_with_ping()
            self.dests.append(dest)
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)

        self.test_request_flag()
        self.test_request_legacy()
        self.test_request_flag_needs_witness_peer()
        self.test_outbound_probe_plain()
        self.test_stripped_answer_refused()
        self.test_serve()

    def stemmed(self, wtxid_hex):
        """True once a stem destination got the transaction whose wtxid this is."""
        return any(wtxid_hex in d.got() for d in self.dests)

    def test_request_flag(self):
        self.log.info("A peer that serves witnesses is asked with the witness flag; the probe keeps its type")
        node = self.nodes[0]
        peer = node.add_p2p_connection(DandelionPeer())
        t = self.wallet.create_self_transfer()
        txid = int(t["txid"], 16)
        assert t["wtxid"] != t["txid"], "the case needs a transaction with a witness"
        peer.serve[txid] = t["tx"]
        peer.announce(DANDELION_DISCOVERYHASH)
        peer.announce(txid)
        peer.sync_with_ping()
        assert_equal(peer.asked(), [(MSG_DANDELION, DANDELION_DISCOVERYHASH), (WITNESS_DANDELION, txid)])

        self.log.info("The whole transaction it sends back is accepted and stemmed onward")
        self.wait_until(lambda: self.stemmed(t["wtxid"]), timeout=20)
        peer.peer_disconnect()
        peer.wait_for_disconnect()

    def test_request_legacy(self):
        self.log.info("A transaction without a witness is fetched and stemmed as before")
        node = self.nodes[0]
        peer = node.add_p2p_connection(DandelionPeer())
        t = self.legacy.create_self_transfer()
        txid = int(t["txid"], 16)
        assert_equal(t["wtxid"], t["txid"])
        peer.serve[txid] = t["tx"]
        peer.announce(txid)
        peer.sync_with_ping()
        assert_equal(len(peer.asked()), 1)
        self.wait_until(lambda: self.stemmed(t["wtxid"]), timeout=20)
        peer.peer_disconnect()
        peer.wait_for_disconnect()

    def test_request_flag_needs_witness_peer(self):
        self.log.info("Control: a peer that serves no witnesses is asked without the flag")
        node = self.nodes[0]
        peer = node.add_p2p_connection(DandelionPeer(), services=NODE_NETWORK)
        peer.announce(0x1234)
        peer.sync_with_ping()
        assert_equal(peer.asked(), [(MSG_DANDELION, 0x1234)])
        peer.peer_disconnect()
        peer.wait_for_disconnect()

    def test_outbound_probe_plain(self):
        self.log.info("An outbound peer's probe is answered with the plain type too")
        node = self.nodes[0]
        peer = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=3)
        peer.announce(DANDELION_DISCOVERYHASH)
        peer.sync_with_ping()
        assert_equal(peer.asked(), [(MSG_DANDELION, DANDELION_DISCOVERYHASH)])
        peer.peer_disconnect()
        peer.wait_for_disconnect()

    def test_stripped_answer_refused(self):
        self.log.info("A stripped copy sent in answer to the flagged request is refused")
        node = self.nodes[0]
        peer = node.add_p2p_connection(DandelionPeer())
        peer.strip_flagged = True
        t = self.wallet.create_self_transfer()
        txid = int(t["txid"], 16)
        peer.serve[txid] = t["tx"]
        peer_id = node.getpeerinfo()[-1]["id"]
        # The first round trip gets the request out; the copy goes back from the peer's own
        # handler, and the second round trip has the node process it.
        refusal = "{} from peer={} was not accepted: mandatory-script-verify-flag-failed (Witness program was passed an empty witness)"
        with node.assert_debug_log(expected_msgs=[refusal.format(t["txid"], peer_id)], timeout=10):
            peer.announce(txid)
            peer.sync_with_ping()
            peer.sync_with_ping()
        assert len(peer.asked()) == 1, "the node asked once"
        peer.peer_disconnect()
        peer.wait_for_disconnect()

    def test_serve(self):
        node = self.nodes[0]
        # Dialled in, so a source and never served; dialled out after both slots were taken,
        # so in the pool but never pushed the transaction.
        stranger = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=2)
        stranger.sync_with_ping()
        dialled_in = node.add_p2p_connection(DandelionPeer())

        self.log.info("Feed in a stem transaction and find the destination it was pushed to")
        feeder = node.add_p2p_connection(DandelionPeer())
        s = self.wallet.create_self_transfer()
        txid, wtxid = int(s["txid"], 16), int(s["wtxid"], 16)
        feeder.send_and_ping(msg_dandeliontx(s["tx"]))
        self.wait_until(lambda: self.stemmed(s["wtxid"]), timeout=20)
        holder = next(d for d in self.dests if s["wtxid"] in d.got())

        self.log.info("While the embargo runs, the holder's flagged request by txid is refused")
        holder.request(WITNESS_DANDELION, txid)
        holder.sync_with_ping()
        assert_equal(holder.refused(txid), 1)
        assert s["txid"] not in node.getrawmempool(), "the embargo must not have lifted mid-case"

        self.log.info("After the embargo, the holder's flagged request by txid is served with the witness")
        self.wait_until(lambda: s["txid"] in node.getrawmempool(), timeout=4 * EMBARGO_SECONDS)
        before = len(holder.got())
        holder.request(WITNESS_DANDELION, txid)
        holder.sync_with_ping()
        assert_equal(holder.got()[before:], [s["wtxid"]])

        self.log.info("Control: by wtxid it is served with the witness, without the flag without it")
        before = len(holder.got())
        holder.request(WITNESS_DANDELION, wtxid)
        holder.request(MSG_DANDELION, txid)
        holder.sync_with_ping()
        assert_equal(holder.got()[before:], [s["wtxid"], s["txid"]])

        self.log.info("Without the flag the hash is a txid, so a request by wtxid is refused")
        holder.request(MSG_DANDELION, wtxid)
        holder.sync_with_ping()
        assert_equal(holder.refused(wtxid), 1)

        self.log.info("A peer that dialled in, and one the transaction was never pushed to, are refused")
        for peer in (dialled_in, stranger):
            peer.request(WITNESS_DANDELION, txid)
            peer.request(MSG_DANDELION, txid)
            peer.sync_with_ping()
            assert_equal(peer.got(), [])
            assert_equal(peer.refused(txid), 2)


if __name__ == '__main__':
    DandelionWitnessFetchTest().main()
