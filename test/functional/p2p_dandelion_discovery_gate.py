#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that only a dandelion-enabled node takes part in stem discovery.

Capability is advertised by behaviour: answering a discovery announcement with a getdata
probe is what marks the answering node Dandelion-capable, so that it is sent Dandelion
transactions, and receiving a probe is what records the prober as capable. A node running
-dandelion=0 honours neither half -- its DANDELIONTX handler ignores stem transactions -- so
taking part in discovery would
advertise a service it refuses: peers would mark it capable and route stem transactions
into a black hole. BIP 156's compatibility rule is decay to ordinary relay, so the
disabled node must sit discovery out entirely (while still answering the raw request
with NOTFOUND like any unknown inventory), and the enabled node must keep both halves.
"""

from test_framework.messages import CInv, MSG_DANDELION, msg_getdata, msg_inv
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1


class DiscoveryProbe(P2PInterface):
    def __init__(self):
        super().__init__()
        self.discovery_getdatas = 0
        self.notfound_hashes = []

    def on_getdata(self, message):
        for inv in message.inv:
            if inv.hash == DANDELION_DISCOVERYHASH:
                self.discovery_getdatas += 1

    def on_notfound(self, message):
        self.notfound_hashes.extend(inv.hash for inv in message.vec)


class DandelionDiscoveryGateTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [["-dandelion=1"], ["-dandelion=0"]]

    def probe(self, node):
        peer = node.add_p2p_connection(DiscoveryProbe())
        peer.sync_with_ping()

        # Half one: a discovery announcement. Answering it with a getdata probe is the
        # capability signal.
        announcement = msg_inv([CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH)])
        peer.send_message(announcement)
        peer.sync_with_ping()

        # Half two: a discovery probe. NOTFOUND is the answer either way -- the probe
        # names no real transaction -- but only a participating node may record the
        # prober as capable.
        request = msg_getdata()
        request.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        peer.send_message(request)
        peer.wait_until(
            lambda: DANDELION_DISCOVERYHASH in peer.notfound_hashes, timeout=30)
        return peer

    def run_test(self):
        self.log.info("The enabled node answers the announcement and records the prober")
        with self.nodes[0].assert_debug_log(
                expected_msgs=["marking as Dandelion-capable"]):
            enabled_peer = self.probe(self.nodes[0])
        assert_equal(enabled_peer.discovery_getdatas, 1)

        self.log.info("The disabled node sits discovery out")
        with self.nodes[1].assert_debug_log(
                expected_msgs=[],
                unexpected_msgs=["marking as Dandelion-capable",
                                 "Requesting dandelion inv"]):
            disabled_peer = self.probe(self.nodes[1])
        assert_equal(disabled_peer.discovery_getdatas, 0)

        self.log.info("Discovery probes write no default-level log lines")
        # Every discovery getdata used to cost two unconditional log lines -- an
        # unauthenticated, repeatable disk-fill lever (~230 logged bytes per
        # 37-byte inv). The sites are category-level now: silent at default
        # logging, present under -debug=dandelion. Assert both halves so the
        # lines can be neither promoted back nor silently deleted.
        self.restart_node(0, extra_args=["-dandelion=1", "-nodebug"])
        with self.nodes[0].assert_debug_log(
                expected_msgs=[],
                unexpected_msgs=["requested Dandelion discovery hash",
                                 "Sent Dandelion discovery hash",
                                 "AddDandelionDestination"]):
            peer = self.nodes[0].add_p2p_connection(DiscoveryProbe())
            request = msg_getdata()
            request.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
            for _ in range(20):
                peer.send_message(request)
            peer.sync_with_ping()

        self.log.info("...and still appear under -debug=dandelion")
        self.restart_node(0, extra_args=["-dandelion=1", "-nodebug", "-debug=dandelion"])
        with self.nodes[0].assert_debug_log(
                expected_msgs=["requested Dandelion discovery hash"]):
            peer = self.nodes[0].add_p2p_connection(DiscoveryProbe())
            request = msg_getdata()
            request.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
            peer.send_message(request)
            peer.sync_with_ping()


if __name__ == '__main__':
    DandelionDiscoveryGateTest().main()
