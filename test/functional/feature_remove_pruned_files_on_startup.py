#!/usr/bin/env python3
# Copyright (c) 2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test removing undeleted pruned blk files on startup."""

import os
from test_framework.blocktools import MIN_BLOCKS_TO_KEEP
from test_framework.test_framework import DigiByteTestFramework

class FeatureRemovePrunedFilesOnStartupTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [["-fastprune", "-prune=1"]]

    def mine_batches(self, blocks):
        n = blocks // 250
        for _ in range(n):
            self.generate(self.nodes[0], 250)
        self.generate(self.nodes[0], blocks % 250)
        self.sync_blocks()

    def run_test(self):
        blk0 = self.nodes[0].blocks_path / "blk00000.dat"
        rev0 = self.nodes[0].blocks_path / "rev00000.dat"
        blk1 = self.nodes[0].blocks_path / "blk00001.dat"
        rev1 = self.nodes[0].blocks_path / "rev00001.dat"
        # arg: a pruned node keeps MIN_BLOCKS_TO_KEEP (3840) blocks, Bitcoin 288; the extra
        # blocks let pruneblockchain(600) reach height 600 as in Bitcoin's test
        self.mine_batches(800 + MIN_BLOCKS_TO_KEEP - 288)
        fo1 = os.open(blk0, os.O_RDONLY)
        fo2 = os.open(rev1, os.O_RDONLY)
        fd1 = os.fdopen(fo1)
        fd2 = os.fdopen(fo2)
        self.nodes[0].pruneblockchain(600)

        # Windows systems will not remove files with an open fd
        if os.name != 'nt':
            assert not os.path.exists(blk0)
            assert not os.path.exists(rev0)
            assert not os.path.exists(blk1)
            assert not os.path.exists(rev1)
        else:
            assert os.path.exists(blk0)
            assert not os.path.exists(rev0)
            assert not os.path.exists(blk1)
            assert os.path.exists(rev1)

        # Check that the files are removed on restart once the fds are closed
        fd1.close()
        fd2.close()
        self.restart_node(0)
        assert not os.path.exists(blk0)
        assert not os.path.exists(rev1)

        # arg: on a datadir that has pruned, start-up notes that -checkblocks above
        # MIN_BLOCKS_TO_KEEP may find missing blocks (init.cpp). The threshold and the number in
        # the note are 3840 here, 288 in Bitcoin.
        self.log.info("The -checkblocks note on a pruned datadir starts above MIN_BLOCKS_TO_KEEP")
        note = "pruned datadir may not have more than"
        with self.nodes[0].assert_debug_log(expected_msgs=[], unexpected_msgs=[note]):
            self.restart_node(0, extra_args=self.extra_args[0] + [f"-checkblocks={MIN_BLOCKS_TO_KEEP}", "-checklevel=1"])
        with self.nodes[0].assert_debug_log(expected_msgs=[f"{note} {MIN_BLOCKS_TO_KEEP} blocks"]):
            self.restart_node(0, extra_args=self.extra_args[0] + [f"-checkblocks={MIN_BLOCKS_TO_KEEP + 1}", "-checklevel=1"])

if __name__ == '__main__':
    FeatureRemovePrunedFilesOnStartupTest().main()
