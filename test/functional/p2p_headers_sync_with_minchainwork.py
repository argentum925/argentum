#!/usr/bin/env python3
# Copyright (c) 2019-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that we reject low difficulty headers to prevent our block tree from filling up with useless bloat"""

from test_framework.test_framework import DigiByteTestFramework

from test_framework.p2p import (
    P2PInterface,
)

from test_framework.messages import (
    msg_headers,
)

from test_framework.blocktools import (
    NORMAL_GBT_REQUEST_PARAMS,
    create_block,
)

from test_framework.util import assert_equal

import time

NODE1_BLOCKS_REQUIRED = 15
NODE2_BLOCKS_REQUIRED = 2047
# arg: test-only override of MAX_HEADERS_RESULTS, which is 20,000 here (src/net_processing.h:57)
# for any peer at SIZE_HEADERS_LIMIT_VERSION -- and the test peer is one (P2P_VERSION = 1100000,
# test_framework/p2p.py:92, == src/version.h:41). Every node below is started with
# -maxheadersresults=HEADERS_BATCH (src/init.cpp:625 -> src/node/peerman_args.cpp:41) so that
#   (a) the presync batch equals the receiver's cap, which is what makes IsHeadersListMax() true
#       (src/net_processing.cpp:3072) and starts a HeadersSyncState instead of dropping the chain;
#   (b) the reorg is served in HEADERS_BATCH-sized windows, the window size the locator arithmetic
#       in test_large_reorgs_can_succeed() assumes.
# The cap must be the SAME on every node: "peer may have more" is a count compare against the
# RECEIVER's cap (src/net_processing.h:45-56), so a server capped below its receiver reads as done.
HEADERS_BATCH = 2000


class RejectLowDifficultyHeadersTest(DigiByteTestFramework):
    def set_test_params(self):
        self.rpc_timeout *= 20  # arg: the largest generate() below is BLOCKS_TO_MINE+2 = 4112 blocks
        self.setup_clean_chain = True
        self.num_nodes = 4
        # Node0 has no required chainwork; node1 requires 15 blocks on top of the genesis block; node2 requires 2047
        # arg: ARG regtest chainwork is 0x100 (256) per block (incl. genesis), so chainwork
        # at height N == (N+1)*0x100. Thresholds are re-derived from this (DGB used 2/block):
        #   node1 requires height>=15  -> chainwork(15)=0x1000  (height 14=0xf00 rejected)
        #   node2/3 require chainwork 0x8000. easypow blocks carry VARIABLE work (DigiShield
        #   retargets per block; measured floor ~0x10/block), so height never maps to an exact
        #   work figure -- 2047 blocks clear 0x8000 even in the all-floor worst case (2048*0x10),
        #   with ~3x margin in a typical run.
        self.extra_args = [["-minimumchainwork=0x0", "-checkblockindex=0", "-dandelion=0", "-easypow", "-peertimeout=600", f"-maxheadersresults={HEADERS_BATCH}"], ["-minimumchainwork=0x1000", "-checkblockindex=0", "-dandelion=0", "-easypow", "-peertimeout=600", f"-maxheadersresults={HEADERS_BATCH}"], ["-minimumchainwork=0x8000", "-checkblockindex=0", "-dandelion=0", "-easypow", "-peertimeout=600", f"-maxheadersresults={HEADERS_BATCH}"], ["-minimumchainwork=0x8000", "-checkblockindex=0", "-whitelist=noban@127.0.0.1", "-dandelion=0", "-easypow", "-peertimeout=600", f"-maxheadersresults={HEADERS_BATCH}"]]

    def setup_network(self):
        self.setup_nodes()
        self.reconnect_all()
        self.sync_all()

    def disconnect_all(self):
        self.disconnect_nodes(0, 1)
        self.disconnect_nodes(0, 2)
        self.disconnect_nodes(0, 3)

    def reconnect_all(self):
        self.connect_nodes(0, 1)
        self.connect_nodes(0, 2)
        self.connect_nodes(0, 3)

    def mocktime_all(self, time):
        for n in self.nodes:
            n.setmocktime(time)

    def test_chains_sync_when_long_enough(self):
        self.log.info("Generate blocks on the node with no required chainwork, and verify nodes 1 and 2 have no new headers in their headers tree")
        with self.nodes[1].assert_debug_log(expected_msgs=["[net] Ignoring low-work chain (height=14)"]), self.nodes[2].assert_debug_log(expected_msgs=["[net] Ignoring low-work chain (height=14)"]), self.nodes[3].assert_debug_log(expected_msgs=["Synchronizing blockheaders, height: 14"]):
            self.generate(self.nodes[0], NODE1_BLOCKS_REQUIRED-1, sync_fun=self.no_op)

        # Node3 should always allow headers due to noban permissions
        self.log.info("Check that node3 will sync headers (due to noban permissions)")

        def check_node3_chaintips(num_tips, tip_hash, height):
            node3_chaintips = self.nodes[3].getchaintips()
            assert_equal(len(node3_chaintips), num_tips)
            assert {
                'height': height,
                'hash': tip_hash,
                'branchlen': height,
                'status': 'headers-only',
            } in node3_chaintips

        check_node3_chaintips(2, self.nodes[0].getbestblockhash(), NODE1_BLOCKS_REQUIRED-1)

        for node in self.nodes[1:3]:
            chaintips = node.getchaintips()
            assert_equal(len(chaintips), 1)
            assert {
                'height': 0,
                'hash': '0e51ba8552318cdffbe48534d0687ecab069015e1cf2579b2b46f273f60aa882',
                'branchlen': 0,
                'status': 'active',
            } in chaintips

        self.log.info("Generate more blocks to satisfy node1's minchainwork requirement, and verify node2 still has no new headers in headers tree")
        with self.nodes[2].assert_debug_log(expected_msgs=["[net] Ignoring low-work chain (height=15)"]), self.nodes[3].assert_debug_log(expected_msgs=["Synchronizing blockheaders, height: 15"]):
            self.generate(self.nodes[0], NODE1_BLOCKS_REQUIRED - self.nodes[0].getblockcount(), sync_fun=self.no_op)
        self.sync_blocks(self.nodes[0:2]) # node3 will sync headers (noban permissions) but not blocks (due to minchainwork)

        assert {
            'height': 0,
            'hash': '0e51ba8552318cdffbe48534d0687ecab069015e1cf2579b2b46f273f60aa882',
            'branchlen': 0,
            'status': 'active',
        } in self.nodes[2].getchaintips()

        assert_equal(len(self.nodes[2].getchaintips()), 1)

        self.log.info("Check that node3 accepted these headers as well")
        check_node3_chaintips(2, self.nodes[0].getbestblockhash(), NODE1_BLOCKS_REQUIRED)

        self.log.info("Generate long chain for node0/node1/node3")
        self.generate(self.nodes[0], NODE2_BLOCKS_REQUIRED-self.nodes[0].getblockcount(), sync_fun=self.no_op)

        self.log.info("Verify that node2 and node3 will sync the chain when it gets long enough")
        self.sync_blocks()

    def test_peerinfo_includes_headers_presync_height(self):
        self.log.info("Test that getpeerinfo() includes headers presync height")

        # Disconnect network, so that we can find our own peer connection more
        # easily
        self.disconnect_all()

        p2p = self.nodes[0].add_p2p_connection(P2PInterface())
        node = self.nodes[0]

        # Ensure we have a long chain already
        current_height = self.nodes[0].getblockcount()
        if (current_height < 3000):
            self.generate(node, 3000-current_height, sync_fun=self.no_op)

        # Send a group of HEADERS_BATCH headers, forking from genesis.
        new_blocks = []
        hashPrevBlock = int(node.getblockhash(0), 16)
        for i in range(HEADERS_BATCH):
            block = create_block(hashprev = hashPrevBlock, tmpl=node.getblocktemplate(NORMAL_GBT_REQUEST_PARAMS))
            block.solve()
            new_blocks.append(block)
            hashPrevBlock = block.sha256

        headers_message = msg_headers(headers=new_blocks)
        p2p.send_and_ping(headers_message)

        # getpeerinfo should show a sync in progress. The batch is exactly this node's count cap,
        # so IsHeadersListMax() is true (src/net_processing.cpp:3072) and TryLowWorkHeadersSync()
        # builds a HeadersSyncState (src/net_processing.cpp:3189-3201) rather than logging
        # "Ignoring low-work chain" and discarding the headers (src/net_processing.cpp:3208).
        assert_equal(node.getpeerinfo()[0]['presynced_headers'], HEADERS_BATCH)

    def test_large_reorgs_can_succeed(self):
        self.log.info("Test that a 2000+ block reorg, starting from a point that is more than 2000 blocks before a locator entry, can succeed")

        self.sync_all() # Ensure all nodes are synced.
        self.disconnect_all()

        # locator(block at height T) will have heights:
        # [T, T-1, ..., T-10, T-11, T-13, T-17, T-25, T-41, T-73, T-137, T-265,
        #  T-521, T-1033, T-2057, T-4105, ...]
        # arg: derived from LocatorEntries() (src/chain.cpp:117-134) rather than transcribed --
        # the step doubles only AFTER the 11th entry is pushed, so the doubled offsets are one
        # higher than upstream's comment claims (T-4105, not T-4104).
        # The sync locator is built from m_best_header->pprev (src/net_processing.cpp:6323-6333),
        # so T = <fork height> + BLOCKS_TO_MINE - 1, and the fork here is the synced tip
        # NODE2_BLOCKS_REQUIRED = 2047. For node1 to answer this locator from GENESIS -- so the
        # first HEADERS_BATCH-sized window of received headers falls strictly between locator
        # entries -- node0's locator must hold no entry in [1, 2047], i.e. T - 4105 > 2047, i.e.
        # BLOCKS_TO_MINE > 4106. (Upper end of the band: T <= 8201, i.e. BLOCKS_TO_MINE <= 6155,
        # or a further entry at T-8201 lands on the common chain and the fork resolves there.)
        BLOCKS_TO_MINE = 4110

        self.generate(self.nodes[0], BLOCKS_TO_MINE, sync_fun=self.no_op)
        self.generate(self.nodes[1], BLOCKS_TO_MINE+2, sync_fun=self.no_op)

        self.reconnect_all()

        # arg: freeze every node's clock while the reorg downloads (upstream
        # fa247e6e8c7fddf9e3461c3e2e6f5fade0fe64cf, scoped to mocktime_all + its two calls). The
        # front-of-queue block-download timeout is nPowTargetSpacing * (BLOCK_DOWNLOAD_TIMEOUT_BASE
        # + 0.5 * other-downloading-peers) (src/net_processing.cpp:6747); with a single serving peer
        # that is ONE spacing, and argentum regtest spacing is 45 s
        # (src/kernel/chainparams.cpp:775) where Bitcoin's is 600 s -- so a download gap upstream
        # absorbs disconnects the only peer here. Both sides of that compare read the mockable clock
        # (GetTime<>() -> NodeClock::now(), src/util/time.cpp:69-77), so freezing stops the timer.
        self.mocktime_all(int(time.time()))
        self.sync_blocks(timeout=600) # Ensure tips eventually agree
        self.mocktime_all(0)


    def run_test(self):
        self.test_chains_sync_when_long_enough()

        self.test_large_reorgs_can_succeed()

        self.test_peerinfo_includes_headers_presync_height()



if __name__ == '__main__':
    RejectLowDifficultyHeadersTest().main()
