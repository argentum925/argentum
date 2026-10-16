#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test how the node requests the Dandelion inventory a peer announces.

One inv message may list up to 50000 entries. Requesting each entry in a getdata of its
own turned a single message from a peer into as many replies, so the requests go out in
getdata messages of up to MAX_GETDATA_SZ (1000) entries, as Bitcoin Core requests
transactions and as the BIP 156 reference client requested Dandelion ones. The discovery
probe is answered once per peer: a repeat, in the same inv or a later one, is already in
the per-peer announcement record, and the reference client did not ask twice either. The
oracle is the wire: each mock peer counts the getdata messages and the entries in them.

The rules for ordinary entries do not change, and the controls pin them: only an inbound
peer's announcements are requested, none during IBD, and none twice. The last cases run
the probe between two real nodes, which must still find each other, and a node running
without Dandelion, which must request nothing at all.
"""

from test_framework.messages import CInv, MSG_DANDELION, MSG_WITNESS_FLAG, msg_inv
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# net_processing.cpp
MAX_GETDATA_SZ = 1000
MAX_INV_SZ = 50000


class GetdataCounter(P2PInterface):
    def __init__(self):
        super().__init__()
        self.sizes = []
        self.requested = []

    def announce(self, hashes):
        self.send_message(msg_inv([CInv(MSG_DANDELION, h) for h in hashes]))

    def on_getdata(self, message):
        # Either form: a peer that serves witnesses is asked with MSG_WITNESS_FLAG set
        # (p2p_dandelion_witness_fetch.py checks the flag itself).
        hashes = [inv.hash for inv in message.inv if (inv.type & ~MSG_WITNESS_FLAG) == MSG_DANDELION]
        if hashes:
            self.sizes.append(len(hashes))
            self.requested.extend(hashes)


class DandelionInvGetdataTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True
        # node0 takes the mock peers' sprays, which would log hundreds of thousands of lines
        # under the framework's default -debug; the oracle there is the wire. node1 stays in
        # IBD for the IBD case, then node1 and node2 probe each other and need the dandelion
        # log lines.
        self.extra_args = [
            ["-dandelion=1", "-nodebug"],
            ["-dandelion=1", "-debug=dandelion"],
            ["-dandelion=1", "-debug=dandelion"],
        ]

    def setup_network(self):
        # No connections: the case that needs two real nodes connects them itself.
        self.setup_nodes()

    def run_test(self):
        # A fresh chain's genesis-only tip leaves node0 in IBD, where announcements other than
        # the probe are not requested; one new block ends that.
        self.generate(self.nodes[0], 1, sync_fun=self.no_op)
        self.test_probe_answered_once_inbound()
        self.test_probe_answered_once_outbound()
        self.test_requests_batched()
        self.test_outbound_announcements_not_requested()
        self.test_full_inv_of_probes()
        self.test_ibd()
        self.test_probe_between_nodes()
        self.test_dandelion_off()

    def test_probe_answered_once_inbound(self):
        self.log.info("An inbound peer's repeated probe is answered once")
        peer = self.nodes[0].add_p2p_connection(GetdataCounter())
        peer.announce([DANDELION_DISCOVERYHASH] * 3)
        peer.announce([DANDELION_DISCOVERYHASH])
        peer.sync_with_ping()
        assert_equal(peer.requested, [DANDELION_DISCOVERYHASH])
        assert_equal(peer.sizes, [1])
        self.nodes[0].disconnect_p2ps()

    def test_probe_answered_once_outbound(self):
        self.log.info("An outbound peer's repeated probe is answered once")
        peer = self.nodes[0].add_outbound_p2p_connection(GetdataCounter(), p2p_idx=0)
        peer.announce([DANDELION_DISCOVERYHASH] * 3)
        peer.announce([DANDELION_DISCOVERYHASH])
        peer.sync_with_ping()
        assert_equal(peer.requested, [DANDELION_DISCOVERYHASH])
        assert_equal(peer.sizes, [1])
        self.nodes[0].disconnect_p2ps()

    def test_requests_batched(self):
        self.log.info("Requests for many announced entries go out in getdata messages of up to 1000")
        peer = self.nodes[0].add_p2p_connection(GetdataCounter())
        hashes = list(range(1, 2501))
        peer.announce(hashes)
        peer.sync_with_ping()
        # Every entry is requested once and in announcement order, so nothing was dropped or
        # reordered on the way into the batches.
        assert_equal(peer.requested, hashes)
        assert_equal(peer.sizes, [MAX_GETDATA_SZ, MAX_GETDATA_SZ, 500])

        self.log.info("Control: the same entries announced again are not requested again")
        peer.announce(hashes)
        peer.sync_with_ping()
        assert_equal(peer.requested, hashes)
        self.nodes[0].disconnect_p2ps()

    def test_outbound_announcements_not_requested(self):
        self.log.info("Control: an outbound peer's announcements are not requested")
        peer = self.nodes[0].add_outbound_p2p_connection(GetdataCounter(), p2p_idx=1)
        peer.announce(list(range(3001, 4001)))
        peer.sync_with_ping()
        assert_equal(peer.requested, [])
        self.nodes[0].disconnect_p2ps()

    def test_full_inv_of_probes(self):
        self.log.info("A full inv of probes is answered once, and the peer stays connected")
        peer = self.nodes[0].add_p2p_connection(GetdataCounter())
        peer.announce([DANDELION_DISCOVERYHASH] * MAX_INV_SZ)
        # A repeated announcement is dropped without a misbehaviour score, as Bitcoin Core drops
        # one; the ping round trip shows the connection is still up.
        peer.sync_with_ping()
        assert_equal(peer.requested, [DANDELION_DISCOVERYHASH])
        assert_equal(peer.sizes, [1])
        self.nodes[0].disconnect_p2ps()

    def test_ibd(self):
        self.log.info("During IBD a repeated probe is still answered once, and no other entry is requested")
        node = self.nodes[1]
        assert node.getblockchaininfo()['initialblockdownload']
        peer = node.add_p2p_connection(GetdataCounter())
        peer.announce([DANDELION_DISCOVERYHASH] * 3 + list(range(5001, 5011)))
        peer.announce([DANDELION_DISCOVERYHASH])
        peer.sync_with_ping()
        assert_equal(peer.requested, [DANDELION_DISCOVERYHASH])
        node.disconnect_p2ps()

    def test_probe_between_nodes(self):
        self.log.info("Two real nodes still find each other with the probe")
        self.connect_nodes(1, 2)
        a, b = self.nodes[1], self.nodes[2]
        b_at_a = a.getpeerinfo()[0]['id']
        a_at_b = b.getpeerinfo()[0]['id']

        # Each node sends its probe after the handshake; the other's answer is what makes it log
        # the peer as Dandelion-capable (ProcessGetData).
        def marked_capable(node, peer_id):
            line = "Peer {} requested Dandelion discovery hash, marking as Dandelion-capable".format(peer_id)
            with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
                return line in dl.read()
        self.wait_until(lambda: marked_capable(a, b_at_a) and marked_capable(b, a_at_b))

    def test_dandelion_off(self):
        self.log.info("Control: a node running without Dandelion requests nothing")
        self.restart_node(0, extra_args=["-dandelion=0", "-nodebug"])
        peer = self.nodes[0].add_p2p_connection(GetdataCounter())
        peer.announce([DANDELION_DISCOVERYHASH] * 3 + list(range(1, 11)))
        peer.sync_with_ping()
        assert_equal(peer.requested, [])
        self.nodes[0].disconnect_p2ps()


if __name__ == '__main__':
    DandelionInvGetdataTest().main()
