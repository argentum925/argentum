#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Whatever merge-mining proofs a valid chain holds, and wherever they fall, its headers can be served.

A proof weighs four times against the block weight limit, so a real block can carry one of about 10 MB. At the default
limits, with blocks holding proofs of several sizes in several places:

- A fresh node syncs the whole chain from a peer, over the network.
- A batch served to a new peer stays under the hard cap, and one served to a legacy peer under the 32 MiB it takes in one
  message, counting the whole message, and every batch moves the peer on, to the tip.
- Blocks announced at once go out as headers while they fit what the peer takes in one message, and as an inv when they
  do not; a node that gets the inv follows them.
"""
from io import BytesIO

from test_framework.messages import CAuxPow, msg_headers, msg_sendheaders, uint256_from_compact
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AuxpowInvalidPowTest
from p2p_headers_size_limit import LEGACY_PROTO_VERSION, SIZE_HEADERS_LIMIT_VERSION, SizeLimitPeer

MAX_HEADERS_SIZE = 16 << 20
LEGACY_MESSAGE_LIMIT = 32 << 20
LARGEST_PROOF = 9_900_000


class AnnouncementPeer(SizeLimitPeer):
    """A peer that records blocks announced to it by inv, and does not ask for them."""

    def __init__(self, version):
        super().__init__(version)
        self.announced_by_inv = []

    def on_inv(self, message):
        self.announced_by_inv += [inv.hash for inv in message.inv]


class HeadersLargeProofsTest(DigiByteTestFramework):
    create_auxpow_block = AuxpowInvalidPowTest.create_auxpow_block

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [["-debug=net"]] * self.num_nodes

    def setup_network(self):
        self.setup_nodes()

    def mine_proofs(self, node, sizes):
        for padding in sizes:
            block = self.create_auxpow_block(node)
            target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
            block.auxpow = CAuxPow()
            block.auxpow.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, padding=padding))))
            assert_equal(node.submitblock(block.serialize().hex()), None)

    def prepare_reorganization(self, node, sizes):
        """Mine blocks with these proofs, then step back onto a chain one block shorter. Reconsidering the first of them
        then moves the node to them in one step and all are announced at once: a node stops at every block better than
        its old tip, so how many of a chain that only extends the tip go out together is down to timing."""
        fork = node.getbestblockhash()
        height = node.getblockcount()
        self.mine_proofs(node, sizes)
        proofs = [node.getblockhash(height + 1 + i) for i in range(len(sizes))]
        node.invalidateblock(proofs[0])
        self.generate(node, len(sizes) - 1, sync_fun=self.no_op)
        # A peer that connects before the node has handled these blocks' tip notification could be sent one of them.
        node.syncwithvalidationinterfacequeue()
        return fork, proofs

    def announcement_peer(self, node, version, fork):
        """A peer that asked for announcements as headers, and that the node knows has the shorter chain."""
        peer = node.add_p2p_connection(AnnouncementPeer(version))
        peer.get_served_headers([fork])
        peer.send_and_ping(msg_sendheaders())
        peer.last_headers = None
        return peer

    def check_announcement(self, node, sizes, *, new_peer_gets_headers, legacy_peer_gets_headers):
        fork, proofs = self.prepare_reorganization(node, sizes)
        peers = [(self.announcement_peer(node, SIZE_HEADERS_LIMIT_VERSION, fork), new_peer_gets_headers),
                 (self.announcement_peer(node, LEGACY_PROTO_VERSION, fork), legacy_peer_gets_headers)]
        node.reconsiderblock(proofs[0])
        assert_equal(node.getbestblockhash(), proofs[-1])
        for peer, gets_headers in peers:
            if gets_headers:
                peer.wait_until(lambda: peer.last_headers is not None, timeout=120)
                for header in peer.last_headers:
                    header.rehash()
                assert_equal([header.hash for header in peer.last_headers], proofs)
                assert_equal(peer.announced_by_inv, [])
            else:
                peer.wait_until(lambda: peer.announced_by_inv, timeout=120)
                assert_equal(peer.announced_by_inv, [int(proofs[-1], 16)])
                assert_equal(peer.last_headers, None)
        node.disconnect_p2ps()

    def check_node_follows_announcement(self, node, follower):
        self.disconnect_nodes(follower.index, node.index)
        _, proofs = self.prepare_reorganization(node, [LARGEST_PROOF] * 8)
        self.connect_nodes(follower.index, node.index)
        self.sync_blocks([node, follower], timeout=600)
        # Only a peer that asked for headers announcements can get several headers at once.
        self.wait_until(lambda: "sendheaders" in node.getpeerinfo()[0]["bytesrecv_per_msg"])
        peer_id = node.getpeerinfo()[0]["id"]
        with node.assert_debug_log([f"sending inv peer={peer_id} hash={proofs[-1]}"]):
            with follower.assert_debug_log([], unexpected_msgs=["Size too large", "Misbehaving"]):
                node.reconsiderblock(proofs[0])
                self.wait_until(lambda: follower.getbestblockhash() == proofs[-1], timeout=300)
        assert_equal(len(follower.getpeerinfo()), 1)

    def check_legacy_message_limit(self, node):
        """Headers that alone come to exactly what a legacy peer takes in one message: the message holds a little more."""
        fork = node.getbestblockhash()
        self.mine_proofs(node, [LARGEST_PROOF] * 3)
        peer = node.add_p2p_connection(SizeLimitPeer(LEGACY_PROTO_VERSION))
        headers = peer.get_served_headers([fork], timeout=120)
        assert_equal(len(headers), 3)
        size = sum(len(header.serialize()) for header in headers)
        self.mine_proofs(node, [LEGACY_MESSAGE_LIMIT - size - (len(headers[0].serialize()) - LARGEST_PROOF)])
        headers = peer.get_served_headers([fork], timeout=120)
        assert_equal(len(headers), 3)
        assert len(msg_headers(headers).serialize()) <= LEGACY_MESSAGE_LIMIT
        headers[-1].rehash()
        headers = peer.get_served_headers([headers[-1].hash], timeout=120)
        assert_equal(len(headers), 1)
        headers[0].rehash()
        assert_equal(headers[0].hash, node.getbestblockhash())
        node.disconnect_p2ps()

    def walk(self, node, version, hard_cap):
        """Ask for headers as a peer of this version would, from genesis to the tip. A new peer's batch is held to the
        cap by its headers' own bytes, as the node counts them; a legacy peer's by the whole message, as v14 reads it."""
        peer = node.add_p2p_connection(SizeLimitPeer(version))
        tip = node.getblockcount()
        locator = node.getblockhash(0)
        served = 0
        batches = 0
        while served < tip:
            headers = peer.get_served_headers([locator], timeout=120)
            if version >= SIZE_HEADERS_LIMIT_VERSION:
                size = sum(len(header.serialize()) for header in headers)
            else:
                size = len(msg_headers(headers).serialize())
            assert size <= hard_cap, f"a batch of {size} bytes is over the cap"
            served += len(headers)
            batches += 1
            headers[-1].rehash()
            locator = headers[-1].hash
        assert_equal(served, tip)
        peer.peer_disconnect()
        peer.wait_for_disconnect()
        return batches

    def run_test(self):
        server, fresh = self.nodes
        self.generate(server, 5, sync_fun=self.no_op)
        sizes = [LARGEST_PROOF] * 8 + [3_000_000] * 30 + [1_000] * 50 + [LARGEST_PROOF] + [1_000] * 3 + [2_200_000] * 20
        self.log.info(f"Mining {len(sizes)} blocks with proofs from 1 KB to {LARGEST_PROOF} bytes")
        self.mine_proofs(server, sizes)
        tip = server.getbestblockhash()

        self.log.info("A batch served to a new peer stays under its cap and moves the peer on, to the tip")
        batches = self.walk(server, SIZE_HEADERS_LIMIT_VERSION, MAX_HEADERS_SIZE)
        self.log.info(f"{batches} batches")

        self.log.info("A batch served to a legacy peer stays under its 32 MiB and moves the peer on, to the tip")
        batches = self.walk(server, LEGACY_PROTO_VERSION, LEGACY_MESSAGE_LIMIT)
        self.log.info(f"{batches} batches")

        self.log.info("A fresh node syncs the whole chain over the network")
        with server.assert_debug_log([], unexpected_msgs=["not pushing oversized"]):
            self.connect_nodes(fresh.index, server.index)
            self.wait_until(lambda: fresh.getbestblockhash() == tip, timeout=600)
        assert_equal(len(fresh.getpeerinfo()), 1)

        self.log.info("Eight such blocks announced at once: over any limit in one message, so a node gets an inv and follows")
        self.check_node_follows_announcement(server, fresh)

        self.log.info("Blocks announced at once go as headers while they fit what the peer takes in one message")
        self.check_announcement(server, [1_000] * 3, new_peer_gets_headers=True, legacy_peer_gets_headers=True)
        self.check_announcement(server, [LARGEST_PROOF] * 2, new_peer_gets_headers=False, legacy_peer_gets_headers=True)
        self.check_announcement(server, [LARGEST_PROOF] * 4, new_peer_gets_headers=False, legacy_peer_gets_headers=False)

        self.log.info("A legacy peer gets no message over its limit, counting all of the message")
        self.check_legacy_message_limit(server)


if __name__ == '__main__':
    HeadersLargeProofsTest().main()
