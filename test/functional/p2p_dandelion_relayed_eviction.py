#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A RELAYED stem transaction still fluffs after the stempool has lost it.

BIP 156: "If the timer expires before the Dandelion transaction is observed as a typical
Bitcoin transaction, then the node MUST fluff the Dandelion transaction." The stempool can
lose a still-embargoed entry first -- eviction under its size limit, expiry, a conflicting
transaction, and both reorg removal paths all reach one -- and the expiry pass then has
nothing to fluff, so the transaction is dropped in silence.

A retained copy satisfies the requirement whichever removal took it, which is why the copy is
held rather than each removal site being guarded. Copies were previously kept only for
transactions this node originated, so a relayed one -- every transaction a relay hop carries --
was still dropped. That is the case here: the transaction arrives from a peer, never from this
node's own RPC.

1. RELAYED, NOT ORIGINATED -- the transaction is delivered as a Dandelion transaction from a
   peer, so nothing about it is ours. Asserted by its absence from the mempool on arrival.
2. EVICTED -- the stempool is driven past its limit so the stem-only entry is trimmed.
   Asserted, because without eviction the retained copy is never consulted and the test would
   pass on the stempool entry alone.
3. STILL FLUFFS -- it reaches the mempool when its embargo expires, from the retained copy.
   The log line for that path is asserted, so the case cannot pass on a stempool entry that
   was never evicted.
4. CONTROL -- a relayed transaction under no pressure fluffs the same way. Without it, a
   failure in case 3 would not distinguish "retention is broken" from "fluffing is broken".
"""

from decimal import Decimal

from test_framework.messages import msg_dandeliontx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_greater_than
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 30
# ~50 kvB each, enough of them to exceed the 5 MB cap the node is started with.
FILLER_WEIGHT = 200_000
FILLER_COUNT = 130


class QuietPeer(P2PInterface):
    def on_inv(self, message):
        pass


class DandelionRelayedEvictionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-maxmempool=5",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            "-debug=mempool",
        ]]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 400)
        peer = node.add_p2p_connection(QuietPeer())

        self.log.info("Case 4 (control): a relayed transaction under no pressure fluffs")
        control = self.wallet.create_self_transfer(fee_rate=Decimal("0.003"))
        peer.send_and_ping(msg_dandeliontx(control["tx"]))
        assert control["txid"] not in node.getrawmempool(), \
            "a stem transaction must not be in the mempool while embargoed"
        self.wait_until(lambda: control["txid"] in node.getrawmempool(),
                        timeout=4 * EMBARGO_SECONDS)

        self.log.info("Case 1: a RELAYED stem transaction arrives from a peer")
        victim = self.wallet.create_self_transfer(fee_rate=Decimal("0.003"))
        peer.send_and_ping(msg_dandeliontx(victim["tx"]))
        assert victim["txid"] not in node.getrawmempool(), \
            "a stem transaction must not be in the mempool while embargoed"

        self.log.info("Case 2: drive the stempool past its limit so the entry is trimmed")
        accepted = 0
        for _ in range(FILLER_COUNT):
            filler = self.wallet.create_self_transfer(
                fee_rate=Decimal("0.01"), target_weight=FILLER_WEIGHT)
            peer.send_and_ping(msg_dandeliontx(filler["tx"]))
            accepted += 1
        # 5 MB of pool against ~50 kvB per filler: this many guarantees the limit was passed and
        # trimming ran. Without it the victim might simply still be in the stempool.
        assert_greater_than(accepted, 100)
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
            log = dl.read()
        assert "AcceptToStemPool" in log, "no stem transaction was ever accepted"

        self.log.info("Case 3: it must still reach the mempool when its embargo expires")
        with node.assert_debug_log(["is no longer in the stempool; fluffing the retained copy"],
                                   timeout=6 * EMBARGO_SECONDS):
            self.wait_until(lambda: victim["txid"] in node.getrawmempool(),
                            timeout=6 * EMBARGO_SECONDS)


if __name__ == '__main__':
    DandelionRelayedEvictionTest().main()
