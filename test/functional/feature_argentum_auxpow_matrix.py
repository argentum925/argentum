#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Merge mining end to end: both RPCs, both merge-mining algorithms, accepted and refused, on two nodes.

arg: argentum merge-mines on sha256d and scrypt only; every other algorithm is mined natively. The merge-mining
RPCs came from Namecoin, which has one algorithm, so each caller and each algorithm is run here on its own, on a
live regtest pair (node 0 and node 1, connected). Parents are solved in Python for both algorithms, so every proof
is good or bad for one known reason.

- For sha256d and for scrypt (both nodes started with -algo=<algo>), in both directions: createauxblock +
  submitauxblock on node 0, and getauxblock on node 1. Refused, with neither tip moved and the same work handed out
  again: a proof that commits to another block (its parent meets the target), a parent that misses the target, and
  a parent that meets the target only under the OTHER merge-mining algorithm. Then a good proof is accepted, the
  block carries the algorithm and its proof, and the other node takes it over the network.
- In each of those four rounds, the proof's size. Neither RPC has a size rule of its own for the proof (a peer's
  headers message has one, see p2p_auxpow_proof_size.py): the block size check refuses the block. An otherwise good
  proof of 10,000,001 bytes is refused for that reason, with neither tip moved and the same work handed out again;
  the same work is then accepted with a small proof. Control: the next work is accepted with a good proof of
  9,999,000 bytes, and the other node takes it.
- Every other algorithm is refused by both RPCs: named in createauxblock (lyra2re2, groestl, argon2d, yescrypt and
  the reserved verushash and equihash), and set by -algo for createauxblock without a name and for getauxblock.
- Over the network, from a Python peer to node 1, refused with the peer punished: a merge-mined block whose
  algorithm field names lyra2re2, groestl, argon2d or yescrypt; and, for sha256d and for scrypt, the three bad
  proofs above. Control, for both algorithms: the same block with a good proof is accepted and the peer kept.
"""
import hashlib
from io import BytesIO

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import (
    BLOCK_VERSION_ARGON2D,
    BLOCK_VERSION_AUXPOW,
    BLOCK_VERSION_GROESTL,
    BLOCK_VERSION_LYRA2RE2,
    BLOCK_VERSION_SCRYPT,
    BLOCK_VERSION_SHA256D,
    BLOCK_VERSION_YESCRYPT,
    CAuxPow,
    msg_block,
    uint256_from_compact,
    uint256_from_str,
)
from test_framework.p2p import P2PDataStore
from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal, assert_raises_rpc_error

from mining_auxpow import build_auxpow, parent_pow_hash

MERGE_MINED = {"sha256d": BLOCK_VERSION_SHA256D, "scrypt": BLOCK_VERSION_SCRYPT}
NATIVE_ONLY = {"lyra2re2": BLOCK_VERSION_LYRA2RE2, "groestl": BLOCK_VERSION_GROESTL,
               "argon2d": BLOCK_VERSION_ARGON2D, "yescrypt": BLOCK_VERSION_YESCRYPT}
# What runs. A mutation run narrows these to reach one arm that an earlier arm would otherwise hide.
RPC_ALGOS = ("sha256d", "scrypt")
RPC_CALLERS = ("createauxblock", "getauxblock")
WIRE_ALGOS = ("sha256d", "scrypt")
REFUSED_ALGO = "auxpow is only allowed on the sha256d and scrypt algorithms"
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"
# The reasons CheckAuxPowProofOfWork logs (src/validation.cpp): these wire arms are pinned to the check they are about.
NOT_ALLOWED = "AUX POW is not allowed on this algo"
NOT_VALID = "AUX POW is not valid"
# The reason CheckBlock gives (src/validation.cpp) for a block whose serialized size, proof included, is over
# MAX_BLOCK_WEIGHT / WITNESS_SCALE_FACTOR bytes.
TOO_LARGE = "bad-blk-length"
MAX_PROOF_SIZE = 40_000_000 // 4   # MAX_BLOCK_WEIGHT / WITNESS_SCALE_FACTOR, the limit of a peer's headers message
LARGE_PROOF_SIZE = MAX_PROOF_SIZE - 1000   # leaves room for the rest of a block that holds only its coinbase
PROBE = 1 << 16                    # a padding long enough for the script's length to take its longest form
# Regtest nVersion of a hand-built merge-mined block: BIP9 top bits, the auxpow chain ID 0x5A in bits 16-23, the
# bit-8 auxpow flag; the algorithm field (bits 9-11) is added per block (as p2p_auxpow_invalidpow.py).
VERSION_BASE = 0x20000000 | (0x5A << 16) | BLOCK_VERSION_AUXPOW


def other_algo(algo):
    return "scrypt" if algo == "sha256d" else "sha256d"


def bad_proofs(block_hash, target_hex, algo):
    """The three proofs a node must refuse for this work, each bad for one reason: (why, proof hex)."""
    target = uint256_from_str(bytes.fromhex(target_hex))
    other = other_algo(algo)

    def only_other(header):
        return parent_pow_hash(header, other) <= target and parent_pow_hash(header, algo) > target

    return [
        ("commits to another block", build_auxpow(block_hash, target_hex, algo=algo, commit_hash_hex="11" * 32)),
        ("parent misses the target", build_auxpow(block_hash, target_hex, algo=algo, fail_pow=True)),
        (f"parent meets the target under {other} only", build_auxpow(block_hash, target_hex, pow_ok=only_other)),
    ]


def sized_proof(work, algo, size):
    """A good proof for this work of exactly size bytes: the extra bytes are in the parent coinbase's script."""
    rest = len(build_auxpow(work["hash"], work["target"], parent_nonce=0, padding=PROBE)) // 2 - PROBE
    proof = build_auxpow(work["hash"], work["target"], algo=algo, padding=size - rest)
    assert_equal(len(proof) // 2, size)
    return proof


class AuxpowMatrixTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()
        if not hasattr(hashlib, "scrypt"):
            raise SkipTest("this Python's OpenSSL has no scrypt (hashlib.scrypt)")

    def restart_both(self, algo):
        for i in range(self.num_nodes):
            self.restart_node(i, extra_args=[f"-algo={algo}"])
            assert_equal(self.nodes[i].getmininginfo()["pow_algo"], algo)
        self.connect_nodes(0, 1)

    def tips(self):
        return [n.getbestblockhash() for n in self.nodes]

    def check_rpc_round(self, algo, name, producer, other, get_work, submit):
        self.log.info(f"{algo} by {name} on node {producer}: bad proofs refused, then node {other} takes a good block")
        work = get_work()
        before = self.tips()
        for why, proof in bad_proofs(work["hash"], work["target"], algo):
            assert_equal(submit(work["hash"], proof), False)
            assert_equal(self.tips(), before)
            assert_equal(get_work()["hash"], work["hash"])  # the same work after a refusal
            self.log.info(f"  refused: {why}")
        with self.nodes[producer].assert_debug_log([TOO_LARGE]):
            assert_equal(submit(work["hash"], sized_proof(work, algo, MAX_PROOF_SIZE + 1)), False)
        assert_equal(self.tips(), before)
        assert_equal(get_work()["hash"], work["hash"])
        self.log.info("  refused: a good proof of 10,000,001 bytes")
        assert_equal(submit(work["hash"], build_auxpow(work["hash"], work["target"], algo=algo)), True)
        self.sync_blocks()
        for n in self.nodes:
            assert_equal(n.getbestblockhash(), work["hash"])
            block = n.getblock(work["hash"], 2)
            assert_equal(block["pow_algo"], algo)
            assert "auxpow" in block
        # Control: a proof almost as large is accepted, so the refusal above is about the limit.
        work = get_work()
        assert_equal(submit(work["hash"], sized_proof(work, algo, LARGE_PROOF_SIZE)), True)
        self.sync_blocks()
        assert_equal(self.tips(), [work["hash"], work["hash"]])
        self.log.info("  accepted: a good proof of 9,999,000 bytes")

    def wire_block(self, node, algo_bits):
        """A merge-mined block on node's tip with the given algorithm field, its proof not yet attached."""
        best_hash = node.getbestblockhash()
        best = node.getblock(best_hash)
        block = create_block(int(best_hash, 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1,
                             version=VERSION_BASE | algo_bits)
        block.rehash()
        # build_auxpow takes the target in the RPC's form, the internal byte order (see p2p_auxpow_invalidpow.py)
        return block, bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()

    def attach(self, block, proof_hex):
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(proof_hex)))
        return block

    def refused_on_wire(self, block, why, expected):
        node = self.nodes[1]
        before = self.tips()
        peer = node.add_p2p_connection(P2PDataStore())
        with node.assert_debug_log(expected + ["high-hash", PUNISHED]):
            peer.send_message(msg_block(block))
            peer.wait_for_disconnect()
        assert_equal(self.tips(), before)
        self.log.info(f"  refused over the network, peer punished: {why}")

    def run_test(self):
        self.generate(self.nodes[0], 1)  # leave genesis; both nodes sync

        for algo in RPC_ALGOS:
            self.restart_both(algo)
            n0, n1 = self.nodes
            addr = n0.getnewaddress()
            if "createauxblock" in RPC_CALLERS:
                self.check_rpc_round(algo, "createauxblock + submitauxblock", 0, 1,
                                     lambda: n0.createauxblock(addr), n0.submitauxblock)
                assert_equal(n0.createauxblock(addr)["hash"], n0.createauxblock(addr, algo)["hash"])  # no name = -algo
            if "getauxblock" in RPC_CALLERS:
                self.check_rpc_round(algo, "getauxblock", 1, 0, n1.getauxblock, n1.getauxblock)

        self.log.info("every other algorithm is refused by both RPCs")
        n0 = self.nodes[0]
        addr = n0.getnewaddress()
        for name in list(NATIVE_ONLY) + ["verushash", "equihash"]:
            assert_raises_rpc_error(-8, REFUSED_ALGO, n0.createauxblock, addr, name)
        for name in list(NATIVE_ONLY) + ["verushash", "equihash"]:
            self.restart_node(0, extra_args=[f"-algo={name}"])
            n0 = self.nodes[0]
            assert_equal(n0.getmininginfo()["pow_algo"], name)
            assert_raises_rpc_error(-8, REFUSED_ALGO, n0.createauxblock, addr)
            assert_raises_rpc_error(-8, REFUSED_ALGO, n0.getauxblock)
        self.restart_both("sha256d")
        node = self.nodes[1]

        self.log.info("over the network: a merge-mined block on a native-only algorithm is refused")
        for name, bits in NATIVE_ONLY.items():
            block, target = self.wire_block(node, bits)
            self.attach(block, build_auxpow(block.hash, target))
            self.refused_on_wire(block, f"auxpow on {name}", [NOT_ALLOWED])

        for algo in WIRE_ALGOS:
            self.log.info(f"over the network, {algo}: bad proofs refused, then a good one accepted")
            block, target = self.wire_block(node, MERGE_MINED[algo])
            for why, proof in bad_proofs(block.hash, target, algo):
                self.refused_on_wire(self.attach(block, proof), f"{algo}, {why}",
                                     [NOT_VALID] if why.startswith("commits") else [])
            # Control: the same block with a good proof. A refused proof must not have marked the block's hash.
            self.attach(block, build_auxpow(block.hash, target, algo=algo))
            peer = node.add_p2p_connection(P2PDataStore())
            peer.send_blocks_and_test([block], node, success=True)
            assert peer.is_connected
            self.sync_blocks()
            assert_equal(self.tips(), [block.hash, block.hash])
            assert_equal(self.nodes[0].getblock(block.hash)["pow_algo"], algo)


if __name__ == '__main__':
    AuxpowMatrixTest().main()
