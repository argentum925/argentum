#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test on the wire the one hop a stem transaction makes at a destination without Dandelion.

BIP 156: "In the worst case when no neighbors support Dandelion, transactions make at least
one hop before diffusing." node0 runs Dandelion. node1 and node2 run -dandelion=0, and node3
runs -blocksonly=1.

ACCEPT -- node1 is node0's only outbound peer. It takes node0's free destination slot as it
connects and never answers the discovery probe, so node0 sends it the transaction itself, as an
ordinary tx. node1 takes it into its mempool while node0 still holds it under its 60 s embargo.
With no way back to node0, the embargo expires and node0 fluffs the transaction itself.

REJECT -- an inbound peer of node0 that claims Dandelion support is sent each transaction in no
form until node0 has made it public. While the first one is embargoed, the peer's plain getdata,
by txid and by wtxid, and its Dandelion getdata are answered notfound; once it is public, a plain
getdata for it is served.

RETURN -- node2 dials node1 and node0. node2 takes a second transaction from node1 by ordinary
relay and announces it to node0, which fetches it with an ordinary getdata although it holds it
in its stempool. That ends node0's embargo well before 60 s, and node0 never fluffs the
transaction itself. node0 announces neither transaction back to node1, which it sent them to.

BLOCKSONLY -- node3 asked for no transactions. As node0's only outbound peer it still takes the
destination slot as it connects, and node0 sends it nothing: with -peerbloomfilters=1 node0 keeps
transaction-relay state for it but the push refuses it, and without it node0 keeps none; either
way the transaction finds no destination. node3 logs no protocol violation and stays connected, and
node0 fluffs the transaction when its embargo expires.

NODEBUG -- at default logging, node0's debug.log names neither a transaction it sent to node1 nor
one it withheld from node3. With the dandelion category on, the same refusal is logged.

No node scores another, and only node0 fills a destination slot.
"""

from datetime import datetime, timezone
import os
import re
import time

from test_framework.messages import CInv, MSG_DANDELION, MSG_TX, MSG_WTX, msg_getdata, msg_tx
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# The ACCEPT, REJECT and RETURN cases. Everything that must happen while the first transaction
# is embargoed is done within its first few seconds.
EMBARGO_SECONDS = 60
# The BLOCKSONLY and NODEBUG cases. Every decision they check is made at the send or on node0's
# next SendMessages pass, so they need only enough embargo to look before it expires.
SHORT_EMBARGO_SECONDS = 20
# The send to a destination leaves on node0's next SendMessages pass for it (the message handler
# wakes at least every 100 ms), and the destination accepts it on receipt. Half the embargo is far
# more than that, and it ends the wait long before node0 fluffs the transaction and sends it the
# ordinary way.
PUSH_TIMEOUT = EMBARGO_SECONDS // 2
SHORT_PUSH_TIMEOUT = SHORT_EMBARGO_SECONDS // 2
# The return takes node1's next announcement to an inbound peer (Poisson, mean 5 s,
# INBOUND_INVENTORY_BROADCAST_INTERVAL), node2's next one to an outbound peer (mean 2 s,
# OUTBOUND_INVENTORY_BROADCAST_INTERVAL), node0's request delay for an inbound announcer
# (NONPREF_PEER_TX_DELAY, 2 s) and up to 1 s until CheckDandelionEmbargoes runs: about 10 s on
# average. By that delay model it runs past 50 s about once in 7,000 runs, and past the 60 s
# embargo, when node0 would fluff it itself, about once in 50,000.
RETURN_BOUND = EMBARGO_SECONDS - 10
# CheckDandelionEmbargoes runs every second (PeerManagerImpl::StartScheduledTasks), so an expired
# embargo is handled within about a second of its deadline.
EXPIRY_SLACK = 3
# A wait for an embargo to expire: the embargo, then generous room for the pass that ends it.
FLUFF_TIMEOUT_SLACK = 30

DANDELION_ARGS = ["-dandelion=1", "-debug=dandelion", "-debug=net", "-debug=mempool"]

TIMESTAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6})Z ")


def log_offset(node):
    return os.path.getsize(node.debug_log_path)


def read_log(node, offset=0):
    with open(node.debug_log_path, "rb") as f:
        f.seek(offset)
        return f.read().decode("utf-8", errors="replace")


def log_has(node, needle, offset=0):
    return needle in read_log(node, offset)


def log_count(node, needle, offset=0):
    return read_log(node, offset).count(needle)


def log_lines(node, pattern, offset=0):
    """The lines from offset on that match the regular expression pattern."""
    return re.findall(r"^.*{}$".format(pattern), read_log(node, offset), re.MULTILINE)


def log_time(node, needle, offset=0):
    """The time stamped on the first line from offset on that contains needle."""
    for line in read_log(node, offset).splitlines():
        if needle in line:
            stamp = TIMESTAMP_RE.match(line)
            assert stamp, "debug.log line without a -logtimemicros time stamp: {}".format(line)
            return datetime.strptime(stamp.group(1), "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=timezone.utc).timestamp()
    raise AssertionError("debug.log has no line containing: {}".format(needle))


def invs_from(node, peer_id, tx, offset=0):
    """node's 'got inv' lines that name tx, by txid or by wtxid, and came from peer peer_id."""
    return log_lines(node, r"got inv: \S+ (?:{}|{})  (?:new|have) peer={}".format(tx["txid"], tx["wtxid"], peer_id), offset)


def received_from(node, msgtype, peer_id, offset=0):
    """node's 'received:' lines for messages of type msgtype from peer peer_id."""
    return log_lines(node, r"received: {} \(\d+ bytes\) peer={}".format(re.escape(msgtype), peer_id), offset)


def embargoed_line(tx, seconds):
    return "dandeliontx {} embargoed for {} seconds".format(tx["txid"], seconds)


def moved_line(tx):
    return "CheckDandelionEmbargoes: Successfully moved tx {} to mempool".format(tx["txid"])


def accepted_line(peer_id, tx):
    return "AcceptToMemoryPool: peer={}: accepted {} (wtxid={})".format(peer_id, tx["txid"], tx["wtxid"])


def fill_line(peer_id):
    return "Added peer {} to Dandelion destinations at connect (total: 1)".format(peer_id)


def pushed_line(peer_id, tx):
    return "SendMessages: peer {} does not support Dandelion; sent {} as an ordinary transaction".format(peer_id, tx["txid"])


def withheld_line(peer_id, tx):
    return "SendMessages: peer {} does not support Dandelion and takes no transactions; leaving {} embargoed".format(peer_id, tx["txid"])


def refused_line(peer_id):
    return "PushDandelionInventory: peer {} does not support Dandelion and takes no transactions".format(peer_id)


def no_destination_line(tx):
    return "BroadcastTransaction: no stem destination for {}; leaving it embargoed to fluff on its timer".format(tx["txid"])


class Recorder(P2PInterface):
    """Records the transaction traffic it is sent -- inv, tx, dandeliontx and notfound -- and the
    time each hash first arrived in an inv, tx or dandeliontx. It requests nothing and answers no
    discovery probe on its own.

    The accessors take p2p_lock, so wait on them with the test's wait_until: the peer's own
    wait_until already holds that lock."""

    def __init__(self):
        super().__init__()
        self.first_seen = {}
        self.txs = {}
        self.dandelion_txs = {}
        self.notfound = []

    # The callbacks run with p2p_lock held, and the framework reads every tx message into one
    # shared transaction object, so each reads what it needs at once.
    def seen(self, *hashes):
        now = time.time()
        for h in hashes:
            self.first_seen.setdefault(h, now)

    def on_inv(self, message):
        self.seen(*(i.hash for i in message.inv))

    def on_tx(self, message):
        txid = message.tx.rehash()
        self.txs[txid] = self.txs.get(txid, 0) + 1
        self.seen(int(txid, 16), message.tx.calc_sha256(with_witness=True))

    def on_dandeliontx(self, message):
        txid = message.tx.rehash()
        self.dandelion_txs[txid] = self.dandelion_txs.get(txid, 0) + 1
        self.seen(int(txid, 16), message.tx.calc_sha256(with_witness=True))

    def on_notfound(self, message):
        self.notfound.extend((i.type, i.hash) for i in message.vec)

    def request_dandelion_discovery(self):
        self.send_message(msg_getdata([CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH)]))

    def first_seen_time(self, tx):
        with p2p_lock:
            times = [self.first_seen[h] for h in (int(tx["txid"], 16), int(tx["wtxid"], 16)) if h in self.first_seen]
        return min(times) if times else None

    def tx_count(self, tx):
        with p2p_lock:
            return self.txs.get(tx["txid"], 0)

    def dandelion_count(self, tx):
        with p2p_lock:
            return self.dandelion_txs.get(tx["txid"], 0)

    def notfound_count(self, inv_type, h):
        with p2p_lock:
            return self.notfound.count((inv_type, h))


class DandelionPlainDestinationWireTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 4
        self.extra_args = [
            DANDELION_ARGS + ["-dandelionembargo={}".format(EMBARGO_SECONDS)],
            ["-dandelion=0", "-debug=net", "-debug=mempool"],
            # dandelion category on, so a destination slot filled by a node with Dandelion off
            # would show in its log.
            ["-dandelion=0", "-debug=net", "-debug=mempool", "-debug=dandelion"],
            ["-dandelion=0", "-blocksonly=1", "-debug=net"],
        ]

    def setup_network(self):
        # No connections yet. Each case dials what it needs, so node0's only outbound peer is
        # node1 in the first cases and node3 in the later ones.
        self.setup_nodes()

    def peer_id(self, node, other_index):
        ids = [p["id"] for p in node.getpeerinfo() if "testnode{}".format(other_index) in p["subver"]]
        assert_equal(len(ids), 1)
        return ids[0]

    def mock_id(self, node, mock):
        sockname = mock._transport.get_extra_info("socket").getsockname()
        addr = "{}:{}".format(sockname[0], sockname[1])
        ids = [p["id"] for p in node.getpeerinfo() if p["addr"] == addr]
        assert_equal(len(ids), 1)
        return ids[0]

    def peer_info(self, node, peer_id):
        info = [p for p in node.getpeerinfo() if p["id"] == peer_id]
        return info[0] if info else None

    def wait_for_no_peer(self, node, other_index):
        """Wait until node has dropped its connection to the node with index other_index, so a
        new connection between them is counted correctly."""
        self.wait_until(lambda: not [p for p in node.getpeerinfo() if "testnode{}".format(other_index) in p["subver"]])

    def sync_real_peer(self, node, peer_id):
        """Two ping rounds from node to its peer peer_id, a real node. When the second pong is back,
        the peer has processed everything node sent it before this call: the second ping leaves on
        a later SendMessages pass than anything that was queued. It returns early if the peer is
        gone, so the caller's checks, not a timeout here, report a dropped connection."""
        def state():
            info = self.peer_info(node, peer_id)
            return None if info is None else (info["bytesrecv_per_msg"].get("pong", 0), "pingwait" in info)

        for _ in range(2):
            start = state()
            if start is None:
                return
            node.ping()

            def answered():
                now = state()
                return now is None or (now[0] > start[0] and not now[1])
            self.wait_until(answered, timeout=30)

    def assert_sent_nothing(self, sender, receiver_id, receiver, sender_id, offset):
        """receiver, which asked for no transactions, was sent none by sender from offset in its
        log on, and the two are still connected."""
        text = read_log(receiver, offset)
        assert "sent in violation of protocol" not in text, \
            "node{} was sent a transaction although it asked for none".format(receiver.index)
        for msgtype in ("tx", "dandeliontx"):
            assert_equal(received_from(receiver, msgtype, sender_id, offset), [])
        # The pattern above does match messages from this sender.
        assert received_from(receiver, "ping", sender_id, offset), "no message from the sender is in the receiver's log"
        assert self.peer_info(sender, receiver_id) is not None, "node{} lost node{}".format(sender.index, receiver.index)
        assert self.peer_info(receiver, sender_id) is not None, "node{} dropped node{}".format(receiver.index, sender.index)

    def run_test(self):
        # setup_nodes() leaves every node at a fresh tip, out of initial block download, so node1
        # and node2 accept the transactions they are sent.
        self.wallet = MiniWallet(self.nodes[0])
        self.test_one_hop()
        self.test_blocksonly(peerbloomfilters=True)
        self.test_blocksonly(peerbloomfilters=False)
        self.test_nodebug()
        self.test_whole_run()

    def test_one_hop(self):
        node0, node1, node2, _ = self.nodes

        self.log.info("ACCEPT: node1, node0's only outbound peer, takes a destination slot as it connects")
        self.connect_nodes(0, 1)
        node1_id = self.peer_id(node0, 1)
        node0_on_node1 = self.peer_id(node1, 0)
        assert log_has(node0, fill_line(node1_id)), "node1 did not take node0's free destination slot as it connected"
        assert_equal(node0.getnetworkinfo()["dandelion"]["stemming"], True)

        # The inbound peer claims Dandelion support. The feeder only supplies a control
        # transaction later.
        spy = node0.add_p2p_connection(Recorder())
        spy.request_dandelion_discovery()
        spy.sync_with_ping()
        spy_id = self.mock_id(node0, spy)
        assert log_has(node0, "ProcessGetData: Peer {} requested Dandelion discovery hash, marking as Dandelion-capable".format(spy_id))
        feeder = node0.add_p2p_connection(Recorder())

        self.log.info("ACCEPT: node0 sends node1 its transaction as an ordinary tx, inside its embargo")
        held = self.wallet.create_self_transfer(confirmed_only=True)
        node0.sendrawtransaction(held["hex"])
        self.wait_until(lambda: held["txid"] in node1.getrawmempool(), timeout=PUSH_TIMEOUT)
        assert held["txid"] not in node0.getrawmempool(), "node0 made the transaction public instead of handing it on"
        # With its witness: the P2TR spend is valid only with it.
        assert_equal(node1.getmempoolentry(held["txid"])["wtxid"], held["wtxid"])
        assert log_has(node1, accepted_line(node0_on_node1, held)), "node1 did not take it from node0"
        assert received_from(node1, "tx", node0_on_node1), "node1 logged no tx message from node0"
        assert log_has(node0, pushed_line(node1_id, held))
        assert not log_has(node0, "ProcessGetData: Peer {} requested Dandelion discovery hash".format(node1_id)), \
            "node1 answered the discovery probe"
        assert "received: dandeliontx" not in read_log(node1), "node1 was sent a Dandelion transaction"

        self.log.info("REJECT: an inbound peer that claims Dandelion support is refused the embargoed transaction")
        held_txid, held_wtxid = int(held["txid"], 16), int(held["wtxid"], 16)
        requests = ((MSG_TX, held_txid), (MSG_WTX, held_wtxid), (MSG_DANDELION, held_txid))
        spy.send_and_ping(msg_getdata([CInv(t, h) for t, h in requests]))
        for inv_type, h in requests:
            assert_equal(spy.notfound_count(inv_type, h), 1)
        assert_equal(spy.tx_count(held), 0)
        assert_equal(spy.dandelion_count(held), 0)
        assert held["txid"] not in node0.getrawmempool(), "the embargo ended before the requests were answered"

        self.log.info("RETURN: node2 dials node1 and node0, and takes the next transaction from node1")
        self.connect_nodes(2, 1)
        self.connect_nodes(2, 0)
        node2_id = self.peer_id(node0, 2)
        node1_on_node2 = self.peer_id(node2, 1)
        returned = self.wallet.create_self_transfer(confirmed_only=True)
        node0.sendrawtransaction(returned["hex"])
        # BroadcastTransaction set the embargo before the call returned, so it ends before
        # returned_sent + EMBARGO_SECONDS.
        returned_sent = time.time()
        self.wait_until(lambda: returned["txid"] in node2.getrawmempool(), timeout=RETURN_BOUND)
        assert log_has(node2, accepted_line(node1_on_node2, returned)), "node2 did not take it from node1"
        assert log_has(node0, pushed_line(node1_id, returned))

        self.log.info("RETURN: node0 fetches it from node2 with an ordinary getdata, which ends its embargo")
        found = "Embargoed dandeliontx {} found in mempool; removing from embargo map".format(returned["txid"])
        self.wait_until(lambda: log_has(node0, found), timeout=max(1, returned_sent + RETURN_BOUND - time.time()))
        assert log_lines(node0, r"Requesting wtx {} peer={}".format(returned["wtxid"], node2_id)), \
            "node0 did not request it from node2"
        assert log_has(node0, accepted_line(node2_id, returned)), "node0 did not take it from node2"
        ended_after = log_time(node0, found) - log_time(node0, embargoed_line(returned, EMBARGO_SECONDS))
        self.log.info("The return ended node0's embargo {:.1f} s after it began".format(ended_after))
        assert ended_after < RETURN_BOUND

        self.log.info("ACCEPT: with no way back, node0 fluffs the first transaction when its embargo expires")
        self.wait_until(lambda: log_has(node0, moved_line(held)), timeout=EMBARGO_SECONDS + FLUFF_TIMEOUT_SLACK)
        assert held["txid"] in node0.getrawmempool()
        held_public = log_time(node0, moved_line(held))
        assert held_public - log_time(node0, embargoed_line(held, EMBARGO_SECONDS)) >= EMBARGO_SECONDS - 1, \
            "node0 fluffed the transaction before its embargo expired"

        self.log.info("REJECT: the inbound peer first sees each transaction after node0 has made it public")
        returned_public = log_time(node0, accepted_line(node2_id, returned))
        for tx, public in ((held, held_public), (returned, returned_public)):
            # Announced to it once public: inbound announcements are Poisson, mean 5 s.
            self.wait_until(lambda: spy.first_seen_time(tx) is not None, timeout=60)
            assert spy.first_seen_time(tx) >= public, "the inbound peer saw {} before it was public".format(tx["txid"])
        spy.send_and_ping(msg_getdata([CInv(MSG_WTX, held_wtxid)]))
        assert_equal(spy.tx_count(held), 1)

        self.log.info("RETURN: node0 never fluffs the returned transaction itself")
        time.sleep(max(0, returned_sent + EMBARGO_SECONDS + EXPIRY_SLACK - time.time()))
        assert not log_has(node0, moved_line(returned)), "node0 fluffed a transaction that had come back to it"
        assert not log_has(node0, "dandeliontx {} embargo expired".format(returned["txid"]))

        self.log.info("RETURN: node0 announces neither transaction back to node1, which it sent them to")
        # node2 leaves node0 first, so node1 can hear of the control transaction from node0 alone.
        self.disconnect_nodes(2, 0)
        control = self.wallet.create_self_transfer(confirmed_only=True)
        feeder.send_and_ping(msg_tx(control["tx"]))
        assert control["txid"] in node0.getrawmempool(), "node0 did not accept the control transaction"
        # node0 queued both transactions for announcement before the control (when it fluffed one
        # and took the other from node2), so an announcement of either to node1 would arrive no
        # later than the control's. Outbound announcements are Poisson, mean 2 s.
        self.wait_until(lambda: invs_from(node1, node0_on_node1, control), timeout=30)
        for tx in (held, returned):
            assert_equal(invs_from(node1, node0_on_node1, tx), [])
            # One send on the edge.
            assert_equal(log_count(node0, pushed_line(node1_id, tx)), 1)

    def test_blocksonly(self, *, peerbloomfilters):
        node0, _, _, node3 = self.nodes
        label = "with" if peerbloomfilters else "without"
        self.log.info("BLOCKSONLY ({} -peerbloomfilters): node3, node0's only outbound peer, takes a destination slot".format(label))
        self.restart_node(0, extra_args=DANDELION_ARGS + ["-dandelionembargo={}".format(SHORT_EMBARGO_SECONDS)] +
                          (["-peerbloomfilters=1"] if peerbloomfilters else []))
        self.wait_for_no_peer(node3, 0)
        offset0, offset3 = log_offset(node0), log_offset(node3)
        self.connect_nodes(0, 3)
        node3_id = self.peer_id(node0, 3)
        node0_on_node3 = self.peer_id(node3, 0)
        assert_equal(self.peer_info(node0, node3_id)["relaytxes"], False)
        assert log_has(node0, fill_line(node3_id), offset0), "node3 did not take node0's free destination slot as it connected"

        self.log.info("BLOCKSONLY ({} -peerbloomfilters): node0 sends node3 nothing".format(label))
        tx = self.wallet.create_self_transfer(confirmed_only=True)
        node0.sendrawtransaction(tx["hex"])
        self.sync_real_peer(node0, node3_id)
        # The receiver's own record decides first.
        self.assert_sent_nothing(node0, node3_id, node3, node0_on_node3, offset3)
        if peerbloomfilters:
            # node0 keeps transaction-relay state for node3, but the push refuses a peer that takes
            # no transactions, so nothing reaches the send path.
            assert log_has(node0, refused_line(node3_id), offset0)
            assert not log_has(node0, withheld_line(node3_id, tx), offset0)
        else:
            # node0 keeps none, so the only destination cannot take the transaction.
            assert log_has(node0, "PushDandelionInventory: peer {} has no tx_relay".format(node3_id), offset0)
        assert log_has(node0, no_destination_line(tx), offset0)
        assert tx["txid"] not in node0.getrawmempool()

        self.log.info("BLOCKSONLY ({} -peerbloomfilters): node0 fluffs it when its embargo expires".format(label))
        self.wait_until(lambda: log_has(node0, moved_line(tx), offset0), timeout=SHORT_EMBARGO_SECONDS + FLUFF_TIMEOUT_SLACK)
        assert tx["txid"] in node0.getrawmempool()
        held_for = log_time(node0, moved_line(tx), offset0) - log_time(node0, embargoed_line(tx, SHORT_EMBARGO_SECONDS), offset0)
        assert held_for >= SHORT_EMBARGO_SECONDS - 1, "node0 fluffed the transaction before its embargo expired"
        self.sync_real_peer(node0, node3_id)
        self.assert_sent_nothing(node0, node3_id, node3, node0_on_node3, offset3)

    def test_nodebug(self):
        node0, node1, _, node3 = self.nodes
        self.log.info("NODEBUG: at default logging node0 sends node1 a transaction")
        # No -debug category after -nodebug: a later one would switch that category back on.
        self.restart_node(0, extra_args=["-dandelion=1", "-dandelionembargo={}".format(SHORT_EMBARGO_SECONDS),
                                         "-peerbloomfilters=1", "-nodebug"])
        offset0 = log_offset(node0)
        self.wait_for_no_peer(node1, 0)
        self.connect_nodes(0, 1)
        node0_on_node1 = self.peer_id(node1, 0)
        pushed = self.wallet.create_self_transfer(confirmed_only=True)
        node0.sendrawtransaction(pushed["hex"])
        # node1 has it while node0 still holds it, so node0 sent it.
        self.wait_until(lambda: pushed["txid"] in node1.getrawmempool(), timeout=SHORT_PUSH_TIMEOUT)
        assert pushed["txid"] not in node0.getrawmempool()
        assert log_has(node1, accepted_line(node0_on_node1, pushed)), "node1 did not take it from node0"

        self.log.info("NODEBUG: ... and withholds one from node3")
        self.disconnect_nodes(0, 1)
        self.wait_for_no_peer(node3, 0)
        offset3 = log_offset(node3)
        self.connect_nodes(0, 3)
        node3_id = self.peer_id(node0, 3)
        node0_on_node3 = self.peer_id(node3, 0)
        withheld = self.wallet.create_self_transfer(confirmed_only=True)
        node0.sendrawtransaction(withheld["hex"])
        self.sync_real_peer(node0, node3_id)
        self.assert_sent_nothing(node0, node3_id, node3, node0_on_node3, offset3)
        assert withheld["txid"] not in node0.getrawmempool()

        self.log.info("NODEBUG: node0's log names neither, up to and through their fluff")
        for tx in (pushed, withheld):
            self.wait_until(lambda: tx["txid"] in node0.getrawmempool(), timeout=SHORT_EMBARGO_SECONDS + FLUFF_TIMEOUT_SLACK)
        text = read_log(node0, offset0)
        for tx in (pushed, withheld):
            for h in (tx["txid"], tx["wtxid"]):
                assert h not in text, "node0's debug.log names {} at default logging".format(h)

        self.log.info("NODEBUG: control -- with the dandelion category on, node0 logs the same refusal")
        offset_on = log_offset(node0)
        node0.logging(include=["dandelion"])
        probe = self.wallet.create_self_transfer(confirmed_only=True)
        node0.sendrawtransaction(probe["hex"])
        self.wait_until(lambda: log_has(node0, no_destination_line(probe), offset_on), timeout=SHORT_PUSH_TIMEOUT)
        assert log_has(node0, refused_line(node3_id), offset_on)

    def test_whole_run(self):
        self.log.info("No node scored another, and only node0 filled a destination slot")
        for node in self.nodes:
            assert "Misbehaving" not in read_log(node), "node{} scored a peer".format(node.index)
        assert "to Dandelion destinations at connect" not in read_log(self.nodes[2]), \
            "node2, which runs without Dandelion, filled a destination slot"
        text = read_log(self.nodes[3])
        assert "sent in violation of protocol" not in text
        assert not re.search(r"received: (?:tx|dandeliontx) \(", text), "node3 was sent a transaction"


if __name__ == "__main__":
    DandelionPlainDestinationWireTest().main()
