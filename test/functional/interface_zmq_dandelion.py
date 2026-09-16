#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the ZMQ publishers are silent about a transaction in the stem phase.

Acceptance side: while a locally originated transaction is embargoed in the stempool, none of the
hashtx, rawtx or sequence publishers may mention it; a subscriber that learns of it at origination
learns exactly what the stem phase exists to hide. When the embargo expires and the transaction
enters the mempool, all of them must announce it -- suppression must not lose delivery.

Removal side: a transaction leaving the stempool for a policy reason (here: a conflict confirmed in
a block while it is still embargoed) must not publish a removal event. The same conflict applied to
a mempool transaction is the control proving the subscriber does observe removal events when they
fire.

Sequence side: a subscriber that mirrors the mempool from the sequence topic (seeded from
getrawmempool with mempool_sequence, as interface_zmq.py's mempool sync does) must stay exactly in
step through all of the above. The stem phase and the stempool-only removal take no mempool
sequence number; the fluff's A event and the control's R event take the next one. A number taken
or skipped by stem activity would tell the subscriber, without naming the transaction, that
something was stemmed.
"""
import struct
import time
from decimal import Decimal

from test_framework.address import ADDRESS_BCRT1_UNSPENDABLE
from test_framework.messages import CInv, MSG_DANDELION, msg_getdata
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, p2p_port
from test_framework.wallet import MiniWallet

# Test may be skipped and not have zmq installed
try:
    import zmq
except ImportError:
    pass

EMBARGO_SECONDS = 30
# How long the publishers are given to break their required silence before it counts as kept.
QUIET_SECONDS = 5
RIVAL_FEE_RATE = Decimal("0.06")  # double MiniWallet's default, so a conflict pair differs
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1


class DandelionPeer(P2PInterface):
    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_inv(self, message):
        pass


class ZMQDandelionNotificationTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.zmq_address = f"tcp://127.0.0.1:{p2p_port(self.num_nodes + 1)}"
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            f"-zmqpubhashtx={self.zmq_address}",
            f"-zmqpubrawtx={self.zmq_address}",
            f"-zmqpubsequence={self.zmq_address}",
        ]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_py3_zmq()
        self.skip_if_no_digibyted_zmq()

    def mentions(self, message, tx):
        """Whether a published (topic, body) pair references the transaction, checked in every
        form a publisher uses: txid in both byte orders, and the raw serialization."""
        topic, body = message
        txid_le = bytes.fromhex(tx.hash)[::-1]
        txid_be = bytes.fromhex(tx.hash)
        if topic in (b"hashtx", b"sequence"):
            return body[:32] in (txid_le, txid_be)
        if topic == b"rawtx":
            return tx.serialize() in body
        return False

    def recv(self):
        """Read one published message. Every sequence message also goes to the mempool mirror,
        whichever window or wait happens to read it."""
        topic, body, _seq = self.socket.recv_multipart()
        if topic == b"sequence":
            self.apply_sequence(body)
        return (topic, body)

    def collect_quietly(self, seconds):
        """Drain every message published within the window; the window only ends on timeout, so a
        late message cannot slip past a premature return."""
        messages = []
        poller = zmq.Poller()
        poller.register(self.socket, zmq.POLLIN)
        end = time.time() + seconds
        while time.time() < end:
            remaining_ms = max(1, int((end - time.time()) * 1000))
            if poller.poll(remaining_ms):
                messages.append(self.recv())
        return messages

    def wait_for_message(self, predicate, what, timeout=60):
        """Bounded wait for a published message satisfying the predicate."""
        poller = zmq.Poller()
        poller.register(self.socket, zmq.POLLIN)
        end = time.time() + timeout
        while time.time() < end:
            remaining_ms = max(1, int((end - time.time()) * 1000))
            if poller.poll(remaining_ms):
                message = self.recv()
                if predicate(message):
                    return message
        raise AssertionError(f"timed out waiting for {what}")

    def drain_until(self, condition, what, timeout=60):
        """Bounded read of published messages until the condition holds; it is checked before each
        read, so a message an earlier wait already consumed still counts."""
        poller = zmq.Poller()
        poller.register(self.socket, zmq.POLLIN)
        end = time.time() + timeout
        while not condition():
            if time.time() >= end:
                raise AssertionError(f"timed out waiting for {what}")
            if poller.poll(max(1, int((end - time.time()) * 1000))):
                self.recv()

    def seed_mirror(self, node):
        """Seed a mempool mirror as a sequence subscriber does: the txids and the next mempool
        sequence number from getrawmempool."""
        snapshot = node.getrawmempool(mempool_sequence=True)
        self.mirror = set(snapshot["txids"])
        self.next_sequence = snapshot["mempool_sequence"]

    def apply_sequence(self, body):
        """Apply one sequence event to the mirror. Every mempool event must carry the next number,
        so a number the stem phase took, or one it skipped, fails here. No block in this test
        confirms a mempool transaction, so no removal is numbered ahead of its block's C event (the
        "R gap" interface_zmq.py allows for)."""
        if self.next_sequence is None:
            return
        hash_hex = body[:32].hex()
        label = chr(body[32])
        if label in ("A", "R"):
            assert_equal(len(body), 32 + 1 + 8)
            (number,) = struct.unpack("<Q", body[33:])
            assert_equal(number, self.next_sequence)
            if label == "A":
                assert hash_hex not in self.mirror
                self.mirror.add(hash_hex)
            else:
                assert hash_hex in self.mirror
                self.mirror.remove(hash_hex)
            self.next_sequence = number + 1
        elif label == "C":
            assert_equal(len(body), 32 + 1)
            for txid in self.nodes[0].getblock(hash_hex)["tx"][1:]:
                if txid in self.mirror:
                    self.mirror.remove(txid)
                    self.next_sequence += 1
            self.connected_blocks.add(hash_hex)
        elif label != "D":
            raise AssertionError(f"unexpected sequence label {label!r}")

    def check_mirror(self, node):
        """The mirror must equal the mempool, and its next number must be the one getrawmempool
        reports: the stream took no number and skipped none."""
        snapshot = node.getrawmempool(mempool_sequence=True)
        assert_equal(snapshot["mempool_sequence"], self.next_sequence)
        assert_equal(sorted(snapshot["txids"]), sorted(self.mirror))

    def sequence_label(self, message):
        topic, body = message
        if topic != b"sequence" or len(body) < 33:
            return None
        return chr(body[32])

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)
        # The mempool mirror starts unseeded: sequence events before seed_mirror are ignored.
        self.next_sequence = None
        self.connected_blocks = set()

        self.log.info("Subscribe to hashtx, rawtx and sequence, and sync up the publisher")
        self.ctx = zmq.Context()
        try:
            self.socket = self.ctx.socket(zmq.SUB)
            for topic in (b"hashtx", b"rawtx", b"sequence"):
                self.socket.setsockopt(zmq.SUBSCRIBE, topic)
            self.socket.connect(self.zmq_address)
            # Publisher readiness: generate until a block's coinbase shows up on the socket.
            self.socket.set(zmq.RCVTIMEO, 1000)
            while True:
                block_hash = self.generate(node, 1)[0]
                coinbase = node.getblock(block_hash, 2)["tx"][0]["txid"]
                seen = False
                try:
                    while True:
                        _topic, body, _seq = self.socket.recv_multipart()
                        if bytes.fromhex(coinbase)[::-1] in body or bytes.fromhex(coinbase) in body:
                            seen = True
                except zmq.error.Again:
                    pass
                if seen:
                    break
            self.socket.set(zmq.RCVTIMEO, 60000)
            self.run_arms(node)
        finally:
            self.ctx.destroy(linger=None)

    def run_arms(self, node):
        self.log.info("Attach a stem destination, so an originated transaction is stemmed rather "
                      "than broadcast in the clear")
        dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)

        # Drain anything left over from setup so the quiet windows start clean.
        self.collect_quietly(1)
        self.seed_mirror(node)

        self.log.info("Acceptance: an embargoed transaction must not appear on any publisher")
        stem_utxo = self.wallet.get_utxo()
        stem_tx = self.wallet.create_self_transfer(utxo_to_spend=stem_utxo)["tx"]
        stem_txid = node.sendrawtransaction(stem_tx.serialize().hex(), 0)
        assert stem_txid not in node.getrawmempool(), "transaction reached the mempool; not embargoed"
        leaked = [m for m in self.collect_quietly(QUIET_SECONDS) if self.mentions(m, stem_tx)]
        assert_equal(leaked, [])

        self.log.info("Sequence: the stem phase takes no mempool sequence number")
        self.check_mirror(node)

        self.log.info("Acceptance: after the fluff every publisher must announce it")
        self.wait_until(lambda: stem_txid in node.getrawmempool(), timeout=EMBARGO_SECONDS + 60)
        seen_topics = set()

        def note_topic(message):
            if self.mentions(message, stem_tx):
                seen_topics.add(message[0])
                if message[0] == b"sequence":
                    assert_equal(self.sequence_label(message), "A")
            return seen_topics == {b"hashtx", b"rawtx", b"sequence"}

        self.wait_for_message(note_topic, "hashtx+rawtx+sequence announcements after fluff")

        self.log.info("Sequence: the fluff's A event takes the next number")
        self.check_mirror(node)
        assert stem_txid in self.mirror

        self.log.info("Removal: a conflict confirmed while embargoed must not publish an R event")
        utxo = self.wallet.get_utxo()
        stem_conflicted = self.wallet.create_self_transfer(utxo_to_spend=utxo)["tx"]
        confirmed_rival = self.wallet.create_self_transfer(
            utxo_to_spend=utxo, fee_rate=RIVAL_FEE_RATE)["tx"]
        stem_conflicted_txid = node.sendrawtransaction(stem_conflicted.serialize().hex(), 0)
        assert stem_conflicted_txid not in node.getrawmempool(), "conflict-arm transaction not embargoed"
        self.collect_quietly(1)  # silence around the send itself is arm 1's claim; keep windows separate
        rival_block = self.generateblock(node, output=ADDRESS_BCRT1_UNSPENDABLE,
                                         transactions=[confirmed_rival.serialize().hex()])["hash"]
        window = self.collect_quietly(QUIET_SECONDS)
        leaked = [m for m in window if self.mentions(m, stem_conflicted)]
        assert_equal(leaked, [])

        self.log.info("Sequence: the stempool-only removal takes no mempool sequence number")
        self.drain_until(lambda: rival_block in self.connected_blocks,
                         "sequence C event for the block that confirms the rival")
        self.check_mirror(node)

        self.log.info("Removal control: the same conflict against a mempool transaction must "
                      "publish an R event")
        assert stem_txid in node.getrawmempool()
        mempool_rival = self.wallet.create_self_transfer(
            utxo_to_spend=stem_utxo, fee_rate=RIVAL_FEE_RATE)["tx"]
        control_block = self.generateblock(node, output=ADDRESS_BCRT1_UNSPENDABLE,
                                           transactions=[mempool_rival.serialize().hex()])["hash"]
        removal = self.wait_for_message(
            lambda m: self.mentions(m, stem_tx) and self.sequence_label(m) == "R",
            "sequence R event for the conflicted mempool transaction")
        assert_equal(removal[0], b"sequence")

        self.log.info("Sequence: the control's R event takes the next number, and the mirror ends "
                      "equal to the mempool")
        self.drain_until(lambda: control_block in self.connected_blocks,
                         "sequence C event for the control block")
        self.check_mirror(node)
        assert stem_txid not in self.mirror


if __name__ == '__main__':
    ZMQDandelionNotificationTest().main()
