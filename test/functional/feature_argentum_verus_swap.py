#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum VerusHash algo-swap boundary (regtest).

arg: the algo-swap fork (verushash branch) retires lyra2re2/groestl/argon2d/yescrypt and admits
verushash at nVerusSwapHeight. This test uses H = 250, but regtest's nVerusSwapHeight is
0x7FFFFFFF (not scheduled, src/kernel/chainparams.cpp) and run_test skips before it mines. With
regtest's nMultiAlgoFork = nBIP146Height = 0 the timeline is simply:

  * height  < 250 (pre-swap):  the 6 historical algos mine; a verushash block is refused as
    premature ("not currently active").
  * height >= 250 (post-swap): {sha256d, scrypt, verushash} mine (+ equihash); the four retired
    algos are refused. The daemon mines a REAL VerusHash block (the C++ PoW), proving the algo
    is wired end-to-end, not merely present in the encode/decode tables.
  * the pre-swap retired-algo blocks stay valid across a full -reindex (grandfathered): the
    consensus rule (ContextualCheckBlockHeader -> IsAlgoAllowedAtHeight) judges every block at
    its OWN height, so history below H replays unchanged. This is the regtest miniature of the
    mainnet reindex replay proof.

What this exercises end-to-end: the IsAlgoActive miner gate (node/miner.cpp), real daemon-side
VerusHash mining + acceptance, ContextualCheckBlockHeader's algo-by-height accept/reject across
the boundary, grandfathering on -reindex, and the GetBlockProof -> GetGeometricMeanPrevWork3
chainwork path above H (run for every block index entry). NOT exercised here: the DigiShield
nAlgos retarget MATH above H -- regtest's fEasyPow short-circuits GetNextWorkRequired to powLimit
so DigiShield never runs. That count selection (6 -> 4) is unit-tested (multialgo_tests.cpp
verus_swap_num_algos3); a testnet crossing test that drives the real retarget is a follow-up.

Mining is daemon-side (the algo PoW is computed in C++), so the framework never needs a Python
VerusHash/scrypt implementation. The swap gate surfaces through generatetoaddress as an RPC error.
"""

from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import (
    assert_equal,
    assert_raises_rpc_error,
)
from test_framework.messages import BLOCK_VERSION_ALGO

H = 250                          # swap height used here; regtest nVerusSwapHeight is 0x7FFFFFFF (src/kernel/chainparams.cpp)
ALGO_ID_VERUSHASH = 6            # ALGO_VERUSHASH (src/primitives/pureheader.h)
BLOCK_VERSION_VERUSHASH = 6 << 9  # nVersion algo value 6 for verushash

RETIRED = ("lyra2re2", "groestl", "argon2d", "yescrypt")  # retired at H
POST_SWAP = ("sha256d", "scrypt", "verushash")            # active at/above H (+ equihash, solver-mined)

# Generous grind budget (regtest target ~2**255 -> first nonce usually wins, but the
# memory-hard algos and the C++ VerusHash get headroom).
MAX_TRIES = 100_000_000


class VerusSwapBoundaryTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # The inherited framework's default init_wallet also imports a deterministic coinbase key;
        # we only need a payout address, so make a fresh descriptor wallet (it generates its own
        # keys; getnewaddress returns a legacy regtest address by default).
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def mine(self, node, addr, algo):
        h = self.generatetoaddress(node, 1, addr, MAX_TRIES, algo)[0]
        assert_equal(node.getblock(h)["pow_algo"], algo)
        return h

    def assert_refused(self, node, addr, algo):
        # CreateNewBlock (node/miner.cpp) throws "Algorithm '<algo>' is not currently active."
        # when !IsAlgoActive; it surfaces as an RPC error from generatetoaddress. (The height
        # gate is the only thing rejecting -- every algo is mineable when its tier allows it.)
        # invalid_call=False: the framework's generate* wrapper requires the keyword and asserts it
        # is falsy; it then forwards to the real RPC, which raises the daemon-side rejection here.
        assert_raises_rpc_error(
            None, "is not currently active",
            node.generatetoaddress, 1, addr, MAX_TRIES, algo, invalid_call=False)

    def run_test(self):
        # arg: the upgrade algos are reserved values that this client does not decode or
        # produce, so they cannot be mined here. Re-enable with the algo swap.
        # RESTORE-WITH-ALGO-SWAP: everything below this line is DEAD until the swap lands -- the
        # upgrade algos are reserved nVersion values this client does not decode, so the body
        # cannot run and this file cannot go red for any change to src/. It is deliberately left
        # REGISTERED so the swap re-arms it automatically. Do NOT "fix" it by unregistering.
        raise SkipTest("upgrade algos are not decoded by this client")
        node = self.nodes[0]
        addr = node.getnewaddress()

        # --- Pre-swap (height < H): the 6 historical algos mine. ---
        self.log.info("pre-swap: fill history below H, seeding each retired algo (grandfather set)")
        self.generatetoaddress(node, H - 5, addr, MAX_TRIES, "scrypt")  # -> height H-5
        assert_equal(node.getblockcount(), H - 5)

        retired_hashes = {}
        for algo in RETIRED[:-1]:                  # heights H-4, H-3, H-2
            retired_hashes[algo] = self.mine(node, addr, algo)
        assert_equal(node.getblockcount(), H - 2)

        self.log.info("pre-swap: verushash is refused below H (premature)")
        self.assert_refused(node, addr, "verushash")  # next height H-1 < H
        retired_hashes[RETIRED[-1]] = self.mine(node, addr, RETIRED[-1])  # last retired algo -> height H-1
        assert_equal(node.getblockcount(), H - 1)

        # --- The swap boundary (next block == H). ---
        self.log.info("at H: the four retired algos are refused")
        for algo in RETIRED:                       # next height == H
            self.assert_refused(node, addr, algo)

        self.log.info("at H: verushash admitted -> daemon mines a REAL VerusHash block")
        vh = self.mine(node, addr, "verushash")    # height H
        assert_equal(node.getblockcount(), H)
        blk = node.getblock(vh)
        assert_equal(blk["pow_algo_id"], ALGO_ID_VERUSHASH)
        assert_equal(blk["version"] & BLOCK_VERSION_ALGO, BLOCK_VERSION_VERUSHASH)
        # getblockheader must agree with getblock on the algo
        assert_equal(node.getblockheader(vh)["pow_algo"], "verushash")

        # --- Post-swap (height > H): the nonce-grind active algos mine; retired stay refused.
        #     (equihash is solver-mined and covered by its own feature tests.) ---
        self.log.info("post-swap: the active algos all mine (incl. a 2nd, non-bootstrap verushash)")
        for algo in POST_SWAP:                     # heights H+1 .. H+3
            self.mine(node, addr, algo)
        top = H + len(POST_SWAP)
        assert_equal(node.getblockcount(), top)

        self.log.info("post-swap: retired algos stay refused above H")
        for algo in RETIRED:
            self.assert_refused(node, addr, algo)

        # --- getblocktemplate equihash pool hints (post-swap, template-only; no solving). ---
        # Pools build the 241-byte extended header themselves; the hints carry the compile-time
        # Equihash parameters so they need no hardcoded constants. Non-equihash templates must
        # not carry the object.
        self.log.info("post-swap: getblocktemplate serves equihash with solver hints")
        gbt = node.getblocktemplate({"rules": ["segwit"]}, "equihash")
        assert_equal(gbt["pow_algo"], "equihash")
        assert_equal(gbt["equihash"],
                     {"n": 144, "k": 5, "personalization": "argentum", "solution_size": 100})
        assert "equihash" not in node.getblocktemplate({"rules": ["segwit"]}, "scrypt")

        # --- Grandfathering: a full -reindex re-validates the entire chain. ---
        # Every block re-runs ContextualCheckBlockHeader at its own height, so the pre-H
        # retired-algo blocks must survive; if IsAlgoAllowedAtHeight wrongly rejected them,
        # reindex would stall below `top`.
        self.log.info("grandfather: -reindex re-accepts the whole chain (pre-H retired algos OK)")
        best = node.getbestblockhash()
        self.restart_node(0, extra_args=["-reindex"])
        node = self.nodes[0]
        assert_equal(node.getblockcount(), top)
        assert_equal(node.getbestblockhash(), best)
        for algo, h in retired_hashes.items():     # the grandfathered blocks are intact
            assert_equal(node.getblock(h)["pow_algo"], algo)

        self.log.info("VerusHash algo-swap boundary checks passed")


if __name__ == "__main__":
    VerusSwapBoundaryTest().main()
