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

1. NOT RE-QUEUED -- the surviving destination never receives, in any form, a transaction that was
   queued for the peer that left.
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
    """Answers the discovery probe, records transactions in every form they arrive in, requests nothing.

    The forms are a stem transaction, an ordinary tx (which the node pushes to a stem destination
    that has not answered the probe) and an inv that names the transaction (which the node sends
    once it is public)."""

    def __init__(self):
        super().__init__()
        self.seen = set()
        self.plain = set()
        self.announced = set()

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_dandeliontx(self, message):
        self.seen.add(message.tx.rehash())

    def on_tx(self, message):
        # Hashed here, not later: every msg_tx the framework deserializes reuses one CTransaction.
        self.plain.add(message.tx.rehash())

    def on_inv(self, message):
        # Requests nothing, so a tx this peer records was pushed to it unasked. An inv names a
        # transaction by txid or by wtxid; both are kept.
        self.announced.update(i.hash for i in message.inv)

    def forms(self, txid, wtxid):
        """The forms in which the transaction has reached this peer."""
        with p2p_lock:
            found = set()
            if txid in self.seen:
                found.add("dandeliontx")
            if txid in self.plain:
                found.add("tx")
            if {int(txid, 16), int(wtxid, 16)} & self.announced:
                found.add("inv")
            return found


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

    def received(self, peer, txids, wtxids):
        """Each (txid, form) pair for a transaction in txids that has reached peer."""
        return {(t, form) for t in txids for form in peer.forms(t, wtxids[t])}

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)

        self.log.info("Occupy both destination slots")
        leaving = self.stem_destination(0)
        survivor = self.stem_destination(1)
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)

        txids, wtxids = [], {}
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
                wtxids[tx["txid"]] = tx["wtxid"]
            node.batch(requests)
            txids.extend(burst)

            before = self.received(survivor, txids, wtxids)
            self.log.info("survivor already holds %d of %d before the disconnect", len({t for t, _ in before}), len(txids))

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

        # A re-queue in any form counts: a stem transaction, an ordinary tx or an inv. Only an inv
        # for an earlier attempt's transaction that is public by now is excused: it can be the
        # announcement of that transaction's fluff. The graded burst must still be inside its
        # embargo, so nothing of it is excused. Nothing here takes a transaction out of the
        # mempool, so one still outside it after the read was outside it at the read.
        survivor.sync_with_ping()
        received = self.received(survivor, txids, wtxids)
        public = set(node.getrawmempool())
        assert not public & set(burst), "an embargo of the graded burst ended before the read; the read proves nothing"
        gained = {(t, form) for t, form in received - before if not (form == "inv" and t in public)}
        assert_equal(gained, set())

        self.log.info("The transactions still reach the mempool when their embargoes expire")
        self.wait_until(lambda: all(t in node.getrawmempool() for t in txids),
                        timeout=6 * EMBARGO_SECONDS)


if __name__ == '__main__':
    DandelionDisconnectNoRequeueTest().main()
