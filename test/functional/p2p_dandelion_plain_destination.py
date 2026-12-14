#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the stem send to a destination that has not answered the Dandelion discovery probe.

BIP 156: "In the worst case when no neighbors support Dandelion, transactions make at least
one hop before diffusing." A manual or full-relay outbound peer takes a free destination slot
as it connects, whether or not it supports Dandelion. A destination that has not answered the
probe is pushed the transaction itself as one ordinary tx, and nothing is announced to it; a
destination that answered is sent a dandeliontx. A destination whose version asked for no
transactions is sent none, and a destination that neither relays by wtxid nor offers
NODE_WITNESS is sent no witness transaction. The embargo stays as the failsafe throughout.

The nodes run on mock time. An embargo ends only when the test moves the clock past it, and
an announcement goes out only when the test moves the clock past the peer's trickle timer. A
periodic shuffle also runs only after the clock moves. Only node1 ever has two peers in its
outbound Dandelion pool, and it connects the second and sends it a transaction before its clock
first moves, so no shuffle redraws the destinations a step relies on.

node0: destination D relays by wtxid and offers NODE_WITNESS. Two inbound peers (S feeds the
relayed transaction; Y answers the probe) and an addr-fetch peer F are not destinations.
 1. THE SLOT COMES WITH THE CONNECTION -- D is a destination as soon as it connects. It was
    sent the probe and never answers it. F takes no slot.
 2. ONE ORDINARY TX -- an originated and a relayed stem transaction each reach D as exactly one
    tx with its witness, never as a dandeliontx or an inv, and the node keeps them embargoed.
 3. ONE COPY PER EDGE -- a second submission during the stem phase is not handed to a
    destination again, so D gets no second copy. An ordinary inv or a Dandelion inv that D sent
    first does not stop the one copy.
 4. THE SERVE PATHS STAY SHUT -- during the embargo, plain getdata (by txid and by wtxid) and
    Dandelion getdata (both forms) from D and from F are answered notfound, and so is Y's.
 5. NOTHING TO ANY OTHER PEER -- S, Y and F are sent none of the stem transactions in any form,
    through an announcement round that brings each of them an ordinary control transaction.
 6. THE EMBARGO STAYS -- when the clock passes the embargo, the node fluffs every one of them.
 7. NOT ANNOUNCED BACK -- after the fluff, D is not announced them in a round that announces a
    later control transaction to D. Y and F, which were never sent them, are announced them.
 8. SERVED AS SENT -- after the embargo, D's Dandelion getdata is served, by txid without the
    witness and by wtxid with it. F's and Y's are still refused.
node1 offers NODE_BLOOM, so a peer whose version said relay=0 keeps transaction-relay state:
 9. NONE TO A PEER THAT TAKES NO TRANSACTIONS -- the push refuses such a destination, so it is
    sent nothing; it is the only destination, so the transaction fluffs at its embargo. With a
    second destination that takes transactions, the node's next transaction goes there.
node2:
10. THE ACCEPTED RACE -- a destination is sent an ordinary tx until its probe answer arrives,
    and a dandeliontx, not a tx, after it.
node3, one destination at a time:
11. WITHHELD -- a manual peer with neither wtxid relay nor NODE_WITNESS is sent a witness
    transaction in no form. It fluffs at its embargo and only then is announced to that peer.
12. A transaction without a witness still goes to that peer, as one tx.
13. A manual peer that relays by wtxid but offers no NODE_WITNESS is sent the witness.
14. A full-relay peer that offers NODE_WITNESS but relays by txid is sent the witness, and after
    the fluff it is not announced the transaction by txid, the hash it relays by.
"""

import time

from test_framework.messages import (
    CInv,
    MSG_DANDELION,
    MSG_TX,
    MSG_WITNESS_FLAG,
    MSG_WTX,
    NODE_NETWORK,
    msg_dandeliontx,
    msg_getdata,
    msg_inv,
    msg_tx,
)
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet, MiniWalletMode

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# A fixed embargo. On mock time it ends only when the test moves the clock past it.
EMBARGO_SECONDS = 120
# The clock step of an announcement round. The node announces to an outbound peer on a timer of
# 2 s on average, and to inbound peers on a shared timer of 5 s (net_processing.cpp).
TRICKLE_STEP_SECONDS = 2
# The most one announcement round may move the clock. Two rounds and an embargo stay under the
# 300 s after which the node drops an addr-fetch peer, and the round inside the embargo ends
# well before the embargo does.
TRICKLE_LIMIT_SECONDS = 60


def node_args(extra=()):
    # No fluff dice: a relayed stem transaction is always sent on.
    return ["-dandelion=1", "-dandelionembargo={}".format(EMBARGO_SECONDS), "-dandelionfluff=0",
            "-debug=dandelion", "-debug=net"] + list(extra)


class Recorder(P2PInterface):
    """A mock peer that records every tx, dandeliontx, inv and notfound message it is sent, and
    asks for nothing on its own. It answers the discovery probe only if answer_probe is set.

    The accessors take p2p_lock, so wait on them with the test's own wait_until: the peer's
    wait_until already holds that lock."""

    def __init__(self, *, answer_probe=False, wtxidrelay=True, relay=True):
        super().__init__(wtxidrelay=wtxidrelay)
        self.answer_probe = answer_probe
        # Not "relay": P2PInterface.on_version stores the node's relay flag under that name.
        self.version_relay = 1 if relay else 0
        self.txs = {}
        self.dandelion_txs = {}
        self.invs = []
        self.notfound_hashes = []

    def peer_connect_send_version(self, services):
        super().peer_connect_send_version(services)
        self.on_connection_send_msg.relay = self.version_relay

    # The callbacks run with p2p_lock held. Every msg_tx shares one CTransaction (the default
    # argument of msg_tx), so each callback reads what it needs at once.
    @staticmethod
    def record(store, tx):
        store.setdefault(tx.rehash(), []).append((tx.getwtxid(), not tx.wit.is_null(), tx.serialize().hex()))

    def on_tx(self, message):
        self.record(self.txs, message.tx)

    def on_dandeliontx(self, message):
        self.record(self.dandelion_txs, message.tx)

    def on_inv(self, message):
        self.invs.extend((i.type, i.hash) for i in message.inv)
        if self.answer_probe and (MSG_DANDELION, DANDELION_DISCOVERYHASH) in ((i.type, i.hash) for i in message.inv):
            self.answer_discovery_probe()

    def on_notfound(self, message):
        self.notfound_hashes.extend(i.hash for i in message.vec)

    def request(self, *invs):
        self.send_message(msg_getdata([CInv(kind, h) for kind, h in invs]))

    def answer_discovery_probe(self):
        self.request((MSG_DANDELION, DANDELION_DISCOVERYHASH))

    def tx_forms(self, txid):
        """(wtxid, has_witness, hex) of each tx message that carried txid."""
        with p2p_lock:
            return list(self.txs.get(txid, []))

    def dandelion_forms(self, txid):
        """(wtxid, has_witness, hex) of each dandeliontx message that carried txid."""
        with p2p_lock:
            return list(self.dandelion_txs.get(txid, []))

    def announced(self, *hashes):
        """(type, hash) of each inv entry that named one of the hashes."""
        with p2p_lock:
            return [(t, h) for t, h in self.invs if h in hashes]

    def got_probe(self):
        with p2p_lock:
            return (MSG_DANDELION, DANDELION_DISCOVERYHASH) in self.invs

    def notfound_count(self, h):
        with p2p_lock:
            return self.notfound_hashes.count(h)


def hashes(tx):
    return int(tx["txid"], 16), int(tx["wtxid"], 16)


class DandelionPlainDestinationTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 4
        self.extra_args = [
            node_args(),
            node_args(["-peerbloomfilters=1"]),
            node_args(),
            node_args(),
        ]

    def setup_network(self):
        # No connections between the nodes: on each node the mocks a case attaches are its only
        # peers.
        self.setup_nodes()

    def log_has(self, node, needle):
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as f:
            return needle in f.read()

    def stemming(self, node):
        return node.getnetworkinfo()["dandelion"]["stemming"]

    def peer_info(self, node, peer):
        """The node's getpeerinfo entry for a mock, found by the mock's own socket address: for
        an inbound mock that is the address the node sees, and for an outbound mock it is the
        address the node dialled."""
        sockname = peer._transport.get_extra_info("socket").getsockname()
        addr = "{}:{}".format(sockname[0], sockname[1])
        info = [p for p in node.getpeerinfo() if p["addr"] == addr]
        assert_equal(len(info), 1)
        return info[0]

    def attach_destination(self, node, peer, connect):
        """Connect an outbound mock and check that it took the node's free destination slot as
        it connected. Returns the node's id for the peer."""
        with node.assert_debug_log(expected_msgs=["to Dandelion destinations at connect (total: 1)"]):
            connect()
        peer_id = self.peer_info(node, peer)["id"]
        assert self.log_has(node, "Added peer {} to Dandelion destinations at connect (total: 1)".format(peer_id))
        assert_equal(self.stemming(node), True)
        return peer_id

    def add_manual_peer(self, node, peer, p2p_idx, services):
        """Connect a mock as a manual (addnode onetry) peer: the one outbound connection type the
        node keeps without NODE_WITNESS."""
        def connect(address, port):
            node.addnode("{}:{}".format(address, port), "onetry")
        # arg: a peer opened by hand: the test node's helpers, which set this flag, are not used
        peer.p2p_connected_to_node = False
        peer.peer_accept_connection(connect_cb=connect, connect_id=p2p_idx + 1, net=node.chain,
                                    timeout_factor=node.timeout_factor, supports_v2_p2p=False, reconnect=False,
                                    services=services)()
        peer.wait_for_connect()
        node.p2ps.append(peer)
        peer.wait_for_verack()
        peer.sync_with_ping()

    def drop_destination(self, node, peer):
        peer_id = self.peer_info(node, peer)["id"]
        peer.peer_disconnect()
        peer.wait_for_disconnect()
        self.wait_until(lambda: peer_id not in [p["id"] for p in node.getpeerinfo()] and not self.stemming(node))

    def send_control(self, node, wallet, sender):
        """The sender relays an ordinary transaction to the node. Returns the transaction."""
        control = wallet.create_self_transfer(confirmed_only=True)
        sender.send_and_ping(msg_tx(control["tx"]))
        assert control["txid"] in node.getrawmempool(), "the control transaction was not accepted"
        return control

    def check_plain_send(self, node, dest, dest_id, tx, *, witness=True):
        """After a stem send to a destination that has not answered the probe: the destination
        was sent the transaction as exactly one tx, with its witness if witness is set, and in no
        other form, and the node still holds the transaction under its embargo."""
        # The stem queue is drained on every send pass, so after one round trip the tx is here.
        dest.sync_with_ping()
        if witness:
            expected = (tx["wtxid"], True, tx["hex"])
        else:
            expected = (tx["txid"], False, tx["tx"].serialize_without_witness().hex())
        assert_equal(dest.tx_forms(tx["txid"]), [expected])
        assert_equal(dest.dandelion_forms(tx["txid"]), [])
        assert_equal(dest.announced(*hashes(tx)), [])
        assert self.log_has(node, "SendMessages: peer {} does not support Dandelion; sent {} as an ordinary transaction".format(dest_id, tx["txid"]))
        assert tx["txid"] not in node.getrawmempool(), "the transaction is no longer embargoed"

    def check_sent_nothing(self, peers, txs):
        """None of the transactions reached any of the peers, in any form."""
        for peer in peers:
            for tx in txs:
                assert_equal(peer.tx_forms(tx["txid"]), [])
                assert_equal(peer.dandelion_forms(tx["txid"]), [])
                assert_equal(peer.announced(*hashes(tx)), [])

    def check_refused(self, peer, tx, *requests):
        """The peer asks for the transaction in each (inv type, "txid" or "wtxid") form given.
        Each request is answered notfound, and nothing else arrives for it."""
        txid_int, wtxid_int = hashes(tx)
        assert txid_int != wtxid_int, "the counts below need two different hashes"
        key_hash = {"txid": txid_int, "wtxid": wtxid_int}
        before = {key: peer.notfound_count(h) for key, h in key_hash.items()}
        forms = (peer.tx_forms(tx["txid"]), peer.dandelion_forms(tx["txid"]))
        peer.request(*[(kind, key_hash[key]) for kind, key in requests])
        peer.sync_with_ping()
        for key, h in key_hash.items():
            assert_equal(peer.notfound_count(h), before[key] + sum(1 for _, k in requests if k == key))
        assert_equal((peer.tx_forms(tx["txid"]), peer.dandelion_forms(tx["txid"])), forms)

    def announcement_round(self, node, watched, wanted, *, peers):
        """Move the node's clock in steps until every peer in watched has been announced the
        hash wanted. After each step every peer in peers is synced, so the node has run its send
        loop for that peer at the new time."""
        moved = 0
        while not all(peer.announced(wanted) for peer in watched):
            assert moved < TRICKLE_LIMIT_SECONDS, "an announcement round did not reach every peer"
            node.bumpmocktime(TRICKLE_STEP_SECONDS)
            moved += TRICKLE_STEP_SECONDS
            for peer in peers:
                peer.sync_with_ping()

    def pass_embargo(self, node, start, txs):
        """Move the clock past an embargo armed at start, and wait for the node to fluff txs."""
        assert node.mocktime < start + EMBARGO_SECONDS, "the clock passed the embargo early"
        node.setmocktime(start + EMBARGO_SECONDS + 1)
        self.wait_until(lambda: all(tx["txid"] in node.getrawmempool() for tx in txs), timeout=20)
        for tx in txs:
            assert self.log_has(node, "CheckDandelionEmbargoes: Successfully moved tx {} to mempool".format(tx["txid"]))

    def run_test(self):
        # Mock time from the start, before any peer connects, so every trickle timer and every
        # embargo deadline is on the mocked clock.
        now = int(time.time())
        for node in self.nodes:
            node.setmocktime(now)
        self.wallets = []
        for node in self.nodes:
            wallet = MiniWallet(node)
            # A fresh block takes the node out of initial block download.
            self.generate(wallet, 1, sync_fun=self.no_op)
            self.wallets.append(wallet)
        self.test_destination(self.nodes[0], self.wallets[0])
        self.test_no_relay_destination(self.nodes[1], self.wallets[1])
        self.test_probe_race(self.nodes[2], self.wallets[2])
        self.test_witness_forms(self.nodes[3], self.wallets[3])

    def test_destination(self, node, wallet):
        self.log.info("1. A full-relay peer that never answers the probe is a destination as it connects")
        dest = Recorder()
        dest_id = self.attach_destination(node, dest, lambda: node.add_outbound_p2p_connection(dest, p2p_idx=0))

        self.log.info("1. An addr-fetch peer takes no slot; inbound peers are sources, not destinations")
        with node.assert_debug_log(expected_msgs=["receive version message"],
                                   unexpected_msgs=["Added outbound Dandelion connection",
                                                    "to Dandelion destinations at connect"]):
            other = node.add_outbound_p2p_connection(Recorder(), p2p_idx=1, connection_type="addr-fetch")
        feeder = node.add_p2p_connection(Recorder())
        spy = node.add_p2p_connection(Recorder(answer_probe=True))
        spy_id = self.peer_info(node, spy)["id"]
        self.wait_until(lambda: self.log_has(
            node, "Peer {} requested Dandelion discovery hash, marking as Dandelion-capable".format(spy_id)))
        assert self.log_has(node, "AddDandelionDestination: peer {} is inbound, not eligible as a stem destination".format(spy_id))
        # Each of the others was sent the probe and has not answered it.
        for peer in (dest, other, feeder):
            assert peer.got_probe(), "a peer was never sent the discovery probe"
            assert not self.log_has(node, "Peer {} requested Dandelion discovery hash".format(self.peer_info(node, peer)["id"]))
        bystanders = (feeder, spy, other)

        self.log.info("2. An originated stem transaction reaches the destination as one ordinary tx, with its witness")
        start = node.mocktime
        own = wallet.create_self_transfer(confirmed_only=True)
        assert own["wtxid"] != own["txid"], "the transaction has no witness to check"
        node.sendrawtransaction(own["hex"])
        self.check_plain_send(node, dest, dest_id, own)

        self.log.info("2. So does a relayed stem transaction")
        relayed = wallet.create_self_transfer(confirmed_only=True)
        feeder.send_and_ping(msg_dandeliontx(relayed["tx"]))
        assert self.log_has(node, "dandeliontx {} embargoed for {} seconds".format(relayed["txid"], EMBARGO_SECONDS))
        self.check_plain_send(node, dest, dest_id, relayed)

        self.log.info("3. A second submission puts no second copy on the edge")
        with node.assert_debug_log(expected_msgs=["BroadcastTransaction: {} is already in its stem phase; not handing it to a destination again".format(own["txid"])]):
            node.sendrawtransaction(own["hex"])
        # The stem queue is drained on every send pass, so a second copy would be here after two
        # round trips.
        dest.sync_with_ping()
        dest.sync_with_ping()
        assert_equal(len(dest.tx_forms(own["txid"])), 1)

        self.log.info("3. An ordinary or a Dandelion inv the destination sent first does not stop the one copy")
        stems = [own, relayed]
        for inv_type, key in ((MSG_WTX, "wtxid"), (MSG_DANDELION, "txid")):
            tx = wallet.create_self_transfer(confirmed_only=True)
            dest.send_and_ping(msg_inv([CInv(inv_type, int(tx[key], 16))]))
            node.sendrawtransaction(tx["hex"])
            self.check_plain_send(node, dest, dest_id, tx)
            stems.append(tx)

        self.log.info("4. During the embargo, plain and Dandelion getdata are answered notfound")
        every_form = ((MSG_TX, "txid"), (MSG_WTX, "wtxid"), (MSG_DANDELION, "txid"),
                      (MSG_DANDELION | MSG_WITNESS_FLAG, "wtxid"))
        self.check_refused(dest, relayed, *every_form)
        self.check_refused(other, own, *every_form)
        self.check_refused(spy, own, (MSG_DANDELION, "txid"))

        self.log.info("5. No other peer is sent them, through a round that announces a control transaction to each")
        self.check_sent_nothing(bystanders, stems)
        control = self.send_control(node, wallet, dest)
        self.announcement_round(node, bystanders, int(control["wtxid"], 16), peers=bystanders + (dest,))
        self.check_sent_nothing(bystanders, stems)
        for tx in stems:
            assert_equal(len(dest.tx_forms(tx["txid"])), 1)
            assert_equal(dest.dandelion_forms(tx["txid"]), [])
            assert_equal(dest.announced(*hashes(tx)), [])
            assert tx["txid"] not in node.getrawmempool(), "an embargo ended before its time"

        self.log.info("6. When the clock passes the embargo, the node fluffs every one of them")
        self.pass_embargo(node, start, stems)

        self.log.info("7. The destination is not announced them; peers that were never sent them are")
        # Queued after every fluffed transaction, so the round that carries it carries them too.
        control = self.send_control(node, wallet, feeder)
        watched = (dest, spy, other)
        self.announcement_round(node, watched, int(control["wtxid"], 16), peers=watched + (feeder,))
        for tx in stems:
            assert_equal(dest.announced(*hashes(tx)), [])
            for peer in (spy, other):
                assert_equal(peer.announced(*hashes(tx)), [(MSG_WTX, int(tx["wtxid"], 16))])

        self.log.info("8. After the embargo the destination's Dandelion getdata is served, by txid and by wtxid")
        txid_int, wtxid_int = hashes(relayed)
        stripped = (relayed["txid"], False, relayed["tx"].serialize_without_witness().hex())
        dest.request((MSG_DANDELION, txid_int))
        dest.sync_with_ping()
        assert_equal(dest.dandelion_forms(relayed["txid"]), [stripped])
        dest.request((MSG_DANDELION | MSG_WITNESS_FLAG, wtxid_int))
        dest.sync_with_ping()
        assert_equal(dest.dandelion_forms(relayed["txid"]), [stripped, (relayed["wtxid"], True, relayed["hex"])])

        self.log.info("8. Peers it was never sent to are still refused it")
        self.check_refused(other, relayed, (MSG_DANDELION, "txid"))
        self.check_refused(spy, relayed, (MSG_DANDELION, "txid"))

    def test_no_relay_destination(self, node, wallet):
        self.log.info("9. A destination whose version asked for no transactions is sent none")
        dest = Recorder(relay=False)
        dest_id = self.attach_destination(node, dest, lambda: node.add_outbound_p2p_connection(dest, p2p_idx=2))
        # The node offers NODE_BLOOM, so the peer keeps transaction-relay state, but the push
        # refuses it: nothing is queued for it, and as the only destination it leaves the
        # transaction with no stem hop to make.
        assert_equal(self.peer_info(node, dest)["relaytxes"], False)
        start = node.mocktime
        tx = wallet.create_self_transfer(confirmed_only=True)
        with node.assert_debug_log(expected_msgs=[
                "PushDandelionInventory: peer {} does not support Dandelion and takes no transactions\n".format(dest_id),
                "BroadcastTransaction: no stem destination for {}; leaving it embargoed to fluff on its timer".format(tx["txid"])],
                unexpected_msgs=["Queued Dandelion transaction {} for peer {}\n".format(tx["txid"], dest_id)]):
            node.sendrawtransaction(tx["hex"])
        dest.sync_with_ping()
        self.check_sent_nothing([dest], [tx])
        assert tx["txid"] not in node.getrawmempool(), "the transaction is no longer embargoed"

        # The clock has not moved on this node yet, so no shuffle can redraw the destinations
        # while it has two: dest stays the first choice, and the push tries it first.
        self.log.info("9. With a second destination that takes transactions, the next one goes there")
        other = Recorder()
        with node.assert_debug_log(expected_msgs=["to Dandelion destinations at connect (total: 2)"]):
            node.add_outbound_p2p_connection(other, p2p_idx=3)
        other_id = self.peer_info(node, other)["id"]
        moved = wallet.create_self_transfer(confirmed_only=True)
        with node.assert_debug_log(expected_msgs=[
                "PushDandelionInventory: peer {} does not support Dandelion and takes no transactions\n".format(dest_id)]):
            node.sendrawtransaction(moved["hex"])
        self.check_plain_send(node, other, other_id, moved)
        dest.sync_with_ping()
        self.check_sent_nothing([dest], [moved])

        self.log.info("9. The embargo is the failsafe")
        self.pass_embargo(node, start, [tx, moved])
        dest.sync_with_ping()
        self.check_sent_nothing([dest], [tx, moved])

    def test_probe_race(self, node, wallet):
        self.log.info("10. A destination is sent an ordinary tx until its probe answer arrives")
        dest = Recorder()
        dest_id = self.attach_destination(node, dest, lambda: node.add_outbound_p2p_connection(dest, p2p_idx=3))
        early = wallet.create_self_transfer(confirmed_only=True)
        node.sendrawtransaction(early["hex"])
        self.check_plain_send(node, dest, dest_id, early)

        self.log.info("10. ... and a dandeliontx, not a tx, once it has answered")
        dest.answer_discovery_probe()
        dest.sync_with_ping()
        assert self.log_has(node, "Peer {} requested Dandelion discovery hash, marking as Dandelion-capable".format(dest_id))
        # The slot came with the connection, not with the answer.
        assert self.log_has(node, "AddDandelionDestination: Peer {} already in destinations".format(dest_id))
        late = wallet.create_self_transfer(confirmed_only=True)
        node.sendrawtransaction(late["hex"])
        dest.sync_with_ping()
        assert_equal(dest.dandelion_forms(late["txid"]), [(late["wtxid"], True, late["hex"])])
        assert_equal(dest.tx_forms(late["txid"]), [])
        assert_equal(dest.announced(*hashes(late)), [])
        assert self.log_has(node, "SendMessages: Sent Dandelion transaction {} to peer={}\n".format(late["txid"], dest_id))
        assert late["txid"] not in node.getrawmempool(), "the transaction is no longer embargoed"
        # Nothing more was sent for the early transaction.
        assert_equal(len(dest.tx_forms(early["txid"])), 1)
        assert_equal(dest.dandelion_forms(early["txid"]), [])

    def test_witness_forms(self, node, wallet):
        # A coin that is spent with no witness, mined directly so that no stem path is involved.
        p2pk = MiniWallet(node, mode=MiniWalletMode.RAW_P2PK)
        funding = wallet.create_self_transfer(confirmed_only=True)["tx"]
        # The coin spent is an anyone-can-spend script path, so changing the output keeps it valid.
        funding.vout[0].scriptPubKey = p2pk.get_scriptPubKey()
        self.generateblock(node, output=wallet.get_address(), transactions=[funding.serialize().hex()],
                           sync_fun=self.no_op)
        p2pk.rescan_utxos()
        # An inbound peer that relays the control transactions. It is never a destination.
        feeder = node.add_p2p_connection(Recorder())

        self.log.info("11. A manual peer with neither wtxid relay nor NODE_WITNESS is sent no witness transaction")
        legacy = Recorder(wtxidrelay=False)
        legacy_id = self.attach_destination(node, legacy, lambda: self.add_manual_peer(node, legacy, 4, NODE_NETWORK))
        assert_equal(self.peer_info(node, legacy)["connection_type"], "manual")
        start = node.mocktime
        held = wallet.create_self_transfer(confirmed_only=True)
        assert held["wtxid"] != held["txid"], "the transaction has no witness to withhold"
        with node.assert_debug_log(expected_msgs=[
                "SendMessages: peer {} does not support Dandelion and cannot parse the witness of {}; leaving it embargoed".format(legacy_id, held["txid"])]):
            node.sendrawtransaction(held["hex"])
        legacy.sync_with_ping()
        self.check_sent_nothing([legacy], [held])
        assert held["txid"] not in node.getrawmempool(), "the transaction is no longer embargoed"

        self.log.info("12. A transaction without a witness still goes to that peer, as one tx")
        plain = p2pk.create_self_transfer(confirmed_only=True)
        assert_equal(plain["wtxid"], plain["txid"])
        node.sendrawtransaction(plain["hex"])
        self.check_plain_send(node, legacy, legacy_id, plain, witness=False)

        self.log.info("11. The withheld transaction fluffs at its embargo, and only then is it announced to that peer")
        self.pass_embargo(node, start, [held, plain])
        # Queued after both fluffed transactions, so the round that carries it carries them too.
        control = self.send_control(node, wallet, feeder)
        self.announcement_round(node, [legacy], int(control["txid"], 16), peers=[legacy, feeder])
        assert_equal(legacy.announced(*hashes(held)), [(MSG_TX, int(held["txid"], 16))])
        assert_equal(legacy.tx_forms(held["txid"]), [])
        assert_equal(legacy.dandelion_forms(held["txid"]), [])
        # The transaction it was sent is not announced back to it.
        assert_equal(legacy.announced(int(plain["txid"], 16)), [])

        self.log.info("13. A manual peer that relays by wtxid but offers no NODE_WITNESS is sent the witness")
        self.drop_destination(node, legacy)
        wtxid_peer = Recorder()
        wtxid_id = self.attach_destination(node, wtxid_peer, lambda: self.add_manual_peer(node, wtxid_peer, 5, NODE_NETWORK))
        tx = wallet.create_self_transfer(confirmed_only=True)
        node.sendrawtransaction(tx["hex"])
        self.check_plain_send(node, wtxid_peer, wtxid_id, tx)

        self.log.info("14. A full-relay peer that offers NODE_WITNESS but relays by txid is sent the witness")
        self.drop_destination(node, wtxid_peer)
        txid_peer = Recorder(wtxidrelay=False)
        txid_id = self.attach_destination(node, txid_peer, lambda: node.add_outbound_p2p_connection(txid_peer, p2p_idx=6))
        start = node.mocktime
        tx = wallet.create_self_transfer(confirmed_only=True)
        node.sendrawtransaction(tx["hex"])
        self.check_plain_send(node, txid_peer, txid_id, tx)

        self.log.info("14. After the fluff it is not announced the transaction by txid, the hash it relays by")
        self.pass_embargo(node, start, [tx])
        control = self.send_control(node, wallet, feeder)
        control_txid = int(control["txid"], 16)
        self.announcement_round(node, [txid_peer], control_txid, peers=[txid_peer, feeder])
        assert_equal(txid_peer.announced(*hashes(control)), [(MSG_TX, control_txid)])
        assert_equal(txid_peer.announced(*hashes(tx)), [])


if __name__ == "__main__":
    DandelionPlainDestinationTest().main()
