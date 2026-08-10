#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a reorg which overflows the disconnect pool keeps both pools consistent.

During a reorg the transactions of each disconnected block are held so they can be re-added
afterwards. That store is bounded, and when it overflows the oldest entries are dropped rather than
re-added -- so their descendants are orphaned and have to be removed from every pool that holds
them. This test drives that scenario at full scale and pins the outcome, not any single removal
site: the node survives the reorg, the orphaned child is gone from the mempool, and both pools come
out consistent. -checkmempool=1 arms the pools' own consistency check across the reorg, so an
entry retained with its parent in neither the stempool nor the UTXO set would abort the node. More
than one code path removes the orphan (the reorg conflict filter does it even where the
overflow-time removal is absent), which is why the property and not one owner is what is pinned.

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


class DandelionReorgEvictOverflowTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[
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
        ]]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, COINBASE_MATURITY + 600)

        # The disconnect pool trims from the FRONT, and the front is what was confirmed closest
        # to the tip (see the order note in kernel/disconnected_transactions.h). So the parent has
        # to sit in a block NEAR THE TIP to be the thing that gets dropped, with the bulk below it
        # to push the pool past its bound. Putting the parent below the padding instead leaves it at
        # the back, where it is never evicted and the test proves nothing.
        self.log.info("Lay down %d bytes of padding BELOW the parent", DISCONNECT_POOL_BYTES)
        fork_hash = node.getbestblockhash()
        padded = 0
        batch = 0
        first_padding_block = None
        while padded < DISCONNECT_POOL_BYTES + 4_000_000:
            tx = self.wallet.send_self_transfer(
                from_node=node, target_weight=PAD_TX_WEIGHT, confirmed_only=True)
            padded += tx["tx"].get_vsize()
            batch += 1
            if batch % 40 == 0:
                blk = self.generate(self.wallet, 1)[0]
                if first_padding_block is None:
                    first_padding_block = blk
        blk = self.generate(self.wallet, 1)[0]
        if first_padding_block is None:
            first_padding_block = blk
        self.log.info("Padded %d bytes", padded)

        self.log.info("Confirm the parent in a block NEAR THE TIP, and leave its child unconfirmed")
        parent = self.wallet.send_self_transfer(from_node=node, confirmed_only=True)
        self.generate(self.wallet, 1)
        child = self.wallet.send_self_transfer(
            from_node=node, utxo_to_spend=parent["new_utxo"])
        assert child["txid"] in node.getrawmempool(), "child did not reach the mempool"

        self.log.info("Reorg back past all of it; the overflow drops entries whose children are "
                      "still held in both pools")
        node.invalidateblock(first_padding_block)

        # The node has to survive the consistency check that runs over both pools, and the child
        # must be gone from them rather than left behind with no parent.
        assert_equal(node.getbestblockhash(), fork_hash)
        assert child["txid"] not in node.getrawmempool(), \
            "the orphaned child survived the reorg in the mempool"
        self.log.info("Both pools stayed consistent and the node survived the reorg")


if __name__ == '__main__':
    DandelionReorgEvictOverflowTest().main()
