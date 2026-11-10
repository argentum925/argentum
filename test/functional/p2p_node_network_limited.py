#!/usr/bin/env python3
# Copyright (c) 2017-2021 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Tests NODE_NETWORK_LIMITED.

Tests that a node configured with -prune=550 signals NODE_NETWORK_LIMITED correctly
and that it responds to getdata requests for blocks correctly:
    - send a block within 3840 + 2 of the tip
    - disconnect peers who request blocks older than that."""
from test_framework.blocktools import MIN_BLOCKS_TO_KEEP
from test_framework.messages import (
    CInv,
    MSG_BLOCK,
    NODE_NETWORK_LIMITED,
    NODE_P2P_V2,
    NODE_WITNESS,
    msg_getblocks,
    msg_getdata,
    msg_verack,
)
from test_framework.p2p import p2p_lock, P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
)

# Minimum blocks required to signal NODE_NETWORK_LIMITED #
# arg: src/net_processing.cpp; 2 days at 45-second blocks, where BIP159 says 288
NODE_NETWORK_LIMITED_MIN_BLOCKS = 3840


class P2PIgnoreInv(P2PInterface):
    firstAddrnServices = 0
    def on_inv(self, message):
        # The node will send us invs for other blocks. Ignore them.
        pass
    def on_addr(self, message):
        self.firstAddrnServices = message.addrs[0].nServices
    def wait_for_addr(self, timeout=60):  # DigiByte: Longer P2P timeout
        test_function = lambda: self.last_message.get("addr")
        self.wait_until(test_function, timeout=timeout)
    def send_getdata_for_block(self, blockhash):
        getdata_request = msg_getdata()
        getdata_request.inv.append(CInv(MSG_BLOCK, int(blockhash, 16)))
        self.send_message(getdata_request)

class NodeNetworkLimitedTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 3
        self.extra_args = [['-prune=550', '-addrmantest', '-dandelion=0', '-easypow', '-peertimeout=300'], ['-dandelion=0', '-easypow', '-peertimeout=300'], ['-dandelion=0', '-easypow', '-peertimeout=300']]
        self.rpc_timeout *= 4  # DigiByte: Scale timeouts for 15s blocks

    def disconnect_all(self):
        self.disconnect_nodes(0, 1)
        self.disconnect_nodes(0, 2)
        self.disconnect_nodes(1, 2)

    def setup_network(self):
        self.add_nodes(self.num_nodes, self.extra_args)
        self.start_nodes()

    def run_test(self):
        node = self.nodes[0].add_p2p_connection(P2PIgnoreInv())

        expected_services = NODE_WITNESS | NODE_NETWORK_LIMITED
        if self.options.v2transport:
            expected_services |= NODE_P2P_V2

        self.log.info("Check that node has signalled expected services.")
        assert_equal(node.nServices, expected_services)

        self.log.info("Check that the localservices is as expected.")
        assert_equal(int(self.nodes[0].getnetworkinfo()['localservices'], 16), expected_services)

        self.log.info("Mine enough blocks to reach the NODE_NETWORK_LIMITED range.")
        self.connect_nodes(0, 1)
        blocks = self.generate(self.nodes[1], NODE_NETWORK_LIMITED_MIN_BLOCKS + 4, sync_fun=lambda: self.sync_blocks([self.nodes[0], self.nodes[1]]))

        self.log.info(f"Make sure we can max retrieve block at tip-{NODE_NETWORK_LIMITED_MIN_BLOCKS + 2}.")
        node.send_getdata_for_block(blocks[1])  # last block in valid range
        node.wait_for_block(int(blocks[1], 16), timeout=60)  # DigiByte: Longer P2P timeout

        self.log.info(f"Requesting block at height 1 (tip-{NODE_NETWORK_LIMITED_MIN_BLOCKS + 3}) must fail (ignored).")
        node.send_getdata_for_block(blocks[0])  # first block outside of the 3840+2 limit
        node.wait_for_disconnect(60)  # DigiByte: Wait longer for expected disconnect

        # arg: a pruned node answers getblocks only with blocks less than MIN_BLOCKS_TO_KEEP minus
        # one hour of blocks below its tip (net_processing.cpp, nPrunedBlocksLikelyToHave):
        # 3840 - 3600 / 45 = 3760 here, 288 - 6 = 282 in Bitcoin. A locator at height h makes the
        # node list blocks from h + 1 on, or nothing when h + 1 is too deep.
        likely_to_have = MIN_BLOCKS_TO_KEEP - 3600 // 45
        self.log.info(f"A pruned node lists blocks up to tip-{likely_to_have - 1} in reply to getblocks")
        tip_height = len(blocks)  # blocks[i] is at height i + 1
        first_listed = tip_height - (likely_to_have - 1)
        inv_peer = self.nodes[0].add_p2p_connection(P2PIgnoreInv())
        for locator_height, listed in ((first_listed - 2, False), (first_listed - 1, True)):
            getblocks = msg_getblocks()
            getblocks.locator.vHave = [int(blocks[locator_height - 1], 16)]
            inv_peer.send_and_ping(getblocks)
            if listed:
                inv_peer.wait_until(lambda: "inv" in inv_peer.last_message)
                with p2p_lock:
                    assert_equal(inv_peer.last_message["inv"].inv[0].hash, int(blocks[first_listed - 1], 16))
            else:
                with p2p_lock:
                    assert "inv" not in inv_peer.last_message
        self.nodes[0].disconnect_p2ps()

        self.log.info("Check local address relay, do a fresh connection.")
        self.nodes[0].disconnect_p2ps()
        node1 = self.nodes[0].add_p2p_connection(P2PIgnoreInv())
        node1.send_message(msg_verack())

        node1.wait_for_addr()
        #must relay address with NODE_NETWORK_LIMITED
        assert_equal(node1.firstAddrnServices, expected_services)

        self.nodes[0].disconnect_p2ps()

        # connect unsynced node 2 with pruned NODE_NETWORK_LIMITED peer
        # because node 2 is in IBD and node 0 is a NODE_NETWORK_LIMITED peer, sync must not be possible
        self.connect_nodes(0, 2)
        try:
            self.sync_blocks([self.nodes[0], self.nodes[2]], timeout=60)  # DigiByte: Longer timeout
        except Exception:
            pass
        # node2 must remain at height 0
        assert_equal(self.nodes[2].getblockheader(self.nodes[2].getbestblockhash())['height'], 0)

        # now connect also to node 1 (non pruned)
        self.connect_nodes(1, 2)

        # sync must be possible
        self.sync_blocks()

        # disconnect all peers
        self.disconnect_all()

        # mine 10 blocks on node 0 (pruned node)
        self.generate(self.nodes[0], 10, sync_fun=self.no_op)

        # connect node1 (non pruned) with node0 (pruned) and check if the can sync
        self.connect_nodes(0, 1)

        # sync must be possible, node 1 is no longer in IBD and should therefore connect to node 0 (NODE_NETWORK_LIMITED)
        self.sync_blocks([self.nodes[0], self.nodes[1]])

        # arg: a real node fetches, over the wire, blocks that lie deeper than BIP159's 288 + 2
        # below the pruned node's tip but inside its 3840 + 2. The first block node 1 asks for is
        # 299 below node 0's tip; a node serving only 288 + 2 drops node 1 at that request.
        self.log.info("A node behind by more than 290 blocks syncs from the pruned node alone")
        self.disconnect_nodes(0, 1)
        self.generate(self.nodes[0], 300, sync_fun=self.no_op)
        self.connect_nodes(0, 1)
        self.sync_blocks([self.nodes[0], self.nodes[1]])

if __name__ == '__main__':
    NodeNetworkLimitedTest().main()
