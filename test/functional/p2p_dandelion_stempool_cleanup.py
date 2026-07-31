#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a Dandelion stem transaction leaves the stempool when it is mined.

A stem transaction is held in the stempool and, when its embargo expires, promoted
into the mempool -- at which point it lives in both pools, exactly as a locally
originated transaction would. It leaves the stempool the same way it leaves the
mempool: when a block confirms it, removeForBlock() drops it from both.

Before this was wired up, removeForBlock() ran on the mempool but not the stempool,
so a confirmed transaction lingered in the stempool as a phantom ancestor. Its
descendants' ancestor counts kept climbing until a fresh stem transaction tripped
the ancestor limit and was rejected, silently stalling the stem path.

Neither pool has an RPC, so the stempool count is read from the line the embargo
pass logs each second under -debug=dandelion. The oracle:

  * a promoted-but-unmined stem transaction STAYS in the stempool (it is not evicted
    early) -- with one other transaction embargoed, the stempool holds two;
  * once a block confirms it, it LEAVES the stempool -- the count drops to one.
"""

import re

from test_framework.messages import msg_dandeliontx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.wallet import MiniWallet

# Long enough that the observer transaction stays embargoed across the block we mine.
EMBARGO_SECONDS = 30

# net_processing.cpp: the embargo pass logs this every second while any embargo is live.
EMBARGO_LINE = re.compile(r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")


class DandelionStempoolCleanupTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        # Fixed embargo, no fluff dice: pool counts are exact and a stem transaction
        # stays in the stempool for precisely its embargo, not a tick longer.
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            "-debug=mempool",
        ]]

    def embargo_lines(self, offset):
        """Every (embargoed, stempool, mempool) triple logged since byte `offset`."""
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(offset)
            text = dl.read().decode("utf-8", errors="replace")
        return [(int(a), int(b), int(c)) for a, b, c in EMBARGO_LINE.findall(text)]

    def log_size(self):
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(0, 2)
            return dl.tell()

    def wait_for_embargo_state(self, offset, embargoed, stempool, context, timeout=40):
        """Wait until the pass logs the given (embargoed, stempool) pair since `offset`."""
        def seen():
            return any(e == embargoed and s == stempool for e, s, _ in self.embargo_lines(offset))
        self.wait_until(seen, timeout=timeout)

    def send_stem_tx(self, peer, tx):
        peer.send_and_ping(msg_dandeliontx(tx["tx"]))

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 120)
        peer = node.add_p2p_connection(P2PInterface())

        self.log.info("Send a stem transaction and let its embargo promote it into the mempool")
        promoted = self.wallet.create_self_transfer()
        self.send_stem_tx(peer, promoted)
        # Fluffed into the mempool when its embargo expires; now in BOTH pools.
        self.wait_until(lambda: promoted["txid"] in node.getrawmempool(), timeout=2 * EMBARGO_SECONDS)

        self.log.info("With one other transaction embargoed, the promoted tx still sits in the stempool")
        offset = self.log_size()
        observer = self.wallet.create_self_transfer()
        self.send_stem_tx(peer, observer)
        # 1 embargoed (observer), stempool=2 (promoted lingering + observer): the promoted
        # transaction is NOT evicted early -- it waits in the stempool until it is mined.
        self.wait_for_embargo_state(offset, embargoed=1, stempool=2,
                                    context="promoted tx lingers in the stempool until mined")

        self.log.info("Mining the promoted transaction drops it from the stempool")
        assert promoted["txid"] in node.getrawmempool(), "promoted tx should still be in the mempool"
        self.generate(self.wallet, 1)
        assert promoted["txid"] not in node.getrawmempool(), "promoted tx should have been mined"

        offset = self.log_size()
        # 1 embargoed (observer), stempool=1 (observer only): removeForBlock cleared the
        # now-confirmed transaction from the stempool. The observer, unmined, stays.
        self.wait_for_embargo_state(offset, embargoed=1, stempool=1,
                                    context="confirmed tx removed from the stempool on block connect")


if __name__ == '__main__':
    DandelionStempoolCleanupTest().main()
