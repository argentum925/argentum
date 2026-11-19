#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A low-work headers sync and the reserved field of the equihash header form.

arg: the second phase of a low-work headers sync keeps each header without its reserved field (nReserved) and releases
it with zeros there. In the equihash header form the hash covers that field, so a header that came with another value
would be released as a different header. Both phases refuse it, and the sync does not score the peer, as for any other
failure inside a sync.

Refused, from a Python peer (node 2):
- the first message of a sync holds an equihash header with one word of the field set, for each of the seven words:
  the sync ends on that message in its first phase, nothing is stored, the peer is not scored;
- after a first phase that the sync passes, the header comes with a word set in the second phase: the sync ends
  there, and the same message starts a new sync that ends in its first phase.
The sync checks the header's hash against the target and does not read the equihash solution, so these headers carry
100 zero bytes as their solution and a nonce that meets the target. Header acceptance would refuse them; no sync here
gets that far.

Accepted, node to node (node 0 to node 1): node 0 mines a chain with one real equihash block. Node 1 is put into the
low-work sync by -minimumchainwork, syncs the headers through both phases and reaches node 0's tip, so an honest
equihash header, whose field is zeros, passes both phases and is released as the header that was sent.

PARKED: GetAlgo (primitives/pureheader.cpp) decodes value 7 as scrypt, so run_test skips.
"""
import struct

from test_framework.messages import (
    BLOCK_VERSION_ALGO,
    BLOCK_VERSION_EQUIHASH,
    CBlockHeader,
    hash256,
    msg_headers,
    ser_string,
    ser_uint256,
    uint256_from_str,
)
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal

NBITS = 0x207fffff
TARGET = 0x7fffff << (8 * (0x20 - 3))
OURS = 0x205A                                   # regtest chain ID field, with the BIP9 top bits folded in
VERSION = (OURS << 16) | (1 << 9)               # our chain ID, sha256d, not merge-mined
EQUIHASH_VERSION = (VERSION & ~BLOCK_VERSION_ALGO) | BLOCK_VERSION_EQUIHASH
MINIMUM = 0x4000                                # reached at about height 70
CHAIN = 90
SHORT_BATCH = 10
BAD_INDEX = 5                                   # the equihash header (0-based), in the first message
SOLUTION_SIZE = 100                             # EQUIHASH_SOLUTION_SIZE
WORDS = 7                                       # nReserved has seven 32-bit words
H = 20                                          # the swap height of nodes 0 and 1; node 0 mines its equihash block there
MAX_TRIES = 100_000_000


def sha256d_header(prev, time, merkle):
    h = CBlockHeader()
    h.nVersion, h.hashPrevBlock, h.hashMerkleRoot, h.nTime, h.nBits, h.nNonce = VERSION, prev, merkle, time, NBITS, 0
    while True:
        raw = h.serialize_base()
        if uint256_from_str(hash256(raw)) <= TARGET:
            return h, uint256_from_str(hash256(raw))
        h.nNonce += 1


def equihash_header(prev, time, merkle, height, word=None):
    """An equihash header whose hash meets the target, with nReserved[word] set if a word is given."""
    h = CBlockHeader()
    h.nVersion, h.hashPrevBlock, h.hashMerkleRoot, h.nTime, h.nBits = EQUIHASH_VERSION, prev, merkle, time, NBITS
    h.nHeight = height
    h.nReserved = [0] * WORDS
    if word is not None:
        h.nReserved[word] = 1
    h.nSolution = bytes(SOLUTION_SIZE)
    h.nNonce256 = 0
    while True:
        raw = (struct.pack("<i", h.nVersion) + ser_uint256(h.hashPrevBlock) + ser_uint256(h.hashMerkleRoot)
               + struct.pack("<I", h.nHeight) + b"".join(struct.pack("<I", x) for x in h.nReserved)
               + struct.pack("<II", h.nTime, h.nBits) + ser_uint256(h.nNonce256) + ser_string(h.nSolution))
        if uint256_from_str(hash256(raw)) <= TARGET:
            return h, uint256_from_str(hash256(raw))
        h.nNonce256 += 1


def build_chain(genesis, start_time, seed, word=None, length=CHAIN):
    """Headers off genesis: sha256d, with an equihash header at BAD_INDEX that has nReserved[word] set if a word is
    given. The hash of an equihash header covers the field, so the headers after it link to the header as built."""
    merkle = seed * sum(1 << (8 * i) for i in range(32))
    chain, positions = [], {}
    prev = genesis
    for i in range(length):
        if i == BAD_INDEX:
            header, prev_next = equihash_header(prev, start_time + i + 1, merkle, i + 1, word)
        else:
            header, prev_next = sha256d_header(prev, start_time + i + 1, merkle)
        chain.append(header)
        positions[prev_next] = i
        prev = prev_next
    return chain, positions


class ServingPeer(P2PInterface):
    """Serves its chain in short batches. When the node asks from genesis, which it does when the second phase
    starts, the peer serves `bad_first` instead: a first batch whose header at BAD_INDEX has a word of the field set.
    The test sends the first message of a sync itself."""
    def __init__(self, chain, positions, bad_first):
        super().__init__()
        self.chain = chain
        self.positions = positions
        self.bad_first = bad_first
        self.serving = False
        self.served_bad = 0

    def on_getheaders(self, message):
        if not self.serving:
            return
        start = next((self.positions[h] + 1 for h in message.locator.vHave if h in self.positions), 0)
        if start == 0:
            self.served_bad += 1
            self.send_message(msg_headers(self.bad_first))
            return
        batch = self.chain[start:start + SHORT_BATCH]
        if batch:
            self.send_message(msg_headers(batch))


class HeadersSyncEquihashReservedTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True
        # One equihash generatetoaddress call blocks for the whole memory-hard solve.
        self.rpc_timeout = 1200
        # Short batches, so that node 0's chain takes more than one headers message and node 1 goes through the sync.
        self.swap_args = ["-dandelion=0", f"-verusswapheight={H}", f"-maxheadersresults={SHORT_BATCH}",
                          f"-legacymaxheadersresults={SHORT_BATCH}"]
        self.extra_args = [
            self.swap_args,
            self.swap_args,                                     # restarted with node 0's chain work
            ["-dandelion=0", f"-minimumchainwork={hex(MINIMUM)}", f"-maxheadersresults={SHORT_BATCH}"],
        ]

    def setup_network(self):
        self.setup_nodes()

    def log_count(self, node, log_start, text):
        with open(node.debug_log_path, encoding="utf-8") as f:
            f.seek(log_start)
            return f.read().count(text)

    def refused(self, seed, word, *, second_phase):
        """One sync that must end on the header with nReserved[word] set."""
        node = self.nodes[2]
        chain, positions = build_chain(self.genesis, self.start_time, seed)
        bad_first, _ = build_chain(self.genesis, self.start_time, seed, word, SHORT_BATCH)
        assert_equal(bad_first[BAD_INDEX].nReserved[word], 1)
        assert_equal(chain[BAD_INDEX].nReserved, [0] * WORDS)
        peer = node.add_p2p_connection(ServingPeer(chain, positions, bad_first))
        peer.sync_with_ping()
        first = chain[:SHORT_BATCH] if second_phase else bad_first
        phases = ("redownload", "presync") if second_phase else ("presync",)
        refusals = [f"non-zero reserved field at height={BAD_INDEX + 1} ({phase} phase)" for phase in phases]
        peer.serving = True
        log_start = node.debug_log_size(encoding="utf-8")
        peer.send_message(msg_headers(first))
        for refusal in refusals:
            self.wait_until(lambda: self.log_count(node, log_start, refusal) == 1, timeout=60)
        peer.sync_with_ping()
        assert_equal(self.log_count(node, log_start, "Initial headers sync started"), len(phases))
        assert_equal(self.log_count(node, log_start, "Initial headers sync aborted"), len(phases))
        assert_equal(self.log_count(node, log_start, "Initial headers sync transition"), 1 if second_phase else 0)
        assert_equal(self.log_count(node, log_start, "Initial headers sync complete"), 0)
        assert_equal(self.log_count(node, log_start, "Misbehaving: peer="), 0)
        assert_equal(peer.served_bad, 1 if second_phase else 0)
        assert_equal(node.getblockchaininfo()["headers"], 0)
        assert_equal(sum(info["presynced_headers"] != -1 for info in node.getpeerinfo()), 0)
        peer.peer_disconnect()
        peer.wait_for_disconnect()
        self.wait_until(lambda: len(node.getpeerinfo()) == 0, timeout=30)

    def accepted(self):
        producer, syncer = self.nodes[0], self.nodes[1]
        addr = producer.get_deterministic_priv_key().address
        self.log.info(f"Node 0 mines scrypt blocks to {H - 1}, a real equihash block at {H}, and two blocks on top")
        producer.generatetoaddress(H - 1, addr, MAX_TRIES, "scrypt", invalid_call=False)
        equihash_block = producer.generatetoaddress(1, addr, MAX_TRIES, "equihash", invalid_call=False)[0]
        assert_equal(producer.getblock(equihash_block)["height"], H)
        assert_equal(producer.getblock(equihash_block)["pow_algo"], "equihash")
        producer.generatetoaddress(1, addr, MAX_TRIES, "scrypt", invalid_call=False)
        producer.generatetoaddress(1, addr, MAX_TRIES, "sha256d", invalid_call=False)
        tip, height = producer.getbestblockhash(), producer.getblockcount()
        assert height > 2 * SHORT_BATCH   # more than two messages, and the equihash header ends the second
        work = producer.getblockchaininfo()["chainwork"]

        self.log.info("Node 1, put into the low-work sync by node 0's chain work, syncs the headers through both phases")
        self.restart_node(1, extra_args=self.swap_args + [f"-minimumchainwork=0x{work}"])
        with syncer.assert_debug_log(["Initial headers sync started", "Initial headers sync transition",
                                      "Initial headers sync complete"],
                                     unexpected_msgs=["Initial headers sync aborted", "Misbehaving"], timeout=120):
            self.connect_nodes(1, 0)
            self.sync_blocks([producer, syncer], timeout=120)
        assert_equal(syncer.getbestblockhash(), tip)
        assert_equal(syncer.getblockcount(), height)
        assert_equal(syncer.getblockhash(H), equihash_block)
        assert_equal(syncer.getblock(equihash_block)["pow_algo"], "equihash")

    def run_test(self):
        # arg: the upgrade algos are reserved values that this client does not decode or produce, so an equihash
        # header cannot be sent or mined here. Re-enable with the algo swap.
        # RESTORE-WITH-ALGO-SWAP: everything below this line is DEAD until the swap lands. Delete the line below with
        # the swap. The file stays REGISTERED until then, so that it is not forgotten.
        raise SkipTest("upgrade algos are not decoded by this client")
        node = self.nodes[2]
        self.genesis = int(node.getblockhash(0), 16)
        self.start_time = node.getblockheader(node.getblockhash(0))["time"]

        seed = 0x60
        for word in range(WORDS):
            self.log.info(f"A sync whose first message holds an equihash header with nReserved[{word}] set ends there")
            self.refused(seed, word, second_phase=False)
            seed += 1
        self.log.info("After a first phase that passes, the header comes with nReserved[3] set in the second phase")
        self.refused(seed, 3, second_phase=True)

        self.accepted()


if __name__ == '__main__':
    HeadersSyncEquihashReservedTest().main()
