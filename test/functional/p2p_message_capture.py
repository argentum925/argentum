#!/usr/bin/env python3
# Copyright (c) 2020-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test per-peer message capture capability.

Additionally, the output of contrib/message-capture/message-capture-parser.py should be verified manually.
"""

import glob
from io import BytesIO
import os
import time

from test_framework.messages import msg_version
from test_framework.p2p import (
    MESSAGEMAP,
    P2P_SUBVERSION,
    P2P_VERSION,
    P2PDataStore,
    P2PInterface,
)
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

TIME_SIZE = 8
LENGTH_SIZE = 4
MSGTYPE_SIZE = 12

# arg: the on-wire protocol version legacy v14 (4.14.5) advertises. It is also
# MIN_PEER_PROTO_VERSION (src/version.h), so such a peer still completes the handshake, but it sits
# below WTXID_RELAY_VERSION and SENDADDRV2_VERSION -- both raised to 1100000 in argentum precisely so
# that BIP339 wtxidrelay and BIP155 sendaddrv2 are never pushed at a v14 peer that predates them.
LEGACY_V14_P2P_VERSION = 1090000


def mini_parser(dat_file: str):
    """Parse a data file created by CaptureMessageToFile.

    The wire format is fixed by CaptureMessageToFile() in src/net.cpp: an int64 timestamp in
    microseconds, a 12-byte NUL-padded message type, a uint32 payload length, then the payload.

    Returns the list of (timestamp_us, msgtype, payload) records so the caller can assert on *which*
    messages were captured and in which direction; the structural checks stay here.

    We deliberately do not check the order of the messages: there's no reason why we can't, say,
    change the order of the messages in the handshake.
    """
    records = []
    with open(dat_file, 'rb') as f_in:
        # This should have at least one message in it
        assert os.fstat(f_in.fileno()).st_size >= TIME_SIZE + LENGTH_SIZE + MSGTYPE_SIZE
        while True:
            tmp_header_raw = f_in.read(TIME_SIZE + LENGTH_SIZE + MSGTYPE_SIZE)
            if not tmp_header_raw:
                break
            assert_equal(len(tmp_header_raw), TIME_SIZE + LENGTH_SIZE + MSGTYPE_SIZE)
            tmp_header = BytesIO(tmp_header_raw)
            time_us: int = int.from_bytes(tmp_header.read(TIME_SIZE), "little", signed=True)
            msgtype = tmp_header.read(MSGTYPE_SIZE).rstrip(b'\x00')
            assert msgtype in MESSAGEMAP
            length: int = int.from_bytes(tmp_header.read(LENGTH_SIZE), "little")
            data = f_in.read(length)
            assert_equal(len(data), length)
            records.append((time_us, msgtype.decode(), data))
    return records


def msgtypes(records) -> set:
    return {msgtype for _, msgtype, _ in records}


def first_payload(records, msgtype: str) -> bytes:
    return next(payload for _, mtype, payload in records if mtype == msgtype)


def capture_dir_of(p2p_conn) -> str:
    """The message_capture subdirectory CaptureMessageToFile() uses for this connection."""
    sockname = p2p_conn._transport.get_extra_info("socket").getsockname()
    return f"{sockname[0]}_{sockname[1]}"


class LegacyV14Peer(P2PInterface):
    """A peer that advertises v14's on-wire protocol version instead of the current one."""
    def peer_connect_send_version(self, services):
        super().peer_connect_send_version(services)
        self.on_connection_send_msg.nVersion = LEGACY_V14_P2P_VERSION


class MessageCaptureTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [["-capturemessages"]]
        self.setup_clean_chain = True

    def capture_files(self, capturedir, peer_dir):
        recv = mini_parser(os.path.join(capturedir, peer_dir, "msgs_recv.dat"))
        sent = mini_parser(os.path.join(capturedir, peer_dir, "msgs_sent.dat"))
        return recv, sent

    def run_test(self):
        capturedir = self.nodes[0].chain_path / "message_capture"
        start_us = int(time.time() * 1_000_000)

        # Connect two peers so that the handshake occurs: one advertising the current protocol
        # version, and one pretending to be a legacy v14 node.
        modern_peer = self.nodes[0].add_p2p_connection(P2PDataStore())
        legacy_peer = self.nodes[0].add_p2p_connection(LegacyV14Peer(wtxidrelay=False))

        # CaptureMessageToFile() names each directory after the peer's source address, so ask each
        # connection for its own socket name (the same trick add_p2p_connection() uses) to decide
        # which directory belongs to which peer. Must happen before the transports are closed.
        modern_dir, legacy_dir = (capture_dir_of(peer) for peer in (modern_peer, legacy_peer))
        assert modern_dir != legacy_dir
        netinfo = self.nodes[0].getnetworkinfo()
        starting_height = self.nodes[0].getblockcount()

        self.nodes[0].disconnect_p2ps()
        assert_equal(sorted(os.path.basename(os.path.dirname(f)) for f in glob.glob(os.path.join(capturedir, "*/msgs_recv.dat"))),
                     sorted([modern_dir, legacy_dir]))

        recv, sent = self.capture_files(capturedir, modern_dir)

        # Every capture record carries a real microsecond timestamp from the node's clock, and a
        # verack is an empty message -- so a length field that does not describe the payload, or a
        # timestamp that is not written at all, is caught here.
        now_us = int(time.time() * 1_000_000)
        for time_us, msgtype, payload in recv + sent:
            assert start_us - 60_000_000 <= time_us <= now_us + 60_000_000, f"{msgtype} captured at {time_us}"
            if msgtype == "verack":
                assert_equal(len(payload), 0)

        # What the peer sent us: the test framework's half of the handshake, plus the getaddr it
        # issues from on_version() and the ping that add_p2p_connection()'s sync_with_ping() sends.
        for msgtype in ("version", "wtxidrelay", "verack", "getaddr", "ping"):
            assert msgtype in msgtypes(recv), f"{msgtype} missing from msgs_recv.dat: {sorted(msgtypes(recv))}"
        # What the node sent: its own version handshake, the wtxidrelay/sendaddrv2 offers it makes to
        # a peer at or above 1100000, the compact-block negotiation from the VERACK handler, and the
        # pong that answered our ping.
        for msgtype in ("version", "wtxidrelay", "sendaddrv2", "verack", "sendcmpct", "pong"):
            assert msgtype in msgtypes(sent), f"{msgtype} missing from msgs_sent.dat: {sorted(msgtypes(sent))}"

        # Direction. The node never asks an INBOUND peer for addresses (net_processing.cpp gates
        # GETADDR on !IsInboundConn()), and the test framework peer offers neither sendcmpct nor
        # sendaddrv2 -- so the two files must not contain the same set of messages.
        assert "getaddr" not in msgtypes(sent)
        for msgtype in ("sendcmpct", "sendaddrv2"):
            assert msgtype not in msgtypes(recv)
        assert msgtypes(recv) != msgtypes(sent)

        # The version message in msgs_sent.dat is ours and the one in msgs_recv.dat is the peer's --
        # check both against an independent source (the RPC / the framework's own constants) rather
        # than against each other.
        our_version = msg_version()
        our_version.deserialize(BytesIO(first_payload(sent, "version")))
        assert_equal(our_version.nVersion, netinfo["protocolversion"])
        assert_equal(our_version.strSubVer, netinfo["subversion"])
        assert_equal(our_version.nServices, int(netinfo["localservices"], 16))
        assert_equal(our_version.nStartingHeight, starting_height)
        assert_equal(our_version.relay, 1)  # transaction relay is on unless -blocksonly

        their_version = msg_version()
        their_version.deserialize(BytesIO(first_payload(recv, "version")))
        assert_equal(their_version.nVersion, P2P_VERSION)
        assert_equal(their_version.strSubVer, P2P_SUBVERSION)

        # arg: the legacy v14 peer must be handshaked with, but must NOT be offered wtxidrelay or
        # sendaddrv2 -- WTXID_RELAY_VERSION and SENDADDRV2_VERSION are both 1100000 here (they are
        # 70018 upstream), so this capture is the wire-level proof of that argentum-only gate.
        legacy_recv, legacy_sent = self.capture_files(capturedir, legacy_dir)
        for msgtype in ("version", "verack", "sendcmpct"):
            assert msgtype in msgtypes(legacy_sent), f"{msgtype} missing from the legacy peer's msgs_sent.dat: {sorted(msgtypes(legacy_sent))}"
        for msgtype in ("wtxidrelay", "sendaddrv2"):
            assert msgtype not in msgtypes(legacy_sent), f"{msgtype} was offered to a v14 peer"
        for msgtype in ("version", "verack"):
            assert msgtype in msgtypes(legacy_recv)

        legacy_version = msg_version()
        legacy_version.deserialize(BytesIO(first_payload(legacy_recv, "version")))
        assert_equal(legacy_version.nVersion, LEGACY_V14_P2P_VERSION)


if __name__ == '__main__':
    MessageCaptureTest().main()
