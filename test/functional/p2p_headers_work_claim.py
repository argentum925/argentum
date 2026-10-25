#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the low-work headers check proves the work it counts.

A headers message is stored only if its chain reaches the node's minimum work. Two routes lead to
that check, and both are tested: -minimumchainwork, and the buffer of 144 blocks below the tip,
which is the only one mainnet has, since its minimum chain work is zero.

Honest headers below the minimum are not stored, and honest headers above it are. A header whose
claim does not prove is refused along with its whole batch, and the peer is punished.

A low-work headers sync over the wire: one that starts after headers the node already has runs to the
end, and ends with everything stored, though the work it needs is reached before the peer's last
header. A claim that does not prove in its second phase ends the sync, with nothing stored.
"""
import copy

from test_framework.messages import (
    CBlockHeader,
    from_hex,
    msg_headers,
)
from test_framework.authproxy import JSONRPCException
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# Work per regtest block is 0x100, so 0x10000 takes 256 blocks.
HIGH_MINIMUM = "0x10000"
# A short "full batch" for node 3, so that its low-work sync starts without thousands of headers.
SHORT_BATCH = 10
# A claim too large for any real hash.
IMPOSSIBLE_NBITS = 0x03000001


class HeadersPeer(P2PInterface):
    """Answers getheaders from a chain, a short batch at a time, once told to serve."""
    def __init__(self, headers, hashes):
        super().__init__()
        self.headers = headers
        self.positions = {int(h, 16): i for i, h in enumerate(hashes)}
        self.serving = False

    def batch(self, start):
        return self.headers[start:start + SHORT_BATCH]

    def on_getheaders(self, message):
        if not self.serving:
            return
        start = next((self.positions[h] + 1 for h in message.locator.vHave if h in self.positions), 0)
        self.send_message(msg_headers(self.batch(start)))


class UnprovedSecondPassPeer(HeadersPeer):
    """Serves the chain until the node asks for it from the start again, then ends that batch with an unproved claim."""
    def batch(self, start):
        batch = super().batch(start)
        if start == 0:
            unproved = copy.copy(batch[-1])
            unproved.nBits = IMPOSSIBLE_NBITS
            unproved.rehash()
            batch = batch[:-1] + [unproved]
        return batch


class HeadersWorkClaimTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 6
        self.setup_clean_chain = True
        self.extra_args = [
            [f"-minimumchainwork={HIGH_MINIMUM}"],  # node 0: the -minimumchainwork route
            [],                                     # node 1: mines the chain the others are sent
            [],                                     # node 2: the route through the buffer below the tip
            [f"-minimumchainwork={HIGH_MINIMUM}", f"-maxheadersresults={SHORT_BATCH}",
             f"-legacymaxheadersresults={SHORT_BATCH}"],  # node 3: batches that start with known headers
            [],                                     # node 4: starts with nothing and syncs from a peer
            [f"-minimumchainwork={HIGH_MINIMUM}", f"-maxheadersresults={SHORT_BATCH}",
             f"-legacymaxheadersresults={SHORT_BATCH}"],  # node 5: an unproved claim in the second phase of a sync
        ]

    def setup_network(self):
        self.setup_nodes()

    def stored(self, node, hashes):
        count = 0
        for block_hash in hashes:
            try:
                node.getblockheader(block_hash)
                count += 1
            except JSONRPCException as e:
                assert_equal(e.error["code"], -5)
        return count

    def unproved_after(self, header, header_hash):
        unproved = copy.copy(header)
        unproved.hashPrevBlock = int(header_hash, 16)
        unproved.nBits = IMPOSSIBLE_NBITS
        unproved.nTime += 1
        unproved.nNonce = 0
        unproved.rehash()
        return unproved

    def check_below_minimum(self, node, hashes, headers):
        self.log.info("Honest headers below the minimum are not stored, and the peer stays connected")
        peer = node.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_headers(headers))
        assert peer.is_connected
        assert_equal(self.stored(node, hashes), 0)
        node.disconnect_p2ps()

    def check_unproved_claim(self, node, hashes, batch):
        peer = node.add_p2p_connection(P2PInterface())
        with node.assert_debug_log(["header with invalid proof of work"]):
            peer.send_message(msg_headers(batch))
            peer.wait_for_disconnect(timeout=30)
        assert_equal(self.stored(node, hashes), 0)
        node.disconnect_p2ps()

    def run_test(self):
        node0, node1, node2, node3, node4, node5 = self.nodes
        address = node1.get_deterministic_priv_key().address
        first_hashes = self.generatetoaddress(node1, 5, address, sync_fun=self.no_op)
        first = [from_hex(CBlockHeader(), node1.getblockheader(h, False)) for h in first_hashes]
        unproved = self.unproved_after(first[-1], first_hashes[-1])

        self.log.info("Through -minimumchainwork")
        self.check_below_minimum(node0, first_hashes, first)
        self.log.info("The same headers with an unproved claim at the end: nothing is stored, the peer is punished")
        self.check_unproved_claim(node0, first_hashes, first + [unproved])
        self.log.info("An unproved claim alone, on a known parent")
        alone = self.unproved_after(first[0], node1.getblockhash(0))
        self.check_unproved_claim(node0, [], [alone])
        self.log.info("An unproved claim in the middle of a batch: nothing before it is stored either")
        middle = self.unproved_after(first[1], first_hashes[1])
        after = copy.copy(first[2])
        after.hashPrevBlock = int(middle.hash, 16)
        after.rehash()
        self.check_unproved_claim(node0, first_hashes[:2], first[:2] + [middle, after])

        self.log.info("Through the buffer below the tip, the only route mainnet has")
        self.generatetoaddress(node2, 200, node2.get_deterministic_priv_key().address, sync_fun=self.no_op)
        tip_before = node2.getbestblockhash()
        self.check_below_minimum(node2, first_hashes, first)
        self.log.info("The same headers with an unproved claim at the end: nothing is stored, the peer is punished")
        self.check_unproved_claim(node2, first_hashes, first + [unproved])
        assert_equal(node2.getbestblockhash(), tip_before)

        self.log.info("Honest headers above the minimum are stored")
        more_hashes = self.generatetoaddress(node1, 300, address, sync_fun=self.no_op)
        hashes = first_hashes + more_hashes
        honest = first + [from_hex(CBlockHeader(), node1.getblockheader(h, False)) for h in more_hashes]
        peer = node0.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_headers(honest))
        assert peer.is_connected
        assert_equal(self.stored(node0, hashes), len(hashes))
        node0.disconnect_p2ps()

        self.log.info("A batch below the minimum that starts with headers the node has: nothing new is stored")
        for h in hashes[:5]:
            assert_equal(node3.submitheader(node1.getblockheader(h, False)), None)
        peer = node3.add_p2p_connection(P2PInterface())
        with node3.assert_debug_log(["Ignoring low-work chain (height=8)"]):
            peer.send_and_ping(msg_headers(honest[:8]))
        assert peer.is_connected
        assert_equal(self.stored(node3, hashes[5:8]), 0)
        node3.disconnect_p2ps()

        self.log.info("A full batch that starts with them begins its low-work sync after them, and the sync runs to the end")
        peer = node3.add_p2p_connection(HeadersPeer(honest, hashes))
        peer.sync_with_ping()
        peer.serving = True
        with node3.assert_debug_log(["Initial headers sync started", "height=5, max_",
                                     "Initial headers sync transition", "Initial headers sync complete"]):
            peer.send_message(msg_headers(honest[:SHORT_BATCH]))
            # The work is reached near height 256, so the last headers come after the sync has ended.
            self.wait_until(lambda: self.stored(node3, hashes[-1:]) == 1, timeout=60)
        assert_equal(self.stored(node3, hashes), len(hashes))
        assert peer.is_connected
        node3.disconnect_p2ps()

        self.log.info("A claim that does not prove in the second phase ends the sync, with nothing stored")
        peer = node5.add_p2p_connection(UnprovedSecondPassPeer(honest, hashes))
        peer.sync_with_ping()
        peer.serving = True
        with node5.assert_debug_log(["Initial headers sync transition", "invalid proof of work at height=10 (redownload phase)"]):
            peer.send_message(msg_headers(honest[:SHORT_BATCH]))
            peer.wait_for_disconnect(timeout=60)
        assert_equal(self.stored(node5, hashes), 0)
        node5.disconnect_p2ps()

        self.log.info("A fork more than 144 blocks below a tip, with more real work, reaches the node over the network")
        self.connect_nodes(1, 2)
        self.sync_blocks([node1, node2], timeout=120)
        assert_equal(node2.getbestblockhash(), node1.getbestblockhash())
        self.log.info("A node that has nothing syncs the whole chain from a peer")
        self.connect_nodes(1, 4)
        self.sync_blocks([node1, node4], timeout=120)
        self.log.info("A node that holds only the headers fetches the blocks")
        self.connect_nodes(1, 0)
        self.sync_blocks([node0, node1], timeout=120)
        self.log.info("New blocks still relay")
        new_tip = self.generatetoaddress(node1, 1, address, sync_fun=self.no_op)[-1]
        self.sync_blocks([node0, node1, node2, node4], timeout=60)
        assert_equal(node0.getbestblockhash(), new_tip)


if __name__ == '__main__':
    HeadersWorkClaimTest().main()
