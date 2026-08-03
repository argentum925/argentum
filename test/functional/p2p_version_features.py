#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Version-gated wtxidrelay (BIP339) / sendaddrv2 (BIP155) feature offers (regtest).

arg: Argentum raises WTXID_RELAY_VERSION and SENDADDRV2_VERSION (src/version.h) to the
v5 floor 1100000, so the node only offers wtxidrelay and sendaddrv2 at the version
handshake to other v5 nodes. Legacy v14 peers (client 4.14.5) advertise 1090000 but
predate BIP339/BIP155, so the stock low gate made the node push them those messages --
benign handshake noise the legacy client does not understand.

The test is self-controlling:
  * a current-version peer (1100000) MUST receive BOTH wtxidrelay and sendaddrv2 --
    proving the node offers them at all;
  * a legacy-version peer (1090000) MUST receive NEITHER -- the actual fix.
A round-trip ping after verack guarantees any handshake messages have been delivered,
so the absence for the legacy peer is meaningful, not just a race.
"""

from test_framework.messages import msg_version
from test_framework.p2p import (
    P2PInterface,
    P2P_SUBVERSION,
    P2P_VERSION,
    P2P_VERSION_RELAY,
)
from test_framework.test_framework import DigiByteTestFramework

# src/version.h -- the v5 floor at/above which these features are offered.
FEATURE_VERSION = 1100000
# v14 on-wire protocol version (== MIN_PEER_PROTO_VERSION): handshakes, predates the features.
LEGACY_VERSION = 1090000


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


class P2PVersionFeaturesTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def feature_offers(self, version, label):
        """Return (offered_wtxidrelay, offered_sendaddrv2) for a peer at `version`."""
        node = self.nodes[0]
        self.log.info(f"version {version} ({label}) -> checking handshake feature offers")
        peer = node.add_p2p_connection(VersionPeer(version))  # waits for verack
        peer.sync_with_ping()  # flush: any pre-verack handshake messages are now delivered
        offered = ("wtxidrelay" in peer.last_message, "sendaddrv2" in peer.last_message)
        peer.peer_disconnect()
        peer.wait_for_disconnect()
        return offered

    def run_test(self):
        # Control: a current-version peer must receive BOTH (proves the node offers them).
        wtxid, addrv2 = self.feature_offers(FEATURE_VERSION, "current / v5")
        assert wtxid, "current-version peer was NOT offered wtxidrelay"
        assert addrv2, "current-version peer was NOT offered sendaddrv2"

        # The fix: a legacy-version peer must receive NEITHER.
        wtxid, addrv2 = self.feature_offers(LEGACY_VERSION, "legacy / v14")
        assert not wtxid, "legacy peer was offered wtxidrelay (should be gated off below 1100000)"
        assert not addrv2, "legacy peer was offered sendaddrv2 (should be gated off below 1100000)"

        self.log.info("wtxidrelay/sendaddrv2 offered only to v5 peers (>= 1100000)")


if __name__ == '__main__':
    P2PVersionFeaturesTest().main()
