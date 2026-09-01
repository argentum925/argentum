#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Indexes, -reindex and chainwork over a scrypt block; the post-swap algos wait for the algo swap.

An equihash block serializes a 241-byte header (nHeight + nReserved[7] + nNonce256 + nSolution)
rather than the 80-byte one, and its hash is taken over that extended form. Three subsystems
re-read blocks from disk or key structures on that hash, and none of them had ever seen an
equihash block:

  -reindex          rebuilds the block index and re-validates every block from the block files,
                    a different code path from the LoadBlockIndexGuts reload that
                    feature_argentum_equihash_restart_serve.py covers (parked until the swap).
  -txindex          maps txid -> (block, offset) using positions recorded while reading blocks.
  -coinstatsindex   accumulates per-block UTXO stats keyed by block.

Several tests mined past regtest's former nVerusSwapHeight of 250 but never mined the new algos,
because generatetoaddress defaults to ALGO_SCRYPT -- so all of the above were only ever
exercised over scrypt blocks. Crossing the activation height is not the same as mining the new
algo, which is why the per-block algo guard is the first assertion here.

The test also pins chainwork: GetBlockProof recomputes it from scratch during -reindex, so comparing
chainwork across the restart proves that path is deterministic. Regtest nVerusSwapHeight is 0x7FFFFFFF,
so the path exercised today is GetGeometricMeanPrevWork2, not the post-swap GetGeometricMeanPrevWork3.

SCOPE TODAY: the post-swap algos are reserved values this client cannot mine, so the blocks tagged
below are scrypt. That still exercises all three subsystems above -- the block-index rebuild, the
txindex offsets and the coinstatsindex accumulation -- across a -reindex, plus the chainwork
determinism check. What is NOT covered until the algo swap lands is the extended 241-byte header
form; every site that needs it carries a RESTORE-WITH-ALGO-SWAP marker.

No equihash block is mined until the algo swap is restored, so no memory-hard solve runs today.
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import getnewdestination

H = 250                       # swap height used here; regtest nVerusSwapHeight is 0x7FFFFFFF (not scheduled)
MAX_TRIES = 100_000_000
INDEX_ARGS = ["-txindex=1", "-coinstatsindex=1"]


class AlgoIndexReindexTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.rpc_timeout = 1200
        self.extra_args = [INDEX_ARGS]

    def mine(self, addr, algo, n=1):
        return self.nodes[0].generatetoaddress(n, addr, MAX_TRIES, algo, invalid_call=False)

    def indexes_synced(self):
        return all(i["synced"] for i in self.nodes[0].getindexinfo().values())

    def check_indexes_over(self, tag, height, blockhash):
        """Both indexes must resolve data inside a block of the named algo."""
        node = self.nodes[0]
        # txindex: no blockhash hint, so this can only succeed via the index.
        txid = node.getblock(blockhash)["tx"][0]
        tx = node.getrawtransaction(txid, True)
        assert_equal(tx["txid"], txid)
        assert_equal(tx["blockhash"], blockhash)
        # coinstatsindex: a historical height is only answerable from the index.
        stats = node.gettxoutsetinfo(hash_type="muhash", hash_or_height=height, use_index=True)
        assert_equal(stats["bestblock"], blockhash)
        assert stats["muhash"], f"empty muhash at {tag} height {height}"
        return tx["hex"], stats["muhash"]

    def run_test(self):
        node = self.nodes[0]
        tagged = {}

        def mine_tagged(algo, want_post):
            """Mine one block with `algo` and prove it really used it before continuing.

            Asking for an algo is not the same as getting it; if a block silently fell back to
            scrypt the rest of the test would exercise scrypt again and pass for the wrong
            reason. Checking here also means a fallback fails in seconds rather than after the
            memory-hard solve. RESTORE-WITH-ALGO-SWAP: no equihash block is mined until the
            post-swap algos are added below, so today the only block this tags is scrypt.
            """
            _, _, addr = getnewdestination('legacy')
            h = self.mine(addr, algo)[0]
            height = node.getblockcount()
            assert_equal(node.getblock(h)["pow_algo"], algo)
            if want_post:
                assert height >= H, f"{algo} at height {height} is below H"
            else:
                assert height < H, f"{algo} at height {height} is not below H"
            tagged[algo] = (h, height)

        self.log.info("Build a chain up to H-1 with scrypt")
        _, _, pad_addr = getnewdestination('legacy')
        self.mine(pad_addr, "scrypt", H - 2)

        # arg: tag a real block so everything below actually runs. The post-swap algos are
        # reserved values this client cannot mine, and leaving `tagged` empty made every loop
        # after this point iterate zero times -- the reindex, chainwork and index assertions were
        # all present and all dead, so the file could not go red for any change to src/. Scrypt
        # exercises the same three subsystems (block-index rebuild, txindex offsets,
        # coinstatsindex accumulation) over the same code paths; only the multi-algo dimension is
        # parked.
        mine_tagged("scrypt", want_post=False)
        assert_equal(node.getblockcount(), H - 1)

        # RESTORE-WITH-ALGO-SWAP: add the post-swap algos here -- mine past H and tag each one, so
        # the assertions below run over an extended-header block as the docstring describes. Until
        # then this file proves the reindex/index half of that claim, not the equihash half.

        self.wait_until(self.indexes_synced)
        tip_before = node.getbestblockhash()
        height_before = node.getblockcount()
        # Chainwork of each tagged block. Regtest nVerusSwapHeight is 0x7FFFFFFF and nBIP146Height is 0,
        # so GetBlockProof takes the work of every block here from GetGeometricMeanPrevWork2.
        work_before = {a: node.getblock(h)["chainwork"] for a, (h, _) in tagged.items()}

        self.log.info("txindex and coinstatsindex resolve data inside the new-algo blocks")
        before = {}
        for algo, (h, height) in tagged.items():
            before[algo] = self.check_indexes_over(algo, height, h)

        self.log.info("Restart with -reindex: block index and both indexes rebuild from disk")
        self.restart_node(0, extra_args=INDEX_ARGS + ["-reindex"])
        self.wait_until(self.indexes_synced)

        self.log.info("Chain survived the reindex intact")
        assert_equal(node.getbestblockhash(), tip_before)
        assert_equal(node.getblockcount(), height_before)
        for algo, (h, height) in tagged.items():
            assert_equal(node.getblockhash(height), h)
            assert_equal(node.getblock(h)["pow_algo"], algo)

        self.log.info("Post-swap chainwork is reproduced exactly by the reindex")
        # GetBlockProof recomputes the chainwork from scratch here (GetGeometricMeanPrevWork2 for the
        # scrypt block tagged today). A mismatch would mean that work path is not deterministic.
        for algo, (h, _) in tagged.items():
            assert_equal(node.getblock(h)["chainwork"], work_before[algo])

        self.log.info("Both indexes still resolve the same data after the reindex")
        for algo, (h, height) in tagged.items():
            assert_equal(self.check_indexes_over(algo, height, h), before[algo])


if __name__ == '__main__':
    AlgoIndexReindexTest().main()
