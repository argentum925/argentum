#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A low-work headers sync refuses a bad merge-mining proof in its second phase.

The second phase of a low-work headers sync checks each merge-mining proof at its header's height and then drops it,
and acceptance does not check a released header's proof again. So the second-phase checks are the last ones a proof
gets. A peer serves an honest first phase, then, in the second phase, the same headers with one bad proof:

- "chain-id": the proof's parent carries our chain ID, which the strict chain ID rule refuses (from height 1 here);
- "work": the proof is well formed, but its parent misses the target.

The header's hash is the same in both phases, so the first phase's commitments cannot see the swap. For each, the
sync ends in its second phase on that header and nothing is stored. The message then goes the normal way, starts a new
sync and ends it in the first phase on the same header. As for every failure inside the sync, the sync itself does not
score the peer, and the peer stays connected.

- "foreign": a good proof, made for another header. It never reaches the sync: every headers message has the
  structure of its proofs checked first, and this proof does not commit to the header it comes with. The peer is
  scored and cut off, in the second phase as anywhere, and nothing is stored.

The peer is a Python peer, which speaks only V1, so there is no V2 twin. A real node serves the same proof in both
phases, so the second phase cannot be reached alone between real nodes.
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
    uint256_from_str,
)
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

NBITS = 0x207fffff
TARGET = 0x7fffff << (8 * (0x20 - 3))
OURS = 0x205A                         # regtest StrictChainIdField: nAuxpowChainId 0x5A with the top bits folded in
VERSION = (OURS << 16) | (1 << 9) | (1 << 8)   # our chain ID, sha256d, merge-mined
STRICT_HEIGHT = 1
MINIMUM = 0x4000                      # reached at about height 70
CHAIN = 90                            # over the minimum
SHORT_BATCH = 10
BAD_INDEX = 5                         # the header (0-based) with the bad proof in the second phase; in the first
                                      # second-phase batch, which starts at genesis
# kind: the reason the sync logs when it refuses the proof; None for a proof refused before the sync
KINDS = {
    "chain-id": "bad-parent-chain-id",
    "work": "invalid proof of work",
    "foreign": None,
}


def header_hash_le(base):
    raw = (struct.pack("<i", base[0]) + base[1].to_bytes(32, "little") + base[2].to_bytes(32, "little")
           + struct.pack("<III", base[3], base[4], base[5]))
    return hash256(raw)


def build_proof(hash_le, *, parent_version=1, meets_target=True):
    """A well-formed proof committing to the header with this hash. Its parent has nVersion parent_version and meets
    the header's sha256d target, or misses it."""
    commitment = hash_le[::-1] + struct.pack("<II", 1, 0)
    coinbase = CTransaction()
    coinbase.nVersion = 1
    coinbase.vin = [CTxIn(COutPoint(0, 0xffffffff), bytes([len(commitment)]) + commitment, 0xffffffff)]
    coinbase.vout = []
    coinbase.nLockTime = 0
    parent = CBlockHeader()
    parent.nVersion = parent_version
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


def full_header(base, proof):
    h = CBlockHeader()
    h.nVersion, h.hashPrevBlock, h.hashMerkleRoot, h.nTime, h.nBits, h.nNonce = base
    h.auxpow = proof
    return h


class SwappingPeer(P2PInterface):
    """Serves an honest merge-mined chain, but in the second phase gives the header at BAD_INDEX the bad proof."""
    def __init__(self, chain, positions, bad_proof):
        super().__init__()
        self.chain = chain
        self.positions = positions
        self.bad_proof = bad_proof
        self.serving = False
        self.second_phase = False
        self.served_bad = False

    def on_getheaders(self, message):
        if not self.serving:
            return
        start = next((self.positions[h] + 1 for h in message.locator.vHave if h in self.positions), 0)
        if start == 0:
            self.second_phase = True   # the node asks from genesis again when it moves to the second phase
        batch = []
        for i in range(start, min(start + SHORT_BATCH, len(self.chain))):
            if self.second_phase and i == BAD_INDEX:
                batch.append(full_header(self.chain[i], self.bad_proof))
                self.served_bad = True
            else:
                batch.append(full_header(self.chain[i], build_proof(header_hash_le(self.chain[i]))))
        if batch:
            self.send_message(msg_headers(batch))


class HeadersSyncAuxpowRejectTest(DigiByteTestFramework):
    def add_options(self, parser):
        parser.add_argument("--kind", dest="kind", default="all", choices=["all"] + list(KINDS),
                            help="Run one kind only (default: %(default)s)")

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[f"-minimumchainwork={hex(MINIMUM)}", f"-maxheadersresults={SHORT_BATCH}",
                            f"-strictchainidheight={STRICT_HEIGHT}", "-dandelion=0"]]

    def build_chain(self, node, seed):
        prev = int(node.getblockhash(0), 16)
        start_time = node.getblockheader(node.getblockhash(0))["time"]
        merkle = seed * sum(1 << (8 * i) for i in range(32))
        chain, positions = [], {}
        for i in range(CHAIN):
            base = (VERSION, prev, merkle, start_time + i + 1, NBITS, 0)
            chain.append(base)
            prev = int.from_bytes(header_hash_le(base), "little")
            positions[prev] = i
        return chain, positions

    def bad_proof(self, kind, chain):
        if kind == "chain-id":
            return build_proof(header_hash_le(chain[BAD_INDEX]), parent_version=OURS << 16)
        if kind == "work":
            return build_proof(header_hash_le(chain[BAD_INDEX]), meets_target=False)
        assert_equal(kind, "foreign")
        return build_proof(header_hash_le(chain[BAD_INDEX + 1]))

    def run_test(self):
        node = self.nodes[0]
        for seed, (kind, reason) in enumerate(KINDS.items(), start=0x21):
            if self.options.kind not in ("all", kind):
                continue
            chain, positions = self.build_chain(node, seed)
            bad_hash = "%064x" % int.from_bytes(header_hash_le(chain[BAD_INDEX]), "little")
            peer = node.add_p2p_connection(SwappingPeer(chain, positions, self.bad_proof(kind, chain)))
            peer.sync_with_ping()
            peer.serving = True
            first = [full_header(b, build_proof(header_hash_le(b))) for b in chain[:SHORT_BATCH]]
            if reason is None:
                self.log.info(f"Second phase, a bad proof ({kind}): refused before the sync, the peer scored")
                with node.assert_debug_log(["Initial headers sync started", "Initial headers sync transition",
                                            "header with invalid proof of work"],
                                           unexpected_msgs=["Initial headers sync aborted", "Saw new header",
                                                            "Initial headers sync complete"], timeout=60):
                    peer.send_message(msg_headers(first))
                    self.wait_until(lambda: peer.served_bad, timeout=60)
                    peer.wait_for_disconnect(timeout=60)
                assert_raises_rpc_error(-5, "Block not found", node.getblockheader, bad_hash)
                assert_equal(node.getblockchaininfo()["headers"], 0)
                self.wait_until(lambda: len(node.getpeerinfo()) == 0, timeout=30)
                continue
            self.log.info(f"Second phase, a bad proof ({kind}): the sync refuses it, nothing is stored")
            at = f"at height={BAD_INDEX + 1}"
            with node.assert_debug_log(["Initial headers sync started", "Initial headers sync transition",
                                        f"{reason} {at} (redownload phase)", f"{reason} {at} (presync phase)"],
                                       unexpected_msgs=["Misbehaving", "Saw new header",
                                                        "Initial headers sync complete"], timeout=60):
                peer.send_message(msg_headers(first))
                self.wait_until(lambda: peer.served_bad, timeout=60)
                peer.sync_with_ping(timeout=60)
            assert_raises_rpc_error(-5, "Block not found", node.getblockheader, bad_hash)
            assert_equal(node.getblockchaininfo()["headers"], 0)
            assert_equal(len(node.getpeerinfo()), 1)
            assert peer.is_connected
            node.disconnect_p2ps()
            self.wait_until(lambda: len(node.getpeerinfo()) == 0, timeout=30)

if __name__ == '__main__':
    HeadersSyncAuxpowRejectTest().main()
