#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that per-peer dandelion announcement tracking is bounded.

A stem source can announce any number of hashes, and the node records each one to
deduplicate its fetches. An unbounded record hands the peer a memory lever: invented
hashes are free to send and 32 bytes each to remember, forever. The record is therefore
a rolling filter sized like the ordinary announcement filter (50000 entries): recent
announcements deduplicate exactly as before, and older ones roll off.

Rolling off is observable on the wire, which is what makes the bound provable from
outside: announce a sentinel, push more than two filter generations of unique hashes
through, and re-announce the sentinel. A bounded record has forgotten it and fetches it
again; an unbounded record would stay silent forever. The dedup itself is pinned the
other way round: an immediate duplicate announcement must NOT be fetched twice.
"""

from test_framework.messages import CInv, MSG_DANDELION, msg_getdata, msg_inv
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# net_processing.cpp: setDandelionInventoryReceived holds 50000 entries; two full
# generations beyond that guarantees the oldest entry has rolled off.
FILTER_SIZE = 50000
SENTINEL = 1


class StemSource(P2PInterface):
    def __init__(self):
        super().__init__()
        self.sentinel_getdatas = 0

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def announce(self, hashes):
        self.send_message(msg_inv([CInv(MSG_DANDELION, h) for h in hashes]))

    def on_getdata(self, message):
        for inv in message.inv:
            if inv.hash == SENTINEL:
                self.sentinel_getdatas += 1


class DandelionInvBoundTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # The spray below produces hundreds of thousands of per-inventory log lines
        # under the test framework's default -debug; this test's oracle is the wire.
        self.extra_args = [["-dandelion=1", "-nodebug"]]

    def run_test(self):
        node = self.nodes[0]
        # A fresh chain's genesis-only tip leaves the node in IBD, where announcements
        # are not fetched at all; one new block ends that.
        self.generate(node, 1)

        peer = node.add_p2p_connection(StemSource())
        # Only a dandelion-inbound peer's announcements are fetched. With -dandelion=1
        # every accepted inbound connection is recorded as one (net.cpp), so the
        # discovery probe is not what records this connection.
        peer.request_dandelion_discovery()
        peer.sync_with_ping()

        self.log.info("A first announcement is fetched, an immediate duplicate is not")
        peer.announce([SENTINEL])
        peer.wait_until(lambda: peer.sentinel_getdatas == 1, timeout=30)
        peer.announce([SENTINEL])
        peer.sync_with_ping()
        assert_equal(peer.sentinel_getdatas, 1)

        self.log.info("Two filter generations of unique hashes roll the sentinel off")
        spray = iter(range(2, 2 * FILTER_SIZE + 2))
        while True:
            batch = [h for _, h in zip(range(25000), spray)]
            if not batch:
                break
            peer.announce(batch)
            peer.sync_with_ping()

        self.log.info("The re-announced sentinel is fetched again: the record is bounded")
        peer.announce([SENTINEL])
        peer.wait_until(lambda: peer.sentinel_getdatas == 2, timeout=60)


if __name__ == '__main__':
    DandelionInvBoundTest().main()
