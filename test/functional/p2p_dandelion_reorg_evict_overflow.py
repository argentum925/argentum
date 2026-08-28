#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a reorg which overflows the disconnect pool keeps both pools consistent.

During a reorg the transactions of each disconnected block are held so they can be re-added
afterwards. That store is bounded, and when it overflows the oldest entries are dropped rather than
re-added -- so their descendants are orphaned and have to be removed from every pool that holds
them. This test drives that scenario at full scale and pins the outcome: the eviction demonstrably
happens (the dropped parent must NOT be resurrected), the orphaned child is gone from the mempool,
and both pools come out consistent under -checkmempool=1.

The reorg MUST come from a competing longer chain, never from invalidateblock: InvalidateBlock
constructs a FRESH disconnect pool for every single block it detaches (validation.cpp, the
DisconnectedBlockTransactions inside its while-loop) and flushes it through
MaybeUpdateMempoolForReorg before the next iteration, so its pool never accumulates past one
block's transactions and the overflow this test exists for is structurally unreachable on that
path -- with any amount of padding, on any binary. An earlier version of this test used
invalidateblock; every one of its ~250 padding transactions was resurrected, nothing was ever
evicted, and its assertions passed for unrelated reasons. Only ActivateBestChainStep's disconnect
loop shares one pool across all detached blocks.

The padding transactions exist only to push the disconnect pool past its bound; the transaction the
scenario is about is the small child left unconfirmed across the reorg.
"""
from test_framework.blocktools import COINBASE_MATURITY
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# kernel/disconnected_transactions.h: MAX_DISCONNECTED_TX_POOL_SIZE is 20'000 kB.
DISCONNECT_POOL_BYTES = 20_000 * 1000
# Deliberately ABOVE 262'144 weight -- the point where a data-push padding would have needed
# OP_PUSHDATA4. MiniWallet pads with single-byte opcodes and no length prefix, so that regime is
# no longer special, and this is the one test that fills a pool with transactions large enough to
# prove it against a running node. Ceiling is MAX_STANDARD_TX_WEIGHT (400'000) and the padding
# script must also stay under MAX_OP_RETURN_RELAY (100'000 bytes = 400'000/4, policy.h:78);
# 390'000 weight is ~97'400 script bytes, inside both. Bigger transactions also mean fewer of them
# to reach the same total.
PAD_TX_WEIGHT = 390_000

EXTRA_ARGS = [
    "-checkmempool=1",     # arms the pool consistency check this test is about
    "-minrelaytxfee=0",    # the padding is bulk, not economics
    # arg: the stempool must exist and mirror the mempool, and it does BOTH regardless of
    # -dandelion: the pool is constructed unconditionally and AddAcceptedTxToStempool
    # mirrors every mempool acceptance into it. What -dandelion=0 removes is the
    # origination embargo, which this test does not want -- with it on, the padding
    # transactions stay in the stempool until their timers expire and never reach the
    # mempool this test needs them in. The subject here is the disconnect-pool overflow
    # mirroring, not the stem path.
    "-dandelion=0",
]


class DandelionReorgEvictOverflowTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [EXTRA_ARGS, EXTRA_ARGS]

    def run_test(self):
        node = self.nodes[0]
        builder = self.nodes[1]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, COINBASE_MATURITY + 600)
        self.sync_blocks()

        # node1 stays at the fork point and later serves the competing chain.
        self.log.info("Split the network at the fork point")
        fork_hash = node.getbestblockhash()
        self.disconnect_nodes(0, 1)

        # The disconnect pool trims from the FRONT, and the front is what was confirmed closest
        # to the tip (see the order note in kernel/disconnected_transactions.h). So the parent has
        # to sit in a block NEAR THE TIP to be the thing that gets dropped, with the bulk below it
        # to push the pool past its bound. Putting the parent below the padding instead leaves it at
        # the back, where it is never evicted and the test proves nothing.
        self.log.info("Lay down %d bytes of padding BELOW the parent", DISCONNECT_POOL_BYTES)
        padded = 0
        batch = 0
        chain_a_blocks = 0
        while padded < DISCONNECT_POOL_BYTES + 4_000_000:
            tx = self.wallet.send_self_transfer(
                from_node=node, target_weight=PAD_TX_WEIGHT, confirmed_only=True)
            padded += tx["tx"].get_vsize()
            batch += 1
            if batch % 40 == 0:
                self.generate(self.wallet, 1, sync_fun=self.no_op)
                chain_a_blocks += 1
        self.generate(self.wallet, 1, sync_fun=self.no_op)
        chain_a_blocks += 1
        self.log.info("Padded %d bytes over %d blocks", padded, chain_a_blocks)

        self.log.info("Confirm the parent in a block NEAR THE TIP, and leave its child unconfirmed")
        parent = self.wallet.send_self_transfer(from_node=node, confirmed_only=True)
        # The sentinel is the eviction PROOF. Parent-absence cannot be one: the reorg's
        # resurrection burst can push the mempool over its size limit, and the resulting trim
        # removes low-fee entries whether or not the disconnect pool ever overflowed -- measured
        # on an earlier version of this arm, which passed identically with the overflow disabled.
        # The trim takes the LOWEST feerate first and the padding pays only MiniWallet's default
        # fee_rate of 0.03 ARG/kvB, so a small transaction at a higher feerate confirmed beside the
        # parent survives any trim; only front-eviction from the overflowing disconnect pool
        # explains its absence after the reorg.
        sentinel = self.wallet.send_self_transfer(
            from_node=node, fee_rate=100 * node.getnetworkinfo()["relayfee"] + 1, confirmed_only=True)
        self.generate(self.wallet, 1, sync_fun=self.no_op)
        chain_a_blocks += 1
        child = self.wallet.send_self_transfer(
            from_node=node, utxo_to_spend=parent["new_utxo"])
        assert child["txid"] in node.getrawmempool(), "child did not reach the mempool"

        # The competing chain: longer, empty, built from the fork point on the isolated node.
        # Connecting the nodes makes node0 switch to it through ActivateBestChain, whose disconnect
        # loop accumulates EVERY detached block into one shared disconnect pool -- the only path on
        # which the pool can overflow.
        self.log.info("Build a longer competing chain and reorg node0 onto it")
        self.generate(builder, chain_a_blocks + 2, sync_fun=self.no_op)
        self.connect_nodes(0, 1)
        self.sync_blocks()
        assert_equal(node.getbestblockhash(), builder.getbestblockhash())

        mempool_after = node.getrawmempool()
        # Had the pool not overflowed, the high-fee sentinel -- like every surviving
        # disconnect-pool entry -- would have been resurrected and would have survived any
        # size-limit trim. It sat at the front (nearest the old tip), so the overflow dropped it,
        # and a dropped entry is never re-added. Without this arm the overflow premise can rot
        # silently: the earlier invalidateblock version of this test resurrected everything and
        # still passed.
        assert sentinel["txid"] not in mempool_after, \
            "the sentinel was resurrected -- the disconnect pool never overflowed"
        assert child["txid"] not in mempool_after, \
            "the orphaned child survived the reorg in the mempool"

        # Both pools' consistency checks run per ActivateBestChainStep during the switch, and one
        # more block re-runs them on the settled state: a child left in the stempool with its
        # evicted parent in neither pool nor the UTXO set aborts the node here instead of passing
        # silently.
        self.log.info("Mine one block so the both-pools consistency check runs on the settled state")
        # no_op sync: the default sync_all would wait for node1 to receive ~20 MB of resurrected
        # padding over relay, and the property under test is node0-local.
        self.generate(self.wallet, 1, sync_fun=self.no_op)
        assert child["txid"] not in node.getrawmempool(), \
            "the orphaned child reappeared after the post-reorg block"
        self.log.info("Overflow proven, both pools consistent, node survived the reorg")


if __name__ == '__main__':
    DandelionReorgEvictOverflowTest().main()
