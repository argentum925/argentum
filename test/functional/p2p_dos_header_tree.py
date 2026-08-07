#!/usr/bin/env python3
# Copyright (c) 2019-2022 The DigiByte Core developers
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a peer cannot grow our block tree with headers it is not entitled to.

Two rejections are pinned, both over the wire, both on the header path only:

  1. a header whose proof of work does not meet its own target ("high-hash"), and
  2. a header that forks the chain BELOW the last checkpoint we have actually reached
     ("bad-fork-prior-to-checkpoint", src/validation.cpp ContextualCheckBlockHeader).

In each case the oracle is the same and it is the point of the test: the rejected header must
leave NO entry in the block tree -- `getchaintips` still reports the single active tip -- and the
sending peer must be disconnected (BLOCK_INVALID_HEADER / BLOCK_CHECKPOINT both score 100 in
MaybePunishNodeForBlock). A test that only watched for a log line would pass on a node that logged
the rejection and stored the header anyway, which is exactly the bloat this rule exists to stop.

The complementary arms matter as much: the same fork headers must be ACCEPTED as a headers-only
tip when checkpoints are switched off, and when the configured checkpoint has not been reached by
any chain in that node's index. Without them, a node that rejected every fork header
unconditionally would pass the first half.

Inherited premise, corrected: this test used to replay data/blockheader_testnet3.hex, which begins
with the BITCOIN testnet3 genesis 43497fd7f826957108f4a30fd9cec3aeba79972084e90ead01ea3309000000000
and therefore cannot connect to argentum's regtest genesis at all. Every header was dropped as
unconnecting, no tip was ever created, and the test returned early -- the checkpoint arms below it
were unreachable. The headers are now built on argentum's own regtest chain, so the rules under
test are actually reached. Regtest ships only the genesis checkpoint, which no block can precede,
so the checkpoint rule needs the regtest-only -checkpoint=<height>:<hash> knob (src/chainparams.cpp)
to be reachable at all; the hash cannot be known before the chain exists, hence the restart.
"""

from test_framework.blocktools import (
    create_block,
    create_coinbase,
)
from test_framework.messages import (
    CBlockHeader,
    from_hex,
    uint256_from_compact,
)
from test_framework.p2p import (
    P2PInterface,
    msg_headers,
)
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

CHAIN_HEIGHT = 20
CHECKPOINT_HEIGHT = 15
FORK_PARENT_HEIGHT = 5          # < CHECKPOINT_HEIGHT, so its children are "prior to checkpoint"
FORK_TIP_HEIGHT = FORK_PARENT_HEIGHT + 2

# -debug=validation makes AcceptBlockHeader log the reject reason, which is how the two rejections
# are told apart. -dandelion=0 keeps relay out of the picture; minimumchainwork=0 keeps the
# headers-presync anti-DoS gate out of it, so the rejections observed here are the ones named above.
BASE_ARGS = ["-minimumchainwork=0x0", "-dandelion=0", "-debug=validation"]


class RejectLowDifficultyHeadersTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.chain = 'regtest'  # DigiByte: Use regtest for consistency
        self.num_nodes = 2
        self.extra_args = [BASE_ARGS] * self.num_nodes

    def setup_network(self):
        # No connections between the nodes: node1 must never learn node0's chain, because the last
        # arm needs a node that has the checkpoint CONFIGURED but has not reached it.
        self.setup_nodes()

    def block_on(self, parent_hash, *, valid_pow=True):
        """A block whose parent is `parent_hash` (a block node0 already knows)."""
        hdr = self.nodes[0].getblockheader(parent_hash)
        block = create_block(int(parent_hash, 16),
                             create_coinbase(hdr["height"] + 1),
                             hdr["mediantime"] + 1)
        if valid_pow:
            block.solve()
        else:
            # The exact inverse of solve(): keep grinding until the PoW hash is ABOVE the target,
            # so "insufficient work" is a property of the header rather than an assumption. Regtest's
            # target is close to 2^255, so roughly every second nonce qualifies.
            block.rehash()
            while block.powHash <= uint256_from_compact(block.nBits):
                block.nNonce += 1
                block.rehash()
        return block

    @staticmethod
    def tip_hashes(node):
        return sorted(t["hash"] for t in node.getchaintips())

    def run_test(self):
        node = self.nodes[0]

        self.log.info(f"Mine a {CHAIN_HEIGHT}-block regtest chain on node0")
        self.generate(node, CHAIN_HEIGHT, sync_fun=self.no_op)
        tip = node.getbestblockhash()
        checkpoint_hash = node.getblockhash(CHECKPOINT_HEIGHT)
        fork_parent = node.getblockhash(FORK_PARENT_HEIGHT)
        assert_equal(self.tip_hashes(node), [tip])

        self.log.info("A header without enough proof of work is rejected and NOT stored")
        peer_low_pow = node.add_p2p_connection(P2PInterface())
        low_pow = self.block_on(tip, valid_pow=False)
        with node.assert_debug_log(['high-hash']):
            peer_low_pow.send_message(msg_headers([CBlockHeader(low_pow)]))
            peer_low_pow.wait_for_disconnect()
        # The tree did not grow: still exactly one tip, the active one.
        assert_equal(self.tip_hashes(node), [tip])
        assert_equal(node.getblockcount(), CHAIN_HEIGHT)

        # Two valid-PoW headers forking off the chain at FORK_PARENT_HEIGHT. Nothing is wrong with
        # them except where they fork, so only the checkpoint rule can reject them.
        first = self.block_on(fork_parent)
        second = create_block(int(first.hash, 16),
                              create_coinbase(FORK_TIP_HEIGHT),
                              first.nTime + 1)
        second.solve()
        fork_headers = [CBlockHeader(first), CBlockHeader(second)]
        fork_tip = second.hash

        self.log.info(f"Restart node0 with a checkpoint at height {CHECKPOINT_HEIGHT}")
        self.restart_node(0, extra_args=BASE_ARGS + [f"-checkpoint={CHECKPOINT_HEIGHT}:{checkpoint_hash}"])
        assert_equal(node.getbestblockhash(), tip)

        self.log.info("Feed the fork headers: rejected below the reached checkpoint, and NOT stored")
        peer_checkpoint = node.add_p2p_connection(P2PInterface())
        with node.assert_debug_log(['bad-fork-prior-to-checkpoint']):
            peer_checkpoint.send_message(msg_headers(fork_headers))
            peer_checkpoint.wait_for_disconnect()
        assert_equal(self.tip_hashes(node), [tip])

        self.log.info("Feed the same fork headers with checkpoints disabled: accepted")
        self.restart_node(0, extra_args=BASE_ARGS + [
            "-nocheckpoints",
            f"-checkpoint={CHECKPOINT_HEIGHT}:{checkpoint_hash}",
        ])
        peer_no_checkpoint = node.add_p2p_connection(P2PInterface())
        peer_no_checkpoint.send_and_ping(msg_headers(fork_headers))
        assert {
            "height": FORK_TIP_HEIGHT,
            "hash": fork_tip,
            "branchlen": 2,
            "status": "headers-only",
        } in node.getchaintips()

        self.log.info("Feed them to a node whose checkpoint is configured but not reached: accepted")
        # node1 needs the fork's ancestry, so hand it headers 1..FORK_PARENT_HEIGHT taken from
        # node0. The round-trip through the node's own serialization is asserted, because a silent
        # mismatch there would make the rest of this arm meaningless.
        prefix = []
        for height in range(1, FORK_PARENT_HEIGHT + 1):
            block_hash = node.getblockhash(height)
            header = from_hex(CBlockHeader(), node.getblockheader(block_hash, False))
            header.rehash()
            assert_equal(header.hash, block_hash)
            prefix.append(header)

        self.restart_node(1, extra_args=BASE_ARGS + [f"-checkpoint={CHECKPOINT_HEIGHT}:{checkpoint_hash}"])
        assert_equal(self.nodes[1].getblockcount(), 0)
        peer_before_checkpoint = self.nodes[1].add_p2p_connection(P2PInterface())
        peer_before_checkpoint.send_and_ping(msg_headers(prefix + fork_headers))
        # The checkpoint at CHECKPOINT_HEIGHT is not in node1's index, so GetLastCheckpoint falls
        # back to genesis and nothing can be "prior to" it.
        assert {
            "height": FORK_TIP_HEIGHT,
            "hash": fork_tip,
            "branchlen": FORK_TIP_HEIGHT,
            "status": "headers-only",
        } in self.nodes[1].getchaintips()


if __name__ == '__main__':
    RejectLowDifficultyHeadersTest().main()
