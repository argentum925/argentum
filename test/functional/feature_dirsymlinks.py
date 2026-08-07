#!/usr/bin/env python3
# Copyright (c) 2022 The DigiByte Core developers
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test successful startup with symlinked directories.

"It started" is not the property that matters here. A node that ignored the symlinks and
initialised a fresh datadir would also start, and would also exit 0, so the oracle has to be the
data: after blocks/ and chainstate/ are turned into symlinks pointing at renamed directories, the
node must still report the SAME tip, the same height and the same UTXO set as before the stop --
which it can only do by reading block data and the coins database THROUGH the links -- and a block
mined afterwards must be written back through them, into the renamed directory on disk.
"""

import os

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal


def rename_and_link(*, from_name, to_name):
    os.rename(from_name, to_name)
    os.symlink(to_name, from_name)
    assert os.path.islink(from_name) and os.path.isdir(from_name)


class SymlinkTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1

    def run_test(self):
        node = self.nodes[0]
        dir_new_blocks = node.chain_path / "new_blocks"
        dir_new_chainstate = node.chain_path / "new_chainstate"

        # Everything the node must still know once its directories are behind symlinks.
        height = node.getblockcount()
        assert height > 0, "the chain must be non-empty or there is nothing to lose"
        tip = node.getbestblockhash()
        utxos_before = node.gettxoutsetinfo()

        self.stop_node(0)

        rename_and_link(
            from_name=node.blocks_path,
            to_name=dir_new_blocks,
        )
        rename_and_link(
            from_name=node.chain_path / "chainstate",
            to_name=dir_new_chainstate,
        )

        self.start_node(0)

        # Read path. The block index and the block files now sit behind a symlink; the chain has to
        # come back identical rather than the node quietly starting over from genesis.
        assert_equal(node.getblockcount(), height)
        assert_equal(node.getbestblockhash(), tip)
        # Not just the index: pull a full block back off disk through the link.
        assert_equal(node.getblock(tip)["hash"], tip)
        # And the coins database behind the other link.
        utxos_after = node.gettxoutsetinfo()
        assert_equal(utxos_after["hash_serialized_3"], utxos_before["hash_serialized_3"])
        assert_equal(utxos_after["txouts"], utxos_before["txouts"])
        assert_equal(utxos_after["total_amount"], utxos_before["total_amount"])

        # Write path. A newly mined block must be appended to the block file inside the RENAMED
        # directory, which is the only place it can go if the node really followed the link.
        blk_file = dir_new_blocks / "blk00000.dat"
        mtime_before = os.stat(blk_file).st_mtime_ns
        self.generate(node, 1)
        assert_equal(node.getblockcount(), height + 1)
        assert os.stat(blk_file).st_mtime_ns > mtime_before, \
            f"{blk_file} was not written to; the new block did not go through the symlink"

        # The node used the links rather than replacing them with real directories.
        assert os.path.islink(node.blocks_path)
        assert os.path.islink(node.chain_path / "chainstate")


if __name__ == "__main__":
    SymlinkTest().main()
