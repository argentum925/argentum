#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""An ordinary transaction belongs in both pools.

BIP 156 keeps the stempool as a superset of the mempool: a Dandelion
transaction goes only to the stempool, but a typical transaction goes to the
mempool *and* to the stempool. Information flows one way, mempool to stempool.

That is what lets a stem transaction resolve a parent it shares with ordinary
traffic without reaching across pools, and it is what makes the stempool
self-consistent enough to be checked -- CTxMemPool::check() resolves each
entry's inputs against the UTXO set plus that pool's own entries, so a stem
child whose parent lives only in the mempool has no resolvable parent at all.

Observation note: the stempool has no RPC view; this test reads its size from
the line the embargo scheduler logs, and the scheduler logs nothing while no
transaction is embargoed.
So one stem transaction is parked under a long embargo to keep that heartbeat
running, and it is accounted for in the expected counts. This checks pool
sizes, not membership -- a unit test is the right place to assert identity.
"""

import re

from test_framework.messages import msg_dandeliontx, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

EMBARGO_SECONDS = 600
ORDINARY_TXS = 5

EMBARGO_LINE = re.compile(
    r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")


class QuietPeer(P2PInterface):
    def on_inv(self, message):
        pass


class P2PDandelionMempoolFlowTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            "-debug=mempool",
            "-persistmempool=0",
            "-checkmempool=1",
        ]]

    def log_size(self, node):
        with open(node.debug_log_path, "rb") as dl:
            dl.seek(0, 2)
            return dl.tell()

    def embargo_ticks(self, node, offset):
        with open(node.debug_log_path, "rb") as dl:
            dl.seek(offset)
            text = dl.read().decode("utf-8", errors="replace")
        return [tuple(int(v) for v in m) for m in EMBARGO_LINE.findall(text)]

    def next_embargo_tick(self, node, offset, timeout=60):
        self.wait_until(lambda: len(self.embargo_ticks(node, offset)) > 0, timeout=timeout)
        return self.embargo_ticks(node, offset)[0]

    def run_test(self):
        from test_framework.wallet import MiniWallet

        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 120)
        peer = node.add_p2p_connection(QuietPeer())

        self.log.info("Park one stem transaction so the embargo pass keeps reporting")
        stem = self.wallet.create_self_transfer()
        peer.send_and_ping(msg_dandeliontx(stem["tx"]))
        self.wait_until(lambda: self.embargo_ticks(node, 0) != [], timeout=30)
        # It is embargoed, so it is in the stempool and must not be in the mempool.
        assert stem["txid"] not in node.getrawmempool()

        self.log.info("Send %d ordinary transactions", ORDINARY_TXS)
        ordinary = [self.wallet.create_self_transfer() for _ in range(ORDINARY_TXS)]
        for tx in ordinary:
            peer.send_and_ping(msg_tx(tx["tx"]))
        for tx in ordinary:
            assert tx["txid"] in node.getrawmempool()
        assert_equal(len(node.getrawmempool()), ORDINARY_TXS)

        offset = self.log_size(node)
        embargoed, stempool, mempool = self.next_embargo_tick(node, offset)
        self.log.info("embargoed=%d stempool=%d mempool=%d", embargoed, stempool, mempool)

        # Control: the mempool count must be what we just put there, or the
        # reading is of something other than the traffic under test.
        assert_equal(mempool, ORDINARY_TXS)

        # The property: every ordinary transaction is in the stempool too, plus
        # the parked stem transaction which is only ever in the stempool.
        assert_equal(stempool, ORDINARY_TXS + 1)


if __name__ == "__main__":
    P2PDandelionMempoolFlowTest().main()
