#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that only full-relay outbound connections can become stem destinations.

BIP 156 makes destinations a subset of outbound peers, but not every outbound connection
qualifies: an addr-fetch or feeler connection is ephemeral by design -- it exists to ask
one question and disconnect -- and handing one the destination slot parks originated
transactions on an edge that is about to vanish. A connecting peer takes a free slot only
through IsManualOrFullOutboundConn(), the predicate that also admits it to the pool the
shuffle draws from; the discovery path must apply the same standard, or a probe arriving
over an ephemeral connection takes the slot the shuffle would never have given it.

The stemming flag of getnetworkinfo is the observable: it reports whether a stem
destination is available, which is exactly the state a probe is or is not allowed to
create. The last two cases check the connection itself: a full-relay peer that never
answers the probe takes a free slot as it connects, and once both slots are taken a
further one only joins the pool.
"""

from test_framework.messages import CInv, MSG_DANDELION, msg_getdata
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1


class DiscoveryProbe(P2PInterface):
    def __init__(self):
        super().__init__()
        self.notfound_hashes = []

    def probe_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_notfound(self, message):
        self.notfound_hashes.extend(inv.hash for inv in message.vec)


class SilentPeer(P2PInterface):
    """A full-relay peer that never answers the discovery probe."""

    def on_inv(self, message):
        pass


class DandelionDestinationConnTypeTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [["-dandelion=1"]]

    def probe_via(self, connection_type, p2p_idx):
        node = self.nodes[0]
        peer = node.add_outbound_p2p_connection(
            DiscoveryProbe(), p2p_idx=p2p_idx, connection_type=connection_type)
        peer.probe_discovery()
        peer.wait_until(
            lambda: DANDELION_DISCOVERYHASH in peer.notfound_hashes, timeout=30)
        return peer

    def run_test(self):
        node = self.nodes[0]
        assert_equal(node.getnetworkinfo()["dandelion"]["stemming"], False)

        self.log.info("A probe over an addr-fetch connection must not take the slot")
        self.probe_via("addr-fetch", p2p_idx=0)
        assert_equal(node.getnetworkinfo()["dandelion"]["stemming"], False)

        self.log.info("A probe over a block-relay-only connection must not take the slot")
        # Block-relay-only peers carry no transactions at all; the probe dies at the
        # missing tx_relay, so there is no NOTFOUND to wait for either.
        peer = node.add_outbound_p2p_connection(
            DiscoveryProbe(), p2p_idx=1, connection_type="block-relay-only")
        peer.probe_discovery()
        peer.sync_with_ping()
        assert_equal(node.getnetworkinfo()["dandelion"]["stemming"], False)

        self.log.info("A full-relay connection takes a free slot as it connects, with no probe answer")
        # The peer never answers the probe, so the slot can only come from the connection.
        with node.assert_debug_log(expected_msgs=["to Dandelion destinations at connect"], timeout=20):
            node.add_outbound_p2p_connection(SilentPeer(), p2p_idx=2)
        assert_equal(node.getnetworkinfo()["dandelion"]["stemming"], True)

        self.log.info("With both slots taken, a further full-relay connection only joins the pool")
        node.add_outbound_p2p_connection(SilentPeer(), p2p_idx=3)
        with node.assert_debug_log(expected_msgs=["Added outbound Dandelion connection"],
                                   unexpected_msgs=["to Dandelion destinations at connect"], timeout=20):
            node.add_outbound_p2p_connection(SilentPeer(), p2p_idx=4)


if __name__ == '__main__':
    DandelionDestinationConnTypeTest().main()
