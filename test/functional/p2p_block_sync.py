#!/usr/bin/env python3
# Copyright (c) 2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test block download

Ensure that even in IBD, we'll eventually sync chain from inbound peers
(whether we have only inbound peers or both inbound and outbound peers).
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

class BlockSyncTest(DigiByteTestFramework):

    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 3

    def setup_network(self):
        self.setup_nodes()
        # Construct a network:
        # node0 -> node1 -> node2
        # So node1 has both an inbound and outbound peer.
        # In our test, we will mine a block on node0, and ensure that it makes
        # to to both node1 and node2.
        self.connect_nodes(0, 1)
        self.connect_nodes(1, 2)

    def run_test(self):
        node0, node1, node2 = self.nodes

        self.log.info("Setup network: node0->node1->node2")
        # The premise of the test is the connection direction, so pin it: node0 has a
        # single outbound peer (node1); node1 has exactly one inbound (node0) and one
        # outbound (node2); node2 has a single inbound peer (node1) and no outbound peer
        # at all. Without this, a topology regression would silently make the test pass
        # for the wrong reason.
        self.wait_until(lambda: [len(n.getpeerinfo()) for n in self.nodes] == [1, 2, 1])
        assert_equal([p['inbound'] for p in node0.getpeerinfo()], [False])
        assert_equal(sorted(p['inbound'] for p in node1.getpeerinfo()), [False, True])
        assert_equal([p['inbound'] for p in node2.getpeerinfo()], [True])

        self.log.info("Verify every node is still in IBD before the block is mined")
        # This is what the test is actually about: block download from an INBOUND peer
        # while in initial block download. src/net_processing.cpp only allows a
        # non-preferred (inbound) peer to be used for headers/blocks when
        # m_num_preferred_download_peers == 0 || mapBlocksInFlight.empty(), and that
        # restriction only bites while IsInitialBlockDownload() is true
        # (src/net_processing.cpp SendMessages: the getdata gate is
        # `(sync_blocks_and_headers_from_peer && !IsLimitedPeer(*peer)) || !IsInitialBlockDownload()`).
        # Each node's tip here is the regtest genesis block, whose nTime (1519460922,
        # src/kernel/chainparams.cpp) is far older than max_tip_age (24h), and regtest
        # nMinimumChainWork is zero -- so IsInitialBlockDownload() must be true.
        for i, node in enumerate(self.nodes):
            info = node.getblockchaininfo()
            assert_equal(info['blocks'], 0)
            assert_equal(info['initialblockdownload'], True)
            self.log.debug("node%d is in IBD at height 0" % i)

        self.log.info("Mining one block on node0 and verify all nodes sync")
        block_hash = self.generate(node0, 1, sync_fun=self.no_op)[0]
        assert_equal(node0.getbestblockhash(), block_hash)

        # node1 must fetch the block from its inbound peer even though it also has an
        # outbound peer that does not have it (node2 can only learn of the block via
        # node1, so node1 provably did not get it from its outbound peer). node2 has no
        # outbound peer at all, so its only possible source is an inbound peer.
        for i, node in enumerate([node1, node2], start=1):
            self.wait_until(lambda node=node: node.getblockcount() == 1, timeout=60)
            assert_equal(node.getbestblockhash(), block_hash)
            self.log.debug("node%d synced the block from an inbound peer" % i)

        # A tip mined moments ago is inside max_tip_age and regtest nMinimumChainWork is
        # zero, so accepting it must take every node out of IBD.
        for node in self.nodes:
            assert_equal(node.getblockchaininfo()['initialblockdownload'], False)

        self.log.info("Success!")


if __name__ == '__main__':
    BlockSyncTest().main()
