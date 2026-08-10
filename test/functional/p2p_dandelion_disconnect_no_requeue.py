#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a disconnecting peer's queued stem transactions are not handed to another peer.

A stem transaction is announced to the destination its inbound connection was assigned, and the
announcement may still be queued when that peer goes away. Handing the queue to the local
destination instead would put a relayed transaction on a second stem edge, and only a transaction
this node originated could move that way at all -- which marks it as ours. It also reached for the
destination while holding the departing peer's inventory lock, taking the connection and peer
locks in the opposite order from the stem relay path.

The transactions are not lost: each one fluffs when its embargo expires, which is the failsafe
BIP 156 defines and what the last step checks.

1. NOT RE-QUEUED -- the surviving destination never receives a transaction that was queued for the
   peer that left.
2. STILL DELIVERED -- the transaction reaches the mempool anyway when its embargo expires.

The peer that leaves is one this node dialled and never drains: it answers the discovery probe so
it takes a destination slot, then ignores everything, so announcements pile up unsent and the
disconnect happens with the queue non-empty. That state is what the removed code reacted to, so a
run where the queue drained first would prove nothing -- the debug log is checked for the
node's own report of a non-empty queue.

The message-handler thread can service the departing peer in the gap between the last queued
transaction and the disconnect, sending every queued transaction in one pass -- a race the test
cannot close from outside, so the precondition is achieved by retry rather than hoped for. When
the node reports an empty queue, the roles swap: the node has re-pointed its local route at the
surviving destination, so the survivor becomes the peer to disconnect, and a fresh peer takes the
freed slot as the new survivor. The attempt that observes the non-empty queue is the one graded.
"""

from decimal import Decimal

from test_framework.messages import CInv, msg_getdata
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# protocol.h: MSG_DANDELION_TX
MSG_DANDELION_TX = 6
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
EMBARGO_SECONDS = 20
BURST = 40
# Chance per attempt that the drain wins the race is load-dependent: ~12% of runs
# on an idle machine, ~20% alongside a parallel suite. Three attempts keep the odds
# of never observing the precondition below one run in a hundred at the worst rate
# measured, and no run has been seen to need the third.
MAX_ATTEMPTS = 3


class StemDestination(P2PInterface):
    """Answers the discovery probe, records stem transactions, requests nothing."""

    def __init__(self):
        super().__init__()
        self.seen = set()

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_dandeliontx(self, message):
        self.seen.add(message.tx.rehash())

    def on_inv(self, message):
        pass

    def got(self, txid):
        with p2p_lock:
            return txid in self.seen


class DandelionDisconnectNoRequeueTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
        ]]

    def stem_destination(self, p2p_idx):
        peer = self.nodes[0].add_outbound_p2p_connection(StemDestination(), p2p_idx=p2p_idx)
        peer.request_dandelion_discovery()
        peer.sync_with_ping()
        return peer

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)

        self.log.info("Occupy both destination slots")
        leaving = self.stem_destination(0)
        survivor = self.stem_destination(1)
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)

        txids = []
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self.log.info("Attempt %d: originate a burst so announcements are still queued at disconnect", attempt)
            # Submitted as ONE batch request, not a loop of round trips. The node drains the
            # stem queue from its message-handling loop, so a burst paced by round-trip
            # latency races that drain and empties under load. A batch hands the node every
            # transaction back-to-back, which shortens the race window but cannot close it.
            requests, burst = [], []
            for _ in range(BURST):
                tx = self.wallet.create_self_transfer(fee_rate=Decimal("0.003"))
                requests.append(node.sendrawtransaction.get_request(hexstring=tx["hex"]))
                burst.append(tx["txid"])
            node.batch(requests)
            txids.extend(burst)

            before = {t for t in txids if survivor.got(t)}
            self.log.info("survivor already holds %d of %d before the disconnect", len(before), len(txids))

            self.log.info("Disconnect the other destination while its queue is non-empty")
            try:
                with node.assert_debug_log(["stem transactions still queued"], timeout=5):
                    leaving.peer_disconnect()
                    leaving.wait_for_disconnect()
                break
            except AssertionError:
                if attempt == MAX_ATTEMPTS:
                    raise AssertionError(
                        "the stem queue drained before every one of {} disconnects; "
                        "the non-empty-queue precondition was never observed".format(MAX_ATTEMPTS))
                # The queue drained first, so that attempt proved nothing. The node has
                # re-pointed its local route at the survivor, so the survivor is now the
                # peer whose queue fills -- swap roles and give it a fresh survivor.
                leaving = survivor
                survivor = self.stem_destination(attempt + 1)

        # Several scheduler ticks: a re-queue would have been sent by now.
        import time
        time.sleep(8)

        gained = {t for t in txids if survivor.got(t)} - before
        assert_equal(len(gained), 0)

        self.log.info("The transactions still reach the mempool when their embargoes expire")
        self.wait_until(lambda: all(t in node.getrawmempool() for t in txids),
                        timeout=6 * EMBARGO_SECONDS)


if __name__ == '__main__':
    DandelionDisconnectNoRequeueTest().main()
