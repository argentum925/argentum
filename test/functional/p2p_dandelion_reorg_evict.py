#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the Dandelion stempool against a reorg that overflows the disconnect pool.

DisconnectTip parks the transactions of every block it disconnects in a disconnect pool,
so that the reorg can put them back into the mempool afterwards. That pool is capped at
MAX_DISCONNECTED_TX_POOL_SIZE (20,000 kB, kernel/disconnected_transactions.h); past the
cap the oldest entries -- the transactions of the blocks nearest the old tip -- are
dropped and never resurrected. For each dropped transaction DisconnectTip calls
m_mempool->removeRecursive(), which also takes out that transaction's in-mempool
children, since their parent is now gone for good. DisconnectTip makes the same call on the
stempool, the second pool this node keeps for Dandelion stem relay, so the question is
whether a stem transaction whose parent was dropped is left behind in it.

It is not, and the two stem children below are gone by different routes. When the dropped
transaction is not itself in a pool, removeRecursive() removes that pool's spenders of its
outputs together with their descendants. After the disconnects, MaybeUpdateMempoolForReorg
runs removeForReorg over the stempool as well as the mempool, dropping the entries the new
chain would not accept. Which route reaches a stem child is decided by the lockpoints it
cached when it was accepted:

  * stemmed while its parent was still UNCONFIRMED, it has no confirmed input to anchor
    relative locks to, so its lockpoints point at the genesis block. That block survives
    every reorg, so removeForReorg takes its fast path, never re-resolves the inputs, and
    keeps the entry. Only DisconnectTip's removeRecursive removes it.
  * stemmed after its parent was CONFIRMED, its lockpoints name the block the reorg takes
    away. removeForReorg recomputes them, cannot find the parent's output in either pool or
    in the UTXO set, and drops the entry -- so either route reaches this one.

The test carries both, so each route is pinned by a child only it can remove. Measured with
the second child alone, deleting either call left the test green.

An ordinary transaction enters the stempool as well as the mempool, so the stempool count
is always the mempool count plus the live stem-only transactions. Every count assertion
below is therefore an offset against the mempool count from the same log line, never a
constant: the offset names exactly the stem transactions expected to be alive.

Reaching the cap is the expensive part of the setup. A block holds at most 10 MB of
transactions (MAX_BLOCK_WEIGHT/WITNESS_SCALE_FACTOR), so overflowing a 20 MB pool takes
more than two full blocks disconnected in ONE reorg -- the pool ActivateBestChainStep builds is
shared by every block of the reorg, unlike the per-block pool invalidateblock uses. So the
test mines three ~9.9 MB blocks of padded transactions, puts the parent transaction alone
in a fourth block at the tip, and reorgs all four away at once. The tip block is
disconnected first, which puts its transactions at the front of the pool, where the
dropping starts.

The stempool has no RPC, so its count is read from the line the embargo pass logs
each second under -debug=dandelion, as in p2p_dandelion_stempool_cleanup.py. What makes
that count mean what it says:

  * the parent really was DROPPED, not merely disconnected: after the reorg it is missing
    from the mempool although the deepest disconnected block's transactions are all back,
    and the coin it spends is still unspent, so it would have been re-accepted;
  * the parent's MEMPOOL child is gone -- removeRecursive doing in the mempool the job its
    stempool call does for the stem child;
  * an unrelated stem transaction is still there, so a count of 1 is not "the stempool was
    emptied", and which one is left is settled by offering each a child: the stempool will
    build on a transaction it still holds.
"""

import re
from decimal import Decimal

from test_framework.blocktools import COINBASE_MATURITY
from test_framework.messages import CTxOut, msg_dandeliontx, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.script import CScript, OP_RETURN
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# OP_RETURN payload. The whole output script must stay within -datacarriersize
# (MAX_OP_RETURN_RELAY, 100,000) and the transaction within MAX_STANDARD_TX_WEIGHT
# (400,000): this gives a ~98.9 kB, ~395,700-weight transaction.
PAD_BYTES = 98_800
# ~98,915 vbytes at DEFAULT_MIN_RELAY_TX_FEE/DEFAULT_BLOCK_MIN_TX_FEE (200,000 sat/kvB) needs
# 0.198 ARG; 0.30 clears both the relay floor and the block-template floor.
FAT_TX_FEE = Decimal("0.30")
# 100 * ~395,700 = ~39,570,000 weight, under DEFAULT_BLOCK_MAX_WEIGHT (39,996,000).
FAT_TXS_PER_BLOCK = 100
# 3 * ~9.9 MB of transactions in one reorg > the 20 MB disconnect-pool cap.
FAT_BLOCKS = 3

# Longer than the test, so every stem transaction stays embargoed -- and the embargo pass
# keeps logging the stempool count -- from the moment it arrives to the last assertion.
EMBARGO_SECONDS = 600

# net_processing.cpp: the embargo pass logs this every second while any embargo is live.
EMBARGO_LINE = re.compile(r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")

# Dandelion off while the chain is built: with it on, sendrawtransaction routes through the
# stempool, which is the thing being measured later.
BUILD_ARGS = ["-dandelion=0", "-datacarriersize=100000", "-persistmempool=0"]
WATCH_ARGS = [
    "-dandelion=1",
    "-dandelionembargo={}".format(EMBARGO_SECONDS),
    "-dandelionfluff=0",
    "-debug=dandelion",
    "-debug=mempool",
    "-datacarriersize=100000",
    "-persistmempool=0",
]


class QuietPeer(P2PInterface):
    """Never answers an inv; the node's 200-odd resurrected transactions stay put."""

    def on_inv(self, message):
        pass


class DandelionReorgEvictTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        # Mining ~10 MB blocks and reorging 30 MB of transactions outlasts the 60s default.
        self.rpc_timeout = 300
        self.extra_args = [
            BUILD_ARGS,
            # The helper only has to out-mine the subject; -blocksonly keeps it from asking
            # for the ~20 MB of transactions the subject resurrects.
            ["-blocksonly=1", "-persistmempool=0"],
        ]

    def fat_tx(self):
        """A ~98.9 kB transaction: MiniWallet's, padded with one big OP_RETURN output.

        The padding is added after signing, which the anyone-can-spend tapscript input
        does not mind, so the fee stays the flat FAT_TX_FEE.
        """
        tx = self.wallet.create_self_transfer(fee=FAT_TX_FEE)["tx"]
        tx.vout.append(CTxOut(nValue=0, scriptPubKey=CScript([OP_RETURN, b'a' * PAD_BYTES])))
        return tx.rehash(), tx.serialize().hex()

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

    def run_test(self):
        node, helper = self.nodes
        self.wallet = MiniWallet(node)

        self.log.info("Fund the wallet: one mature coinbase per padded transaction")
        # +2 for the parent transaction and the unrelated stem transaction.
        self.generate(self.wallet, FAT_BLOCKS * FAT_TXS_PER_BLOCK + 2 + 20 + COINBASE_MATURITY)
        self.sync_all()
        fork_hash = node.getbestblockhash()
        fork_height = node.getblockcount()
        assert_equal(helper.getbestblockhash(), fork_hash)

        self.log.info("Split the network at height %d", fork_height)
        self.disconnect_nodes(0, 1)

        self.log.info("Mine %d blocks of ~%.1f MB of transactions",
                      FAT_BLOCKS, FAT_TXS_PER_BLOCK * PAD_BYTES / 1e6)
        fat_txids = []
        for i in range(FAT_BLOCKS):
            in_block = []
            for _ in range(FAT_TXS_PER_BLOCK):
                txid, tx_hex = self.fat_tx()
                node.sendrawtransaction(hexstring=tx_hex, maxfeerate=0)
                in_block.append(txid)
            assert_equal(node.getmempoolinfo()["size"], FAT_TXS_PER_BLOCK)
            block_hash = self.generate(node, 1, sync_fun=self.no_op)[0]
            assert_equal(node.getmempoolinfo()["size"], 0)
            block = node.getblock(block_hash)
            assert_equal(len(block["tx"]), FAT_TXS_PER_BLOCK + 1)
            self.log.info("  block %d at height %d: %d transactions, %d bytes",
                          i, block["height"], len(block["tx"]), block["size"])
            fat_txids.append(in_block)

        self.log.info("Restart the subject with Dandelion on and attach a peer")
        self.restart_node(0, extra_args=WATCH_ARGS)
        node = self.nodes[0]
        peer = node.add_p2p_connection(QuietPeer())

        self.log.info("Send the parent and stem a child of it while it is still unconfirmed")
        # An ordinary P2P transaction goes to the mempool, so the parent can still be mined
        # into the tip block below; sendrawtransaction would route it through the stempool
        # now that Dandelion is on.
        parent = self.wallet.create_self_transfer_multi(num_outputs=3, fee_per_output=1_000_000)
        peer.send_and_ping(msg_tx(parent["tx"]))
        assert parent["txid"] in node.getrawmempool(), "the parent was not accepted"
        early_child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][2])
        offset = self.log_size()
        peer.send_and_ping(msg_dandeliontx(early_child["tx"]))
        # Every input it has is in a pool, so it has no confirmed input to anchor relative
        # locks to and its lockpoints are left pointing at genesis. That is what makes
        # removeForReorg keep it later, leaving only removeRecursive to remove it.
        self.wait_until(lambda: any(s == m + 1 for _, s, m in self.embargo_lines(offset)),
                        timeout=30)
        assert early_child["txid"] not in node.getrawmempool(), \
            "the early child must be stemmed, not fluffed"

        self.log.info("Put the parent transaction alone in the block at the tip")
        tip_hash = self.generate(node, 1, sync_fun=self.no_op)[0]
        tip_txs = node.getblock(tip_hash)["tx"]
        assert_equal(len(tip_txs), 2)
        assert_equal(tip_txs[1], parent["txid"])
        assert_equal(node.getmempoolinfo()["size"], 0)

        self.log.info("Give the confirmed parent one mempool child and one stempool child")
        pool_child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][0])
        stem_child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxos"][1])
        # An unrelated stem transaction: it keeps an embargo (and so the stempool log line)
        # alive to the end, and it is the control for "the stempool was not simply emptied".
        bystander = self.wallet.create_self_transfer()

        peer.send_and_ping(msg_tx(pool_child["tx"]))
        assert pool_child["txid"] in node.getrawmempool(), "mempool child was not accepted"
        offset = self.log_size()
        peer.send_and_ping(msg_dandeliontx(stem_child["tx"]))
        peer.send_and_ping(msg_dandeliontx(bystander["tx"]))
        # All three stem transactions alive: stempool = mempool + 3.
        self.wait_until(lambda: any(s == m + 3 for _, s, m in self.embargo_lines(offset)),
                        timeout=30)
        assert stem_child["txid"] not in node.getrawmempool(), "stem child must not be in the mempool"
        assert bystander["txid"] not in node.getrawmempool(), "bystander must not be in the mempool"

        self.log.info("The confirmed parent itself cannot re-enter the stempool")
        offset = self.log_size()
        peer.send_and_ping(msg_dandeliontx(parent["tx"]))
        _, s, m = self.next_embargo_line(offset)
        assert_equal(s, m + 3)

        self.log.info("Reorg all %d blocks away with a longer chain from the helper", FAT_BLOCKS + 1)
        self.generate(helper, FAT_BLOCKS + 2, sync_fun=self.no_op)
        assert_equal(helper.getblockcount(), fork_height + FAT_BLOCKS + 2)
        self.connect_nodes(0, 1)
        self.wait_until(lambda: node.getbestblockhash() == helper.getbestblockhash(), timeout=300)
        assert_equal(node.getblockcount(), fork_height + FAT_BLOCKS + 2)

        self.log.info("Check the disconnect pool overflowed: the tip-most transactions are gone")
        mempool = set(node.getrawmempool())
        back = [sum(1 for txid in block if txid in mempool) for block in fat_txids]
        for i, n in enumerate(back):
            self.log.info("  block %d: %d/%d transactions resurrected", i, n, FAT_TXS_PER_BLOCK)
        assert parent["txid"] not in mempool, \
            "the parent was resurrected -- the disconnect pool never overflowed"
        assert_equal(back[0], FAT_TXS_PER_BLOCK)
        assert back[-1] < FAT_TXS_PER_BLOCK, \
            "nothing was dropped -- the disconnect pool never overflowed"
        # And it was dropped, not rejected on the way back: the coin it spends is still
        # in the UTXO set, so it would have been re-accepted like the 200 above it.
        prevout = parent["tx"].vin[0].prevout
        assert node.gettxout("%064x" % prevout.hash, prevout.n) is not None, \
            "the parent's input is gone -- it failed re-acceptance rather than being dropped"

        self.log.info("The parent's MEMPOOL child is gone")
        assert pool_child["txid"] not in mempool

        self.log.info("The parent's STEMPOOL child is gone too")
        offset = self.log_size()
        embargoed, stempool, mempool_size = self.next_embargo_line(offset)
        self.log.info("  after the reorg: embargoed=%d stempool=%d mempool=%d",
                      embargoed, stempool, mempool_size)
        assert_equal(mempool_size, len(mempool))
        # An offset of 3 would mean both stem children outlived the parent that was
        # dropped from the disconnect pool. It is 1: only the bystander is left beyond the
        # mempool's own contents. Each child is removed by a different route -- the early
        # one only by DisconnectTip's removeRecursive on the stempool, the late one by
        # either that or removeForReorg (see the module docstring).
        #
        # Losing the early child's removal does not show up here as an offset of 2: the
        # stempool would carry an entry whose parent is in neither pool nor the UTXO set
        # into the consistency check ActivateBestChainStep runs right after the reorg,
        # which asserts on exactly that state, and the node would not survive the reorg.
        assert_equal(stempool, mempool_size + 1)

        self.log.info("Confirm which one is left, by what the stempool will still build on")
        # A stem transaction resolves its inputs against both pools, so acceptance of a
        # child is a direct read of whether the parent is still held in either -- and
        # none of the probed parents is in the mempool.
        for gone, name in ((early_child, "early"), (stem_child, "late")):
            orphan_probe = self.wallet.create_self_transfer(utxo_to_spend=gone["new_utxo"])
            offset = self.log_size()
            peer.send_and_ping(msg_dandeliontx(orphan_probe["tx"]))
            _, s, m = self.next_embargo_line(offset)
            assert_equal(s, m + 1)
            self.log.info("  the %s child is gone: its own child is not accepted", name)

        bystander_probe = self.wallet.create_self_transfer(utxo_to_spend=bystander["new_utxo"])
        offset = self.log_size()
        peer.send_and_ping(msg_dandeliontx(bystander_probe["tx"]))
        self.wait_until(lambda: any(s == m + 2 for _, s, m in self.embargo_lines(offset)),
                        timeout=30)


if __name__ == '__main__':
    DandelionReorgEvictTest().main()
