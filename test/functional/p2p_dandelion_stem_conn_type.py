#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that only transaction-relaying outbound peers enter the stem destination pool.

Being outbound is not enough. A block-relay-only connection exists precisely to carry no
transactions -- that is what makes it hard for an observer to map the topology -- and a feeler
connects, tests reachability and disconnects. Neither is given transaction-relay state at all, so a
stem transaction can never be sent to one.

A feeler is checked differently from a block-relay-only peer, because the node closes a feeler as
soon as it has seen the peer's version message. By the time anything could read the pool the peer
is already gone, so a size assertion there would pass whether or not the filter exists. What the
test asserts instead is that the lines the node prints when it admits a peer to the pool and to a
destination slot are never printed for the feeler at all.

Such a peer in the pool is not merely a wasted entry. A connecting peer takes a free destination
slot at once, the pool is what the periodic shuffle draws the slots from, and there are only two;
when every slot is held by a peer that cannot be pushed to, the origination path finds no stem
destination, so the transaction gets no stem phase at all: it stays embargoed and fluffs from this
node when its timer expires. A slot is held for a whole shuffle epoch.

The node logs the size of the pool and the number of filled slots whenever it looks for a
destination, so this test asserts on those counts directly rather than waiting out a ten-minute
shuffle.
"""

from test_framework.messages import CInv, msg_getdata
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# protocol.h: MSG_DANDELION_TX
MSG_DANDELION_TX = 6
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
EMBARGO_SECONDS = 60


class DandelionPeer(P2PInterface):
    """A peer that asks to be treated as Dandelion-capable."""

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)


class DandelionStemConnTypeTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            "-debug=net",
        ]]

    def originate_and_read_pool_size(self, node):
        """Originate a transaction and return the outbound-pool size and the number of filled
        destination slots the node reports."""
        tx = self.wallet.create_self_transfer()["tx"]
        with node.assert_debug_log([" - Inbound="], timeout=20):
            node.sendrawtransaction(tx.serialize().hex(), 0)
        with open(node.debug_log_path, encoding="utf-8") as f:
            lines = [line for line in f if "Current Dandelion state - Inbound=" in line]
        assert lines, "the node never reported its dandelion state"
        # "... - Inbound=0, Outbound=1, Destinations=0"
        outbound = int(lines[-1].split("Outbound=")[1].split(",")[0])
        destinations = int(lines[-1].split("Destinations=")[1].split()[0])
        return outbound, destinations

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)

        assert_equal(node.getnetworkinfo()["dandelion"]["enabled"], True)

        self.log.info("A block-relay-only outbound peer must NOT enter the stem destination pool")
        block_relay = node.add_outbound_p2p_connection(
            DandelionPeer(), p2p_idx=0, connection_type="block-relay-only")
        block_relay.request_dandelion_discovery()
        block_relay.sync_with_ping()
        assert_equal(self.originate_and_read_pool_size(node), (0, 0))

        self.log.info("A feeler outbound peer must NOT be admitted to the pool either")
        # The node drops a feeler the moment it has the peer's version, so assert on the admission
        # line rather than on the pool: it is printed at connection time, before the drop.
        with node.assert_debug_log(expected_msgs=["receive version message"],
                                   unexpected_msgs=["Added outbound Dandelion connection",
                                                    "to Dandelion destinations at connect"],
                                   timeout=20):
            node.add_outbound_p2p_connection(
                DandelionPeer(), p2p_idx=1, connection_type="feeler")

        self.log.info("A full-relay outbound peer DOES enter the pool")
        friend = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=2)
        friend.request_dandelion_discovery()
        friend.sync_with_ping()
        assert_equal(self.originate_and_read_pool_size(node), (1, 1))


if __name__ == '__main__':
    DandelionStemConnTypeTest().main()
