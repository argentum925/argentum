#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a stem transaction can spend a parent held only by the mempool.

Stem validation resolves inputs against the stempool and, failing that, against the
mempool. Ordinary traffic reaches both pools, so most parents are in both and the second
lookup never runs -- but a package submitted with submitpackage goes to the mempool alone,
and a stem child of such a parent is a live, remotely-reachable case. Without the second
lookup that child has no resolvable parent: it is refused as an orphan, and the consensus
re-check that follows loses the coin it was about to verify.

1. MEMPOOL-ONLY PARENT -- a submitpackage parent is in the mempool and not in the stempool.
   The stempool has no RPC, so its size is read from the line the embargo scheduler logs; a
   transaction is parked under a long embargo to keep that heartbeat running, and is counted
   in the expected totals.
2. ACCEPTED -- a stem transaction spending that parent's unspent output is accepted, which
   only the mempool lookup can explain: the parent is unconfirmed, so the UTXO set cannot
   supply it.
3. CONTROL -- a stem transaction whose parent is in neither pool is refused. Without this,
   case 2 would not show that acceptance depends on the parent being findable at all.
"""

import re
from decimal import Decimal

from test_framework.authproxy import JSONRPCException
from test_framework.messages import msg_dandeliontx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 600
EMBARGO_LINE = re.compile(
    r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")


class QuietPeer(P2PInterface):
    def on_inv(self, message):
        pass


class DandelionStemMempoolParentTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-checkmempool=1",
            "-debug=dandelion",
        ]]

    def pool_sizes(self, offset):
        """The (embargoed, stempool, mempool) triples logged since `offset`."""
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(offset)
            text = dl.read().decode("utf-8", errors="replace")
        return [(int(a), int(b), int(c)) for a, b, c in EMBARGO_LINE.findall(text)]

    def log_size(self):
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(0, 2)
            return dl.tell()

    def wait_for_pools(self, offset, stempool, mempool, timeout=40):
        self.wait_until(lambda: any(s == stempool and m == mempool
                                    for _, s, m in self.pool_sizes(offset)), timeout=timeout)

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 150)
        peer = node.add_p2p_connection(QuietPeer())

        self.log.info("Park one stem transaction so the embargo pass keeps reporting pool sizes")
        parked = self.wallet.create_self_transfer(fee_rate=Decimal("0.003"))
        peer.send_and_ping(msg_dandeliontx(parked["tx"]))
        offset = self.log_size()
        self.wait_for_pools(offset, stempool=1, mempool=0)

        self.log.info("Case 1: submitpackage puts a parent in the mempool only")
        parent = self.wallet.create_self_transfer_multi(num_outputs=2)
        child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][0])
        try:
            node.submitpackage([parent["hex"], child["hex"]])
        except JSONRPCException as e:
            # The package is accepted and then re-broadcast one transaction at a time; with
            # Dandelion enabled that second step reports the transactions it just added as
            # already present. The submission itself succeeded, which the assertion below
            # checks, so tolerate exactly that error and nothing else.
            if "txn-already-in-mempool" not in str(e):
                raise
        assert parent["txid"] in node.getrawmempool(), "the package parent must be in the mempool"
        offset = self.log_size()
        # Two in the mempool, and the stempool still holds only the parked transaction.
        self.wait_for_pools(offset, stempool=1, mempool=2)

        self.log.info("Case 2: a stem child of that mempool-only parent is accepted")
        stem_child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][1])
        peer.send_and_ping(msg_dandeliontx(stem_child["tx"]))
        offset = self.log_size()
        self.wait_for_pools(offset, stempool=2, mempool=2)

        self.log.info("Case 3 (control): a stem transaction with no parent anywhere is refused")
        orphan_parent = self.wallet.create_self_transfer_multi(num_outputs=2)  # never submitted
        orphan = self.wallet.create_self_transfer(utxo_to_spend=orphan_parent["new_utxos"][0])
        peer.send_and_ping(msg_dandeliontx(orphan["tx"]))
        offset = self.log_size()
        # The stempool count must stay where case 2 left it.
        self.wait_for_pools(offset, stempool=2, mempool=2)
        assert orphan["txid"] not in node.getrawmempool()


if __name__ == '__main__':
    DandelionStemMempoolParentTest().main()
