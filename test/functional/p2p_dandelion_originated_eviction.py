#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a transaction this node originated still fluffs after the stempool evicts it.

A transaction submitted here goes to the stempool and not to the mempool, so the stempool
holds the only copy while the embargo runs. The stempool shares the mempool's size limit,
and the entries the mempool also holds are protected from eviction, so a stem-only entry is
exactly what eviction takes under pressure. If the transaction were only ever read back from
the stempool, expiry would find nothing and the transaction would be dropped in silence --
after the RPC that accepted it had already returned success. BIP 156 requires the
transaction to fluff when its timer expires.

1. SURVIVES -- an originated transaction that the stempool evicted still reaches the mempool
   when its embargo expires.
2. CONTROL -- an originated transaction under no pressure fluffs the same way. If it did not,
   the test would never have observed a fluff at all and case 1 would prove nothing.

Pressure is applied with further originations, which is what fills the stempool here: a
transaction submitted over RPC on a Dandelion node goes to the stempool, so the pool reaches
its limit and trims the stem-only entries.
"""

from decimal import Decimal

from test_framework.authproxy import JSONRPCException
from test_framework.messages import CInv, msg_getdata
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_greater_than
from test_framework.wallet import MiniWallet

# protocol.h: MSG_DANDELION_TX
MSG_DANDELION_TX = 6
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# The fillers must evict the victim before its embargo expires. The loop took 4.9 s on an
# idle machine; 60 s keeps a loaded one from losing that race.
EMBARGO_SECONDS = 60
# ~50 kvB each; enough of them to exceed the 5 MB cap the node is started with.
FILLER_WEIGHT = 200_000
FILLER_COUNT = 120


class DandelionPeer(P2PInterface):
    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_inv(self, message):
        pass


class DandelionOriginatedEvictionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-maxmempool=5",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
        ]]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 400)

        self.log.info("Attach the stem destination so originated transactions are stemmed")
        dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)

        self.log.info("Control: an originated transaction under no pressure fluffs")
        control = self.wallet.create_self_transfer(fee_rate=Decimal("0.003"))
        node.sendrawtransaction(control["hex"])
        assert control["txid"] not in node.getrawmempool(), "an originated tx starts in the stempool only"
        self.wait_until(lambda: control["txid"] in node.getrawmempool(), timeout=4 * EMBARGO_SECONDS)

        self.log.info("Originate the transaction that will be evicted")
        victim = self.wallet.create_self_transfer(fee_rate=Decimal("0.003"))
        node.sendrawtransaction(victim["hex"])
        assert victim["txid"] not in node.getrawmempool(), "an originated tx starts in the stempool only"

        self.log.info("Fill the stempool past its limit so the stem-only entries are trimmed")
        accepted = 0
        for _ in range(FILLER_COUNT):
            tx = self.wallet.create_self_transfer(fee_rate=Decimal("0.01"), target_weight=FILLER_WEIGHT)
            try:
                node.sendrawtransaction(tx["hex"], maxfeerate=0)
                accepted += 1
            except JSONRPCException as e:
                # Only the pool being at its limit may end the loop.
                assert_equal(e.error["code"], -26)
                assert e.error["message"].startswith(("mempool full", "mempool min fee not met")), e.error["message"]
                break
        # The pool holds 5 MB and each filler is ~50 kvB, so this many guarantees the limit
        # was reached and trimming ran; without it the test could pass having evicted nothing.
        assert_greater_than(accepted, 90)

        self.log.info("The evicted transaction must still fluff when its embargo expires")
        # Assert on the retained-copy path specifically. Without this the test passes whenever
        # the stempool still holds the victim at expiry -- which is what happens if the filler
        # loop runs long on a loaded machine -- and it would then never exercise the fix again.
        with self.nodes[0].assert_debug_log(["is no longer in the stempool; fluffing the retained copy"],
                                            timeout=6 * EMBARGO_SECONDS):
            self.wait_until(lambda: victim["txid"] in node.getrawmempool(), timeout=6 * EMBARGO_SECONDS)


if __name__ == '__main__':
    DandelionOriginatedEvictionTest().main()
