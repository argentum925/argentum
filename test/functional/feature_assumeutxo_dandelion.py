#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the Dandelion stempool moves to the snapshot chainstate when it is activated.

A node keeps two pools, the mempool and the stempool it uses for Dandelion stem relay, and
the active chainstate holds a pointer to each: connecting a block removes the confirmed
transactions from both pools through those pointers. Activating a UTXO snapshot creates a new
chainstate and makes it the active one, so both pointers have to be handed over to it. That
happens at two sites: ActivateSnapshot, when loadtxoutset loads a snapshot, and
ActivateExistingSnapshot, when a node starts with a snapshot chainstate on disk. If the stempool is left behind at either site, stem transactions are still
accepted into it, because the stem receive path reaches the stempool directly rather than
through the chainstate, but a block connected on the active chain no longer removes anything
from it.

The stempool has no RPC, so its count is read from the line the embargo pass logs each second
under -debug=dandelion, as in p2p_dandelion_stempool_cleanup.py. Each round makes the same
check on a node whose active chainstate is the snapshot chainstate:

  * a stem transaction that has been promoted to the mempool is still in the stempool, so with
    one other transaction embargoed the stempool holds two;
  * once a block confirms it, it leaves the stempool, and the count drops to one.

Round one runs after loadtxoutset, and round two after a restart. Background validation cannot
finish in between, because the snapshot node never receives the blocks below the snapshot base,
so after the restart the reloaded snapshot chainstate is still the active one.
"""

import re

from test_framework.messages import msg_dandeliontx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

START_HEIGHT = 199
SNAPSHOT_BASE_HEIGHT = 299
# chainparams.cpp, CRegTestParams::m_assumeutxo_data: the height-299 entry, which is also
# what feature_assumeutxo.py loads.
SNAPSHOT_TXOUTSET_HASH = "518d81afa9b5b75c5301dfb71e008addb08c3dec67e68d99e24d206d4ce2cb25"

# Long enough that the observer transaction stays embargoed across the block we mine.
EMBARGO_SECONDS = 20

# net_processing.cpp: the embargo pass logs this every second while any embargo is live.
EMBARGO_LINE = re.compile(r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")


class AssumeutxoDandelionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        # Node1 loads the snapshot. A fixed embargo and no fluff dice keep the pool counts
        # exact, as in p2p_dandelion_stempool_cleanup.py.
        self.extra_args = [
            [],
            [
                "-dandelion=1",
                "-dandelionembargo={}".format(EMBARGO_SECONDS),
                "-dandelionfluff=0",
                "-debug=dandelion",
            ],
        ]

    def setup_network(self):
        """Keep the nodes apart, so that node1 gets headers only and never the blocks
        background validation would need."""
        self.add_nodes(self.num_nodes)
        self.start_nodes(extra_args=self.extra_args)

    def log_size(self, node):
        with open(node.debug_log_path, "rb") as dl:
            dl.seek(0, 2)
            return dl.tell()

    def embargo_lines(self, node, offset):
        """Every (embargoed, stempool, mempool) triple logged since byte `offset`."""
        with open(node.debug_log_path, "rb") as dl:
            dl.seek(offset)
            text = dl.read().decode("utf-8", errors="replace")
        return [(int(a), int(b), int(c)) for a, b, c in EMBARGO_LINE.findall(text)]

    def wait_for_embargo_state(self, node, offset, embargoed, stempool):
        """Wait until the pass logs the given (embargoed, stempool) pair since `offset`."""
        def seen():
            return any(e == embargoed and s == stempool for e, s, _ in self.embargo_lines(node, offset))
        self.wait_until(seen, timeout=EMBARGO_SECONDS)

    def assert_snapshot_active(self, node, base_hash):
        normal, snapshot = node.getchainstates()["chainstates"]
        assert_equal(normal["validated"], True)
        assert_equal(normal["blocks"], START_HEIGHT)
        assert_equal(snapshot["snapshot_blockhash"], base_hash)
        assert_equal(snapshot["validated"], False)

    def check_mined_stem_tx_leaves_stempool(self, node, wallet, coins):
        peer = node.add_p2p_connection(P2PInterface())

        self.log.info("  send a stem transaction and let its embargo promote it into the mempool")
        promoted = wallet.create_self_transfer(utxo_to_spend=coins.pop())
        peer.send_and_ping(msg_dandeliontx(promoted["tx"]))
        self.wait_until(lambda: promoted["txid"] in node.getrawmempool(), timeout=2 * EMBARGO_SECONDS)

        self.log.info("  with one other transaction embargoed, the promoted one still sits in the stempool")
        offset = self.log_size(node)
        observer = wallet.create_self_transfer(utxo_to_spend=coins.pop())
        peer.send_and_ping(msg_dandeliontx(observer["tx"]))
        self.wait_for_embargo_state(node, offset, embargoed=1, stempool=2)

        self.log.info("  a block on the snapshot chainstate confirms it and drops it from the stempool")
        self.generate(node, 1, sync_fun=self.no_op)
        assert promoted["txid"] in node.getblock(node.getbestblockhash())["tx"]
        offset = self.log_size(node)
        self.wait_for_embargo_state(node, offset, embargoed=1, stempool=1)

        # Confirm the observer too, so that no transaction is left to persist across a restart.
        self.wait_until(lambda: observer["txid"] in node.getrawmempool(), timeout=2 * EMBARGO_SECONDS)
        self.generate(node, 1, sync_fun=self.no_op)
        assert_equal(node.getrawmempool(), [])
        node.disconnect_p2ps()

    def run_test(self):
        n0, n1 = self.nodes

        self.log.info("Build the snapshot chain on node0 and give node1 its headers only")
        # Mocktime keeps node0's chain identical to the one the committed hash was taken from.
        # Node1 runs on the real clock, which the embargo timer follows.
        n0.setmocktime(n0.getblockheader(n0.getbestblockhash())["time"])
        for _ in range(SNAPSHOT_BASE_HEIGHT - START_HEIGHT):
            self.generate(n0, nblocks=1, sync_fun=self.no_op)
            n1.submitheader(n0.getblock(n0.getbestblockhash(), 0))
        dump = n0.dumptxoutset("utxos.dat")
        assert_equal(dump["txoutset_hash"], SNAPSHOT_TXOUTSET_HASH)

        self.log.info("Load the snapshot into node1")
        with n1.assert_debug_log(["[snapshot] successfully activated snapshot"]):
            loaded = n1.loadtxoutset(dump["path"])
        assert_equal(loaded["base_height"], SNAPSHOT_BASE_HEIGHT)
        self.assert_snapshot_active(n1, dump["base_hash"])

        # The cached chain pays some of its coinbases to the MiniWallet address, and all of
        # them are mature at the snapshot base.
        wallet = MiniWallet(n1)
        wallet.rescan_utxos()
        coins = wallet.get_utxos(mark_as_spent=True)

        self.log.info("Round one: the snapshot chainstate loadtxoutset activated")
        self.check_mined_stem_tx_leaves_stempool(n1, wallet, coins)

        self.log.info("Restart node1 while background validation is still unfinished")
        with n1.assert_debug_log(["DetectSnapshotChainstate: Activated existing snapshot"]):
            self.restart_node(1, extra_args=self.extra_args[1])
        self.assert_snapshot_active(n1, dump["base_hash"])
        assert_equal(n1.getrawmempool(), [])

        self.log.info("Round two: the snapshot chainstate the restart reloaded")
        self.check_mined_stem_tx_leaves_stempool(n1, wallet, coins)


if __name__ == '__main__':
    AssumeutxoDandelionTest().main()
