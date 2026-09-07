#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A reorg that makes a stem transaction's coinbase input immature must evict it.

A reorg leaves the pools holding transactions the new chain would not accept, so
MaybeUpdateMempoolForReorg walks each pool with removeForReorg and drops the entries
that are no longer final, whose sequence locks no longer hold, or that spend a coinbase
the shorter chain has not matured yet. It makes that pass over the stempool, the second
pool this node keeps for Dandelion stem relay, as well as over the mempool.

This test pins the stempool pass. Nothing else in a reorg can reach the transaction it
uses: the other stempool removal, DisconnectTip's removeRecursive, fires only for
transactions the disconnect pool DROPS, and that pool only drops past its 20,000 kB cap
(MAX_DISCONNECTED_TX_POOL_SIZE) -- one disconnected block cannot fill it. The coinbase
being spent is not in the disconnected block either, so the removeRecursive that
MaybeUpdateMempoolForReorg itself runs for each transaction it does not resurrect cannot
reach it. If the stempool pass is gone, nothing takes the transaction out.

Making a coinbase spend immature needs the chain to get SHORTER. On a live network a
reorg can do that: the node follows the chain with the most work, not the most blocks,
and the work a block adds changes with difficulty. Regtest gives every block the same
work, so this test shrinks the chain with invalidateblock instead, as the mempool's own
mempool_reorg.py does. invalidateblock disconnects one block through the same
DisconnectTip and MaybeUpdateMempoolForReorg the network path uses.

Maturity on regtest is COINBASE_MATURITY_2 (100): a spend is valid when the block that
would hold it, tip + 1, is at least 100 blocks above the coinbase. The two stem
transactions here sit on either side of that line by ONE block:

  * the subject spends the shallowest coinbase the current tip matures, height tip - 99,
    so losing one block makes it immature and the pass must drop it;
  * the bystander spends the coinbase one block deeper, which is still mature at the lower
    tip, so it must survive -- a count that fell by two would mean the pass had emptied
    the pool rather than filtered it.

The stempool has no RPC, so its size is read from the line the embargo pass logs each
second under -debug=dandelion, as in p2p_dandelion_stempool_cleanup.py. Which of the two
is left is then settled by offering each one a child: the stempool accepts a child whose
parent it still holds, and holds an orphan back.
"""

import re

from test_framework.blocktools import COINBASE_MATURITY
from test_framework.messages import msg_dandeliontx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# Longer than the test, so both stem transactions stay embargoed -- and the embargo pass
# keeps logging the stempool size -- from the moment they arrive to the last assertion.
EMBARGO_SECONDS = 600

# net_processing.cpp: the embargo pass logs this every second while any embargo is live.
EMBARGO_LINE = re.compile(r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")


class QuietPeer(P2PInterface):
    """Takes stem transactions without answering the inv chatter."""

    def on_inv(self, message):
        pass


class DandelionReorgImmatureTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            # Long embargo and no fluff dice: both transactions must still be in the
            # stempool when the chain shrinks, not already fluffed into the mempool.
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            "-debug=mempool",
            "-persistmempool=0",
            "-checkmempool=1",
        ]]

    def log_size(self):
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(0, 2)
            return dl.tell()

    def embargo_lines(self, offset):
        """Every (embargoed, stempool, mempool) triple logged since byte `offset`."""
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(offset)
            text = dl.read().decode("utf-8", errors="replace")
        return [(int(a), int(b), int(c)) for a, b, c in EMBARGO_LINE.findall(text)]

    def next_embargo_line(self, offset, timeout=30):
        """The first (embargoed, stempool, mempool) triple logged after byte `offset`."""
        self.wait_until(lambda: len(self.embargo_lines(offset)) > 0, timeout=timeout)
        return self.embargo_lines(offset)[0]

    def coinbase_utxo(self, height):
        """The wallet's coinbase output of the block at `height`."""
        node = self.nodes[0]
        txid = node.getblock(node.getblockhash(height))["tx"][0]
        utxo = self.wallet.get_utxo(txid=txid)
        # Both assertions guard the arithmetic below: a non-coinbase input skips the
        # maturity branch entirely, and a wrong height moves the spend off the boundary.
        assert utxo["coinbase"], "input at height {} is not a coinbase output".format(height)
        assert_equal(utxo["height"], height)
        return utxo

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)

        self.log.info("Mine the coinbases this test spends, so the wallet owns them")
        self.generate(self.wallet, COINBASE_MATURITY + 2)
        tip_height = node.getblockcount()
        # tip + 1 - height >= 100 is the maturity rule, so tip - 99 is the shallowest
        # coinbase this tip matures and tip - 100 is the first one with a block to spare.
        subject_height = tip_height - (COINBASE_MATURITY - 1)
        bystander_height = subject_height - 1
        self.log.info("Tip %d: the boundary coinbase is at height %d, the deeper one at %d",
                      tip_height, subject_height, bystander_height)

        peer = node.add_p2p_connection(QuietPeer())

        self.log.info("Two stem transactions, one on each side of the maturity line")
        subject = self.wallet.create_self_transfer(utxo_to_spend=self.coinbase_utxo(subject_height))
        bystander = self.wallet.create_self_transfer(utxo_to_spend=self.coinbase_utxo(bystander_height))
        offset = self.log_size()
        peer.send_and_ping(msg_dandeliontx(subject["tx"]))
        peer.send_and_ping(msg_dandeliontx(bystander["tx"]))
        # Both alive and embargoed: the mempool is empty, so the stempool holds exactly 2.
        self.wait_until(lambda: any(s == m + 2 for _, s, m in self.embargo_lines(offset)),
                        timeout=30)
        assert_equal(node.getrawmempool(), [])

        self.log.info("Invalidate the tip: the chain gets one block shorter")
        node.invalidateblock(node.getbestblockhash())
        assert_equal(node.getblockcount(), tip_height - 1)
        # The RPC returns only after the disconnect, so every line logged from here on
        # reports the stempool as the reorg left it.
        offset = self.log_size()

        embargoed, stempool, mempool_size = self.next_embargo_line(offset)
        self.log.info("  after the reorg: embargoed=%d stempool=%d mempool=%d",
                      embargoed, stempool, mempool_size)
        assert_equal(mempool_size, len(node.getrawmempool()))
        # One of the two is gone. An offset of 2 would mean the now-immature spend
        # outlived the block that matured it; 0 would mean both were dropped.
        assert_equal(stempool, mempool_size + 1)

        self.log.info("Confirm which one is left, by what the stempool will still build on")
        # A stem transaction resolves its inputs against both pools, so acceptance of a
        # child is a direct read of whether the parent is still held.
        orphan_probe = self.wallet.create_self_transfer(utxo_to_spend=subject["new_utxo"])
        offset = self.log_size()
        peer.send_and_ping(msg_dandeliontx(orphan_probe["tx"]))
        _, s, m = self.next_embargo_line(offset)
        assert_equal(s, m + 1)

        bystander_probe = self.wallet.create_self_transfer(utxo_to_spend=bystander["new_utxo"])
        offset = self.log_size()
        peer.send_and_ping(msg_dandeliontx(bystander_probe["tx"]))
        self.wait_until(lambda: any(s == m + 2 for _, s, m in self.embargo_lines(offset)),
                        timeout=30)


if __name__ == '__main__':
    DandelionReorgImmatureTest().main()
