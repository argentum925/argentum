#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Which messages over 10 MiB a node reads, and from whom.

Up to 10 MiB every message is read: that holds one header with the largest proof a valid block can carry, and a
compact block of any valid block. Above it:

- headers are read from a peer the node chose, or with NoBan, up to 32 MiB, the most a legacy peer can send.
- block, blocktxn and cmpctblock are read from a peer the node is waiting on for a block, or with NoBan, up to the
  largest real block.
- Nothing else is read. A message that is not read is skipped, holds no memory, and the peer stays connected.
- When the node stops waiting on a peer, a large message that peer has begun is dropped at once.
- A large malformed message gets the peer cut off. A late reply, a compact block that does not rebuild, a
  witness in a merge-mining proof and a headers batch with nothing new do not.
- Headers a node sends a peer it connected to stay within what that peer reads from it, the whole message counted:
  several blocks announced at once go out as an inv when their headers pass it, and a reply to a new peer's request
  ends before the header that would pass it. A peer that connected to the node gets headers up to the hard cap, and a
  legacy peer gets replies up to its own cap.
- Two real nodes pass blocks over 10 MiB both ways, up to near the largest real block, and a header with a proof near
  the largest is read from a peer that connected to the node. A node with only inbound peers syncs past a header that
  would take a reply over the limit, one step per new block.
- A legacy peer that serves over 32 MiB stays connected, and the node syncs from a new peer.
"""
from io import BytesIO
import os
import struct
import time

from test_framework.blocktools import add_witness_commitment, create_block, create_coinbase
from test_framework.messages import (
    BLOCK_VERSION_AUXPOW,
    BlockTransactions,
    CAuxPow,
    CBlockHeader,
    COutPoint,
    CTransaction,
    CTxIn,
    CTxInWitness,
    CTxOut,
    HeaderAndShortIDs,
    msg_block,
    msg_blocktxn,
    msg_cmpctblock,
    msg_headers,
    msg_sendheaders,
    ser_compact_size,
    uint256_from_compact,
)
from test_framework.p2p import P2PInterface
from test_framework.script import CScript, OP_2, OP_TRUE
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AuxpowInvalidPowTest
from p2p_headers_large_proofs import AnnouncementPeer
from p2p_headers_size_limit import LEGACY_PROTO_VERSION, SIZE_HEADERS_LIMIT_VERSION, SizeLimitPeer

LIMIT = 10 << 20
HARD_CAP = 16 << 20
HEADERS_LIMIT = 32 << 20
BLOCK_LIMIT = 40_000_000
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"
BLOCK_TYPES = ["block", "blocktxn", "cmpctblock"]
LARGE_BLOCK_TIMEOUT = 300


class RawMessage:
    def __init__(self, msgtype, data):
        self.msgtype = msgtype.encode()
        self.data = data

    def serialize(self):
        return self.data

    def __repr__(self):
        return f"RawMessage({self.msgtype}, {len(self.data)} bytes)"


class LargeMessagesTest(DigiByteTestFramework):
    create_auxpow_block = AuxpowInvalidPowTest.create_auxpow_block
    attach_auxpow = AuxpowInvalidPowTest.attach_auxpow

    def set_test_params(self):
        self.num_nodes = 6
        self.setup_clean_chain = True
        # What it reads in the logs is V1's. The V2 cases are in net_tests.
        self.options.v2transport = False
        self.extra_args = [[], ["-whitelist=noban@127.0.0.1"], [], [], [], []]
        self.next_outbound = 0

    def setup_network(self):
        self.setup_nodes()

    def outbound(self, node, peer=None):
        """One outbound test peer at a time. Its index picks the port it listens on, p2p_port(MAX_NODES - 1 - index), so
        the indices stay small enough never to meet a node's own port, and are reused once the last peer is gone."""
        self.next_outbound = self.next_outbound % 4 + 1
        return node.add_outbound_p2p_connection(peer or P2PInterface(), p2p_idx=self.next_outbound, connection_type="outbound-full-relay")

    def assert_read(self, node, peer, msgtype, data):
        with node.assert_debug_log([f"received: {msgtype} ({len(data)} bytes)"], timeout=120):
            peer.send_message(RawMessage(msgtype, data))
            peer.sync_with_ping(timeout=120)

    def assert_not_read(self, node, peer, msgtype, size):
        with node.assert_debug_log([f"Not reading a message over the limit ({msgtype}, {size} bytes)"], unexpected_msgs=[f"received: {msgtype} ({size} bytes)", PUNISHED], timeout=120):
            peer.send_message(RawMessage(msgtype, bytes(size)))
            peer.sync_with_ping(timeout=120)
        assert peer.is_connected

    def heavy_block(self, node, witness_len):
        """A valid block, its size mostly witness of a version with no rules yet."""
        wallet = MiniWallet(node)
        wallet.rescan_utxos()
        funding = wallet.create_self_transfer()["tx"]
        funding.vout[0].scriptPubKey = CScript([OP_2, b"\x01" * 32])
        funding.rehash()
        spend = CTransaction()
        spend.vin = [CTxIn(COutPoint(funding.sha256, 0))]
        spend.vout = [CTxOut(funding.vout[0].nValue, CScript([OP_TRUE]))]
        spend.wit.vtxinwit = [CTxInWitness()]
        spend.wit.vtxinwit[0].scriptWitness.stack = [bytes(witness_len)]
        spend.rehash()
        best = node.getblock(node.getbestblockhash())
        block = create_block(int(best["hash"], 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1, txlist=[funding, spend])
        add_witness_commitment(block)
        block.hashMerkleRoot = block.calc_merkle_root()
        block.solve()
        return block

    def small_block(self, node):
        best = node.getblock(node.getbestblockhash())
        block = create_block(int(best["hash"], 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1)
        block.solve()
        return block

    def proof_block(self, node, padding):
        """A merge-mined block whose proof is that much larger than usual."""
        block = self.create_auxpow_block(node)
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, padding=padding))))
        return block

    def announce(self, node, peer, block):
        peer.send_message(msg_headers([CBlockHeader(block)]))
        peer.wait_for_getdata([block.sha256], timeout=30)

    def rss(self, node):
        with open(f"/proc/{node.process.pid}/status", encoding="utf8") as f:
            for line in f:
                if line.startswith("VmRSS"):
                    return int(line.split()[1]) // 1024

    def begin_message(self, node, peer, msgtype, size, sent):
        """Start a message of this size and send only the first bytes of it."""
        before = {p["id"]: p["bytesrecv"] for p in node.getpeerinfo()}
        peer.send_raw_message(peer.magic_bytes + msgtype.encode().ljust(12, b"\x00") + struct.pack("<I", size) + b"\x00" * 4 + bytes(sent))
        ids = set(before)
        self.wait_until(lambda: any(p["id"] in ids and p["bytesrecv"] - before[p["id"]] >= sent for p in node.getpeerinfo()), timeout=120)

    def who_arm(self, node, noban):
        self.log.info("Inbound peer: up to the limit a message is read, above it none is, and the peer stays connected")
        peer = node.add_p2p_connection(P2PInterface())
        self.assert_read(node, peer, "unknownmsg", bytes(LIMIT))
        for msgtype in ["unknownmsg", "tx", "headers"] + BLOCK_TYPES:
            self.assert_not_read(node, peer, msgtype, LIMIT + 1)
        node.disconnect_p2ps()

        self.log.info("A peer the node chose: headers are read, nothing else is unasked")
        peer = self.outbound(node)
        self.assert_read(node, peer, "headers", bytes(HEADERS_LIMIT))
        self.assert_not_read(node, peer, "headers", HEADERS_LIMIT + 1)
        for msgtype in ["unknownmsg", "tx"] + BLOCK_TYPES:
            self.assert_not_read(node, peer, msgtype, LIMIT + 1)
        node.disconnect_p2ps()

        self.log.info("A peer with NoBan: headers and block messages are read, up to the largest real block; nothing else")
        peer = noban.add_p2p_connection(P2PInterface())
        self.assert_read(noban, peer, "headers", bytes(HEADERS_LIMIT))
        self.assert_not_read(noban, peer, "headers", HEADERS_LIMIT + 1)
        self.assert_read(noban, peer, "blocktxn", bytes(LIMIT + 1))
        self.assert_not_read(noban, peer, "blocktxn", BLOCK_LIMIT + 1)
        self.assert_not_read(noban, peer, "tx", LIMIT + 1)
        noban.disconnect_p2ps()

    def asked_arm(self, node):
        for name, make_peer in [("An inbound peer", lambda: node.add_p2p_connection(P2PInterface())), ("A peer the node chose", lambda: self.outbound(node))]:
            self.log.info(f"{name}: a block over the limit is read only while the node is waiting on that peer for a block")
            peer = make_peer()
            tip = node.getbestblockhash()
            block = self.heavy_block(node, LIMIT + 1000)
            size = len(block.serialize())
            with node.assert_debug_log([f"Not reading a message over the limit (block, {size} bytes)"], unexpected_msgs=[PUNISHED], timeout=60):
                peer.send_message(msg_block(block))
                peer.sync_with_ping()
            assert_equal(node.getbestblockhash(), tip)
            self.announce(node, peer, block)
            self.assert_not_read(node, peer, "block", BLOCK_LIMIT + 1)
            assert_equal(node.getbestblockhash(), tip)
            with node.assert_debug_log([f"received: block ({size} bytes)"], unexpected_msgs=[PUNISHED], timeout=60):
                peer.send_message(msg_block(block))
                peer.sync_with_ping(timeout=120)
            assert_equal(node.getbestblockhash(), block.hash)
            self.log.info(f"{name}: delivered, so the next one is not read")
            self.assert_not_read(node, peer, "block", LIMIT + 1)
            node.disconnect_p2ps()

    def memory_arm(self, node):
        if not os.path.exists(f"/proc/{node.process.pid}/status"):
            self.log.warning("No /proc here: not measuring what the node holds")
            return
        self.log.info("Peers that begin a message over the limit make the node hold nothing")
        peers = [node.add_p2p_connection(P2PInterface()) for _ in range(5)]
        start = self.rss(node)
        for peer in peers:
            self.begin_message(node, peer, "block", 31_000_000, 30_000_000)
        assert self.rss(node) - start < 20, "the node held what it does not read"
        node.disconnect_p2ps()

        self.log.info("A message begun by a peer the node stops waiting on is dropped at once, and the peer stays")
        asked = node.add_p2p_connection(P2PInterface())
        other = node.add_p2p_connection(P2PInterface())
        block = self.small_block(node)
        self.announce(node, asked, block)
        start = self.rss(node)
        self.begin_message(node, asked, "block", 31_000_000, 30_000_000)
        time.sleep(1)
        held = self.rss(node)
        assert held - start > 20, "the message being read was not held"
        with node.assert_debug_log(["Not reading a message over the limit (block, 31000000 bytes)"], unexpected_msgs=[PUNISHED], timeout=60):
            other.send_message(msg_block(block))
            other.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        time.sleep(1)
        assert held - self.rss(node) > 20, "the message was not dropped"
        asked.send_raw_message(bytes(1_000_000))
        asked.sync_with_ping()
        assert asked.is_connected
        node.disconnect_p2ps()

    def assert_punished(self, node, peer, msgtype, data, *, reason=PUNISHED):
        with node.assert_debug_log([reason, PUNISHED], timeout=120):
            peer.send_message(RawMessage(msgtype, data))
            peer.wait_for_disconnect(timeout=120)

    def penalty_arm(self, node):
        self.log.info("A malformed message up to the limit: no penalty, as on Bitcoin Core")
        peer = node.add_p2p_connection(P2PInterface())
        junk = bytes(80) + ser_compact_size(LIMIT)
        with node.assert_debug_log(["Exception"], unexpected_msgs=[PUNISHED], timeout=60):
            peer.send_message(RawMessage("block", junk + bytes(LIMIT - len(junk))))
            peer.sync_with_ping()
        assert peer.is_connected
        node.disconnect_p2ps()

        self.log.info("A large malformed message: the peer is cut off, a peer the node chose as well")
        block = self.small_block(node)
        peer = node.add_p2p_connection(P2PInterface())
        self.announce(node, peer, block)
        junk = block.serialize()[:80] + ser_compact_size(LIMIT)
        self.assert_punished(node, peer, "block", junk + bytes(LIMIT + 1 - len(junk)))
        peer = self.outbound(node)
        version = struct.pack("<i", BLOCK_VERSION_AUXPOW | 0x20000000)
        truncated = ser_compact_size(1) + version + bytes(76) + struct.pack("<i", 1) + ser_compact_size(1) + bytes(36) + ser_compact_size(LIMIT * 2)
        self.assert_punished(node, peer, "headers", truncated + bytes(LIMIT + 1 - len(truncated)))
        node.disconnect_p2ps()

        self.log.info("A large blocktxn for a block not expected, held or not: a late reply, no penalty, as on Bitcoin Core")
        block = self.small_block(node)
        peer = node.add_p2p_connection(P2PInterface())
        self.announce(node, peer, block)
        for blockhash in [12345, int(node.getbestblockhash(), 16)]:
            late = BlockTransactions(blockhash, [])
            with node.assert_debug_log(["for block we weren't expecting"], unexpected_msgs=[PUNISHED], timeout=60):
                peer.send_message(RawMessage("blocktxn", late.serialize() + bytes(LIMIT + 1)))
                peer.sync_with_ping()
            assert peer.is_connected
        node.disconnect_p2ps()

        self.log.info("A large blocktxn that does not rebuild may be a collision with the mempool: no penalty, and the node asks for the block")
        wallet = MiniWallet(node)
        wallet.rescan_utxos()
        tx = wallet.create_self_transfer()["tx"]
        best = node.getblock(node.getbestblockhash())
        block = create_block(int(best["hash"], 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1, txlist=[tx])
        add_witness_commitment(block)
        block.hashMerkleRoot = block.calc_merkle_root()
        block.solve()
        peer = node.add_p2p_connection(P2PInterface())
        self.announce(node, peer, block)
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=True)
        peer.send_message(msg_cmpctblock(compact.to_p2p()))
        peer.wait_until(lambda: "getblocktxn" in peer.last_message, timeout=30)
        wrong = CTransaction()
        wrong.vin = [CTxIn(COutPoint(1, 0))]
        wrong.vout = [CTxOut(1, CScript([OP_TRUE]))]
        wrong.wit.vtxinwit = [CTxInWitness()]
        wrong.wit.vtxinwit[0].scriptWitness.stack = [bytes(LIMIT + 1000)]
        wrong.rehash()
        answer = msg_blocktxn()
        answer.block_transactions = BlockTransactions(block.sha256, [wrong])
        peer.last_message.pop("getdata", None)
        with node.assert_debug_log([f"received: blocktxn ({len(answer.serialize())} bytes)"], unexpected_msgs=[PUNISHED], timeout=60):
            peer.send_message(answer)
            peer.wait_for_getdata([block.sha256], timeout=30)
        assert peer.is_connected
        peer.send_message(msg_block(block))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

        self.log.info("A large compact block that does not rebuild: no penalty, and the node asks for the block, as on Bitcoin Core")
        block = self.small_block(node)
        peer = node.add_p2p_connection(P2PInterface())
        self.announce(node, peer, block)
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=True)
        wrong = CTransaction()
        wrong.vin = [CTxIn(COutPoint(1, 0))]
        wrong.vout = [CTxOut(1, CScript([OP_TRUE]))]
        wrong.wit.vtxinwit = [CTxInWitness()]
        wrong.wit.vtxinwit[0].scriptWitness.stack = [bytes(LIMIT + 1000)]
        wrong.rehash()
        compact.prefilled_txn[0].tx = wrong
        data = msg_cmpctblock(compact.to_p2p()).serialize()
        assert len(data) > LIMIT
        peer.last_message.pop("getdata", None)
        with node.assert_debug_log([f"received: cmpctblock ({len(data)} bytes)"], unexpected_msgs=[PUNISHED], timeout=60):
            peer.send_message(RawMessage("cmpctblock", data))
            peer.wait_for_getdata([block.sha256], timeout=30)
        assert peer.is_connected
        peer.send_message(msg_block(block))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

    def proof_with_witness(self, block, witness_len):
        """The header and proof of a merge-mined block, with a witness added to the proof's coinbase, and the rest."""
        proof = block.auxpow.serialize()
        whole = block.serialize()
        assert_equal(whole[80:80 + len(proof)], proof)
        coinbase = block.auxpow.coinbaseTx
        plain = coinbase.serialize_without_witness()
        assert proof.startswith(plain)
        coinbase.wit.vtxinwit = [CTxInWitness()]
        coinbase.wit.vtxinwit[0].scriptWitness.stack = [bytes(witness_len)]
        fat = coinbase.serialize_with_witness()
        coinbase.wit.vtxinwit = []
        return whole[:80] + fat + proof[len(plain):], whole[80 + len(proof):]

    def assert_taken_unpunished(self, node, peer, msgtype, data):
        with node.assert_debug_log([f"received: {msgtype} ({len(data)} bytes)"], unexpected_msgs=[PUNISHED], timeout=120):
            peer.send_message(RawMessage(msgtype, data))
            peer.sync_with_ping(timeout=120)
        assert peer.is_connected

    def witness_in_proof_arm(self, node):
        self.log.info("A witness in a proof, in a block, a compact block and a headers message: dropped on reading, what it carries is taken, and the peer stays")
        block = self.create_auxpow_block(node)
        self.attach_auxpow(block, ok=True)
        peer = node.add_p2p_connection(P2PInterface())
        self.announce(node, peer, block)
        head, rest = self.proof_with_witness(block, 100)
        self.assert_taken_unpunished(node, peer, "block", head + rest)
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

        block = self.create_auxpow_block(node)
        self.attach_auxpow(block, ok=True)
        peer = node.add_p2p_connection(P2PInterface())
        self.announce(node, peer, block)
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=False)
        data = msg_cmpctblock(compact.to_p2p()).serialize()
        head, _ = self.proof_with_witness(block, 100)
        self.assert_taken_unpunished(node, peer, "cmpctblock", head + data[80 + len(block.auxpow.serialize()):])
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

        block = self.create_auxpow_block(node)
        self.attach_auxpow(block, ok=True)
        peer = node.add_p2p_connection(P2PInterface())
        head, _ = self.proof_with_witness(block, 100)
        self.assert_taken_unpunished(node, peer, "headers", ser_compact_size(1) + head + ser_compact_size(0))
        assert_equal(node.getblockheader(block.hash)["hash"], block.hash)
        node.disconnect_p2ps()
        self.generate(node, 1, sync_fun=self.no_op)

    def proof_blocks(self, node, paddings):
        """Merge-mined blocks with proofs that much larger than usual, one on the other, each taken by the node."""
        blocks = []
        for padding in paddings:
            block = self.proof_block(node, padding)
            assert_equal(node.submitblock(block.serialize().hex()), None)
            assert_equal(node.getbestblockhash(), block.hash)
            blocks.append(block)
        return blocks

    def no_penalty_arm(self, node):
        self.log.info("A headers message over the limit with nothing new, from a peer the node chose: read, and no penalty")
        blocks = self.proof_blocks(node, [LIMIT // 2] * 2)
        data = msg_headers([CBlockHeader(block) for block in blocks]).serialize()
        assert len(data) > LIMIT
        peer = self.outbound(node)
        self.assert_taken_unpunished(node, peer, "headers", data)
        node.disconnect_p2ps()

    def announcement_peer(self, node, fork, outbound):
        """A peer that asked for announcements as headers, and that the node knows has the shorter chain."""
        peer = AnnouncementPeer(SIZE_HEADERS_LIMIT_VERSION)
        peer = self.outbound(node, peer) if outbound else node.add_p2p_connection(peer)
        peer.get_served_headers([fork])
        peer.send_and_ping(msg_sendheaders())
        peer.last_headers = None
        return peer

    def announce_arm(self, node):
        self.log.info("Blocks announced at once, over the limit together: an inv to a peer the node connected to, headers to one that connected to it")
        fork = node.getbestblockhash()
        height = node.getblockcount()
        blocks = self.proof_blocks(node, [LIMIT // 2] * 2)
        hashes = [block.hash for block in blocks]
        assert LIMIT < len(msg_headers([CBlockHeader(block) for block in blocks]).serialize()) < HARD_CAP
        node.invalidateblock(hashes[0])
        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getblockcount(), height + 1)
        chosen = self.announcement_peer(node, fork, outbound=True)
        inbound = self.announcement_peer(node, fork, outbound=False)
        node.reconsiderblock(hashes[0])
        assert_equal(node.getbestblockhash(), hashes[-1])
        chosen.wait_until(lambda: chosen.announced_by_inv, timeout=60)
        assert_equal(chosen.announced_by_inv, [int(hashes[-1], 16)])
        assert_equal(chosen.last_headers, None)
        inbound.wait_until(lambda: inbound.last_headers is not None, timeout=60)
        for header in inbound.last_headers:
            header.rehash()
        assert_equal([header.hash for header in inbound.last_headers], hashes)
        assert_equal(inbound.announced_by_inv, [])
        node.disconnect_p2ps()

    def relay_arm(self, a, b):
        self.log.info("Two real nodes relay blocks over the limit, both ways")
        self.connect_nodes(a.index, b.index)
        self.generate(MiniWallet(a), 110, sync_fun=lambda: self.sync_blocks([a, b]))
        for miner in [a, b]:
            block = self.heavy_block(miner, LIMIT + 1000)
            assert_equal(miner.submitblock(block.serialize().hex()), None)
            self.sync_blocks([a, b], timeout=120)
            assert_equal(a.getbestblockhash(), block.hash)
        for miner, other in [(a, b), (b, a)]:
            self.largest_relayed(miner, other)
            self.largest_fetched(a, b, miner, other)
        assert_equal(len(a.getpeerinfo()), 1)

    def give_block(self, node, block):
        """For a block whose hex is too large for submitblock."""
        peer = node.add_p2p_connection(P2PInterface())
        self.announce(node, peer, block)
        peer.send_message(msg_block(block))
        peer.sync_with_ping(timeout=LARGE_BLOCK_TIMEOUT)
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

    def largest_relayed(self, miner, other):
        self.log.info(f"A block near the largest real one: node {other.index} gets it from node {miner.index} as it is found")
        block = self.heavy_block(miner, BLOCK_LIMIT - 10_000)
        with other.assert_debug_log([f"new best={block.hash}"], unexpected_msgs=["over the limit", PUNISHED], timeout=LARGE_BLOCK_TIMEOUT):
            self.give_block(miner, block)
            self.sync_blocks([miner, other], timeout=LARGE_BLOCK_TIMEOUT)

    def largest_fetched(self, a, b, miner, other):
        self.log.info(f"A block near the largest real one: node {other.index} comes back and fetches it from node {miner.index}")
        self.disconnect_nodes(a.index, b.index)
        self.generate(miner, 1, sync_fun=self.no_op)
        block = self.heavy_block(miner, BLOCK_LIMIT - 10_000)
        self.give_block(miner, block)
        with other.assert_debug_log([f"received: block ({len(block.serialize())} bytes)"], unexpected_msgs=["over the limit", PUNISHED], timeout=LARGE_BLOCK_TIMEOUT):
            self.connect_nodes(a.index, b.index)
            self.sync_blocks([miner, other], timeout=LARGE_BLOCK_TIMEOUT)

    def large_proof_arm(self, a, b, c):
        self.log.info("Blocks with proofs up to near the largest: announced by a peer that connected to the node, each header is read and the block fetched")
        # The first does not reach a batch's soft stop of 4 MiB alone, so a sync batch would hold both: over the limit.
        with b.assert_debug_log([], unexpected_msgs=["Not reading a message over the limit", PUNISHED], timeout=LARGE_BLOCK_TIMEOUT):
            blocks = self.proof_blocks(a, [3_900_000, 9_900_000])
            self.sync_blocks([a, b], timeout=LARGE_BLOCK_TIMEOUT)
        assert_equal(b.getbestblockhash(), blocks[-1].hash)
        assert_equal(len(a.getpeerinfo()), 1)

        self.log.info("A node with only inbound peers syncs past a header that would take a reply over the limit, one step per new block")
        height = a.getblockcount()
        with c.assert_debug_log([], unexpected_msgs=["Not reading a message over the limit", PUNISHED], timeout=LARGE_BLOCK_TIMEOUT):
            self.connect_nodes(a.index, c.index)
            self.wait_until(lambda: c.getblockchaininfo()["headers"] >= height - 1, timeout=120)
            assert_equal(c.getblockchaininfo()["headers"], height - 1)
            self.generate(a, 1, sync_fun=self.no_op)
            self.sync_blocks([a, c], timeout=LARGE_BLOCK_TIMEOUT)
        assert_equal(len(c.getpeerinfo()), 1)
        self.disconnect_nodes(a.index, c.index)

    def proof_block_sized(self, node, header_size):
        """A merge-mined block whose header, proof included, is exactly this many bytes."""
        probe = self.proof_block(node, 1_000_000)
        block = self.proof_block(node, 1_000_000 + header_size - len(CBlockHeader(probe).serialize()))
        assert_equal(len(CBlockHeader(block).serialize()), header_size)
        return block

    def reply_walk(self, node, peer):
        """Ask for headers as a peer would, from genesis to the tip. Returns each reply's size, the whole message counted."""
        tip = node.getblockcount()
        locator = node.getblockhash(0)
        served, sizes = 0, []
        while served < tip:
            headers = peer.get_served_headers([locator], timeout=120)  # an empty reply times this out
            sizes.append(len(msg_headers(headers).serialize()))
            served += len(headers)
            headers[-1].rehash()
            locator = headers[-1].hash
        assert_equal(served, tip)
        return sizes

    def reply_arm(self, node):
        self.log.info("A reply to a new peer the node connected to may be exactly what that peer reads; one byte more and it ends before the header that would pass it")
        for extra, count in [(0, 2), (1, 1)]:
            fork = node.getbestblockhash()
            first = self.proof_blocks(node, [1_000_000])[0]
            # One byte for the count of two headers, and one after each header for its transaction count.
            second = self.proof_block_sized(node, LIMIT + extra - len(CBlockHeader(first).serialize()) - 3)
            assert_equal(node.submitblock(second.serialize().hex()), None)
            assert_equal(len(msg_headers([CBlockHeader(first), CBlockHeader(second)]).serialize()), LIMIT + extra)
            peer = self.outbound(node, SizeLimitPeer(SIZE_HEADERS_LIMIT_VERSION))
            assert_equal(len(peer.get_served_headers([fork], timeout=120)), count)
            node.disconnect_p2ps()

        self.log.info("A new peer the node connected to walks the whole chain: every reply fits what it reads, and it reaches the tip")
        sizes = self.reply_walk(node, self.outbound(node, SizeLimitPeer(SIZE_HEADERS_LIMIT_VERSION)))
        assert max(sizes) <= LIMIT, f"a reply of {max(sizes)} bytes"
        node.disconnect_p2ps()

        self.log.info("A new peer that connected to the node, and a legacy peer it connected to, get replies over 10 MiB")
        for make_peer in [lambda: node.add_p2p_connection(SizeLimitPeer(SIZE_HEADERS_LIMIT_VERSION)), lambda: self.outbound(node, SizeLimitPeer(LEGACY_PROTO_VERSION))]:
            sizes = self.reply_walk(node, make_peer())
            assert max(sizes) > LIMIT, f"no reply over the limit: {sizes}"
            node.disconnect_p2ps()

    def legacy_peer_arm(self, a, fresh):
        self.log.info("A batch over 32 MiB from a legacy peer is not read and the peer stays; a new block starts the node syncing from a new peer")
        peer = self.outbound(fresh, SizeLimitPeer(LEGACY_PROTO_VERSION))
        self.assert_not_read(fresh, peer, "headers", HEADERS_LIMIT + 1)
        assert_equal(fresh.getblockchaininfo()["headers"], 0)
        self.connect_nodes(fresh.index, a.index)
        self.generate(a, 1, sync_fun=self.no_op)
        self.sync_blocks([a, fresh], timeout=120)
        assert peer.is_connected
        fresh.disconnect_p2ps()

    def run_test(self):
        node, noban, a, b, c, fresh = self.nodes
        self.generate(MiniWallet(node), 120, sync_fun=self.no_op)
        self.who_arm(node, noban)
        self.asked_arm(node)
        self.memory_arm(node)
        self.penalty_arm(node)
        self.witness_in_proof_arm(node)
        self.no_penalty_arm(node)
        self.announce_arm(node)
        self.reply_arm(node)
        self.relay_arm(a, b)
        self.large_proof_arm(a, b, c)
        self.legacy_peer_arm(a, fresh)


if __name__ == '__main__':
    LargeMessagesTest().main()
