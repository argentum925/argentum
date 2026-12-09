#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A merge-mining proof that carries our chain ID is refused however the block arrives after its header.

arg: a block's hash does not cover its merge-mining proof. So a block can arrive with another proof than the one its
header came with, and the node checks the chain ID rule again for the proof the block arrives with. From
nStrictChainIdHeight a proof whose parent header carries our chain ID (regtest 0x205A) is refused there
(bad-parent-chain-id), and the block is not marked invalid: the same hash with a good proof is still the real block.
feature_argentum_strict_chainid.py covers the full block message. This test covers the other ways in.

Node 0 has the rule at STRICT_HEIGHT. A Python peer sends it a header with a good proof, then the block with a proof
whose parent header carries our chain ID:

- One below the height, as a compact block: taken, and the peer stays (the rule does not apply yet).
- At the height, as a compact block: refused, the peer punished and cut off, the block left headers-only. The same
  hash then comes with the good proof as a compact block and is taken.
- One above, as a compact block whose missing transaction comes by blocktxn after a getblocktxn: the same.
- One above that, by submitblock: refused with the reason, left headers-only, then taken with the good proof.

Node 1 has the rule too and syncs from node 0 at the end, headers first. It reaches node 0's tip with no refusal, and
it stores the good proofs: what node 0 kept and served is the real block, not the swapped proof.
The Python peer runs over V1 even with --v2transport; the node-to-node sync uses the transport the run asks for.
"""
from io import BytesIO

from test_framework.blocktools import add_witness_commitment, create_block, create_coinbase
from test_framework.messages import (
    BlockTransactions,
    CAuxPow,
    CBlockHeader,
    HeaderAndShortIDs,
    msg_blocktxn,
    msg_cmpctblock,
    msg_headers,
    uint256_from_compact,
)
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AUXPOW_BLOCK_VERSION

STRICT_HEIGHT = 120  # above the MiniWallet's mature coins
OURS = 0x205A        # regtest nAuxpowChainId 0x005A with the versionbits top bits folded in
GOOD_PARENT = 1      # a version-1 parent header, as a real parent chain's old blocks carry
BAD_PARENT = OURS << 16
PROOF_ID = "bad-parent-chain-id"
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"


class StrictChainIdProofSwapTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [[f"-strictchainidheight={STRICT_HEIGHT}"] for _ in range(2)]

    def setup_network(self):
        self.setup_nodes()  # node 1 connects at the end, to sync from nothing

    def proof(self, block, parent_version):
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        proof = CAuxPow()
        proof.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, parent_version=parent_version))))
        return proof

    def block_at_tip(self, node, txlist=None):
        """A merge-mined sha256d block at the node's tip, with its good and its bad proof. Both proofs commit to the
        same hash and meet the target; only the bad one's parent header carries our chain ID."""
        tip = node.getbestblockhash()
        best = node.getblock(tip)
        block = create_block(int(tip, 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1,
                             version=AUXPOW_BLOCK_VERSION, txlist=txlist)
        if txlist:
            add_witness_commitment(block)
            block.hashMerkleRoot = block.calc_merkle_root()
        block.rehash()
        good, bad = self.proof(block, GOOD_PARENT), self.proof(block, BAD_PARENT)
        block.auxpow = good
        return block, good, bad

    def announce(self, node, block, proof):
        """A new peer sends the header with this proof. The node asks that peer for the block."""
        peer = node.add_p2p_connection(P2PInterface())
        peer.sync_with_ping()
        header = CBlockHeader(block)
        header.auxpow = proof
        peer.send_message(msg_headers([header]))
        peer.wait_for_getdata([block.sha256], timeout=30)
        return peer

    @staticmethod
    def compact(block, proof, use_witness=False):
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=use_witness)
        compact.header.auxpow = proof
        return msg_cmpctblock(compact.to_p2p())

    def check_headers_only(self, node, block_hash):
        status = {t["hash"]: t["status"] for t in node.getchaintips()}
        assert_equal(status.get(block_hash), "headers-only")

    def compact_below_height(self, node):
        self.log.info("One below the height, a compact block with a proof carrying our chain ID: taken, the peer stays")
        assert_equal(node.getblockcount(), STRICT_HEIGHT - 2)
        block, good, bad = self.block_at_tip(node)
        peer = self.announce(node, block, good)
        with node.assert_debug_log(["received: cmpctblock"], unexpected_msgs=[PROOF_ID, PUNISHED]):
            peer.send_message(self.compact(block, bad))
            peer.sync_with_ping()
        assert peer.is_connected
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()
        block.auxpow = bad
        return block

    def compact_arm(self, node):
        self.log.info("At the height, header with a good proof, compact block with ours in its proof: refused, the peer cut off")
        assert_equal(node.getblockcount(), STRICT_HEIGHT - 1)
        tip = node.getbestblockhash()
        block, good, bad = self.block_at_tip(node)
        peer = self.announce(node, block, good)
        with node.assert_debug_log(["received: cmpctblock", PROOF_ID, PUNISHED]):
            peer.send_message(self.compact(block, bad))
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), tip)
        self.check_headers_only(node, block.hash)

        self.log.info("The same hash with the good proof, as a compact block from another peer, is the real block")
        peer = self.announce(node, block, good)
        with node.assert_debug_log(["received: cmpctblock"], unexpected_msgs=[PROOF_ID, PUNISHED]):
            peer.send_message(self.compact(block, good))
            peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()
        return block

    def blocktxn_arm(self, node):
        self.log.info("Above the height, a compact block with ours in its proof, its missing transaction by blocktxn: refused, the peer cut off")
        assert_equal(node.getblockcount(), STRICT_HEIGHT)
        tip = node.getbestblockhash()
        tx = self.wallet.create_self_transfer()["tx"]  # not in the node's mempool, so the node has to ask for it
        block, good, bad = self.block_at_tip(node, txlist=[tx])
        answer = msg_blocktxn()
        answer.block_transactions = BlockTransactions(block.sha256, [tx])

        peer = self.announce(node, block, good)
        peer.send_message(self.compact(block, bad, use_witness=True))
        peer.wait_until(lambda: "getblocktxn" in peer.last_message, timeout=30)
        with node.assert_debug_log(["received: blocktxn", PROOF_ID, PUNISHED]):
            peer.send_message(answer)
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), tip)
        self.check_headers_only(node, block.hash)

        self.log.info("The same route with the good proof is the real block")
        peer = self.announce(node, block, good)
        peer.send_message(self.compact(block, good, use_witness=True))
        peer.wait_until(lambda: "getblocktxn" in peer.last_message, timeout=30)
        with node.assert_debug_log(["received: blocktxn"], unexpected_msgs=[PROOF_ID, PUNISHED]):
            peer.send_message(answer)
            peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        assert_equal(len(node.getblock(block.hash)["tx"]), 2)
        node.disconnect_p2ps()
        return block

    def submitblock_arm(self, node):
        self.log.info("Header known with a good proof, submitblock with ours in the proof: refused; with the good proof: taken")
        assert_equal(node.getblockcount(), STRICT_HEIGHT + 1)
        tip = node.getbestblockhash()
        block, good, bad = self.block_at_tip(node)
        self.announce(node, block, good)
        node.disconnect_p2ps()
        block.auxpow = bad
        assert_equal(node.submitblock(block.serialize().hex()), PROOF_ID)
        assert_equal(node.getbestblockhash(), tip)
        self.check_headers_only(node, block.hash)
        block.auxpow = good
        assert_equal(node.submitblock(block.serialize().hex()), None)
        assert_equal(node.getbestblockhash(), block.hash)
        return block

    def run_test(self):
        node, fresh = self.nodes
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, STRICT_HEIGHT - 2, sync_fun=self.no_op)

        kept = [self.compact_below_height(node), self.compact_arm(node), self.blocktxn_arm(node),
                self.submitblock_arm(node)]
        tip = node.getbestblockhash()
        assert_equal(node.getblockcount(), STRICT_HEIGHT + 2)
        for block in kept:
            assert_equal(node.getblock(block.hash, 0), block.serialize().hex())

        self.log.info("A second node syncs from it, headers first, with no refusal, and stores the same proofs")
        with fresh.assert_debug_log([], unexpected_msgs=[PROOF_ID, "Misbehaving"]):
            self.connect_nodes(1, 0)
            self.sync_blocks([node, fresh])
        assert_equal(fresh.getbestblockhash(), tip)
        for block in kept:
            assert_equal(fresh.getblock(block.hash, 0), block.serialize().hex())


if __name__ == '__main__':
    StrictChainIdProofSwapTest().main()
