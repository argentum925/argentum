#!/usr/bin/env python3
# Copyright (c) 2023 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test fastprune mode.

-fastprune is defined entirely by what it does to block-file layout
(src/node/blockstorage.cpp):

  * BlockFileSeq()  uses a 16 kiB allocation chunk instead of BLOCKFILE_CHUNK_SIZE
  * FindBlockPos()  caps a block file at 0x10000 (64 kiB) instead of
                    MAX_BLOCKFILE_SIZE (128 MiB), and raises that cap to
                    nAddSize + 1 for a single block that does not fit,
                    so an over-sized block gets a block file to itself

So the oracle for this test is the blocks directory, not the block count: the
node must roll over to a new blk?????.dat every 64 kiB, must keep every
rolled-off file under 64 kiB, and must still be able to store and read back a
block that is larger than the 64 kiB cap.
"""
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_greater_than,
    assert_greater_than_or_equal,
)
from test_framework.wallet import MiniWallet

# src/node/blockstorage.cpp FindBlockPos(): max_blockfile_size under -fastprune
FASTPRUNE_MAX_BLOCKFILE_SIZE = 0x10000  # 64 kiB
# Witness annex size used for the "medium" blocks; six of them are 144 kiB of
# block data, which cannot fit in fewer than three 64 kiB block files.
MEDIUM_ANNEX_SIZE = 0x6000
# Witness annex size used for the over-sized block: on its own it already
# exceeds the 64 kiB cap.
LARGE_ANNEX_SIZE = 0x10000
MEDIUM_BLOCKS = 6


class FeatureFastpruneTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [["-fastprune"]]

    def blk_files(self):
        """Every blk?????.dat currently on disk, in file-number order."""
        return sorted(p for p in self.nodes[0].blocks_path.iterdir()
                      if p.name.startswith("blk") and p.name.endswith(".dat"))

    def mine_block_with_annex(self, annex_size):
        """Mine a block containing one tx padded with a witness annex."""
        tx = self.wallet.create_self_transfer()['tx']
        annex = b"\x50" + b"\xff" * annex_size
        tx.wit.vtxinwit[0].scriptWitness.stack.append(annex)
        txid = tx.rehash()
        block_hash = self.generateblock(self.nodes[0], output="raw(55)",
                                        transactions=[tx.serialize().hex()])["hash"]
        # The padding has to actually reach the block, otherwise nothing below
        # is measuring block-file rollover.
        block = self.nodes[0].getblock(block_hash, 1)
        assert txid in block["tx"], "annex tx did not make it into the block"
        assert_greater_than(block["size"], annex_size)
        return block_hash, block["size"]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        start_height = node.getblockcount()
        files_start = self.blk_files()

        self.log.info("-fastprune rolls over to a new block file every 64 kiB")
        for _ in range(MEDIUM_BLOCKS):
            self.mine_block_with_annex(MEDIUM_ANNEX_SIZE)
        files_medium = self.blk_files()
        # 6 * 24 kiB = 144 kiB of blocks cannot live in fewer than three 64 kiB
        # files, so at least two block files must have been added. Without
        # -fastprune the cap is 128 MiB and no new file would appear at all.
        assert_greater_than_or_equal(len(files_medium), len(files_start) + 2)
        assert_equal(files_medium[:len(files_start)], files_start)

        # Every file the node has moved off is finalized (truncated to the bytes
        # actually used), and FindBlockPos only appends while
        # nSize + nAddSize < 64 kiB, so each of them must be under the cap.
        rolled_off = files_medium[len(files_start):-1]
        assert rolled_off, "expected at least one finalized block file"
        for path in rolled_off:
            assert_greater_than(FASTPRUNE_MAX_BLOCKFILE_SIZE, path.stat().st_size)

        self.log.info("a block larger than the 64 kiB cap gets a block file to itself")
        files_before = self.blk_files()
        block_hash, block_size = self.mine_block_with_annex(LARGE_ANNEX_SIZE)
        assert_greater_than(block_size, FASTPRUNE_MAX_BLOCKFILE_SIZE)
        files_after = self.blk_files()
        # FindBlockPos() rolls once (the current file is non-empty) and then
        # stops, because it widens max_blockfile_size to nAddSize + 1.
        assert_equal(len(files_after), len(files_before) + 1)
        # 8-byte on-disk record header (network magic + size) precedes the block.
        assert_greater_than_or_equal(files_after[-1].stat().st_size, block_size + 8)

        self.log.info("the over-sized block reads back from disk intact")
        assert_equal(node.getbestblockhash(), block_hash)
        assert_equal(len(node.getblock(block_hash, 0)) // 2, block_size)
        assert_equal(node.getblockcount(), start_height + MEDIUM_BLOCKS + 1)


if __name__ == '__main__':
    FeatureFastpruneTest().main()
