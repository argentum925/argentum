#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""An equihash block that actually CONTAINS transactions.

No other functional test puts a transaction in an equihash block: none of the equihash or verus
tests builds one, so the equihash blocks they mine are coinbase-only -- and today none is mined
at all, because this client does not decode the upgrade algos. That leaves a real hole, because
the merkle root is committed INTO the Equihash solution input: SerializeEquihashInput() writes
nVersion|prevhash|hashMerkleRoot|nHeight|nReserved[7]|nTime|nBits, and the Wagner solution is bound
to that 108-byte blob. A coinbase-only block has a degenerate merkle tree (root == coinbase txid),
so the binding is never exercised against a tree that has actual branches.

Three paths only a multi-transaction equihash block reaches:

  * the solution's commitment to a NON-trivial merkle root (mine + re-validate + reindex);
  * a merkle PROOF with a real branch -- gettxoutproof over a coinbase-only block proves nothing
    about branch handling because the branch is empty;
  * a BIP158 filter whose elements include a SPENT prevout, not just coinbase outputs -- the basic
    filter's prevout half is otherwise never populated for an equihash block.

Once the algo swap restores the body, the equihash solve dominates its runtime (~1-4 min observed).

PARKED: GetAlgo (primitives/pureheader.cpp) decodes value 7 as scrypt, so run_test skips.
"""

from test_framework.blocktools import COINBASE_MATURITY_2
from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet, getnewdestination

H = 250                       # swap height used here; regtest nVerusSwapHeight is 0x7FFFFFFF (not scheduled)
MAX_TRIES = 100_000_000
N_TXS = 3                     # enough for a merkle tree with real branches


class EquihashBlockTxsTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.rpc_timeout = 1200
        self.extra_args = [["-blockfilterindex=1", "-txindex=1", "-dandelion=0"]]

    def mine(self, addr, algo, n=1):
        return self.nodes[0].generatetoaddress(n, addr, MAX_TRIES, algo, invalid_call=False)

    def run_test(self):
        # arg: the upgrade algos are reserved values that this client does not decode or
        # produce, so they cannot be mined here. Re-enable with the algo swap.
        # RESTORE-WITH-ALGO-SWAP: everything below this line is DEAD until the swap lands -- the
        # upgrade algos are reserved nVersion values this client does not decode, so the body
        # cannot run and this file cannot go red for any change to src/. It is deliberately left
        # REGISTERED so the swap re-arms it automatically. Do NOT "fix" it by unregistering.
        raise SkipTest("upgrade algos are not decoded by this client")
        node = self.nodes[0]
        wallet = MiniWallet(node)
        _, _, addr = getnewdestination('legacy')

        self.log.info("Fund a MiniWallet and pad to H-1 with scrypt (also matures the coins)")
        wallet.rescan_utxos()
        self.mine(wallet.get_address(), "scrypt", COINBASE_MATURITY_2 + 5)
        self.mine(addr, "scrypt", H - 1 - node.getblockcount())
        assert_equal(node.getblockcount(), H - 1)
        wallet.rescan_utxos()

        self.log.info(f"Put {N_TXS} transactions in the mempool")
        txids = []
        for _ in range(N_TXS):
            txids.append(wallet.send_self_transfer(from_node=node)["txid"])
        assert_equal(len(set(txids)), N_TXS)
        for t in txids:
            assert t in node.getrawmempool(), f"{t} did not reach the mempool"

        self.log.info("Confirm them in a single EQUIHASH block")
        blockhash = self.mine(addr, "equihash")[0]
        block = node.getblock(blockhash, 2)
        # GUARD: asking for an algo is not the same as getting it.
        assert_equal(block["pow_algo"], "equihash")
        assert node.getblockcount() >= H
        # GUARD, and the point of this test: the block must really carry the transactions, so the
        # merkle tree has branches rather than being the degenerate coinbase-only case.
        in_block = [t["txid"] for t in block["tx"]]
        for t in txids:
            assert t in in_block, f"{t} was not included in the equihash block"
        assert len(in_block) == N_TXS + 1, f"expected coinbase + {N_TXS} txs, got {len(in_block)}"
        assert block["merkleroot"] != in_block[0], \
            "merkle root equals the coinbase txid -- the tree is degenerate, nothing new is covered"

        self.wait_until(lambda: all(i["synced"] for i in node.getindexinfo().values()))

        self.log.info("Merkle proofs with a REAL branch verify")
        for t in txids:
            proof = node.gettxoutproof([t], blockhash)
            assert_equal(node.verifytxoutproof(proof), [t])
        # A multi-transaction proof exercises the partial-merkle-tree encoding itself.
        multi = node.gettxoutproof(txids, blockhash)
        assert_equal(sorted(node.verifytxoutproof(multi)), sorted(txids))

        self.log.info("The BIP158 filter covers spent prevouts, not just coinbase outputs")
        entry = node.getblockfilter(blockhash, "basic")
        assert len(entry["filter"]) > 0
        # scanblocks must find this block from a scriptPubKey that was SPENT in it -- the prevout
        # half of the basic filter, which a coinbase-only block never populates.
        # MiniWallet spends its own scriptPubKey, so that IS the prevout script consumed inside the
        # block. Taken from the wallet rather than getrawtransaction verbosity 2, which keeps the
        # check independent of that RPC's prevout-reporting level.
        spent_spk = wallet._scriptPubKey.hex()
        out = node.scanblocks("start", [{"desc": f"raw({spent_spk})"}], H - 1)
        assert blockhash in out["relevant_blocks"], \
            "filter does not match a prevout spent inside the equihash block"

        self.log.info("txindex resolves a NON-coinbase transaction inside the equihash block")
        for t in txids:
            tx = node.getrawtransaction(t, True)   # no blockhash hint -> needs the index
            assert_equal(tx["blockhash"], blockhash)

        self.log.info("A full -reindex re-validates the multi-transaction equihash block")
        work_before = node.getblock(blockhash)["chainwork"]
        self.restart_node(0, extra_args=self.extra_args[0] + ["-reindex"])
        self.wait_until(lambda: all(i["synced"] for i in node.getindexinfo().values()))
        assert_equal(node.getbestblockhash(), blockhash)
        assert_equal(node.getblock(blockhash)["pow_algo"], "equihash")
        assert_equal(node.getblock(blockhash)["chainwork"], work_before)
        # The solution is bound to the merkle root, so a reindex that mis-rebuilt the tree would
        # fail PoW re-validation rather than silently reaching the same tip.
        for t in txids:
            assert_equal(node.getrawtransaction(t, True)["blockhash"], blockhash)


if __name__ == '__main__':
    EquihashBlockTxsTest().main()
