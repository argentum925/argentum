#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Auxpow merkle-branch depth caps -- P2P boundary accept + adversarial reject (regtest).

CAuxPow::check (src/auxpow.cpp) bounds both peer-supplied merkle branches at depth 30. The
parent-block coinbase branch (vMerkleBranch) is hashed (CheckMerkleBranch) before any proof
of work is verified, so its length is CPU a peer can spend with no work done first; the
64 MiB message envelope (MAX_SIZE) would otherwise admit a multi-million-entry branch in a
single forged header. This test builds merge-mined blocks whose auxpow is FULLY VALID at a
chosen parent-branch depth -- the parent block is synthetic, so its merkle root is COMPUTED
from the branch (CheckMerkleBranch fold), and the sha256d parent is then solved in pure
Python against the regtest target -- and drives the cap's boundary over the wire:

  ACCEPT (depth 30, at the cap) -- a valid merge-mined block whose parent branch is exactly
        30 deep is ACCEPTED over P2P and advances the chain: the cap admits its boundary
        (depth 30 = a parent of 2^30 transactions; it rejects nothing legitimate).
  REJECT (depth 31, over the cap) -- the identical construction with ONE more branch entry
        (the only difference) is rejected up front ('high-hash'; debug log 'Aux POW parent
        block merkle branch too long'), the chain does not advance, and the peer is
        disconnected (misbehavior).
  REJECT (chain branch depth 31) -- the sibling vChainMerkleBranch cap, over the wire
        ('Aux POW chain merkle branch too long').
  sanity -- the node still accepts valid blocks afterwards (not wedged).

Real-data companion: mainnet IBD exercises these caps on every historical merge-mined
block (~45% of mainnet blocks from 1.83M to tip carry auxpow). SHA256D is used so the
parent solves in pure Python (no scrypt extension required).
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
from test_framework.util import assert_equal

MAX_TRIES = 100_000_000
CAP_PARENT_MSG = "Aux POW parent block merkle branch too long"
CAP_CHAIN_MSG = "Aux POW chain merkle branch too long"


def fold_merkle_branch(leaf, branch):
    """CheckMerkleBranch with nIndex=0: at every level our node is the LEFT sibling,
    so the fold is hash256(current || branch_elem). Returns the root as an int."""
    h = ser_uint256(leaf)
    for elem in branch:
        h = hash256(h + ser_uint256(elem))
    return uint256_from_str(h)


def build_branched_auxpow(aux_hash_be_hex, target, parent_depth, chain_depth=0):
    """A CAuxPow committing to the aux block hash whose PARENT merkle branch is
    parent_depth entries deep. The branch entries are arbitrary: the synthetic parent's
    hashMerkleRoot is computed FROM them, so the auxpow is structurally valid at ANY
    depth and the parent is solved against the real target -- the branch depth is the
    only lever. chain_depth > 0 instead junk-fills vChainMerkleBranch (used to trip the
    sibling cap, which fires before any commitment parsing)."""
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
    aux.vMerkleBranch = parent_branch
    aux.nIndex = 0
    aux.vChainMerkleBranch = [0x0202 + i for i in range(chain_depth)]
    aux.nChainIndex = 0
    aux.parentBlock = parent
    return aux


class AuxpowBranchCapP2PTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def _aux_block(self, parent_depth, chain_depth=0):
        node = self.nodes[0]
        tmpl = node.getblocktemplate({"rules": ["segwit"]})
        version = (tmpl["version"] & ~BLOCK_VERSION_ALGO) \
            | BLOCK_VERSION_SHA256D | BLOCK_VERSION_AUXPOW
        block = create_block(tmpl=tmpl, version=version)
        block.rehash()  # the aux hash = the base-header hash (the auxpow blob is not hashed)
        target = uint256_from_compact(block.nBits)
        block.auxpow = build_branched_auxpow(block.hash, target, parent_depth, chain_depth)
        return block

    def _reject(self, block, cap_msg):
        node = self.nodes[0]
        peer = node.add_p2p_connection(P2PDataStore())
        pre_count = node.getblockcount()
        pre_tip = node.getbestblockhash()
        with node.assert_debug_log(expected_msgs=[cap_msg]):
            peer.send_blocks_and_test(
                [block], node, force_send=True, success=False,
                reject_reason="high-hash", expect_disconnect=True)
        assert_equal(node.getblockcount(), pre_count)      # chain did not advance
        assert_equal(node.getbestblockhash(), pre_tip)     # tip unchanged

    def run_test(self):
        node = self.nodes[0]
        addr = node.get_deterministic_priv_key().address
        self.generatetoaddress(node, 3, addr, MAX_TRIES, "sha256d")

        # ---------------- ACCEPT: parent branch depth 30 (at the cap) over the wire ----------------
        self.log.info("ACCEPT: valid merge-mined block, parent merkle branch depth 30 (at the cap)")
        peer = node.add_p2p_connection(P2PDataStore())
        block30 = self._aux_block(parent_depth=30)
        with node.assert_debug_log(expected_msgs=[], unexpected_msgs=[CAP_PARENT_MSG]):
            peer.send_blocks_and_test([block30], node, force_send=True, success=True)
        assert_equal(node.getbestblockhash(), block30.hash)
        node.disconnect_p2ps()

        # ---------------- REJECT: parent branch depth 31 (one entry over the cap) ----------------
        self.log.info("REJECT: the same construction at depth 31 -> cap fires, peer disconnected")
        self._reject(self._aux_block(parent_depth=31), CAP_PARENT_MSG)

        # ---------------- REJECT: chain branch depth 31 (the sibling cap) ----------------
        self.log.info("REJECT: vChainMerkleBranch depth 31 -> sibling cap fires, peer disconnected")
        self._reject(self._aux_block(parent_depth=1, chain_depth=31), CAP_CHAIN_MSG)

        # ---------------- not wedged: valid blocks still advance after the rejections ----------------
        self.log.info("sanity: node still accepts valid blocks after the rejections")
        pre = node.getblockcount()
        self.generatetoaddress(node, 1, addr, MAX_TRIES, "sha256d")
        assert_equal(node.getblockcount(), pre + 1)

        self.log.info("auxpow branch-cap P2P boundary accept + reject test passed")


if __name__ == "__main__":
    AuxpowBranchCapP2PTest().main()
