#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Auxpow merkle branches over the wire: which lengths are valid (regtest).

CAuxPow::check (src/auxpow.cpp) limits the CHAIN merkle branch (vChainMerkleBranch) to 30
entries. The PARENT-block merkle branch (vMerkleBranch) has no length limit, as in the old
client and in Namecoin: the parent block is made by the miner and is not checked against
another chain, so a block whose parent branch is longer than any real block needs is a
valid block of the old client's network, and a node that refused it would leave that chain.

This test builds merge-mined blocks whose auxpow is FULLY VALID at a chosen parent-branch
length -- the parent block is synthetic, so its merkle root is COMPUTED from the branch
(CheckMerkleBranch fold), and the sha256d parent is then solved in pure Python against
the regtest target -- and sends them over P2P:

  ACCEPT -- parent branches of 30, 31 and 5000 entries: node0 accepts each block from the
        test peer and serves the whole branch back over RPC, node1 receives each block by
        relay from node0, and node2, connected only afterwards, syncs them headers-first.
        node0 then reads them back from disk (-reindex) and keeps the same tip and branches.
  REJECT (a changed entry) -- the 31-entry construction with one branch entry changed
        after the parent was solved: the branch no longer leads to the parent's merkle
        root ('Aux POW merkle root incorrect'), the chain does not advance and the peer
        is disconnected.
  REJECT (chain branch of 31 entries) -- the limit that exists
        ('Aux POW chain merkle branch too long'), with the peer disconnected.
  RPC -- submitblock accepts a 31-entry parent branch and refuses one with a changed entry.
  sanity -- the nodes still accept valid blocks afterwards.

SHA256D is used so the parent solves in pure Python (no scrypt extension required).
"""
import struct

from test_framework.test_framework import DigiByteTestFramework
from test_framework.blocktools import create_block
from test_framework.messages import (
    BLOCK_VERSION_ALGO,
    BLOCK_VERSION_AUXPOW,
    BLOCK_VERSION_SHA256D,
    CAuxPow,
    CBlockHeader,
    COutPoint,
    CTransaction,
    CTxIn,
    hash256,
    ser_uint256,
    uint256_from_compact,
    uint256_from_str,
)
from test_framework.p2p import P2PDataStore
from test_framework.util import assert_equal, assert_greater_than

MAX_TRIES = 100_000_000
PARENT_LENGTHS = (30, 31, 5000)
BAD_ROOT_MSG = "Aux POW merkle root incorrect"
CHAIN_LIMIT_MSG = "Aux POW chain merkle branch too long"


def fold_merkle_branch(leaf, branch):
    """CheckMerkleBranch with nIndex=0: at every level our node is the LEFT sibling,
    so the fold is hash256(current || branch_elem). Returns the root as an int."""
    h = ser_uint256(leaf)
    for elem in branch:
        h = hash256(h + ser_uint256(elem))
    return uint256_from_str(h)


def build_branched_auxpow(aux_hash_be_hex, target, parent_depth, chain_depth=0, change_entry=False):
    """A CAuxPow committing to the aux block hash whose PARENT merkle branch has
    parent_depth entries. The branch entries are arbitrary: the synthetic parent's
    hashMerkleRoot is computed FROM them, so the auxpow is structurally valid at ANY
    length and the parent is solved against the real target -- the branch length is the
    only lever. With change_entry, one entry is changed after the parent was solved, so
    the branch no longer leads to the parent's root while the parent's work stays valid.
    chain_depth > 0 instead junk-fills vChainMerkleBranch (used to trip its limit, which
    fires before any commitment parsing)."""
    # Parent coinbase commits to the chain merkle root (= the aux hash for an empty
    # chain branch, byte-reversed) + LE32 tree size (1 << height) + LE32 nonce (0).
    commit = bytes.fromhex(aux_hash_be_hex)
    commitment = commit + struct.pack("<I", 1 << chain_depth) + struct.pack("<I", 0)
    script_sig = bytes([len(commitment)]) + commitment  # direct push (< OP_PUSHDATA1)

    coinbase = CTransaction()
    coinbase.nVersion = 1
    coinbase.vin = [CTxIn(COutPoint(0, 0xFFFFFFFF), script_sig, 0xFFFFFFFF)]
    coinbase.vout = []
    coinbase.nLockTime = 0
    txid = uint256_from_str(hash256(coinbase.serialize_without_witness()))

    parent_branch = [0x0101 + i for i in range(parent_depth)]

    parent = CBlockHeader()
    parent.nVersion = 1  # legacy: must NOT carry the auxpow version
    parent.hashPrevBlock = 0
    parent.hashMerkleRoot = fold_merkle_branch(txid, parent_branch)
    parent.nTime = 0
    parent.nBits = 0x207FFFFF  # cosmetic; the daemon checks against the aux block's bits
    parent.nNonce = 0
    while uint256_from_str(hash256(parent.serialize())) > target:
        parent.nNonce += 1

    aux = CAuxPow()
    aux.coinbaseTx = coinbase
    aux.hashBlock = 0
    aux.vMerkleBranch = list(parent_branch)
    if change_entry:
        aux.vMerkleBranch[parent_depth // 2] ^= 1
    aux.nIndex = 0
    aux.vChainMerkleBranch = [0x0202 + i for i in range(chain_depth)]
    aux.nChainIndex = 0
    aux.parentBlock = parent
    return aux


class AuxpowBranchCapP2PTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True

    def setup_network(self):
        # node2 stays apart until the blocks exist, so it has to sync them headers-first.
        self.setup_nodes()
        self.connect_nodes(0, 1)

    def _aux_block(self, parent_depth, chain_depth=0, change_entry=False):
        node = self.nodes[0]
        tmpl = node.getblocktemplate({"rules": ["segwit"]})
        version = (tmpl["version"] & ~BLOCK_VERSION_ALGO) \
            | BLOCK_VERSION_SHA256D | BLOCK_VERSION_AUXPOW
        block = create_block(tmpl=tmpl, version=version)
        block.rehash()  # the aux hash = the base-header hash (the auxpow blob is not hashed)
        target = uint256_from_compact(block.nBits)
        block.auxpow = build_branched_auxpow(block.hash, target, parent_depth, chain_depth, change_entry)
        return block

    def _reject(self, block, log_msg):
        node = self.nodes[0]
        peer = node.add_p2p_connection(P2PDataStore())
        pre_count = node.getblockcount()
        pre_tip = node.getbestblockhash()
        with node.assert_debug_log(expected_msgs=[log_msg]):
            peer.send_blocks_and_test(
                [block], node, force_send=True, success=False,
                reject_reason="high-hash", expect_disconnect=True)
        assert_equal(node.getblockcount(), pre_count)      # chain did not advance
        assert_equal(node.getbestblockhash(), pre_tip)     # tip unchanged

    def run_test(self):
        node, relay_node, late_node = self.nodes
        first_two = [node, relay_node]
        addr = node.get_deterministic_priv_key().address
        self.generatetoaddress(node, 3, addr, MAX_TRIES, "sha256d", sync_fun=lambda: self.sync_blocks(first_two))

        # ---------------- ACCEPT: parent branches of 30, 31 and 5000 entries, over the wire ----------------
        peer = node.add_p2p_connection(P2PDataStore())
        accepted = []  # (block hash, parent branch length)
        for length in PARENT_LENGTHS:
            self.log.info(f"ACCEPT: valid merge-mined block, parent merkle branch of {length} entries")
            block = self._aux_block(parent_depth=length)
            with relay_node.assert_debug_log([], unexpected_msgs=["high-hash", "Misbehaving"]):
                peer.send_blocks_and_test([block], node, force_send=True, success=True)
                self.sync_blocks(first_two)                # live relay, node to node
            # each node stored the whole branch and serves it back
            for n in first_two:
                assert_equal(len(n.getblock(block.hash)["auxpow"]["merklebranch"]), length)
            accepted.append((block.hash, length))
        node.disconnect_p2ps()
        tip = node.getbestblockhash()
        height = node.getblockcount()
        assert_equal(height, 3 + len(PARENT_LENGTHS))

        self.log.info("A node connected only now syncs the blocks headers-first, with no complaint")
        with late_node.assert_debug_log([], unexpected_msgs=["high-hash", "Misbehaving"]):
            self.connect_nodes(0, 2)
            self.sync_blocks(self.nodes)
        assert_equal(len(late_node.getblock(tip)["auxpow"]["merklebranch"]), PARENT_LENGTHS[-1])
        # the proofs came in headers messages: the longest branch alone is 32 bytes an entry
        headers_bytes = sum(p["bytesrecv_per_msg"].get("headers", 0) for p in late_node.getpeerinfo())
        assert_greater_than(headers_bytes, 32 * PARENT_LENGTHS[-1])

        # ---------------- REJECT: a 31-entry branch that does not lead to the parent's root ----------------
        self.log.info("REJECT: 31 entries with one entry changed -> root mismatch, peer disconnected")
        self._reject(self._aux_block(parent_depth=31, change_entry=True), BAD_ROOT_MSG)

        # ---------------- REJECT: chain branch of 31 entries (the limit that exists) ----------------
        self.log.info("REJECT: vChainMerkleBranch of 31 entries -> its limit fires, peer disconnected")
        self._reject(self._aux_block(parent_depth=1, chain_depth=31), CHAIN_LIMIT_MSG)

        # ---------------- the RPC route: submitblock, accept and reject ----------------
        self.log.info("ACCEPT: submitblock takes a block whose parent merkle branch has 31 entries")
        block = self._aux_block(parent_depth=31)
        assert_equal(node.submitblock(block.serialize().hex()), None)
        self.sync_blocks(self.nodes)
        tip = node.getbestblockhash()
        height += 1
        assert_equal(tip, block.hash)
        assert_equal(node.getblockcount(), height)
        accepted.append((block.hash, 31))

        self.log.info("REJECT: submitblock refuses 31 entries with one entry changed")
        bad = self._aux_block(parent_depth=31, change_entry=True)
        assert_equal(node.submitblock(bad.serialize().hex()), "high-hash")
        assert_equal(node.getbestblockhash(), tip)

        # ---------------- the blocks survive a read back from disk ----------------
        self.log.info("-reindex keeps the chain: the stored proofs pass the same check on read")
        self.restart_node(0, extra_args=["-reindex"])
        self.wait_until(lambda: node.getbestblockhash() == tip, timeout=60)
        assert_equal(node.getblockcount(), height)
        for block_hash, length in accepted:
            assert_equal(len(node.getblock(block_hash)["auxpow"]["merklebranch"]), length)
        self.connect_nodes(0, 1)
        self.connect_nodes(0, 2)

        # ---------------- not wedged: valid blocks still advance everywhere ----------------
        self.log.info("sanity: the nodes still accept valid blocks afterwards")
        self.generatetoaddress(node, 1, addr, MAX_TRIES, "sha256d")  # waits until every node has the block
        assert_equal(node.getblockcount(), height + 1)

        self.log.info("auxpow merkle branch lengths: P2P accept, relay, sync, RPC, reindex and reject test passed")


if __name__ == "__main__":
    AuxpowBranchCapP2PTest().main()
