#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum multi-algo external mining path: getblocktemplate -> submitblock (regtest).

arg: The internal mining path (generatetoaddress, which grinds + submits inside the
daemon) is already covered for all six algos by feature_digibyte_multialgo_mining.py,
and direct ProcessNewBlock acceptance by the multialgo_tests.cpp unit test. The
EXTERNAL pool path -- getblocktemplate(algo) -> assemble + solve off-node ->
submitblock -- was only exercised on the default algo (scrypt) in mining_basic.py.

This closes that gap: for every one of the six algos it drives the full pool round-trip
and proves the node accepts an externally-assembled block whose algo is selected purely
through getblocktemplate's `algo` parameter and the nVersion algo bits (9-11).

  * getblocktemplate(algo) reports that algo (pow_algo / pow_algo_id) and stamps the
    matching algo bits into the template `version` (used verbatim per the RPC contract).
  * the assembled block, ground off-node, is accepted via submitblock (the node is the
    PoW oracle -- it validates the *algo-specific* hash, which Python cannot compute), the
    tip advances, and the stored block reports the same algo + version bits.
  * resubmitting the accepted block returns "duplicate", proving the accept was real.

Solving is done by grinding nNonce and letting the node validate each candidate: on
regtest the target is ~2**255, so ~half of all nonces satisfy any algo, and the node --
not Python -- decides validity. This means the test needs no scrypt/lyra2/groestl/
argon2d/yescrypt extension, exactly like the internal-mining test.
"""

from test_framework.blocktools import (
    create_block,
    add_witness_commitment,
)
from test_framework.messages import (
    BLOCK_VERSION_ALGO,
    BLOCK_VERSION_SHA256D,
    BLOCK_VERSION_LYRA2RE2,
    BLOCK_VERSION_GROESTL,
    BLOCK_VERSION_ARGON2D,
    BLOCK_VERSION_YESCRYPT,
)
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# arg: getblocktemplate `algo` input -> (algo id, RPC display name, nVersion algo bits).
# Mirrors src/primitives/pureheader.{h,cpp}; scrypt carries NO algo bits (value 0).
ALGOS = {
    "sha256d":  (0, "sha256d",  BLOCK_VERSION_SHA256D),
    "scrypt":   (1, "scrypt",   0),
    "lyra2re2": (2, "lyra2re2", BLOCK_VERSION_LYRA2RE2),
    "groestl":  (3, "groestl",  BLOCK_VERSION_GROESTL),
    "argon2d":  (4, "argon2d",  BLOCK_VERSION_ARGON2D),
    "yescrypt": (5, "yescrypt", BLOCK_VERSION_YESCRYPT),
}

# Each nonce satisfies the ~2**255 regtest target with ~50% probability for any algo, so
# acceptance is expected within a couple of tries; this ceiling only guards a pathology.
NONCE_BUDGET = 1 << 16


class MultiAlgoSubmitblockTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.supports_cli = False

    def grind_via_submitblock(self, node, block):
        """Grind nNonce, submitting each candidate; the node validates the algo-specific
        PoW. Returns the winning nonce, or None if the budget is exhausted."""
        for nonce in range(NONCE_BUDGET):
            block.nNonce = nonce
            block.rehash()
            res = node.submitblock(block.serialize().hex())
            if res is None:
                return nonce
            if res != "high-hash":
                raise AssertionError(f"unexpected submitblock result {res!r} at nonce {nonce}")
        return None

    def test_algo(self, node, name, algo_id, display, vbits):
        self.log.info(f"getblocktemplate({name}) -> submitblock round-trip")
        height_before = node.getblockcount()

        # getblocktemplate honours the `algo` (2nd positional) parameter.
        tmpl = node.getblocktemplate({"rules": ["segwit"]}, name)
        assert_equal(tmpl["pow_algo_id"], algo_id)
        assert_equal(tmpl["pow_algo"], display)
        # the template version encodes exactly this algo in bits 9-11 (use verbatim).
        assert_equal(tmpl["version"] & BLOCK_VERSION_ALGO, vbits)

        block = create_block(tmpl=tmpl)
        add_witness_commitment(block)

        nonce = self.grind_via_submitblock(node, block)
        assert nonce is not None, f"no valid nonce found for {name} within {NONCE_BUDGET}"

        # the external submit advanced the chain to our block...
        assert_equal(node.getblockcount(), height_before + 1)
        assert_equal(node.getbestblockhash(), block.hash)
        # ...and the stored block carries the algo selected purely via GBT + nVersion bits.
        blk = node.getblock(block.hash)
        assert_equal(blk["pow_algo_id"], algo_id)
        assert_equal(blk["pow_algo"], display)
        assert_equal(blk["version"] & BLOCK_VERSION_ALGO, vbits)

        # resubmitting the accepted block proves the accept was real (it's now on disk).
        assert_equal(node.submitblock(block.serialize().hex()), "duplicate")

    def run_test(self):
        node = self.nodes[0]
        for name, (algo_id, display, vbits) in ALGOS.items():
            self.test_algo(node, name, algo_id, display, vbits)
        self.log.info("All six algos accepted via the getblocktemplate -> submitblock pool path")

        # A new algo at an UNCHANGED tip must still rebuild the template. getblocktemplate
        # keeps a single-slot cache (pindexPrev / pblocktemplate / lastAlgo in rpc/mining.cpp)
        # and, once the tip has stopped moving, only the `algo != lastAlgo` term forces the
        # rebuild. Every arm above mines a block, so the tip always moves and that term never
        # decides anything -- drop it and the whole suite stays green while a pool asking for a
        # second algo is handed the first algo's template.
        self.log.info("getblocktemplate rebuilds for a new algo at an unchanged tip")
        tip = node.getbestblockhash()
        for name, (algo_id, display, vbits) in ALGOS.items():
            tmpl = node.getblocktemplate({"rules": ["segwit"]}, name)
            # The premise: nothing mined between these calls, so a tip change cannot be what
            # rebuilt the template. Without this the arm could pass for the wrong reason.
            assert_equal(node.getbestblockhash(), tip)
            assert_equal(tmpl["pow_algo_id"], algo_id)
            assert_equal(tmpl["pow_algo"], display)
            assert_equal(tmpl["version"] & BLOCK_VERSION_ALGO, vbits)


if __name__ == '__main__':
    MultiAlgoSubmitblockTest().main()
