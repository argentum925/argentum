#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A merge-mined header whose proof has no work is refused outside a low-work headers sync, on every path.

Header acceptance skips the proof checks only for a header that a low-work headers sync released, because that sync
checked the proof and dropped it. A header from anywhere else keeps its proof and must have it checked in full. This
test sends, outside any low-work sync, a merge-mined header whose proof is well formed but whose parent misses the
target, so acceptance is the only place that checks the work:

- in a headers message from an ordinary peer: refused as high-hash, the peer is scored and cut off;
- in a headers message from a peer with the noban permission, whose headers skip the anti-DoS checks: refused as
  high-hash and scored, though not cut off;
- in a compact block from an ordinary peer, the header not yet known: refused as high-hash, the peer scored;
- by the submitheader RPC: refused as high-hash;
- in a new block by the submitblock RPC: refused as high-hash, and its header is not stored.
Controls: the same header with a proof that meets the target is stored, by a headers message and by submitheader.
Then a new peer sends that stored header again, with its proof: a known header skips the anti-DoS checks, and the
node takes the message without a score. A build that aborts on a failed Assume() also proves here that the headers
path does not tell acceptance that a known header came from a low-work sync.

The peers are Python peers, which speak only V1, so there is no V2 twin.
"""
import struct

from test_framework.messages import (
    COutPoint,
    CAuxPow,
    CBlockHeader,
    CTransaction,
    CTxIn,
    HeaderAndShortIDs,
    hash256,
    msg_cmpctblock,
    msg_headers,
    uint256_from_str,
)
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

from p2p_auxpow_invalidpow import AuxpowInvalidPowTest

NBITS = 0x207fffff
TARGET = 0x7fffff << (8 * (0x20 - 3))
OURS = 0x205A                                   # regtest chain ID field, with the BIP9 top bits folded in
VERSION = (OURS << 16) | (1 << 9) | (1 << 8)    # our chain ID, sha256d, merge-mined
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"


def header_hash_le(base):
    raw = (struct.pack("<i", base[0]) + base[1].to_bytes(32, "little") + base[2].to_bytes(32, "little")
           + struct.pack("<III", base[3], base[4], base[5]))
    return hash256(raw)


def build_proof(hash_le, meets_target):
    """A well-formed proof for the header with this hash. Its parent meets the target, or misses it."""
    commitment = hash_le[::-1] + struct.pack("<II", 1, 0)
    coinbase = CTransaction()
    coinbase.nVersion = 1
    coinbase.vin = [CTxIn(COutPoint(0, 0xffffffff), bytes([len(commitment)]) + commitment, 0xffffffff)]
    coinbase.vout = []
    coinbase.nLockTime = 0
    parent = CBlockHeader()
    parent.nVersion = 1
    parent.hashMerkleRoot = uint256_from_str(hash256(coinbase.serialize_without_witness()))
    parent.nBits = NBITS
    while (uint256_from_str(hash256(parent.serialize_base())) <= TARGET) != meets_target:
        parent.nNonce += 1
    aux = CAuxPow()
    aux.coinbaseTx = coinbase
    aux.hashBlock = 0
    aux.vMerkleBranch = []
    aux.nIndex = 0
    aux.vChainMerkleBranch = []
    aux.nChainIndex = 0
    aux.parentBlock = parent
    return aux


def full_header(base, meets_target):
    h = CBlockHeader()
    h.nVersion, h.hashPrevBlock, h.hashMerkleRoot, h.nTime, h.nBits, h.nNonce = base
    h.auxpow = build_proof(header_hash_le(base), meets_target)
    return h


class HeadersAuxpowBadWorkTest(DigiByteTestFramework):
    create_auxpow_block = AuxpowInvalidPowTest.create_auxpow_block
    attach_auxpow = AuxpowInvalidPowTest.attach_auxpow

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [["-dandelion=0"], ["-dandelion=0", "-whitelist=noban@127.0.0.1"]]

    def setup_network(self):
        self.setup_nodes()

    def header_base(self, node, seed):
        genesis = int(node.getblockhash(0), 16)
        start_time = node.getblockheader(node.getblockhash(0))["time"]
        base = (VERSION, genesis, seed * sum(1 << (8 * i) for i in range(32)), start_time + 1, NBITS, 0)
        return base, "%064x" % int.from_bytes(header_hash_le(base), "little")

    def headers_message(self, node, noban):
        base, block_hash = self.header_base(node, 0x33)
        headers_before = node.getblockchaininfo()["headers"]
        peer = node.add_p2p_connection(P2PInterface())
        peer.sync_with_ping()
        assert_equal("noban" in node.getpeerinfo()[0]["permissions"], noban)
        with node.assert_debug_log(["high-hash", "Misbehaving", "invalid header received"]):
            peer.send_message(msg_headers([full_header(base, meets_target=False)]))
            if noban:
                peer.sync_with_ping()
            else:
                peer.wait_for_disconnect()
        assert_raises_rpc_error(-5, "Block not found", node.getblockheader, block_hash)
        assert_equal(node.getblockchaininfo()["headers"], headers_before)

        # Control: the same header with a proof that meets the target is stored.
        if not noban:
            peer = node.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_headers([full_header(base, meets_target=True)]))
        assert_equal(node.getblockheader(block_hash)["height"], 1)

        # The stored header again, with its proof, from a new peer.
        again = node.add_p2p_connection(P2PInterface())
        with node.assert_debug_log([], unexpected_msgs=["Misbehaving"]):
            again.send_and_ping(msg_headers([full_header(base, meets_target=True)]))
        assert again.is_connected
        assert_equal(node.getblockchaininfo()["headers"], headers_before + 1)
        node.disconnect_p2ps()
        self.wait_until(lambda: len(node.getpeerinfo()) == 0, timeout=30)

    def compact_block(self, node):
        block = self.create_auxpow_block(node)
        self.attach_auxpow(block, ok=False)
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=False)
        compact.header.auxpow = block.auxpow
        peer = node.add_p2p_connection(P2PInterface())
        peer.sync_with_ping()
        with node.assert_debug_log(["high-hash", "invalid header via cmpctblock", PUNISHED]):
            peer.send_message(msg_cmpctblock(compact.to_p2p()))
            peer.wait_for_disconnect()
        assert_raises_rpc_error(-5, "Block not found", node.getblockheader, block.hash)
        self.wait_until(lambda: len(node.getpeerinfo()) == 0, timeout=30)

    def submit_header(self, node):
        base, block_hash = self.header_base(node, 0x44)
        assert_raises_rpc_error(-25, "high-hash", node.submitheader,
                                full_header(base, meets_target=False).serialize().hex())
        assert_raises_rpc_error(-5, "Block not found", node.getblockheader, block_hash)
        assert_equal(node.submitheader(full_header(base, meets_target=True).serialize().hex()), None)
        assert_equal(node.getblockheader(block_hash)["height"], 1)

    def submit_block(self, node):
        tip = node.getbestblockhash()
        block = self.create_auxpow_block(node)
        self.attach_auxpow(block, ok=False)
        assert_equal(node.submitblock(block.serialize().hex()), "high-hash")
        # Refused at its header: the header is not stored either.
        assert_raises_rpc_error(-5, "Block not found", node.getblockheader, block.hash)
        assert_equal(node.getbestblockhash(), tip)

    def run_test(self):
        self.log.info("A headers message from an ordinary peer, with a proof that has no work")
        self.headers_message(self.nodes[0], noban=False)
        self.log.info("A headers message from a peer with the noban permission, the same")
        self.headers_message(self.nodes[1], noban=True)
        self.log.info("A compact block whose header is new, with a proof that has no work")
        self.compact_block(self.nodes[0])
        self.log.info("The submitheader RPC, the same")
        self.submit_header(self.nodes[0])
        self.log.info("The submitblock RPC, a new block with the same: its header is not stored")
        self.submit_block(self.nodes[0])


if __name__ == '__main__':
    HeadersAuxpowBadWorkTest().main()
