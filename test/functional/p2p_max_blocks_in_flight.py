#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the limit on the blocks that a node waits for from one peer.

A node asks one peer for at most 128 blocks at a time, so that one slow peer cannot hold up the download
of more than that. The peer here offers real blocks and does not send them until the test says so.

1. Normal download: a peer offers 300 blocks. The node asks for the first 128, and then for one more for each
   block that arrives. With all blocks delivered, it reaches the peer's tip.
2. Headers direct fetch: a peer offers 129 blocks on top of the node's recent tip. The node asks for 128 of them.
3. Compact block: with 128 blocks outstanding, that peer sends a compact block with a transaction that the node
   does not have. The node does not ask for it. It does ask another peer, which has no blocks outstanding.
"""
from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import (
    BLOCK_VERSION_SHA256D,
    CBlockHeader,
    COutPoint,
    CTransaction,
    CTxIn,
    CTxOut,
    HeaderAndShortIDs,
    MSG_BLOCK,
    MSG_TYPE_MASK,
    msg_block,
    msg_cmpctblock,
    msg_headers,
)
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.script import CScript, OP_TRUE
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# MAX_BLOCKS_IN_TRANSIT_PER_PEER in net_processing.cpp. Bitcoin Core has 16 here.
MAX_BLOCKS_IN_FLIGHT = 128
# sha256d blocks, because Python can solve them without the optional scrypt extension.
BLOCK_VERSION = 0x20000004 | BLOCK_VERSION_SHA256D


class HoldingPeer(P2PInterface):
    """A peer that notes each request for a block, and sends a block only when the test tells it to."""

    def __init__(self):
        super().__init__()
        self.requests = []          # hashes, in the order of the requests
        self.outstanding = set()
        self.most_outstanding = 0
        self.tx_requests = []       # the block hashes of the getblocktxn messages

    def on_getdata(self, message):
        for inv in message.inv:
            if inv.type & MSG_TYPE_MASK == MSG_BLOCK:
                self.requests.append(inv.hash)
                self.outstanding.add(inv.hash)
        self.most_outstanding = max(self.most_outstanding, len(self.outstanding))

    def on_getblocktxn(self, message):
        self.tx_requests.append(message.block_txn_request.blockhash)

    def on_getheaders(self, message):
        pass

    def offer(self, blocks):
        self.send_message(msg_headers([CBlockHeader(block) for block in blocks]))
        self.sync()

    def deliver(self, blocks):
        for block in blocks:
            with p2p_lock:
                self.outstanding.remove(block.sha256)  # fails if the node did not ask for the block
            self.send_message(msg_block(block))
        self.sync()

    def sync(self):
        # The node answers a ping before it sends its own requests for blocks, so one ping is not enough.
        self.sync_with_ping()
        self.sync_with_ping()


class MaxBlocksInFlightTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 1

    def make_chain(self, count):
        """Make valid blocks on top of the node's tip. The node does not see them."""
        node = self.nodes[0]
        prev = int(node.getbestblockhash(), 16)
        height = node.getblockcount() + 1
        block_time = node.getblockheader(node.getbestblockhash())["time"] + 1
        blocks = []
        for i in range(count):
            block = create_block(prev, create_coinbase(height + i), block_time + i, version=BLOCK_VERSION)
            block.solve()
            blocks.append(block)
            prev = block.sha256
        return blocks

    def make_rival_block(self):
        """A block on the node's tip with a transaction that the node does not have."""
        tx = CTransaction()
        tx.vin.append(CTxIn(COutPoint(1, 0)))
        tx.vout.append(CTxOut(1, CScript([OP_TRUE])))
        tx.rehash()
        node = self.nodes[0]
        block_time = node.getblockheader(node.getbestblockhash())["time"] + 2
        block = create_block(int(node.getbestblockhash(), 16), create_coinbase(node.getblockcount() + 1), block_time,
                             version=BLOCK_VERSION, txlist=[tx])
        block.solve()
        return block

    def check_requested(self, peer, blocks):
        """The node asked this peer for these blocks, each one once, in this order, and for no others."""
        with p2p_lock:
            assert_equal(peer.requests, [block.sha256 for block in blocks])

    def check_in_flight(self, peer_index, count):
        assert_equal(len(self.nodes[0].getpeerinfo()[peer_index]["inflight"]), count)

    def run_test(self):
        # A recent tip takes the node out of the initial download and allows the direct fetch.
        self.generate(self.nodes[0], 1)
        self.test_normal_download()
        self.test_direct_fetch_and_compact_block()

    def test_normal_download(self):
        self.log.info("A peer offers 300 blocks: the node asks for no more than 128 at a time")
        node = self.nodes[0]
        peer = node.add_p2p_connection(HoldingPeer())
        blocks = self.make_chain(300)
        with node.assert_debug_log(["Large reorg, won't direct fetch"], unexpected_msgs=["via headers direct fetch"]):
            peer.offer(blocks)
            self.check_requested(peer, blocks[:MAX_BLOCKS_IN_FLIGHT])
        self.check_in_flight(0, MAX_BLOCKS_IN_FLIGHT)

        self.log.info("Each block that arrives makes room for one more request")
        peer.deliver(blocks[:1])
        self.check_requested(peer, blocks[:MAX_BLOCKS_IN_FLIGHT + 1])
        peer.deliver(blocks[1:10])
        self.check_requested(peer, blocks[:MAX_BLOCKS_IN_FLIGHT + 10])
        self.check_in_flight(0, MAX_BLOCKS_IN_FLIGHT)

        for start in range(10, len(blocks), 50):
            peer.deliver(blocks[start:start + 50])
        self.check_requested(peer, blocks)
        self.check_in_flight(0, 0)
        assert_equal(peer.most_outstanding, MAX_BLOCKS_IN_FLIGHT)
        assert_equal(node.getbestblockhash(), blocks[-1].hash)
        node.disconnect_p2ps()

    def test_direct_fetch_and_compact_block(self):
        self.log.info("A peer offers 129 blocks on top of a recent tip: the direct fetch asks for 128")
        node = self.nodes[0]
        peer = node.add_p2p_connection(HoldingPeer())
        blocks = self.make_chain(MAX_BLOCKS_IN_FLIGHT + 1)
        rival = self.make_rival_block()
        with node.assert_debug_log(["via headers direct fetch"], unexpected_msgs=["Large reorg, won't direct fetch"]):
            peer.offer(blocks)
            self.check_requested(peer, blocks[:MAX_BLOCKS_IN_FLIGHT])
        self.check_in_flight(0, MAX_BLOCKS_IN_FLIGHT)

        self.log.info("With 128 blocks outstanding, a compact block from that peer causes no request")
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(rival, prefill_list=[0], use_witness=True)
        peer.send_message(msg_cmpctblock(compact.to_p2p()))
        peer.sync()
        assert rival.hash in [tip["hash"] for tip in node.getchaintips()]  # the node did read the message
        with p2p_lock:
            assert_equal(peer.tx_requests, [])
        self.check_requested(peer, blocks[:MAX_BLOCKS_IN_FLIGHT])
        self.check_in_flight(0, MAX_BLOCKS_IN_FLIGHT)

        self.log.info("The same compact block from a peer with no blocks outstanding does cause a request")
        other_peer = node.add_p2p_connection(HoldingPeer())
        other_peer.send_message(msg_cmpctblock(compact.to_p2p()))
        other_peer.sync()
        with p2p_lock:
            assert_equal(other_peer.tx_requests, [rival.sha256])
        self.check_in_flight(1, 1)

        self.log.info("The last block is asked for when there is room, and the node reaches the peer's tip")
        peer.deliver(blocks[:1])
        self.check_requested(peer, blocks)
        peer.deliver(blocks[1:])
        assert_equal(peer.most_outstanding, MAX_BLOCKS_IN_FLIGHT)
        assert_equal(node.getbestblockhash(), blocks[-1].hash)


if __name__ == '__main__':
    MaxBlocksInFlightTest().main()
