#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that -blocksonly keeps a node out of the Dandelion stem path.

-blocksonly says "reject transactions from network peers", and the node states it on the
wire: its VERSION carries fRelay = false to every peer without the relay permission. A
stem transaction is a transaction, so both halves of Dandelion have to honour that:

  1. NOT ADVERTISED -- answering a discovery announcement with a getdata probe is what
     marks this node Dandelion-capable to the peer that announced. A node that will refuse
     the stem transaction must not offer itself as the place to send it. BIP 156 makes
     this the conformant answer: a node that never answers the probe "appears no
     differently to Bitcoin nodes running older software", so a sender never pushes it a
     Dandelion transaction, and, because its VERSION said fRelay = false, no ordinary one
     either, instead of losing the transaction to a node that drops it.
  2. NOT ACCEPTED -- a peer that pushes DANDELIONTX anyway is ignoring the same statement
     a plain TX would ignore, and gets the same answer: disconnect, no misbehaviour score.
     Nothing is destroyed by refusing, because that peer holds its own embargo timer and
     fluffs the transaction when it expires.

The control is the relay permission, which is the exact condition the gate reads
(RejectIncomingTxs). Restarted with -whitelist=relay@127.0.0.1 and nothing else changed,
the same node must answer the same announcement and accept the same stem transaction into
its stempool -- otherwise the two assertions above would pass on a node that simply never
reached the Dandelion code, and would prove nothing.
"""

from test_framework.messages import CInv, MSG_DANDELION, msg_dandeliontx, msg_inv
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# Longer than the test: the accepted stem transaction must still be embargoed at the last
# assertion, so acceptance shows up in the stempool and never in the mempool.
EMBARGO_SECONDS = 600

DANDELION_ARGS = [
    "-dandelion=1",
    "-dandelionembargo={}".format(EMBARGO_SECONDS),
    "-dandelionfluff=0",
    "-persistmempool=0",
    "-debug=net",
    "-debug=dandelion",
    "-debug=mempool",
]


class DiscoveryProbe(P2PInterface):
    def __init__(self):
        super().__init__()
        self.discovery_getdatas = 0

    def on_getdata(self, message):
        for inv in message.inv:
            if inv.hash == DANDELION_DISCOVERYHASH:
                self.discovery_getdatas += 1

    def on_inv(self, message):
        pass


class DandelionBlocksOnlyTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [DANDELION_ARGS + ["-blocksonly=1"]]

    def announce(self, peer):
        """Send a discovery announcement; a Dandelion-capable node answers it with a getdata."""
        peer.send_and_ping(msg_inv([CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH)]))

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 150)
        # Both stem transactions are built now, before the restart, so the two phases differ
        # in exactly one thing: the relay permission.
        refused = self.wallet.create_self_transfer()
        accepted = self.wallet.create_self_transfer()

        assert_equal(node.getnetworkinfo()["localrelay"], False)

        self.log.info("A -blocksonly node does not mark itself Dandelion-capable")
        peer = node.add_p2p_connection(DiscoveryProbe())
        with node.assert_debug_log(expected_msgs=[],
                                   unexpected_msgs=["Requesting dandelion inv"]):
            self.announce(peer)
        assert_equal(peer.discovery_getdatas, 0)

        self.log.info("A -blocksonly node refuses a pushed stem transaction and disconnects")
        with node.assert_debug_log(
                expected_msgs=["dandelion transaction sent in violation of protocol"],
                unexpected_msgs=["AcceptToStemPool"]):
            peer.send_message(msg_dandeliontx(refused["tx"]))
            peer.wait_for_disconnect()
        del node.p2ps[0]
        assert_equal(node.getrawmempool(), [])

        self.log.info("Control: the relay permission reopens both halves on the same node")
        self.restart_node(0, DANDELION_ARGS + ["-blocksonly=1",
                                               "-whitelist=relay@127.0.0.1"])
        permitted = node.add_p2p_connection(DiscoveryProbe())
        assert_equal(node.getpeerinfo()[0]["permissions"], ["relay"])

        with node.assert_debug_log(expected_msgs=["Requesting dandelion inv"]):
            self.announce(permitted)
        assert_equal(permitted.discovery_getdatas, 1)

        with node.assert_debug_log(
                expected_msgs=["dandeliontx {} embargoed for".format(accepted["txid"])]):
            permitted.send_and_ping(msg_dandeliontx(accepted["tx"]))
        assert_equal(permitted.is_connected, True)
        # Accepted onto the stem path only: an embargoed transaction is not in the mempool.
        assert_equal(node.getrawmempool(), [])


if __name__ == '__main__':
    DandelionBlocksOnlyTest().main()
