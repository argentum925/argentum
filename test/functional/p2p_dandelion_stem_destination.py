#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that only outbound peers can become Dandelion stem destinations.

BIP156: "Dandelion destinations are a subset of outbound peers." A stem successor
must be a peer we chose to connect to. Any peer can mark itself Dandelion-capable
simply by requesting the discovery hash, so if inbound peers were eligible then
whoever dialled us could take the destination slot and receive every transaction we
originate before anyone else -- precisely the deanonymization Dandelion exists to
prevent. Inbound peers are still routed FROM; they are just never routed TO.

Modelled on Bitcoin Core's p2p_tx_privacy.py: a spy connects, and we assert what it
does NOT become.
"""

from test_framework.messages import CInv, msg_getdata
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# protocol.h: MSG_DANDELION_TX
MSG_DANDELION_TX = 6
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1


class DandelionPeer(P2PInterface):
    """A peer that asks to be treated as Dandelion-capable."""

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)


class DandelionStemDestinationTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [["-dandelion=1", "-debug=dandelion"]]

    def stemming(self):
        return self.nodes[0].getnetworkinfo()["dandelion"]["stemming"]

    def run_test(self):
        node = self.nodes[0]

        # The node reports Dandelion on, but with no peers it cannot stem yet.
        assert_equal(node.getnetworkinfo()["dandelion"]["enabled"], True)
        assert_equal(self.stemming(), False)

        self.log.info("An INBOUND peer requesting the discovery hash must NOT become a stem destination")
        spy = node.add_p2p_connection(DandelionPeer())
        spy.request_dandelion_discovery()
        spy.sync_with_ping()
        # The security property: an unsolicited inbound peer never receives our
        # originated transactions first.
        assert_equal(self.stemming(), False)
        assert spy.is_connected, "the inbound peer should be refused as a destination, not disconnected"

        # An outbound full-relay peer takes a free slot as it connects, before any probe answer;
        # its request for the discovery hash then only marks it Dandelion-capable.
        self.log.info("An OUTBOUND peer takes a stem destination slot as it connects")
        with node.assert_debug_log(expected_msgs=["to Dandelion destinations at connect"], timeout=20):
            friend = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=0)
        assert_equal(self.stemming(), True)
        with node.assert_debug_log(expected_msgs=["marking as Dandelion-capable", "already in destinations"], timeout=20):
            friend.request_dandelion_discovery()
            friend.sync_with_ping()

        self.log.info("Stem destination established only from the outbound peer")


if __name__ == '__main__':
    DandelionStemDestinationTest().main()
