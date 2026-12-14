#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Block races: a peer is not punished for what a race leaves behind.

Two blocks often compete at one height on this network. The peers on the losing side then send headers, compact
blocks, block transactions and blocks for a block that ended up stale, or that the node has stopped waiting for. Such
a peer did nothing wrong. In every scenario the test asserts that the peers stay connected to node 2 and that no
Misbehaving line in node 2's log names them. Node 0 and node 1 are manual connections of node 2, which it never cuts
off for misbehaving, so for them the log is what shows a penalty. Every wait has a time limit.

Node 2 is connected to node 0 and node 1. Node 0 and node 1 are never connected to each other.

A   Headers race. Node 0 and node 1 each mine a block at one height. Node 2 learns of both by headers announcements.
    Node 0 is held back, so node 2 takes node 1's block first; node 0's arrives later and is stale. Node 0 then mines
    the next block and node 2 reorgs to it. Node 2 has asked both miners for headers announcements, and runs with
    -blocksonly here: with it a node never asks a peer for compact blocks, so both announcements are headers.
B   Compact-block race. As A, but both miners are high-bandwidth compact-block peers of node 2, and each block holds a
    transaction node 2 has not seen, so both blocks reach node 2 by cmpctblock, getblocktxn and blocktxn.
C1  A test peer that node 2 picked as a high-bandwidth peer announces a block by cmpctblock. Node 2 asks it for the
    missing transactions; the peer holds the reply back. Node 0 relays the block to node 2. Then the peer sends its
    blocktxn, now late. Node 2 reads it and ignores it.
C2  As C1, with a blocktxn over 10 MiB, the most node 2 reads from a peer it is not waiting on for a block. Node 2
    skips it unread.
D1  A test peer announces a block by headers and node 2 asks it for the whole block. Node 0 relays the block first.
    Then the peer sends the block, now late. Node 2 reads it.
D2  As D1, with a block over 10 MiB. Node 2 skips it unread.
C3  As C2, but instead of node 0 relaying the block, node 2's operator asks the same peer for the whole block with
    getblockfrompeer, which drops every earlier request for that block. The late blocktxn then arrives for a block
    node 2 is no longer waiting on by compact block and does not hold. Node 2 still waits on the peer for the whole
    block, so it reads the blocktxn and ignores it. The peer then sends the block.

In C and D the test shows the message is late: before it, getpeerinfo "inflight" shows that node 2 stopped waiting on
the peer for the block (in C3, a getdata shows that node 2 asked the peer for the whole block, and "inflight" that it
waits on the peer for that block alone). After it, the test asserts the way node 2 dealt with it: read (counted under
its own type, and the line for that path is logged) or skipped unread (counted under *other*, and the skip is logged).

At the end a control peer sends something that is punished. The test asserts that its Misbehaving line is found by
its id and that the not-punished check fails for it, so the log matching and that check are shown to work.

With --v2transport, node 2's links to node 0 and node 1 are V2, and the test asserts it; the races of A and B and
node 0's relays then run over V2. The test peers of C and D still speak V1: the test framework's V2 peer encrypts in
plain Python, too slowly for these messages of 10 MB and more.

The test stops node processes with SIGSTOP and finds them in /proc, so it runs on Linux only. --scenario takes one
name or several, comma separated; the default, all, runs every scenario in the order above.
"""
import argparse
import os
import re
import signal
import time

from test_framework.authproxy import JSONRPCException
from test_framework.blocktools import add_witness_commitment, create_block, create_coinbase
from test_framework.messages import (
    MSG_BLOCK,
    MSG_CMPCT_BLOCK,
    MSG_TYPE_MASK,
    MSG_WITNESS_FLAG,
    BlockTransactions,
    BlockTransactionsRequest,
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
    msg_getblocktxn,
    msg_headers,
    msg_ping,
    msg_sendcmpct,
)
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.script import CScript, OP_2, OP_TRUE
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# MAX_UNASKED_MESSAGE_LENGTH in src/net.h: above it, node 2 reads a block, blocktxn or cmpctblock only from a peer it
# waits on for a block, or a NoBan peer. The large cases send messages bigger than this.
LARGE = 10 << 20
LARGE_WITNESS = LARGE + 50_000
SMALL_WITNESS = 100
WAIT = 60
LARGE_WAIT = 180
# All three Misbehaving log lines in net_processing.cpp start "Misbehaving: peer=%d (". The id is compared as a
# number, so peer=1 never matches peer=12.
MISBEHAVING = re.compile(r"Misbehaving: peer=(\d+) \(")
ALL = ["A", "B", "C1", "C2", "D1", "D2", "C3"]


def scenario_list(text):
    names = []
    for name in text.split(","):
        name = name.strip()
        if name == "all":
            names += ALL
        elif name in ALL:
            names.append(name)
        else:
            raise argparse.ArgumentTypeError(f"unknown scenario {name!r}: choose all, or any of {', '.join(ALL)}")
    return names


def proc_state(pid):
    """The process's state letter from /proc, or None when the process is gone."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as f:
            return f.read().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return None


def proc_tree(pid):
    """The process and every process below it, in case the node runs under a wrapper that forks."""
    children = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", encoding="ascii", errors="replace") as f:
                ppid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(ppid, []).append(int(entry))
    tree, todo = [], [pid]
    while todo:
        p = todo.pop()
        tree.append(p)
        todo.extend(children.get(p, []))
    return tree


class LogWindow:
    """A node's debug log from the moment this is made, read as bytes so that the start is exact."""

    def __init__(self, node):
        self.path = node.debug_log_path
        self.start = os.path.getsize(self.path)

    def lines(self):
        with open(self.path, "rb") as f:
            f.seek(self.start)
            return f.read().decode("utf-8", errors="replace").splitlines()

    def misbehaving(self, peer_id):
        """Every Misbehaving line that names exactly this peer id."""
        found = []
        for line in self.lines():
            m = MISBEHAVING.search(line)
            if m and int(m.group(1)) == peer_id:
                found.append(line)
        return found

    def about(self, peer_id, *words):
        """Lines that name this peer id and hold one of the words: what explains a disconnect, or shows a path."""
        named = re.compile(rf"[Pp]eer[= ]{peer_id}(?!\d)")
        return [line for line in self.lines() if named.search(line) and any(w in line for w in words)]


class RacePeer(P2PInterface):
    """A peer that serves only the blocks put in self.blocks. Anything else node 2 asks for is left unanswered, so
    the test can send the answer when it chooses: late."""

    def __init__(self):
        super().__init__()
        self.blocks = {}
        self.high_bandwidth = False

    def on_inv(self, message):
        pass

    def on_sendcmpct(self, message):
        # Node 2 sends sendcmpct(0) after the handshake, and sendcmpct(1) when it picks this peer as high-bandwidth.
        self.high_bandwidth = message.announce

    def on_getdata(self, message):
        for inv in message.inv:
            block = self.blocks.get(inv.hash)
            if block is None:
                continue
            if inv.type == MSG_CMPCT_BLOCK:
                compact = HeaderAndShortIDs()
                compact.initialize_from_block(block, use_witness=True)
                self.send_message(msg_cmpctblock(compact.to_p2p()))
            elif (inv.type & MSG_TYPE_MASK) == MSG_BLOCK:
                self.send_message(msg_block(block))


class BlockRaceTest(DigiByteTestFramework):
    def add_options(self, parser):
        parser.add_argument("--scenario", dest="scenarios", type=scenario_list, default="all",
                            help=f"one or more of {', '.join(ALL)}, comma separated, or all")

    def skip_test_if_missing_module(self):
        # pause() stops node processes with SIGSTOP and finds them in /proc.
        self.skip_if_platform_not_linux()

    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True
        # Regtest already sets -dandelion=0 (init.cpp's parameter interaction); set it here so the test does not
        # depend on that default.
        self.extra_args = [["-dandelion=0"] for _ in range(self.num_nodes)]
        self.paused = {}
        self.blocksonly = False
        self.ping_nonce = 0x0dd00000

    def setup_network(self):
        self.setup_nodes()

    # Peers and counters

    def peer_id(self, node, other):
        """The id a node gives its connection to another test node."""
        ids = [p["id"] for p in node.getpeerinfo() if f"testnode{other.index}" in p["subver"]]
        assert_equal(len(ids), 1)
        return ids[0]

    def test_peer_id(self, node, peer):
        """The id a node gives a test peer, found the way add_p2p_connection finds it: by the peer's own address."""
        host, port = peer._transport.get_extra_info("socket").getsockname()[:2]
        ids = [p["id"] for p in node.getpeerinfo() if p["addr"] == f"{host}:{port}"]
        assert_equal(len(ids), 1)
        return ids[0]

    def entry(self, node, peer_id):
        """getpeerinfo for one peer, or None when it is not connected."""
        return next((p for p in node.getpeerinfo() if p["id"] == peer_id), None)

    def count(self, node, peer_id, direction, msgtype):
        """Bytes of one message type a node sent to ("sent") or received from ("recv") a peer."""
        entry = self.entry(node, peer_id)
        assert entry is not None, f"peer={peer_id} is not connected to node {node.index}"
        return entry[f"bytes{direction}_per_msg"].get(msgtype, 0)

    def inflight(self, node, peer_id):
        """The heights of the blocks a node waits on this peer for: getpeerinfo "inflight", filled from the peer's
        vBlocksInFlight (GetNodeStateStats in net_processing.cpp)."""
        entry = self.entry(node, peer_id)
        assert entry is not None, f"peer={peer_id} is not connected to node {node.index}"
        return entry["inflight"]

    def poll(self, predicate, timeout):
        """As wait_until, but answers whether the predicate came true instead of failing."""
        end = time.time() + timeout * self.options.timeout_factor
        while time.time() < end:
            if predicate():
                return True
            time.sleep(0.05)
        return predicate()

    def has_data(self, node, blockhash):
        try:
            return node.getblockheader(blockhash)["nTx"] > 0
        except JSONRPCException:
            return False

    # Pausing a node

    def pause(self, node):
        """Stop the node's process. What peers send it waits in its socket until it resumes."""
        pids = proc_tree(node.process.pid)
        self.paused[node.index] = pids
        for pid in pids:
            try:
                os.kill(pid, signal.SIGSTOP)
            except ProcessLookupError:
                pass
        self.wait_until(lambda: all(proc_state(pid) in ("T", "t", None) for pid in pids), timeout=10)

    def resume(self, node):
        for pid in self.paused.pop(node.index, []):
            try:
                os.kill(pid, signal.SIGCONT)
            except OSError:
                pass

    # Node 2's settings and its relations with the miners

    def connect_node2(self):
        self.connect_nodes(2, 0)
        self.connect_nodes(2, 1)
        self.sync_blocks(self.nodes, timeout=2 * WAIT)
        # So that a run with --v2transport cannot quietly run over V1.
        want = "v2" if self.options.v2transport else "v1"
        for miner in self.nodes[:2]:
            assert_equal(self.entry(self.nodes[2], self.peer_id(self.nodes[2], miner))["transport_protocol_type"], want)

    def configure_node2(self, blocksonly):
        """Restart node 2 with or without -blocksonly, unless it already runs that way."""
        if self.blocksonly == blocksonly:
            return
        node2 = self.nodes[2]
        args = [a for a in node2.extra_args if not a.startswith("-blocksonly")]
        self.restart_node(2, extra_args=args + (["-blocksonly=1"] if blocksonly else []))
        self.blocksonly = blocksonly
        self.connect_node2()

    def ensure_sendheaders(self, miner):
        """Node 2 has asked the miner for headers announcements (BIP 130), and the miner has the request. Node 2 asks
        once it knows a block of the miner's, so the miner mines one when needed."""
        node2 = self.nodes[2]

        def done():
            asked = self.count(node2, self.peer_id(node2, miner), "sent", "sendheaders")
            got = self.count(miner, self.peer_id(miner, node2), "recv", "sendheaders")
            return asked > 0 and got > 0
        if not done():
            self.generate(miner, 1, sync_fun=lambda: self.sync_blocks(self.nodes, timeout=WAIT))
            self.wait_until(done, timeout=WAIT)

    def high_bandwidth(self, miner):
        node2 = self.nodes[2]
        return (self.entry(node2, self.peer_id(node2, miner))["bip152_hb_to"]
                and self.entry(miner, self.peer_id(miner, node2))["bip152_hb_from"])

    def ensure_high_bandwidth(self, miners):
        """Node 2 has picked each miner as a high-bandwidth compact-block peer (BIP 152), and the miner knows it. Node
        2 picks a peer that gives it a new block, up to three, dropping the oldest, so a miner mines one when needed."""
        for _ in range(4):
            missing = [m for m in miners if not self.high_bandwidth(m)]
            if not missing:
                return
            for miner in missing:
                self.generate(miner, 1, sync_fun=lambda: self.sync_blocks(self.nodes, timeout=WAIT))
                self.poll(lambda: self.high_bandwidth(miner), WAIT)
        missing = [m.index for m in miners if not self.high_bandwidth(m)]
        assert not missing, f"node 2 did not pick node(s) {missing} as high-bandwidth compact-block peers"

    def peer_high_bandwidth(self, peer):
        with p2p_lock:
            return peer.high_bandwidth

    def make_high_bandwidth(self, peer):
        """Node 2 picks the test peer as a high-bandwidth peer, as it picks any peer that gives it a new block. Only
        then may the peer send it a cmpctblock unasked (BIP 152)."""
        node2 = self.nodes[2]
        for _ in range(3):
            best = node2.getblock(node2.getbestblockhash())
            block = create_block(int(best["hash"], 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1)
            block.solve()
            with p2p_lock:
                peer.blocks[block.sha256] = block
            peer.send_message(msg_headers([CBlockHeader(block)]))
            self.wait_until(lambda: node2.getbestblockhash() == block.hash, timeout=WAIT)
            if self.poll(lambda: self.peer_high_bandwidth(peer), 10):
                break
        assert self.peer_high_bandwidth(peer), "node 2 did not pick the test peer as a high-bandwidth peer"
        self.sync_blocks(self.nodes, timeout=WAIT)

    # Blocks

    def mine(self, node, tx_hex=None):
        """One block on the node's tip. With tx_hex, the block holds that transaction, which is in no mempool."""
        if tx_hex is None:
            return self.generate(node, 1, sync_fun=self.no_op)[0]
        return self.generateblock(node, output=node.get_deterministic_priv_key().address, transactions=[tx_hex],
                                  sync_fun=self.no_op)["hash"]

    def race_block(self, node, witness_len):
        """A valid block on the node's tip, built as p2p_large_messages.py's heavy_block builds one: two transactions
        no node has seen, one paying to a witness version with no rules yet, one spending it with one witness item
        of witness_len bytes."""
        wallet = MiniWallet(node)
        funding = wallet.create_self_transfer(confirmed_only=True)["tx"]
        funding.vout[0].scriptPubKey = CScript([OP_2, b"\x01" * 32])
        funding.rehash()
        spend = CTransaction()
        spend.vin = [CTxIn(COutPoint(funding.sha256, 0))]
        spend.vout = [CTxOut(funding.vout[0].nValue, CScript([OP_TRUE]))]
        spend.wit.vtxinwit = [CTxInWitness()]
        spend.wit.vtxinwit[0].scriptWitness.stack = [bytes(witness_len)]
        spend.rehash()
        best = node.getblock(node.getbestblockhash())
        block = create_block(int(best["hash"], 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1,
                             txlist=[funding, spend])
        add_witness_commitment(block)
        block.hashMerkleRoot = block.calc_merkle_root()
        block.solve()
        return block

    def relay_from_node0(self, block):
        """Node 0, a high-bandwidth compact-block peer of node 2, gets the block and relays it to node 2 by cmpctblock,
        getblocktxn and blocktxn."""
        node0, _, node2 = self.nodes
        n0 = self.peer_id(node2, node0)
        before = self.entry(node2, n0)
        assert_equal(node0.submitblock(block.serialize().hex()), None)
        self.wait_until(lambda: node2.getbestblockhash() == block.hash, timeout=LARGE_WAIT)
        after = self.entry(node2, n0)
        for direction, msgtype in [("recv", "cmpctblock"), ("sent", "getblocktxn"), ("recv", "blocktxn")]:
            key = f"bytes{direction}_per_msg"
            assert after[key].get(msgtype, 0) > before[key].get(msgtype, 0), \
                f"node 0 did not relay the block by compact block: no {msgtype} {direction}"

    # Checks

    def send_late(self, peer, peer_id, message, msgtype, size, read_line, expect):
        """Send a late message, then wait until node 2 has dealt with it: it answers a ping sent after it, or it
        drops the peer. If the peer is still there, node 2 dealt with it the expected way, each way with its own
        counter and its own log line, in a log window opened just before the send:
        - "read": the message's bytes count under msgtype, and a line matching read_line is logged;
        - "skipped": unread, its bytes count under *other* (CNode::ReceiveMsgBytes in net.cpp), and the skip is logged.
        A dropped peer is left to assert_unpunished, which then fails."""
        node2 = self.nodes[2]
        entry = self.entry(node2, peer_id)
        assert entry is not None, f"the test peer (peer={peer_id}) left node 2 before its late {msgtype}"
        before = {key: entry["bytesrecv_per_msg"].get(key, 0) for key in (msgtype, "*other*")}
        late = LogWindow(node2)
        peer.send_message(message)
        self.ping_nonce += 1
        nonce = self.ping_nonce
        try:
            peer.send_message(msg_ping(nonce=nonce))
        except IOError:
            pass
        peer.wait_until(lambda: not peer.is_connected or (peer.last_message.get("pong") is not None
                                                          and peer.last_message["pong"].nonce == nonce),
                        timeout=LARGE_WAIT, check_connected=False)
        entry = self.entry(node2, peer_id)
        if entry is None:
            self.log.info(f"Node 2 dropped the test peer after its late {msgtype}: "
                          f"{late.about(peer_id, 'expecting', 'Not reading', 'Misbehaving', 'isconnect')}")
            return
        read = entry["bytesrecv_per_msg"].get(msgtype, 0) - before[msgtype]
        skipped = entry["bytesrecv_per_msg"].get("*other*", 0) - before["*other*"]
        if expect == "read":
            assert read >= size and skipped == 0, \
                f"node 2 did not read the late {msgtype} ({size} bytes): {read} bytes read, {skipped} skipped"
            pattern = read_line
        else:
            assert_equal(expect, "skipped")
            assert skipped >= size and read == 0, \
                f"node 2 did not skip the late {msgtype} ({size} bytes) unread: {read} bytes read, {skipped} skipped"
            pattern = re.escape(f"Not reading a message over the limit ({msgtype}, {size} bytes), peer={peer_id}")
            pattern += r"(?!\d)"
        lines = [line for line in late.lines() if re.search(pattern, line)]
        assert lines, f"node 2 {expect} the late {msgtype}, but logged no line matching {pattern!r}"
        self.log.info(f"Node 2 {expect} the late {msgtype}: {lines[0]}")

    def assert_unpunished(self, window, peers):
        """No Misbehaving line names any of these peers, and each is still connected to node 2."""
        node2 = self.nodes[2]
        connected = {p["id"] for p in node2.getpeerinfo()}
        for name, peer_id in peers.items():
            lines = window.misbehaving(peer_id)
            assert not lines, f"{name} (peer={peer_id}) was punished: {lines}"
            assert peer_id in connected, (f"{name} (peer={peer_id}) is no longer connected to node 2; its log: "
                                          f"{window.about(peer_id, 'isconnect', 'stalling', 'Timeout')}")
        others = [line for line in window.lines() if MISBEHAVING.search(line)]
        if others:
            self.log.info(f"Misbehaving lines naming other peers: {others}")

    # Scenarios

    def race(self, compact):
        """A or B. Node 2 is paused while node 0 mines, so node 0's announcement waits in node 2's socket; node 0 is
        paused before node 2 resumes, so node 2 asks node 0 for the block and waits; node 1 mines meanwhile, on the
        same parent, and node 2 takes node 1's block; node 0 resumes and its block reaches node 2, stale. Then node 0
        mines the next block and node 2 reorgs to node 0's chain."""
        node0, node1, node2 = self.nodes
        self.configure_node2(blocksonly=not compact)
        window = LogWindow(node2)
        if compact:
            self.ensure_high_bandwidth([node0, node1])
            wallet = MiniWallet(node0)
            txs = [wallet.create_self_transfer(confirmed_only=True)["hex"] for _ in range(3)]
        else:
            for miner in (node0, node1):
                self.ensure_sendheaders(miner)
            txs = [None] * 3
        self.sync_blocks(self.nodes, timeout=WAIT)
        miners = {"node 0": node0, "node 1": node1}
        ids = {name: self.peer_id(node2, m) for name, m in miners.items()}
        to_node2 = self.peer_id(node0, node2)
        announce, ask = ("cmpctblock", "getblocktxn") if compact else ("headers", "getdata")
        before = {name: self.entry(node2, ids[name]) for name in miners}
        announced = self.count(node0, to_node2, "sent", announce)
        asked = before["node 0"]["bytessent_per_msg"].get(ask, 0)

        self.log.info(f"Node 2 is paused; node 0 mines, and its {announce} waits for node 2; node 0 is paused")
        self.pause(node2)
        try:
            a0 = self.mine(node0, txs[0])
            assert self.poll(lambda: self.count(node0, to_node2, "sent", announce) > announced, WAIT), \
                f"node 0 did not announce its block to node 2 by {announce}"
            self.pause(node0)
        finally:
            self.resume(node2)
        try:
            self.log.info(f"Node 2 asks node 0 for the block ({ask}); node 1 mines a competing block")
            assert self.poll(lambda: self.count(node2, ids["node 0"], "sent", ask) > asked, WAIT), \
                f"node 2 did not ask node 0 for its block by {ask}"
            a1 = self.mine(node1, txs[1])
            self.wait_until(lambda: node2.getbestblockhash() == a1, timeout=WAIT)
        finally:
            self.resume(node0)
        self.log.info("Node 0 resumes and answers late: its block reaches node 2, which keeps node 1's")
        self.wait_until(lambda: self.has_data(node2, a0), timeout=WAIT)
        assert_equal(node0.getbestblockhash(), a0)
        assert_equal(node1.getbestblockhash(), a1)
        assert_equal(node2.getbestblockhash(), a1)

        after = {name: self.entry(node2, ids[name]) for name in miners}
        for name in miners:
            assert after[name] is not None, \
                f"{name} left node 2 during the race: {window.about(ids[name], 'isconnect', 'stalling', 'Timeout')}"

        def delta(name, direction, msgtype):
            key = f"bytes{direction}_per_msg"
            return after[name][key].get(msgtype, 0) - before[name][key].get(msgtype, 0)
        for name in miners:
            if compact:
                for direction, msgtype in [("recv", "cmpctblock"), ("sent", "getblocktxn"), ("recv", "blocktxn")]:
                    assert delta(name, direction, msgtype) > 0, f"the race did not use {msgtype} {direction} with {name}"
                # A failed rebuild falls back to asking for the whole block (READ_STATUS_FAILED in
                # net_processing.cpp).
                assert delta(name, "recv", "block") == 0, f"{name}'s block fell back to a whole block, not rebuilt"
            else:
                assert delta(name, "recv", "headers") > 0, f"{name} did not announce its block by headers"
                # Node 2 answers a block inv with getheaders, so an inv announcement would show here too. With
                # -blocksonly node 2's version message asks for no transactions (PushNodeVersion), so no inv at all
                # is expected.
                assert delta(name, "recv", "inv") == 0, f"{name} announced by inv, not headers"
                assert delta(name, "sent", "getheaders") == 0, f"node 2 asked {name} for headers during the race"
                assert_equal(delta(name, "recv", "cmpctblock"), 0)
                assert delta(name, "recv", "block") > 0, f"{name}'s block did not reach node 2 as a block"

        self.log.info("Node 0 mines the next block: node 2 reorgs to node 0's chain")
        tip = self.mine(node0, txs[2])
        self.wait_until(lambda: node2.getbestblockhash() == tip, timeout=WAIT)
        self.sync_blocks(self.nodes, timeout=WAIT)
        stale = {t["hash"]: t["status"] for t in node2.getchaintips()}.get(a1)
        assert stale in ("valid-fork", "valid-headers"), f"node 1's block is not a stale branch on node 2: {stale}"
        self.assert_unpunished(window, ids)

    def late_blocktxn(self, witness_len, expect, refetch=False):
        """C1, C2, or C3 with refetch."""
        node0, node1, node2 = self.nodes
        self.configure_node2(blocksonly=False)
        window = LogWindow(node2)
        peers = {"node 0": self.peer_id(node2, node0), "node 1": self.peer_id(node2, node1)}
        peer = node2.add_p2p_connection(RacePeer(), supports_v2_p2p=False)
        peer.send_and_ping(msg_sendcmpct(announce=False, version=2))
        peer_id = self.test_peer_id(node2, peer)
        peers["the test peer"] = peer_id
        self.make_high_bandwidth(peer)
        if not refetch:
            self.ensure_high_bandwidth([node0])
        self.sync_blocks(self.nodes, timeout=WAIT)
        block = self.race_block(node0, witness_len)

        self.log.info("The test peer announces a block by cmpctblock and holds back the blocktxn node 2 asks for")
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=True)
        with p2p_lock:
            peer.last_message.pop("getblocktxn", None)
        peer.send_message(msg_cmpctblock(compact.to_p2p()))
        peer.wait_until(lambda: "getblocktxn" in peer.last_message
                        and peer.last_message["getblocktxn"].block_txn_request.blockhash == block.sha256, timeout=WAIT)
        with p2p_lock:
            wanted = peer.last_message["getblocktxn"].block_txn_request.to_absolute()
        assert_equal(wanted, [1, 2])
        height = node2.getblockheader(block.hash)["height"]
        # Node 2 waits on the test peer for this block, and for nothing else.
        assert_equal(self.inflight(node2, peer_id), [height])
        reply = msg_blocktxn()
        reply.block_transactions = BlockTransactions(block.sha256, [block.vtx[i] for i in wanted])
        size = len(reply.serialize())
        if witness_len == LARGE_WITNESS:
            assert size > LARGE, f"the blocktxn is {size} bytes, not over {LARGE}"

        if refetch:
            self.log.info("Node 2's operator asks the same peer for the whole block: node 2 drops its compact request")
            node2.getblockfrompeer(block.hash, peer_id)
            peer.wait_for_getdata([block.sha256], timeout=WAIT)
            with p2p_lock:
                kind = peer.last_message["getdata"].inv[0].type
            assert_equal(kind, MSG_BLOCK | MSG_WITNESS_FLAG)
            # FetchBlock in net_processing.cpp dropped every earlier request for the block and asked for the whole
            # block, so node 2 waits on the peer for this block alone. The late blocktxn's "weren't expecting" line
            # below shows that the compact request is gone.
            assert_equal(self.inflight(node2, peer_id), [height])
        else:
            self.log.info("Node 0 gets the block and relays it to node 2 first")
            self.relay_from_node0(block)
            # Storing the block dropped every request for it (ProcessBlock in net_processing.cpp). That runs just
            # after the tip changes, so wait for it.
            self.wait_until(lambda: self.inflight(node2, peer_id) == [], timeout=WAIT)
        self.log.info(f"The test peer sends its blocktxn, {size} bytes, late")
        self.send_late(peer, peer_id, reply, "blocktxn", size,
                       re.escape(f"Peer {peer_id} sent us block transactions for block we weren't expecting"), expect)
        if refetch and peer.is_connected:
            self.log.info("The test peer answers the request for the whole block")
            peer.send_message(msg_block(block))
            self.wait_until(lambda: node2.getbestblockhash() == block.hash, timeout=LARGE_WAIT)
        self.assert_unpunished(window, peers)
        assert_equal(node2.getbestblockhash(), block.hash)
        node2.disconnect_p2ps()

    def late_block(self, witness_len, expect):
        """D1 or D2."""
        node0, node1, node2 = self.nodes
        self.configure_node2(blocksonly=False)
        window = LogWindow(node2)
        peers = {"node 0": self.peer_id(node2, node0), "node 1": self.peer_id(node2, node1)}
        # No sendcmpct from this peer, so node 2 asks it for a whole block, not a compact one.
        peer = node2.add_p2p_connection(RacePeer(), supports_v2_p2p=False)
        peer_id = self.test_peer_id(node2, peer)
        peers["the test peer"] = peer_id
        self.ensure_high_bandwidth([node0])
        self.sync_blocks(self.nodes, timeout=WAIT)
        block = self.race_block(node0, witness_len)
        size = len(block.serialize())
        if witness_len == LARGE_WITNESS:
            assert size > LARGE, f"the block is {size} bytes, not over {LARGE}"

        self.log.info(f"The test peer announces a {size}-byte block by headers and holds back the block node 2 asks for")
        peer.send_message(msg_headers([CBlockHeader(block)]))
        peer.wait_for_getdata([block.sha256], timeout=WAIT)
        with p2p_lock:
            kind = peer.last_message["getdata"].inv[0].type
        assert_equal(kind, MSG_BLOCK | MSG_WITNESS_FLAG)
        # Node 2 waits on the test peer for this block, and for nothing else.
        assert_equal(self.inflight(node2, peer_id), [node2.getblockheader(block.hash)["height"]])
        self.log.info("Node 0 gets the block and relays it to node 2 first")
        self.relay_from_node0(block)
        # As in C. "received block ... peer=N" is logged whether or not the block was asked for, so this wait is what
        # shows that the block is late.
        self.wait_until(lambda: self.inflight(node2, peer_id) == [], timeout=WAIT)
        self.log.info(f"The test peer sends the block, {size} bytes, late")
        self.send_late(peer, peer_id, msg_block(block), "block", size,
                       re.escape(f"received block {block.hash} peer={peer_id}") + r"(?!\d)", expect)
        self.assert_unpunished(window, peers)
        node2.disconnect_p2ps()

    def control(self):
        """A peer asks for a transaction index past the end of node 2's tip block, which is punished (Misbehaving
        100). Its line must be found by its id, and the peers that did nothing must pass assert_unpunished. Then
        assert_unpunished, which every scenario relies on, must fail for the punished peer."""
        node0, node1, node2 = self.nodes
        self.log.info("Control: a punished peer's Misbehaving line is found, by its id alone")
        window = LogWindow(node2)
        culprit = node2.add_p2p_connection(P2PInterface())
        bystander = node2.add_p2p_connection(P2PInterface())
        culprit_id = self.test_peer_id(node2, culprit)
        others = {"node 0": self.peer_id(node2, node0), "node 1": self.peer_id(node2, node1),
                  "the bystander": self.test_peer_id(node2, bystander)}
        tip = node2.getbestblockhash()
        request = msg_getblocktxn()
        request.block_txn_request = BlockTransactionsRequest(int(tip, 16))
        request.block_txn_request.from_absolute([node2.getblock(tip)["nTx"]])
        culprit.send_message(request)
        culprit.wait_for_disconnect(timeout=WAIT)
        bystander.sync_with_ping()
        lines = window.misbehaving(culprit_id)
        assert lines, f"no Misbehaving line names the control peer (peer={culprit_id})"
        assert "getblocktxn with out-of-bounds tx indices" in lines[0], lines
        assert culprit_id not in {p["id"] for p in node2.getpeerinfo()}
        self.assert_unpunished(window, others)
        try:
            self.assert_unpunished(window, {"the control peer": culprit_id})
        except AssertionError as e:
            assert f"(peer={culprit_id}) was punished" in str(e), f"assert_unpunished failed for another reason: {e}"
        else:
            raise AssertionError(f"assert_unpunished passed for the punished control peer (peer={culprit_id})")
        node2.disconnect_p2ps()

    def run_test(self):
        self.log.info("Node 0 mines the coins the blocks below spend; node 2 connects to node 0 and node 1")
        self.generate(MiniWallet(self.nodes[0]), 120, sync_fun=self.no_op)
        self.connect_node2()
        scenarios = {
            "A": lambda: self.race(compact=False),
            "B": lambda: self.race(compact=True),
            "C1": lambda: self.late_blocktxn(SMALL_WITNESS, "read"),
            "C2": lambda: self.late_blocktxn(LARGE_WITNESS, "skipped"),
            "C3": lambda: self.late_blocktxn(LARGE_WITNESS, "read", refetch=True),
            "D1": lambda: self.late_block(SMALL_WITNESS, "read"),
            "D2": lambda: self.late_block(LARGE_WITNESS, "skipped"),
        }
        try:
            for name in self.options.scenarios:
                self.log.info(f"Scenario {name}")
                scenarios[name]()
            self.control()
        finally:
            # A paused node would never answer the framework's stop.
            for index in list(self.paused):
                self.resume(self.nodes[index])


if __name__ == '__main__':
    BlockRaceTest().main()
