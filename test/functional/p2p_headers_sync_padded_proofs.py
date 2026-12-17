#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The second phase of a low-work headers sync keeps no merge-mining proof, so padded proofs do not grow a node.

A merge-mined header's hash does not cover its proof, so a peer can pad a proof and solve its parent again at the
header's own target: nothing on regtest, and little for any header with an easy target. The node
holds the second-phase headers until that phase has seen enough work. If it held their proofs, one peer could make it
hold gigabytes. This test gives the node an honest first phase with small proofs, then sends the same headers in the
second phase with proofs padded to about 1 MiB each, nine per message, under the 10 MiB any peer may send. A padded
proof is valid, so the node refuses none of them and keeps the sync open; it checks each one at its header's height
and drops it.

The test asserts that every padded header was sent and taken (the sync did not end early, and the peer was not
scored), that the node's peak memory over the second phase grows by less than BOUND_MIB, a few messages' worth, and
that its memory stays within that bound after the peer leaves. A buffer that kept the proofs would grow by about the
padding sent, SECOND_PHASE_HEADERS MiB.

The peer is a Python peer, which speaks only V1, so there is no V2 twin. p2p_headers_sync_auxpow.py measures large
proofs between real nodes, over V1 and V2.
"""
import struct

from test_framework.messages import (
    COutPoint,
    CAuxPow,
    CBlockHeader,
    CTransaction,
    CTxIn,
    hash256,
    msg_headers,
    ser_compact_size,
    ser_vector,
    uint256_from_str,
)
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

WORK_PER_HEADER = 0x100
CHAIN = 31000                 # more than one full first-phase message, so the first phase needs two messages
NEEDED = 30000                # headers' worth of work the node asks for
NBITS = 0x207fffff
TARGET = 0x7fffff << (8 * (0x20 - 3))
VERSION = 0x20000000 | (1 << 9) | (1 << 8)   # sha256d, merge-mined
FIRST_PHASE_BATCH = 20000
PAD = 1 << 20                 # padding per proof, about 1 MiB
PER_MESSAGE = 9               # 9 padded proofs stay under the 10 MiB unasked limit
SECOND_PHASE_HEADERS = 1800   # how many padded headers to send before stopping: 200 messages, 1800 MiB of padding
# About seven messages of 9 MiB: room for the message being read and the allocator, far below the 1800 MiB a buffer
# that kept the proofs would hold.
BOUND_MIB = 64


class ManyBytesCoinbase(CTransaction):
    """A coinbase whose script carries `pad` extra bytes, serialized by hand (the framework's path is slow here)."""
    pad = 0
    base_script = b""

    def serialize_without_witness(self):
        script = self.base_script + b"\x00" * self.pad
        vin = [CTxIn(COutPoint(0, 0xffffffff), script, 0xffffffff)]
        return (struct.pack("<i", self.nVersion) + ser_vector(vin) + ser_compact_size(0)
                + struct.pack("<I", self.nLockTime))

    def serialize(self):
        return self.serialize_without_witness()


def make_padded_proof(header_hash_le, pad):
    commitment = header_hash_le[::-1] + struct.pack("<II", 1, 0)
    coinbase = ManyBytesCoinbase()
    coinbase.base_script = bytes([len(commitment)]) + commitment
    coinbase.pad = pad
    coinbase.nVersion = 1
    coinbase.nLockTime = 0
    txid = uint256_from_str(hash256(coinbase.serialize_without_witness()))
    parent = CBlockHeader()
    parent.nVersion = 1
    parent.hashMerkleRoot = txid
    parent.nBits = NBITS
    while uint256_from_str(hash256(parent.serialize_base())) > TARGET:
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


def header_with_proof(base, pad):
    h = CBlockHeader()
    h.nVersion, h.hashPrevBlock, h.hashMerkleRoot, h.nTime, h.nBits, h.nNonce = base
    probe = (struct.pack("<i", h.nVersion) + h.hashPrevBlock.to_bytes(32, "little")
             + h.hashMerkleRoot.to_bytes(32, "little") + struct.pack("<III", h.nTime, h.nBits, h.nNonce))
    h.auxpow = make_padded_proof(hash256(probe), pad)
    return h


class ServingPeer(P2PInterface):
    """Serves the first phase with small proofs. In the second phase it holds the node's first request until the test
    calls release_second_phase, so that the test can read the node's memory before any padded proof arrives, then
    serves padded proofs until stop_after headers."""
    def __init__(self, chain, positions, stop_after):
        super().__init__()
        self.chain = chain
        self.positions = positions
        self.stop_after = stop_after
        self.serving = False
        self.second_phase = False
        self.second_phase_released = False
        self.served_second = 0
        self.padding_sent = 0

    def on_getheaders(self, message):
        if not self.serving:
            return
        start = next((self.positions[h] + 1 for h in message.locator.vHave if h in self.positions), 0)
        if start == 0:
            self.second_phase = True   # the first phase never asks from the start: the test sent the first batch
        if not self.second_phase:
            batch = [header_with_proof(b, 0) for b in self.chain[start:start + FIRST_PHASE_BATCH]]
            self.send_message(msg_headers(batch))
            return
        if self.second_phase_released:
            self.serve_padded(start)

    def release_second_phase(self):
        self.second_phase_released = True
        self.serve_padded(0)

    def serve_padded(self, start):
        if self.served_second >= self.stop_after:
            return   # keep the sync open, holding what it has
        batch = [header_with_proof(b, PAD) for b in self.chain[start:start + PER_MESSAGE]]
        # Counted before the send: the next request can come back on the network thread before this one returns.
        self.served_second += len(batch)
        self.padding_sent += len(batch) * PAD
        self.send_message(msg_headers(batch))


class PaddedProofsTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[f"-minimumchainwork={hex(NEEDED * WORK_PER_HEADER)}", "-dandelion=0"]]

    def memory_mib(self, field):
        with open(f"/proc/{self.nodes[0].process.pid}/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith(field):
                    return int(line.split()[1]) >> 10
        raise AssertionError(f"no {field} in the node's status")

    def run_test(self):
        node = self.nodes[0]
        self.log.info(f"Build {CHAIN} merge-mined headers from genesis")
        prev_bytes = int(node.getblockhash(0), 16).to_bytes(32, "little")
        start_time = node.getblockheader(node.getblockhash(0))["time"]
        merkle = 0x11 * sum(1 << (8 * i) for i in range(32))
        chain, positions = [], {}
        for i in range(CHAIN):
            base = (VERSION, int.from_bytes(prev_bytes, "little"), merkle, start_time + i + 1, NBITS, 0)
            chain.append(base)
            raw = (struct.pack("<i", base[0]) + prev_bytes + merkle.to_bytes(32, "little")
                   + struct.pack("<III", base[3], base[4], base[5]))
            prev_bytes = hash256(raw)
            positions[int.from_bytes(prev_bytes, "little")] = i

        # arg: v1, as Core does for its large sends: the Python ChaCha20 is too slow for the padded proofs.
        peer = node.add_p2p_connection(ServingPeer(chain, positions, SECOND_PHASE_HEADERS), supports_v2_p2p=False)
        peer.sync_with_ping()
        peer.serving = True
        with node.assert_debug_log(["Initial headers sync started", "Initial headers sync transition"], timeout=300):
            peer.send_message(msg_headers([header_with_proof(b, 0) for b in chain[:FIRST_PHASE_BATCH]]))
            self.wait_until(lambda: peer.second_phase, timeout=300)
        # The peer holds the second phase's first request, so no padded proof has been sent yet. The peak so far
        # covers the first phase; VmHWM then rises only if the second phase needs more.
        assert_equal(peer.served_second, 0)
        baseline_peak = self.memory_mib("VmHWM")
        baseline = self.memory_mib("VmRSS")
        self.log.info(f"Second phase reached: memory {baseline} MiB, peak so far {baseline_peak} MiB")

        with node.assert_debug_log([], unexpected_msgs=["Initial headers sync aborted", "Misbehaving",
                                                        "Saw new header"]):
            peer.release_second_phase()
            self.wait_until(lambda: peer.served_second >= SECOND_PHASE_HEADERS, timeout=600)
            peer.sync_with_ping(timeout=300)
        assert_equal(peer.served_second, SECOND_PHASE_HEADERS)
        assert_equal(peer.padding_sent, SECOND_PHASE_HEADERS * PAD)
        grown = self.memory_mib("VmHWM") - baseline_peak
        padding_mib = peer.padding_sent >> 20
        self.log.info(f"Padding sent {padding_mib} MiB; peak memory grew {grown} MiB in the second phase")
        assert peer.is_connected, "the padded proofs are valid, so the peer must stay connected"
        assert_equal(node.getblockchaininfo()["headers"], 0)   # nothing stored: the work is not yet reached
        assert grown < BOUND_MIB, (
            f"node grew {grown} MiB for {padding_mib} MiB of padding; the buffer is keeping the proofs")

        node.disconnect_p2ps()
        self.wait_until(lambda: len(node.getpeerinfo()) == 0, timeout=30)
        after = self.memory_mib("VmRSS") - baseline
        self.log.info(f"After the peer left: memory {after:+d} MiB from the start of the second phase")
        assert after < BOUND_MIB, f"node holds {after} MiB more after the sync ended"


if __name__ == '__main__':
    PaddedProofsTest().main()
