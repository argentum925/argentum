#!/usr/bin/env python3
# Copyright (c) 2018-2024 Daniel Kraft
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Regtest merge-mining (auxpow) round-trip.

arg: Exercises the merge-mining RPC plumbing end-to-end against the
auxpow verification through ProcessNewBlock:

  createauxblock -> build & solve a SHA256D parent in Python -> submitauxblock
  getauxblock (wallet) no-arg work item -> solve -> getauxblock submit

The parent's PoW is plain double-SHA256 (SHA256D), so it is computed directly
with hash256 -- this avoids the functional framework's algo decoding, which still
carries DigiByte's encoding rather than Argentum's. Merge-mining is restricted to
SHA256D / SCRYPT, so we use SHA256D throughout.
"""

import struct

from test_framework.test_framework import DigiByteTestFramework
from test_framework.messages import (
    CBlockHeader,
    COutPoint,
    CTransaction,
    CTxIn,
    hash256,
    ser_uint256,
    uint256_from_str,
)
from test_framework.util import (
    assert_equal,
    assert_raises_rpc_error,
)


def build_auxpow(aux_hash_hex, target_hex, *, commit_hash_hex=None):
    """Build a serialized CAuxPow (hex) committing to aux_hash_hex, with a SHA256D
    parent solved against target_hex. commit_hash_hex overrides what the parent
    coinbase commits to (to forge an invalid auxpow for negative tests)."""
    commit = bytes.fromhex(commit_hash_hex if commit_hash_hex else aux_hash_hex)
    # createAuxPow format (no merged-mining header): the chain merkle root (= the
    # aux hash, empty chain branch) byte-reversed, then LE32 tree size (1) and
    # LE32 nonce (0). RPC "hash" is already big-endian, matching the reversed root.
    commitment = commit + struct.pack("<I", 1) + struct.pack("<I", 0)
    script_sig = bytes([len(commitment)]) + commitment  # direct push (< OP_PUSHDATA1)

    coinbase = CTransaction()
    coinbase.nVersion = 1
    coinbase.vin = [CTxIn(COutPoint(0, 0xffffffff), script_sig, 0xffffffff)]
    coinbase.vout = []
    coinbase.nLockTime = 0
    txid = uint256_from_str(hash256(coinbase.serialize_without_witness()))

    parent = CBlockHeader()
    parent.nVersion = 1            # legacy: must NOT carry the auxpow version
    parent.hashPrevBlock = 0
    parent.hashMerkleRoot = txid   # single-tx parent -> merkle root == coinbase txid
    parent.nTime = 0
    parent.nBits = 0x207fffff      # cosmetic; the daemon checks against the aux bits
    parent.nNonce = 0

    target = uint256_from_str(bytes.fromhex(target_hex))
    while uint256_from_str(hash256(parent.serialize())) > target:
        parent.nNonce += 1

    blob = b""
    blob += coinbase.serialize_without_witness()
    blob += ser_uint256(0)            # hashBlock (unused)
    blob += b"\x00"                   # vMerkleBranch (empty)
    blob += struct.pack("<i", 0)      # nIndex
    blob += b"\x00"                   # vChainMerkleBranch (empty)
    blob += struct.pack("<i", 0)      # nChainIndex
    blob += parent.serialize()        # parentBlock (80-byte header)
    return blob.hex()


class AuxpowMiningTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # The inherited framework imports a deterministic coinbase WIF whose key
        # prefix is DigiByte's, which Argentum's chainparams reject. We only need
        # a wallet to hold a payout address, so just create one (a descriptor
        # wallet generates its own valid keys).
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def run_test(self):
        node = self.nodes[0]
        addr = node.getnewaddress()

        # Build a normal tip with native SHA256D mining.
        self.generatetoaddress(node, 5, addr, 1000000, "sha256d")
        assert_equal(node.getblockcount(), 5)

        self.log.info("createauxblock returns a well-formed, cached work item")
        aux = node.createauxblock(addr)
        assert_equal(aux["height"], 6)
        assert_equal(aux["previousblockhash"], node.getbestblockhash())
        for key in ("hash", "chainid", "bits", "target", "coinbasevalue"):
            assert key in aux, f"createauxblock missing '{key}'"
        # Same tip + same address + same algo -> same cached template.
        assert_equal(node.createauxblock(addr)["hash"], aux["hash"])

        self.log.info("submitauxblock with a solved parent is accepted")
        assert_equal(node.submitauxblock(aux["hash"], build_auxpow(aux["hash"], aux["target"])), True)
        assert_equal(node.getblockcount(), 6)
        assert_equal(node.getbestblockhash(), aux["hash"])
        # The accepted block carries the auxpow version flag (bit 8).
        assert (node.getblock(aux["hash"])["version"] & (1 << 8)) != 0

        self.log.info("submitauxblock negatives")
        # Unknown saved-block hash.
        assert_raises_rpc_error(-8, "block hash unknown",
                                node.submitauxblock, "00" * 32,
                                build_auxpow(aux["hash"], aux["target"]))
        # Disallowed algo on createauxblock.
        assert_raises_rpc_error(-8, None, node.createauxblock, addr, "groestl")
        # Valid format but the parent coinbase commits to the wrong block hash.
        aux2 = node.createauxblock(addr)
        forged = build_auxpow(aux2["hash"], aux2["target"], commit_hash_hex="11" * 32)
        assert_equal(node.submitauxblock(aux2["hash"], forged), False)
        assert_equal(node.getblockcount(), 6)  # tip unchanged

        self.log.info("wallet getauxblock round-trip")
        work = node.getauxblock()
        for key in ("hash", "chainid", "bits", "target"):
            assert key in work, f"getauxblock missing '{key}'"
        assert_equal(node.getauxblock(work["hash"], build_auxpow(work["hash"], work["target"])), True)
        assert_equal(node.getbestblockhash(), work["hash"])
        assert_equal(node.getblockcount(), 7)


if __name__ == "__main__":
    AuxpowMiningTest().main()
