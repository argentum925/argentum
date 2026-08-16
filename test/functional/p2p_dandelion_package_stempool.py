#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A package-accepted transaction enters the stempool as well as the mempool.

BIP 156: "When a typical Bitcoin transaction arrives, the transaction MUST be added to the
mempool and MUST be added to the stempool." Package acceptance is the third way into the
mempool, alongside the two AcceptToMemoryPool overloads that reorg resurrection and the
mempool.dat reload both reach. It fed the mempool alone, so a submitpackage transaction was
missing from the stempool and a stem transaction spending it could only be resolved through
the secondary-pool lookup rather than from the stempool itself.

Neither pool has an RPC, so the stempool count is read from the line the embargo pass logs
each second; a transaction is parked under a long embargo to keep that heartbeat running and
is counted in the expected totals.

1. BASELINE -- with one parked stem transaction, stempool = 1 and mempool = 0.
2. BOTH POOLS -- submitpackage adds a parent and a child to the mempool, and the stempool
   count rises by the same two. Before the fix it stayed at 1.
3. CONTROL -- an ordinary transaction sent as a plain TX also lands in both, so case 2 is
   about the package path specifically and not about the counter being stuck.
"""

import re
from decimal import Decimal

from test_framework.messages import msg_dandeliontx, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 600
EMBARGO_LINE = re.compile(
    r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")


class QuietPeer(P2PInterface):
    def on_inv(self, message):
        pass


class DandelionPackageStempoolTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-checkmempool=1",
            "-debug=dandelion",
        ]]

    def log_size(self):
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(0, 2)
            return dl.tell()

    def pool_sizes(self, offset):
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(offset)
            text = dl.read().decode("utf-8", errors="replace")
        return [(int(a), int(b), int(c)) for a, b, c in EMBARGO_LINE.findall(text)]

    def wait_for_pools(self, offset, stempool, mempool, timeout=40):
        self.wait_until(lambda: any(s == stempool and m == mempool
                                    for _, s, m in self.pool_sizes(offset)), timeout=timeout)

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 150)
        peer = node.add_p2p_connection(QuietPeer())

        self.log.info("Case 1: park one stem transaction so the pass keeps reporting sizes")
        parked = self.wallet.create_self_transfer(fee_rate=Decimal("0.003"))
        peer.send_and_ping(msg_dandeliontx(parked["tx"]))
        offset = self.log_size()
        self.wait_for_pools(offset, stempool=1, mempool=0)

        self.log.info("Case 2: a submitpackage parent and child enter BOTH pools")
        parent = self.wallet.create_self_transfer_multi(num_outputs=2)
        child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][0])
        node.submitpackage([parent["hex"], child["hex"]])
        mempool = node.getrawmempool()
        assert parent["txid"] in mempool and child["txid"] in mempool, \
            "the package must be in the mempool, or this proves nothing about the stempool"
        offset = self.log_size()
        # mempool = the two package transactions; stempool = those two plus the parked stem one.
        self.wait_for_pools(offset, stempool=3, mempool=2)

        self.log.info("Case 3 (control): an ordinary transaction also enters both")
        ordinary = self.wallet.create_self_transfer()
        peer.send_and_ping(msg_tx(ordinary["tx"]))
        assert ordinary["txid"] in node.getrawmempool()
        offset = self.log_size()
        self.wait_for_pools(offset, stempool=4, mempool=3)


if __name__ == '__main__':
    DandelionPackageStempoolTest().main()
