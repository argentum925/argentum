#!/usr/bin/env python3
# Copyright (c) 2023-present The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that two peers sending a large message at each other at the same time do not deadlock.

A deadlock manifests as a hang, and the inherited version of this test could detect
nothing else: if both messages had been dropped on the floor, if the peers had
disconnected, or if the messages had never been large enough to fill the socket buffers
in the first place, it would still have passed.  So after the exchange this test also
pins that the same connection is still up on both sides, that each node really absorbed
the full 4 MB message, and that the link still relays a block.
"""

import threading
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_greater_than_or_equal, random_bytes

# Large enough that neither side can buffer the whole thing, which is what made the
# original deadlock reachable.  It is well under MAX_PROTOCOL_MESSAGE_LENGTH (src/net.h),
# so the message must be accepted, not rejected.
MSG_SIZE = 4000000
# src/protocol.h CMessageHeader::HEADER_SIZE: 4 magic + 12 command + 4 length + 4 checksum.
# The per-message byte counters cover the header too (CNetMessage::m_raw_message_size).
HEADER_SIZE = 24
# src/net.cpp: bytes of an unrecognised message type are accounted to NET_MESSAGE_TYPE_OTHER
# on receive, but under the literal type name on send (CNode::AccountForSentBytes, src/net.h).
RECV_KEY = '*other*'
SEND_KEY = 'unknown'


class NetDeadlockTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 2

    def run_test(self):
        node0 = self.nodes[0]
        node1 = self.nodes[1]

        # Remember which connection carries the traffic. Without this a peer that was
        # dropped and re-established would be indistinguishable from one that survived.
        peers0 = node0.getpeerinfo()
        peers1 = node1.getpeerinfo()
        assert_equal(len(peers0), 1)
        assert_equal(len(peers1), 1)
        id0 = peers0[0]['id']
        id1 = peers1[0]['id']
        base_recv0 = peers0[0]['bytesrecv_per_msg'].get(RECV_KEY, 0)
        base_recv1 = peers1[0]['bytesrecv_per_msg'].get(RECV_KEY, 0)

        self.log.info("Simultaneously send a large message on both sides")
        rand_msg = random_bytes(MSG_SIZE).hex()

        thread0 = threading.Thread(target=node0.sendmsgtopeer, args=(id0, SEND_KEY, rand_msg))
        thread1 = threading.Thread(target=node1.sendmsgtopeer, args=(id1, SEND_KEY, rand_msg))

        thread0.start()
        thread1.start()
        thread0.join()
        thread1.join()

        self.log.info("Check whether a deadlock happened")
        self.generate(node0, 1)
        self.sync_blocks()

        self.log.info("Check both messages were absorbed and both peers survived")
        peers0 = node0.getpeerinfo()
        peers1 = node1.getpeerinfo()

        # Still the same single connection on each side: an unknown message, however
        # large, is not grounds for dropping the peer.
        assert_equal([p['id'] for p in peers0], [id0])
        assert_equal([p['id'] for p in peers1], [id1])

        # Each node received the whole message rather than stalling part-way through it.
        assert_greater_than_or_equal(peers0[0]['bytesrecv_per_msg'].get(RECV_KEY, 0) - base_recv0,
                                     MSG_SIZE + HEADER_SIZE)
        assert_greater_than_or_equal(peers1[0]['bytesrecv_per_msg'].get(RECV_KEY, 0) - base_recv1,
                                     MSG_SIZE + HEADER_SIZE)
        # ...and each node got the whole message out, so neither send queue is wedged.
        assert_greater_than_or_equal(peers0[0]['bytessent_per_msg'].get(SEND_KEY, 0),
                                     MSG_SIZE + HEADER_SIZE)
        assert_greater_than_or_equal(peers1[0]['bytessent_per_msg'].get(SEND_KEY, 0),
                                     MSG_SIZE + HEADER_SIZE)

        # The link still relays: the block node0 mined after the exchange reached node1
        # over this very connection (the nodes are started with connect=0, so there is no
        # other path it could have taken).
        assert_equal(node0.getblockcount(), 1)
        assert_equal(node1.getblockcount(), 1)
        assert_equal(node0.getbestblockhash(), node1.getbestblockhash())


if __name__ == '__main__':
    NetDeadlockTest().main()
