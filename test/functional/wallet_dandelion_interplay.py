#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Core node flows with Dandelion ON: the shipped default, exercised deliberately.

Regtest defaults Dandelion off so the inherited suite keeps its submit-then-observe premise; the
cost is that no test outside the dandelion suite runs the shipped (default-on) configuration. This
file is that coverage, made deliberate: the everyday flows -- spending, mining, restarting -- run
WITH the stem phase active, and every assertion is about delivery THROUGH the embargo, never about
instant visibility. The two wallet defects this class of coverage exists to catch were both of
exactly this shape: visible only when ordinary wallet activity meets an active embargo.

Phases:
1. Spending: chained sends while every parent is still embargoed -- the wallet stays liquid, the
   chain stays silent until it fluffs, everything is delivered and mines.
2. Mining: a block mined during the embargo must NOT contain the transaction (it is not public);
   a block mined after the fluff must.
3. Restart mid-embargo: a transaction embargoed at shutdown is not lost -- the wallet resubmits it
   on load and it still reaches the mempool. Control: with -walletbroadcast=0 it must NOT
   reappear, proving both that the resubmit is the delivery mechanism and that the wait can fail.
4. Negative control: the same flow with -dandelion=0 reaches the mempool at once.
"""

import time
from decimal import Decimal

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

EMBARGO_SECONDS = 4
DANDELION_ARGS = ["-dandelion=1", "-dandelionembargo={}".format(EMBARGO_SECONDS),
                  "-dandelionfluff=0"]


class DandelionInterplayTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [DANDELION_ARGS]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def deliver_all(self, node, txids, timeout=90):
        self.wait_until(lambda: all(t in node.getrawmempool() for t in txids), timeout=timeout)

    def run_test(self):
        node = self.nodes[0]
        self.generate(node, 101, sync_fun=self.no_op)
        addr = node.getnewaddress()

        self.log.info("Phase 1: chained spending while every parent is embargoed")
        node.sendall(recipients=[node.getnewaddress()])
        self.generate(node, 1, sync_fun=self.no_op)
        # One confirmed coin: every send after the first can only spend embargoed change.
        txids = [node.sendtoaddress(addr, Decimal("0.1")) for _ in range(3)]
        assert_equal(node.getrawmempool(), [])
        # The wallet's own view stays coherent while everything it sent is still hidden:
        # nothing is confirmed, and the chain's outputs remain part of its spendable balance.
        balances = node.getbalances()["mine"]
        assert balances["trusted"] + balances["untrusted_pending"] > 0, \
            "the wallet lost sight of its funds while they were embargoed"
        self.deliver_all(node, txids)
        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getrawmempool(), [])
        for txid in txids:
            assert_equal(node.gettransaction(txid)["confirmations"], 1)

        self.log.info("Phase 2: a block mined during the embargo excludes the transaction")
        embargoed = node.sendtoaddress(addr, Decimal("0.1"))
        block_during = self.generate(node, 1, sync_fun=self.no_op)[0]
        assert embargoed not in node.getblock(block_during)["tx"], \
            "an embargoed transaction was mined -- it was public after all"
        self.wait_until(lambda: embargoed in node.getrawmempool(), timeout=90)
        block_after = self.generate(node, 1, sync_fun=self.no_op)[0]
        assert embargoed in node.getblock(block_after)["tx"], \
            "the fluffed transaction did not mine"

        self.log.info("Phase 3: a transaction embargoed at shutdown is redelivered after restart")
        lost_candidate = node.sendtoaddress(addr, Decimal("0.1"))
        assert lost_candidate not in node.getrawmempool()
        # The stempool and the embargo map are memory-only; delivery across the restart is the
        # wallet's job, via resubmission on load.
        self.restart_node(0, extra_args=DANDELION_ARGS)
        self.wait_until(lambda: lost_candidate in node.getrawmempool(), timeout=120)
        self.generate(node, 1, sync_fun=self.no_op)

        self.log.info("Phase 3 control: with -walletbroadcast=0 nothing redelivers")
        silent = node.sendtoaddress(addr, Decimal("0.1"))
        assert silent not in node.getrawmempool()
        self.restart_node(0, extra_args=DANDELION_ARGS + ["-walletbroadcast=0"])
        # Give it every chance the delivering arm needed; it must still not appear.
        time.sleep(EMBARGO_SECONDS + 4)
        assert silent not in node.getrawmempool(), \
            "the transaction reappeared without the wallet's resubmit -- the control is broken"
        # Leave the node able to deliver it, so the test ends with nothing stranded.
        self.restart_node(0, extra_args=DANDELION_ARGS)
        self.wait_until(lambda: silent in node.getrawmempool(), timeout=120)
        self.generate(node, 1, sync_fun=self.no_op)

        self.log.info("Phase 4 (negative control): -dandelion=0 reaches the mempool at once")
        self.restart_node(0, extra_args=["-dandelion=0"])
        instant = node.sendtoaddress(addr, Decimal("0.1"))
        assert instant in node.getrawmempool(), "non-Dandelion broadcast failed"


if __name__ == "__main__":
    DandelionInterplayTest().main()
