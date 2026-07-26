#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Merkle proofs (gettxoutproof / verifytxoutproof) over every header form.

CMerkleBlock serializes a FULL block header -- `SERIALIZE_METHODS(CMerkleBlock, obj)
{ READWRITE(obj.header, obj.txn); }` -- so a merkle proof inherits whichever algo-gated form the
proved block's header takes:

  * equihash: 241 bytes rather than 80 (self-declared nHeight + nReserved[7] + 256-bit nNonce256 +
    the appended 100-byte Wagner solution), all committed into the block hash;
  * auxpow: the whole merge-mining payload serialized after the 80-byte header.

gettxoutproof builds a CMerkleBlock and verifytxoutproof parses one back, so any asymmetry between
the write and read directions breaks the proof for those blocks.

These are NOT BIP37: they are plain RPCs available on any node -- `-peerbloomfilters` defaults to
false and does not gate them. No existing test combines a merkle proof with either header form:
rpc_txoutproof.py mines a handful of blocks, never reaching regtest's nVerusSwapHeight of 250 and
never merge-mining. This family has already produced one serving bug (GetBlockHeader with a
null auxpow -> crash), which is why the serialize/deserialize pair is worth pinning rather than
assumed.

Runtime is dominated by the single memory-hard equihash solve and varies widely (~1-4 min observed).
"""

from mining_auxpow import build_auxpow
from test_framework.authproxy import JSONRPCException
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error
from test_framework.wallet import getnewdestination

H = 250                       # regtest nVerusSwapHeight
MAX_TRIES = 100_000_000
VERSION_AUXPOW = 1 << 8       # primitives/pureheader.h CPureBlockHeader::VERSION_AUXPOW


class AlgoTxoutProofTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # One equihash generatetoaddress call blocks for the whole solve.
        self.rpc_timeout = 1200
        self.extra_args = [["-dandelion=0"]]

    def mine(self, addr, algo, n=1):
        return self.nodes[0].generatetoaddress(n, addr, MAX_TRIES, algo, invalid_call=False)

    def prove_roundtrip(self, tag, blockhash):
        """gettxoutproof -> verifytxoutproof must return the txid it proved."""
        node = self.nodes[0]
        txid = node.getblock(blockhash)["tx"][0]
        # Pass the blockhash so the lookup does not depend on -txindex.
        proof = node.gettxoutproof([txid], blockhash)
        assert len(proof) > 0, f"empty proof for {tag} block {blockhash}"
        assert_equal(node.verifytxoutproof(proof), [txid])
        return txid, proof

    def run_test(self):
        node = self.nodes[0]
        blocks = {}

        _, _, addr = getnewdestination('legacy')

        self.log.info("Pre-swap: a scrypt block (control) and a merge-mined auxpow block")
        blocks["scrypt"] = self.mine(addr, "scrypt")[0]
        assert_equal(node.getblock(blocks["scrypt"])["pow_algo"], "scrypt")

        aux = node.createauxblock(addr)
        assert_equal(node.submitauxblock(aux["hash"], build_auxpow(aux["hash"], aux["target"])), True)
        blocks["auxpow"] = aux["hash"]
        assert_equal(node.getbestblockhash(), aux["hash"])
        # GUARD: the block must really carry the auxpow flag, or the proof below is just another
        # 80-byte header and proves nothing about the merge-mining payload.
        assert (node.getblock(aux["hash"])["version"] & VERSION_AUXPOW) != 0, \
            "auxpow block does not carry VERSION_AUXPOW -- the auxpow path was not exercised"
        assert node.getblockcount() < H, "the auxpow block must sit below the swap height"

        self.log.info("Pad to H-1 with scrypt")
        pad = H - 1 - node.getblockcount()
        assert pad > 0
        self.mine(addr, "scrypt", pad)
        assert_equal(node.getblockcount(), H - 1)

        self.log.info("Post-swap: an equihash block (the 241-byte header form)")
        blocks["equihash"] = self.mine(addr, "equihash")[0]
        # GUARD: asking for an algo is not the same as getting it. Without this a silent fallback to
        # scrypt would make every assertion below pass while never touching the 241-byte layout.
        assert_equal(node.getblock(blocks["equihash"])["pow_algo"], "equihash")
        assert node.getblockcount() >= H

        self.log.info("Merkle proof round-trips for every header form")
        proofs = {}
        for tag, blockhash in blocks.items():
            proofs[tag] = self.prove_roundtrip(tag, blockhash)
            self.log.info(f"  {tag}: proof {len(proofs[tag][1]) // 2} bytes, verified")

        # The equihash proof must be visibly larger than the scrypt one: same single-transaction
        # merkle tree, but a 241-byte header instead of 80. If they matched, the header would not be
        # travelling in the proof at all.
        assert len(proofs["equihash"][1]) > len(proofs["scrypt"][1]), \
            "equihash proof is not larger than the scrypt proof -- the extended header is missing"
        # Likewise the auxpow proof carries the parent-block payload.
        assert len(proofs["auxpow"][1]) > len(proofs["scrypt"][1]), \
            "auxpow proof is not larger than the scrypt proof -- the auxpow payload is missing"

        self.log.info("Negative control: a corrupted proof must not verify")
        # Without this the round-trips above could pass on a verifier that accepts anything. Flip a
        # byte inside the serialized header region of the equihash proof.
        good = proofs["equihash"][1]
        bad = good[:8] + ("0" if good[8] != "0" else "1") + good[9:]
        try:
            verified = node.verifytxoutproof(bad)
        except JSONRPCException:
            verified = []   # an RPC error is an equally acceptable rejection
        assert proofs["equihash"][0] not in verified, \
            "a corrupted proof still verified -- the round-trips above prove nothing"

        # And a proof cannot be minted for a transaction that is not in the named block.
        assert_raises_rpc_error(-5, "Not all transactions found in specified or retrieved block",
                                node.gettxoutproof,
                                [node.getblock(blocks["scrypt"])["tx"][0]], blocks["equihash"])


if __name__ == '__main__':
    AlgoTxoutProofTest().main()
