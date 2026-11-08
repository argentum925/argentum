#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A peer that keeps retrying a low-work headers sync with a merge-mining proof that breaks the strict chain ID rule
costs the node no more than one that retries with a merge-mining proof that has no work.

A failure inside a low-work headers sync ends the sync, and the sync does not score the peer, as in Bitcoin Core, so
the peer can try again. Both sync phases refuse a merge-mining proof whose parent misses the target ("work"), and both
apply the proof half of the strict chain ID rule (from height 1 here): a proof whose parent carries our chain ID
("chain-id"). This test retries each kind and compares what the tries cost, with the bad proof:

- in the first message of a sync, TRIES times: the sync ends on that message, the node asks the peer for nothing more;
- in a later message of the first phase, LATER_TRIES times: the sync ends on that message, which then goes the normal
  way, does not connect to any stored header and costs the peer 10 points, as any such message does;
- in the first message of the second phase, after an honest first phase, TRIES times: that sync ends there, the same
  message starts a new sync and ends it in its first phase, so each try costs a whole first phase and that message
  twice.

In each case every kind must cost what "work" costs: the same syncs started and ended, the same getheaders sent, the
same score, nothing stored, no sync left open, and memory within MEMORY_BOUND_MIB. Each try waits until the node has
logged the refusal it expects. Another peer is served between the tries, and its honest chain syncs at the end.

The peers are Python peers, which speak only V1, so there is no V2 twin.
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
from test_framework.util import assert_equal

NBITS = 0x207fffff
TARGET = 0x7fffff << (8 * (0x20 - 3))
OURS = 0x205A                                   # regtest chain ID field, with the BIP9 top bits folded in
VERSION = (OURS << 16) | (1 << 9) | (1 << 8)    # our chain ID, sha256d, merge-mined
MINIMUM = 0x4000                                # reached at about height 70
CHAIN = 90
SHORT_BATCH = 10
BAD_INDEX = 5                                   # the header (0-based) with the bad proof, in the first message
LATER_BAD_INDEX = SHORT_BATCH + BAD_INDEX       # the header (0-based) with the bad proof, in the second message
TRIES = 20
LATER_TRIES = 3                                 # each costs 10 points; the peer is cut off at 100
MEMORY_BOUND_MIB = 50
# kind: (what the bad proof is, the reason the sync logs)
KINDS = {
    "work": ({"meets_target": False}, "invalid proof of work"),
    "chain-id": ({"parent_version": OURS << 16}, "bad-parent-chain-id"),
}
# case: (the 0-based index of the header with the bad proof, whether the test's own first message carries it, how many
# tries, the phases whose refusal each try logs). Otherwise the peer serves it: in the second phase it serves the
# header at BAD_INDEX only when the node asks from genesis.
CASES = {
    "first message": (BAD_INDEX, True, TRIES, ("presync",)),
    "later message": (LATER_BAD_INDEX, False, LATER_TRIES, ("presync",)),
    "second phase": (BAD_INDEX, False, TRIES, ("redownload", "presync")),
}


def header_hash_le(base):
    raw = (struct.pack("<i", base[0]) + base[1].to_bytes(32, "little") + base[2].to_bytes(32, "little")
           + struct.pack("<III", base[3], base[4], base[5]))
    return hash256(raw)


def build_proof(hash_le, parent_version=1, meets_target=True):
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


def full_header(base, **proof):
    h = CBlockHeader()
    h.nVersion, h.hashPrevBlock, h.hashMerkleRoot, h.nTime, h.nBits, h.nNonce = base
    h.auxpow = build_proof(header_hash_le(base), **proof)
    return h


def build_chain(genesis, start_time, seed):
    merkle = seed * sum(1 << (8 * i) for i in range(32))
    chain, positions = [], {}
    prev = genesis
    for i in range(CHAIN):
        base = (VERSION, prev, merkle, start_time + i + 1, NBITS, 0)
        chain.append(base)
        prev = int.from_bytes(header_hash_le(base), "little")
        positions[prev] = i
    return chain, positions


class RetryingPeer(P2PInterface):
    """Serves its chain in short batches, with the bad proof on the header at bad_at whenever a batch holds it. The
    test sends the first message of a sync itself, so the peer serves a header of that message only when the node
    asks from genesis, which it does when the second phase starts. Counts the getheaders it gets."""
    def __init__(self, chain, positions, bad_proof, bad_at):
        super().__init__()
        self.chain = chain
        self.positions = positions
        self.bad_proof = bad_proof
        self.bad_at = bad_at
        self.counting = False
        self.getheaders_seen = 0
        self.served_bad = 0

    def on_getheaders(self, message):
        if not self.counting:
            return
        self.getheaders_seen += 1
        start = next((self.positions[h] + 1 for h in message.locator.vHave if h in self.positions), 0)
        batch = []
        for i in range(start, min(start + SHORT_BATCH, len(self.chain))):
            if i == self.bad_at:
                batch.append(full_header(self.chain[i], **self.bad_proof))
                self.served_bad += 1
            else:
                batch.append(full_header(self.chain[i]))
        if batch:
            self.send_message(msg_headers(batch))


class HonestPeer(P2PInterface):
    """Serves an honest merge-mined chain, in short batches."""
    def __init__(self, chain, positions):
        super().__init__()
        self.chain = chain
        self.positions = positions
        self.serving = False

    def on_getheaders(self, message):
        if not self.serving:
            return
        start = next((self.positions[h] + 1 for h in message.locator.vHave if h in self.positions), 0)
        batch = [full_header(b) for b in self.chain[start:start + SHORT_BATCH]]
        if batch:
            self.send_message(msg_headers(batch))


class HeadersSyncRetryTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[f"-minimumchainwork={hex(MINIMUM)}", f"-maxheadersresults={SHORT_BATCH}",
                            "-strictchainidheight=1", "-dandelion=0"]]

    def rss_mib(self):
        with open(f"/proc/{self.nodes[0].process.pid}/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith("VmRSS"):
                    return int(line.split()[1]) >> 10
        raise AssertionError("no VmRSS in the node's status")

    def log_count(self, log_start, text):
        with open(self.nodes[0].debug_log_path, encoding="utf-8") as f:
            f.seek(log_start)
            return f.read().count(text)

    def retry(self, case, kind, seed, other):
        """Failing syncs of one kind, in one case. Returns what they cost."""
        node = self.nodes[0]
        bad_proof, reason = KINDS[kind]
        bad_at, first_has_it, tries, phases = CASES[case]
        chain, positions = build_chain(self.genesis, self.start_time, seed)
        retrier = node.add_p2p_connection(RetryingPeer(chain, positions, bad_proof, bad_at))
        retrier.sync_with_ping()
        # The test sends the first message of each try; the peer serves the rest.
        first = msg_headers([full_header(b, **(bad_proof if first_has_it and i == bad_at else {}))
                             for i, b in enumerate(chain[:SHORT_BATCH])])
        refusals = [f"{reason} at height={bad_at + 1} ({phase} phase)" for phase in phases]
        retrier.counting = True
        baseline = self.rss_mib()
        log_start = node.debug_log_size(encoding="utf-8")
        for t in range(tries):
            retrier.send_message(first)
            for refusal in refusals:
                self.wait_until(lambda: self.log_count(log_start, refusal) == t + 1, timeout=60)
            retrier.sync_with_ping()
            other.sync_with_ping()   # the other peer is served between the tries
        with open(node.debug_log_path, encoding="utf-8") as f:
            f.seek(log_start)
            log = f.read()
        cost = {
            "started": log.count("Initial headers sync started"),
            "aborted": log.count("Initial headers sync aborted"),
            "aborted at the bad proof, presync": log.count(f"{reason} at height={bad_at + 1} (presync phase)"),
            "aborted at the bad proof, redownload": log.count(f"{reason} at height={bad_at + 1} (redownload phase)"),
            "transitions": log.count("Initial headers sync transition"),
            "getheaders": retrier.getheaders_seen,
            "bad proofs served by the peer": retrier.served_bad,
            # One count per scoring: under -logsourcelocations a scoring line also names its function, [Misbehaving].
            "scored": log.count("Misbehaving: peer="),
            "unconnected headers scored": log.count("invalid header received"),
            "headers stored": node.getblockchaininfo()["headers"],
            "syncs open": sum(info["presynced_headers"] != -1 for info in node.getpeerinfo()),
            "peers": len(node.getpeerinfo()),
        }
        grown = self.rss_mib() - baseline
        self.log.info(f"{case}, {kind}: {cost}, memory grown {grown} MiB")
        assert grown < MEMORY_BOUND_MIB, f"node grew {grown} MiB over {tries} failed syncs"
        retrier.peer_disconnect()
        retrier.wait_for_disconnect()
        self.wait_until(lambda: len(node.getpeerinfo()) == 1, timeout=30)
        return cost

    def run_test(self):
        node = self.nodes[0]
        self.genesis = int(node.getblockhash(0), 16)
        self.start_time = node.getblockheader(node.getblockhash(0))["time"]
        good_chain, good_positions = build_chain(self.genesis, self.start_time, 0x55)
        other = node.add_p2p_connection(HonestPeer(good_chain, good_positions))
        other.sync_with_ping()

        seed = 0x60
        for case, (_, _, tries, _) in CASES.items():
            costs = {}
            for kind, (_, reason) in KINDS.items():
                self.log.info(f"The peer retries {tries} times, with the bad proof in the {case}: {reason}")
                costs[kind] = self.retry(case, kind, seed, other)
                seed += 1
            # Every kind costs what a proof without work costs, try for try.
            for kind in costs:
                assert_equal(costs[kind], costs["work"])
            cost = costs["work"]
            assert_equal(cost["headers stored"], 0)
            assert_equal(cost["syncs open"], 0)
            assert_equal(cost["peers"], 2)
            if case == "first message":
                # One sync a try, ended on the message that started it; the node asked for nothing more.
                assert_equal(cost["started"], tries)
                assert_equal(cost["aborted"], tries)
                assert_equal(cost["aborted at the bad proof, presync"], tries)
                assert_equal(cost["transitions"], 0)
                assert_equal(cost["getheaders"], 0)
                assert_equal(cost["bad proofs served by the peer"], 0)
                assert_equal(cost["scored"], 0)
            elif case == "later message":
                # One sync a try, ended on the second message, which then costs 10 points as unconnected headers.
                assert_equal(cost["started"], tries)
                assert_equal(cost["aborted"], tries)
                assert_equal(cost["aborted at the bad proof, presync"], tries)
                assert_equal(cost["transitions"], 0)
                assert_equal(cost["getheaders"], tries)
                assert_equal(cost["bad proofs served by the peer"], tries)
                assert_equal(cost["scored"], tries)
                assert_equal(cost["unconnected headers scored"], tries)
            else:
                # Two syncs a try: one ended in its second phase, then one on the same message in its first.
                assert_equal(cost["started"], 2 * tries)
                assert_equal(cost["aborted"], 2 * tries)
                assert_equal(cost["aborted at the bad proof, redownload"], tries)
                assert_equal(cost["aborted at the bad proof, presync"], tries)
                assert_equal(cost["transitions"], tries)
                assert_equal(cost["bad proofs served by the peer"], tries)
                assert_equal(cost["scored"], 0)

        self.log.info("The other peer's honest chain syncs")
        other.serving = True
        with node.assert_debug_log(["Initial headers sync complete"], timeout=120):
            other.send_message(msg_headers([full_header(b) for b in good_chain[:SHORT_BATCH]]))
            self.wait_until(lambda: node.getblockchaininfo()["headers"] == CHAIN, timeout=120)


if __name__ == '__main__':
    HeadersSyncRetryTest().main()
