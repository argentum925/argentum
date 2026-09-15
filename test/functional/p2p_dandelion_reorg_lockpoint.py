#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A reorg must not disturb the node while a stem transaction is in the stempool.

MaybeUpdateMempoolForReorg builds one filter and applies it to both pools -- the
mempool first, then the stempool. The filter re-checks each entry's cached
lockpoints and, when they are stale but recomputable, writes the fresh ones
back. That write-back has to reach the pool the entry actually belongs to.

The case that reaches it is ordinary: a stem transaction whose parent was
confirmed in a block that a reorg then takes away. Losing the block makes the
child's lockpoints stale; the reorg puts the parent back into the mempool a few
lines earlier, which makes them recomputable. Both halves are needed -- if the
parent does not come back, the child is simply dropped and the write-back never
runs.

Nothing here is adversarial: a two-block reorg from an honest peer, with
Dandelion enabled, as it is by default outside regtest.
"""

import re

from test_framework.messages import msg_dandeliontx, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

EMBARGO_SECONDS = 600

# The embargo scheduler reports both pool sizes on every tick while any
# transaction is embargoed. This test reads the stempool size from it.
EMBARGO_LINE = re.compile(
    r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")


class QuietPeer(P2PInterface):
    """Takes stem transactions without answering the inv chatter."""

    def on_inv(self, message):
        pass


class P2PDandelionReorgLockPointTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.extra_args = [
            [
                "-dandelion=1",
                # Long embargo and no fluff dice: the child must still be sitting
                # in the stempool when the reorg arrives, not already fluffed.
                "-dandelionembargo={}".format(EMBARGO_SECONDS),
                "-dandelionfluff=0",
                "-debug=dandelion",
                "-debug=mempool",
                "-persistmempool=0",
                "-checkmempool=1",
            ],
            # The helper only has to out-mine node0, and must not hand it
            # transactions of its own.
            ["-blocksonly=1", "-persistmempool=0"],
        ]

    def log_has(self, node, needle):
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
            return needle in dl.read()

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

        node0, helper = self.nodes
        self.wallet = MiniWallet(node0)
        blocks = self.generate(self.wallet, 130)
        self.sync_all()
        # Kept for the second case, which needs an input the node will treat as a
        # coinbase spend. It is deep enough to stay mature across the reorg.
        coinbase_txid = node0.getblock(blocks[0])["tx"][0]

        fork_height = node0.getblockcount()
        self.disconnect_nodes(0, 1)
        peer = node0.add_p2p_connection(QuietPeer())

        self.log.info("Confirm a parent in the block the reorg will take away")
        parent = self.wallet.create_self_transfer()
        peer.send_and_ping(msg_tx(parent["tx"]))
        assert parent["txid"] in node0.getrawmempool()
        self.generate(node0, 1, sync_fun=self.no_op)
        assert_equal(node0.getrawmempool(), [])

        self.log.info("Put a stem child of that parent in the stempool")
        child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxo"])
        peer.send_and_ping(msg_dandeliontx(child["tx"]))
        self.wait_until(lambda: self.log_has(node0, "accepted {}".format(child["txid"])),
                        timeout=30)
        # It must be embargoed, not fluffed -- otherwise it is an ordinary
        # mempool entry and the stempool pass has nothing to walk.
        assert child["txid"] not in node0.getrawmempool()

        self.log.info("Reorg the parent's block away with a longer chain")
        self.generate(helper, 2, sync_fun=self.no_op)

        # The reorg is what exercises the filter, and it starts the moment the
        # peers are joined -- so the connect is inside the guard too. If the node
        # does not come back from it, that is the failure this test exists to
        # catch.
        try:
            self.connect_nodes(0, 1)
            self.wait_until(
                lambda: node0.getbestblockhash() == helper.getbestblockhash(),
                timeout=120,
            )
        except Exception:
            returncode = node0.process.poll()
            if returncode is None:
                returncode = node0.process.wait(timeout=30)
            node0.running = False
            raise AssertionError(
                "node0 did not survive a two-block reorg with a stem transaction in "
                "the stempool: process exited with returncode {} (negative means it "
                "was killed by that signal)".format(returncode)
            )

        assert_equal(node0.getblockcount(), fork_height + 2)
        offset = self.log_size(node0)

        # Surviving is not enough on its own. The write-back only runs when the
        # child's lockpoints are stale AND recomputable, and recomputing them
        # needs the parent back in the mempool -- so check both. Without these
        # two, a filter that simply dropped the child would also pass, having
        # never reached the line under test.
        assert parent["txid"] in node0.getrawmempool(), (
            "the parent was not resurrected into the mempool, so the child's "
            "lockpoints were never recomputable and this test proves nothing")
        embargoed, stempool, mempool = self.next_embargo_tick(node0, offset)
        # The stempool holds everything the mempool holds -- here the resurrected
        # parent -- plus the transactions that are only ever stemmed. The child
        # is the single stem-only entry, so the pools differ by exactly one. If
        # the child had been dropped the two would be equal.
        assert_equal(stempool, mempool + 1)
        assert child["txid"] not in node0.getrawmempool()
        self.log.info("Reorg survived with the stem child intact: "
                      "embargoed=%d stempool=%d mempool=%d", embargoed, stempool, mempool)

        # Survival is the point, but a node can also come back from a reorg with
        # damaged pools. Keep using it: mine across it (regtest re-checks the
        # mempool every block) and make it serve the peer again.
        self.generate(node0, 3, sync_fun=self.no_op)
        assert_equal(node0.getblockcount(), fork_height + 5)
        node0.getmempoolinfo()
        node0.getrawmempool()
        peer.sync_with_ping()
        self.log.info("Node still healthy after the reorg, height=%d",
                      node0.getblockcount())

        self.reorg_keeps_stem_tx_spending_coinbase_and_pool_parent(
            node0, helper, peer, coinbase_txid)

    def reorg_keeps_stem_tx_spending_coinbase_and_pool_parent(
            self, node0, helper, peer, coinbase_txid):
        """A stem transaction that spends a coinbase must survive a reorg.

        The maturity check skips any input supplied by a transaction still in a
        pool, because such an input is not in the UTXO set and has no maturity to
        judge. A stem transaction can take that input from the main mempool
        rather than from the stempool, so the check has to consult both -- if it
        looks only at the stempool the input reads as spent and the transaction
        is thrown away for no reason.
        """
        self.log.info("Stem transaction spending a coinbase and an unconfirmed parent")
        fork_height = node0.getblockcount()
        self.disconnect_nodes(0, 1)

        # node0 must hold a block the helper does not, or joining the two only
        # extends node0's chain, nothing is disconnected, and the filter under
        # test never runs at all.
        parent = self.wallet.create_self_transfer()
        peer.send_and_ping(msg_tx(parent["tx"]))
        assert parent["txid"] in node0.getrawmempool()
        self.generate(node0, 1, sync_fun=self.no_op)
        assert_equal(node0.getrawmempool(), [])

        coinbase_utxo = self.wallet.get_utxo(txid=coinbase_txid)
        # If this is not a coinbase output the maturity branch is skipped and the
        # case degenerates into a repeat of the first one.
        assert coinbase_utxo["coinbase"], "input is not a coinbase output"
        stem = self.wallet.create_self_transfer_multi(
            utxos_to_spend=[coinbase_utxo, parent["new_utxo"]])
        peer.send_and_ping(msg_dandeliontx(stem["tx"]))
        self.wait_until(
            lambda: self.log_has(node0, "accepted {}".format(stem["tx"].rehash())),
            timeout=30)

        offset = self.log_size(node0)
        self.generate(helper, 2, sync_fun=self.no_op)
        self.connect_nodes(0, 1)
        self.wait_until(
            lambda: node0.getbestblockhash() == helper.getbestblockhash(), timeout=120)
        assert_equal(node0.getblockcount(), fork_height + 2)

        # The parent must still be in the mempool, or the input would have been
        # resolvable from the UTXO set and the lookup under test never runs.
        assert parent["txid"] in node0.getrawmempool(), (
            "the parent left the mempool, so this case proves nothing")
        embargoed, stempool, mempool = self.next_embargo_tick(node0, offset)
        self.log.info("Stem transaction kept across the reorg: "
                      "embargoed=%d stempool=%d mempool=%d", embargoed, stempool, mempool)
        # Two stem-only entries survive on top of whatever the mempool holds:
        # this case's transaction and the one parked by the case above.
        assert_equal(stempool, mempool + 2)


if __name__ == "__main__":
    P2PDandelionReorgLockPointTest().main()
