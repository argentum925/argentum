#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum protocol-version floor at the P2P handshake (regtest).

arg: Argentum raises MIN_PEER_PROTO_VERSION to 1090000 (src/version.h) to refuse
peers older than v14. net_processing.cpp disconnects any peer whose version
message advertises nVersion < MIN_PEER_PROTO_VERSION ("obsolete version;
disconnecting") before the handshake completes; v14 (== 1090000) and v5
(== 1100000) both pass. That deliberate hardening had no functional coverage.

The test pins the exact boundary and is self-controlling:
  * a peer one below the floor MUST be disconnected -- otherwise wait_for_disconnect
    times out and the test fails;
  * a peer exactly at the floor (and at the current version) MUST complete the
    handshake -- otherwise wait_for_verack times out and the test fails.
So it catches the gate being wrong in either direction.
"""

from test_framework.messages import msg_version
from test_framework.p2p import (
    P2PInterface,
    P2P_SUBVERSION,
    P2P_VERSION,
    P2P_VERSION_RELAY,
)
from test_framework.test_framework import DigiByteTestFramework

# src/version.h MIN_PEER_PROTO_VERSION -- peers below this are obsolete and refused.
MIN_PEER_PROTO_VERSION = 1090000


class VersionPeer(P2PInterface):
    """A P2P peer that handshakes with a caller-chosen protocol version."""
    def __init__(self, handshake_version):
        super().__init__()
        self.handshake_version = handshake_version

    def peer_connect_send_version(self, services):
        # identical to the framework's version message except for nVersion.
        vt = msg_version()
        vt.nVersion = self.handshake_version
        vt.strSubVer = P2P_SUBVERSION
        vt.relay = P2P_VERSION_RELAY
        vt.nServices = services
        vt.addrTo.ip = self.dstaddr
        vt.addrTo.port = self.dstport
        vt.addrFrom.ip = "0.0.0.0"
        vt.addrFrom.port = 0
        self.on_connection_send_msg = vt  # sent in the connection_made callback


class P2PVersionFloorTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def assert_refused(self, node, version, label):
        self.log.info(f"version {version} ({label}) -> expect disconnect")
        peer = node.add_p2p_connection(VersionPeer(version), wait_for_verack=False)
        peer.wait_for_disconnect()
        assert not peer.is_connected, f"{label}: node failed to disconnect a sub-floor peer"

    def assert_accepted(self, node, version, label):
        self.log.info(f"version {version} ({label}) -> expect successful handshake")
        peer = node.add_p2p_connection(VersionPeer(version))  # waits for verack
        assert peer.is_connected, f"{label}: handshake did not complete"

    def run_test(self):
        node = self.nodes[0]
        # one below the floor: obsolete -> refused before handshake completes.
        self.assert_refused(node, MIN_PEER_PROTO_VERSION - 1, "one below floor")
        # exactly at the floor (v14) and the current version (v5): accepted.
        self.assert_accepted(node, MIN_PEER_PROTO_VERSION, "at floor / v14")
        self.assert_accepted(node, P2P_VERSION, "current / v5")
        self.log.info("MIN_PEER_PROTO_VERSION handshake floor enforced at the boundary")


if __name__ == '__main__':
    P2PVersionFloorTest().main()
