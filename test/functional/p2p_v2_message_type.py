#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test which message type names a node accepts over v2 and v1 connections.

A message type name may only hold the bytes 0x20 to 0x7E. A test peer sends four messages of an unknown type:
two with a byte just outside that range (0x7F and 0x1F) and two with the byte at each edge (0x7E and 0x20).
The node must drop the first two, pass the other two on as unknown messages, and keep the peer connected.

1. v2, inbound: the test peer connects to the node.
2. v2, outbound: the node connects to the test peer.
3. v1, inbound: the same messages over a v1 connection, where the same range applies.

The node's debug log tells a dropped message from an accepted one. The log line of an accepted message shows its
name with unsafe characters removed, so each message has its own payload size to tell them apart.
"""
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# (message type, accepted). Each payload size is different, so that the log lines can be told apart.
CASES = [
    (b"a\x7f", False),
    (b"b~", True),
    (b"c\x1f", False),
    (b"d ", True),
]
PAYLOAD_SIZES = [11, 12, 13, 14]
SAFE_NAMES = ["a", "b", "c", "d "]  # the names as the log shows them (SanitizeString)

V2_CONTENTS_OVERHEAD = 1 + 12  # long encoding: a 0x00 byte, then the 12-byte message type
V2_PACKET_OVERHEAD = 4 + 1 + 16  # arg: BIP324Cipher::EXPANSION: the 4-byte length (BIP324: 3), header byte, tag
V1_HEADER_SIZE = 24


class msg_named:
    """A message with any type name and payload."""
    def __init__(self, msgtype, data):
        self.msgtype = msgtype
        self.data = data

    def serialize(self):
        return self.data


class P2PV2MessageType(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [["-v2transport=1"]]

    def send_cases(self, conn, *, v2):
        node = self.nodes[0]
        expected = []
        unexpected = []
        for (_, accepted), size, safe_name in zip(CASES, PAYLOAD_SIZES, SAFE_NAMES):
            received = f"received: {safe_name} ({size} bytes)"
            if v2:
                dropped = f"V2 transport error: invalid message type ({V2_CONTENTS_OVERHEAD + size} bytes contents)"
            else:
                dropped = f"Header error: Invalid message type ({safe_name}, {size} bytes)"
            expected.append(received if accepted else dropped)
            unexpected.append(dropped if accepted else received)
        with node.assert_debug_log(expected_msgs=expected, unexpected_msgs=unexpected):
            for (msgtype, _), size in zip(CASES, PAYLOAD_SIZES):
                conn.send_message(msg_named(msgtype, b"x" * size))
            conn.sync_with_ping()
        assert conn.is_connected

        info = node.getpeerinfo()
        assert_equal(len(info), 1)
        assert_equal(info[0]["transport_protocol_type"], "v2" if v2 else "v1")
        # Dropped and unknown messages are both counted under *other*.
        if v2:
            total = sum(V2_CONTENTS_OVERHEAD + size + V2_PACKET_OVERHEAD for size in PAYLOAD_SIZES)
        else:
            total = sum(V1_HEADER_SIZE + size for size in PAYLOAD_SIZES)
        assert_equal(info[0]["bytesrecv_per_msg"]["*other*"], total)

    def run_test(self):
        node = self.nodes[0]

        self.log.info("v2, inbound: names outside 0x20-0x7E are dropped, the edges are accepted")
        conn = node.add_p2p_connection(P2PInterface(), supports_v2_p2p=True)
        self.send_cases(conn, v2=True)
        node.disconnect_p2ps()

        self.log.info("v2, outbound: the same, on a connection the node makes")
        conn = node.add_outbound_p2p_connection(P2PInterface(), p2p_idx=0, supports_v2_p2p=True, advertise_v2_p2p=True)
        self.send_cases(conn, v2=True)
        node.disconnect_p2ps()

        self.log.info("v1, inbound: the same range applies")
        conn = node.add_p2p_connection(P2PInterface(), supports_v2_p2p=False)
        self.send_cases(conn, v2=False)
        node.disconnect_p2ps()


if __name__ == '__main__':
    P2PV2MessageType().main()
