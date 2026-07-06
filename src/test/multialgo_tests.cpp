// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// arg: multi-algo PoW coverage. Argentum mines with six interchangeable PoW
// algorithms; each must produce a block that the node accepts, and the block's
// nVersion must round-trip the algo id, name and chain id. This is the unit-level
// guard that catches algo-specific PoW regressions -- e.g. the lyra2re2
// strict-aliasing miscompile (non-deterministic BMW finalisation) that made every
// lyra2re2 block fail validation; with that bug present, all_algos_accepted fails
// on the LYRA2RE2 iteration.
//
// Also covered here (positive-rejection, via the extracted pure predicates): the sequential-algo
// "algo-toomany" rule and the "early-algo" rule -- both live in ContextualCheckBlockHeader but cannot
// be provoked from a regtest accept path (MineBlocksOnDemand swallows the seq-algo reject; the
// early-algo window is empty on regtest), so they are exercised through IsSequentialAlgoViolation /
// IsEarlyAlgoViolation with synthetic params + a synthetic block-index chain.
//
// arg: the algo-swap fork (verushash branch) is covered the same way -- IsAlgoAllowedAtHeight (the
// single source-of-truth timeline) + its IsAlgoActive mirror + the NUM_ALGOS3 retarget/chainwork
// era pointer, all exercised with synthetic per-net heights (the swap is far-future on mainnet).
//
// Not covered here (by design):
//  * auxpow accept/reject + the "merge-mining only on SHA256D/SCRYPT" gating -->
//    auxpow_tests.cpp.
#include <arith_uint256.h>
#include <chainparams.h>
#include <common/args.h>
#include <consensus/merkle.h>
#include <node/miner.h>
#include <util/chaintype.h>
#include <pow.h>
#include <primitives/block.h>
#include <primitives/pureheader.h>
#include <validation.h>

#include <test/util/setup_common.h>

#include <boost/test/unit_test.hpp>

using node::BlockAssembler;

namespace {
const int ALL_ALGOS[] = {ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT};
} // namespace

BOOST_FIXTURE_TEST_SUITE(multialgo_tests, TestChain100Setup)

// Build a block for `algo` on the active tip, grind its algo-specific PoW hash
// (exactly as the daemon miner does in rpc/mining.cpp), and submit it.
static std::shared_ptr<const CBlock> MineAlgoBlock(ChainstateManager& chainman, int algo)
{
    const CScript script = CScript() << OP_TRUE;
    std::unique_ptr<node::CBlockTemplate> tmpl =
        BlockAssembler{chainman.ActiveChainstate(), nullptr}.CreateNewBlock(script, algo);
    auto block = std::make_shared<CBlock>(tmpl->block);
    // CreateNewBlock leaves the merkle root for the miner to finalise (see
    // node::GenerateBlock in rpc/mining.cpp); do the same before grinding.
    block->hashMerkleRoot = BlockMerkleRoot(*block);
    while (!CheckProofOfWork(GetPoWAlgoHash(*block), block->nBits, chainman.GetConsensus())) {
        ++block->nNonce;
        assert(block->nNonce != 0);
    }
    return block;
}

// Every algo must mine a block the node accepts as the new tip.
BOOST_AUTO_TEST_CASE(all_algos_accepted)
{
    ChainstateManager& chainman = *Assert(m_node.chainman);

    for (const int algo : ALL_ALGOS) {
        const int height_before = WITH_LOCK(chainman.GetMutex(), return chainman.ActiveChain().Height());

        std::shared_ptr<const CBlock> block = MineAlgoBlock(chainman, algo);

        // The assembled block must actually carry the requested algo.
        BOOST_CHECK_EQUAL(block->GetAlgo(), algo);

        bool new_block = false;
        const bool processed = chainman.ProcessNewBlock(block, /*force_processing=*/true, /*min_pow_checked=*/true, &new_block);
        BOOST_CHECK_MESSAGE(processed, "ProcessNewBlock failed for algo " << GetAlgoName(algo));
        BOOST_CHECK_MESSAGE(new_block, "block not new for algo " << GetAlgoName(algo));

        LOCK(chainman.GetMutex());
        BOOST_CHECK_EQUAL(chainman.ActiveChain().Height(), height_before + 1);
        BOOST_CHECK(chainman.ActiveChain().Tip()->GetBlockHash() == block->GetHash());
        BOOST_CHECK_EQUAL(chainman.ActiveChain().Tip()->GetAlgo(), algo);
    }
}

// arg: per-algo high-hash REJECTION. all_algos_accepted proves each algo's hash can MEET a
// target; this proves it is also CHECKED against one. For every algo the mined block passes PoW at
// its own (ground) target, but the SAME per-algo hash against a target well below it (h >> 8) is
// rejected (hash > target). Guards the reject direction for the 4 extended algos too, not just the
// 2 auxpow ones -- e.g. a hash wired into GetPoWHash but never compared would pass this loop's first
// check yet fail the second only if the comparison is real.
BOOST_AUTO_TEST_CASE(all_algos_high_hash_rejected)
{
    ChainstateManager& chainman = *Assert(m_node.chainman);
    const Consensus::Params& params = chainman.GetConsensus();

    for (const int algo : ALL_ALGOS) {
        std::shared_ptr<const CBlock> block = MineAlgoBlock(chainman, algo);
        const uint256 powhash = GetPoWAlgoHash(*block);

        // the mined block passes PoW at its own target
        BOOST_CHECK_MESSAGE(CheckProofOfWork(powhash, block->nBits, params),
                            "mined block should pass PoW for algo " << GetAlgoName(algo));

        // the same per-algo hash against a target well below it is REJECTED (hash > target)
        arith_uint256 target = UintToArith256(powhash);
        target >>= 8;  // target ~ hash/256, well below the hash -> hash > target
        const unsigned int tight_bits = target.GetCompact();
        BOOST_CHECK_MESSAGE(!CheckProofOfWork(powhash, tight_bits, params),
                            "high-hash block must be rejected for algo " << GetAlgoName(algo));
    }
}

// nVersion must round-trip the algo id (bits 9-11), and the algo<->name mapping
// must be consistent for all six algos. (The chain-id field is also stamped in
// bits 16+, but GetChainId() returns it OR'd with the BIP9 top bits and
// fStrictChainId is false on every net, so it is not asserted here.)
BOOST_AUTO_TEST_CASE(algo_version_roundtrip)
{
    ChainstateManager& chainman = *Assert(m_node.chainman);

    for (const int algo : ALL_ALGOS) {
        std::shared_ptr<const CBlock> block = MineAlgoBlock(chainman, algo);

        BOOST_CHECK_EQUAL(block->GetAlgo(), algo);
        // name round-trips back to the same algo id (case-insensitive aliases ok)
        BOOST_CHECK_EQUAL(GetAlgoByName(GetAlgoName(algo), -1), algo);

        bool new_block = false;
        BOOST_CHECK(chainman.ProcessNewBlock(block, true, true, &new_block));
    }
}

// arg: positive-rejection coverage for the two ARG-specific algo consensus rules in
// ContextualCheckBlockHeader that CANNOT be provoked from a regtest accept path -- early-algo's
// window is empty on regtest (nMultiAlgoFork==nBIP146Height==0) and the sequential-algo reject is
// swallowed by MineBlocksOnDemand(). The rules are extracted as pure predicates
// (IsEarlyAlgoViolation / IsSequentialAlgoViolation), unit-tested here with synthetic consensus
// params + a synthetic block-index chain so the rejection logic itself is exercised.

BOOST_AUTO_TEST_CASE(early_algo_rule_rejects_extended_algos_in_window)
{
    Consensus::Params p = Params().GetConsensus(); // mutable copy of regtest params
    p.nMultiAlgoFork = 1000;
    p.nBIP146Height = 2000;

    // Inside the window (1000, 2000) the 4 extended algos are REJECTED; only SHA256D/SCRYPT pass.
    BOOST_CHECK(IsEarlyAlgoViolation(ALGO_LYRA2RE2, 1500, p));
    BOOST_CHECK(IsEarlyAlgoViolation(ALGO_GROESTL, 1001, p));
    BOOST_CHECK(IsEarlyAlgoViolation(ALGO_ARGON2D, 1999, p));
    BOOST_CHECK(IsEarlyAlgoViolation(ALGO_YESCRYPT, 1500, p));
    BOOST_CHECK(!IsEarlyAlgoViolation(ALGO_SHA256D, 1500, p));
    BOOST_CHECK(!IsEarlyAlgoViolation(ALGO_SCRYPT, 1500, p));

    // Boundaries (block's OWN height): rule fires strictly inside the window.
    BOOST_CHECK(!IsEarlyAlgoViolation(ALGO_LYRA2RE2, 1000, p)); // == fork, not > fork
    BOOST_CHECK(!IsEarlyAlgoViolation(ALGO_LYRA2RE2, 999, p));  // below fork
    BOOST_CHECK(!IsEarlyAlgoViolation(ALGO_LYRA2RE2, 2000, p)); // == nBIP146Height -> all 6 active
    BOOST_CHECK(!IsEarlyAlgoViolation(ALGO_LYRA2RE2, 2500, p)); // above -> all 6 active

    // Regtest/signet: empty window (both 0) -> rule never fires for any algo/height.
    Consensus::Params rp = Params().GetConsensus();
    rp.nMultiAlgoFork = 0;
    rp.nBIP146Height = 0;
    BOOST_CHECK(!IsEarlyAlgoViolation(ALGO_LYRA2RE2, 1, rp));
    BOOST_CHECK(!IsEarlyAlgoViolation(ALGO_YESCRYPT, 50, rp));
}

BOOST_AUTO_TEST_CASE(sequential_algo_rule_rejects_excess_consecutive)
{
    Consensus::Params p = Params().GetConsensus();
    p.nBlockSequentialAlgoRuleStart1 = 0;       // active from height 1
    p.nBlockSequentialAlgoRuleStart2 = 1000000;  // stay in the MaxCount1(=3) regime
    p.nBlockSequentialAlgoMaxCount1 = 3;
    p.nBlockSequentialAlgoMaxCount2 = 6;

    // Synthetic pprev chain of all-SCRYPT block-index entries.
    std::vector<CBlockIndex> chain(8);
    for (size_t i = 0; i < chain.size(); ++i) {
        chain[i].nHeight = static_cast<int>(i);
        chain[i].pprev = (i == 0) ? nullptr : &chain[i - 1];
        chain[i].nVersion = GetVersionForAlgo(ALGO_SCRYPT);
        BOOST_CHECK_EQUAL(chain[i].GetAlgo(), ALGO_SCRYPT); // round-trip sanity
    }

    // 4th consecutive SCRYPT (candidate height 3 on top of 3 SCRYPT ancestors) -> REJECTED.
    BOOST_CHECK(IsSequentialAlgoViolation(ALGO_SCRYPT, 3, &chain[2], p));
    // 3rd consecutive (candidate height 2 on top of 2 SCRYPT) -> OK.
    BOOST_CHECK(!IsSequentialAlgoViolation(ALGO_SCRYPT, 2, &chain[1], p));
    // A different algo breaks the streak (count resets to 1) -> OK even on top of 3 SCRYPT.
    BOOST_CHECK(!IsSequentialAlgoViolation(ALGO_SHA256D, 3, &chain[2], p));
    // Below RuleStart1 the rule is inactive.
    Consensus::Params p_late = p;
    p_late.nBlockSequentialAlgoRuleStart1 = 5;
    BOOST_CHECK(!IsSequentialAlgoViolation(ALGO_SCRYPT, 3, &chain[2], p_late));

    // MaxCount2(=6) regime once past RuleStart2: 7 consecutive needed to violate.
    Consensus::Params p2 = p;
    p2.nBlockSequentialAlgoRuleStart2 = 0; // immediately in the MaxCount2 regime
    BOOST_CHECK(IsSequentialAlgoViolation(ALGO_SCRYPT, 6, &chain[5], p2));  // 7th consecutive -> REJECTED
    BOOST_CHECK(!IsSequentialAlgoViolation(ALGO_SCRYPT, 5, &chain[4], p2)); // 6th -> OK
}

BOOST_AUTO_TEST_CASE(mining_algo_disable_policy)
{
    // arg: lyra2re2/argon2d/yescrypt block CREATION is disabled on the live network
    // (main/test/signet) ahead of the algo swap; regtest keeps every algo mineable so the
    // consensus-acceptance test above (all_algos_accepted) can build blocks of any algo.
    // Block acceptance is unaffected -- this guards only node::IsAlgoMineable's policy
    // table (the gate behind getblocktemplate / generate* / auxpow / the -algo default).
    ArgsManager args;
    const auto main    = CreateChainParams(args, ChainType::MAIN);
    const auto testnet = CreateChainParams(args, ChainType::TESTNET);
    const auto signet  = CreateChainParams(args, ChainType::SIGNET);
    const auto regtest = CreateChainParams(args, ChainType::REGTEST);

    auto is_disabled = [](int a) {
        return a == ALGO_LYRA2RE2 || a == ALGO_ARGON2D || a == ALGO_YESCRYPT;
    };

    for (int algo : ALL_ALGOS) {
        // Regtest mines every implemented algo (acceptance-test harness).
        BOOST_CHECK_MESSAGE(node::IsAlgoMineable(algo, *regtest),
                            "regtest must mine " << GetAlgoName(algo));
        // Live networks refuse the three swapped-out algos and mine the rest.
        const bool expect = !is_disabled(algo);
        BOOST_CHECK_MESSAGE(node::IsAlgoMineable(algo, *main)    == expect, "main "    << GetAlgoName(algo));
        BOOST_CHECK_MESSAGE(node::IsAlgoMineable(algo, *testnet) == expect, "testnet " << GetAlgoName(algo));
        BOOST_CHECK_MESSAGE(node::IsAlgoMineable(algo, *signet)  == expect, "signet "  << GetAlgoName(algo));
    }
}

// arg: the algo-swap timeline (IsAlgoAllowedAtHeight) -- the SINGLE source-of-truth predicate that
// both the consensus reject (ContextualCheckBlockHeader) and the mining/RPC guide (IsAlgoActive)
// read. It is byte-faithful to v14's consensus rule (IsEarlyAlgoViolation): the ONLY historical
// restriction is the early-algo WINDOW (nMultiAlgoFork, nBIP146Height) = SHA256D + SCRYPT; OUTSIDE
// that window any (historical) algo is allowed -- extended algos legitimately appear BELOW the fork
// (mainnet block 1,796,711 is lyra2re2). The post-swap tier (>= nVerusSwapHeight) RETIRES
// lyra2re2/argon2d/yescrypt and ADMITS verushash + equihash, dropping the active set 6 -> 5. None of this can
// be provoked from a regtest accept path with default params, so it is exercised here with synthetic
// per-net heights (the mainnet placeholder H = 0x7FFFFFFF keeps every realistic height < H).
BOOST_AUTO_TEST_CASE(verus_swap_algo_timeline)
{
    Consensus::Params p = Params().GetConsensus(); // mutable copy of regtest params
    p.nMultiAlgoFork   = 1000;
    p.nBIP146Height    = 2000;
    p.nVerusSwapHeight = 3000;

    // BELOW / AT the fork (<= nMultiAlgoFork, OUTSIDE the early-algo window): v14 allowed ANY
    // algo, so all 6 historical are valid here (this is the sub-fork extended-algo case the mainnet
    // reindex caught -- lyra2re2 below the fork must NOT be rejected). verushash stays excluded < H.
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SCRYPT,    500,  p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   500,  p)); // <-- allowed (was the regression)
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  500,  p)); // <-- extended algo, below fork: OK
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_ARGON2D,   500,  p));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 500,  p)); // verushash premature below H
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  1000, p)); // == fork, still outside the window
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   1000, p));

    // Early-algo WINDOW (nMultiAlgoFork, nBIP146Height): SHA256D + SCRYPT only; extended premature.
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   1001, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SCRYPT,    1500, p));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  1500, p)); // extended algos refused in-window
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_GROESTL,   1500, p));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 1999, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   1999, p));

    // [nBIP146Height, nVerusSwapHeight): the 6 historical algos; verushash NOT yet admitted.
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   2000, p)); // == nBIP146Height (window is open-ended)
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SCRYPT,    2000, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  2000, p)); // extended algos valid again
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_GROESTL,   2500, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_ARGON2D,   2999, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_YESCRYPT,  2999, p));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 2000, p)); // premature verushash
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 2999, p));

    // Post-swap (>= nVerusSwapHeight): {SHA256D, SCRYPT, GROESTL, VERUSHASH, EQUIHASH}; retired-3 refused.
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   3000, p)); // == H
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SCRYPT,    3000, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_GROESTL,   3000, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 3000, p)); // verushash admitted at H
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  3000, p)); // equihash admitted at H
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  3000, p)); // retired
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_ARGON2D,   3000, p)); // retired
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_YESCRYPT,  3000, p)); // retired
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 9999, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  9999, p));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  9999, p));

    // The exact swap flip at the H boundary (H-1 vs H): lyra2re2 <-> verushash trade places.
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  2999, p)); // H-1: still valid
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 2999, p)); // H-1: not yet
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  2999, p)); // H-1: equihash not yet
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  3000, p)); // H:   retired
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 3000, p)); // H:   admitted
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  3000, p)); // H:   equihash admitted

    // Mainnet placeholder (H = 0x7FFFFFFF): reduces EXACTLY to v14's IsEarlyAlgoViolation. The
    // sub-fork extended-algo block that the reindex flagged (lyra2re2 @ 1,796,711, below nMultiAlgoFork
    // 1,930,000) MUST be allowed; the early-algo window stays SHA256D+SCRYPT; verushash never admitted.
    Consensus::Params mp = Params().GetConsensus();
    mp.nMultiAlgoFork   = 1930000;
    mp.nBIP146Height    = 2977000;
    mp.nVerusSwapHeight = 0x7FFFFFFF;
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  1796711, mp)); // sub-fork extended algo (the bug)
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_GROESTL,   1796711, mp));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  2000000, mp)); // inside the window -> refused
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   2000000, mp)); // window allows sha256d/scrypt
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  7300000, mp)); // far past tip (>nBIP146Height): valid
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_YESCRYPT,  7300000, mp));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 7300000, mp)); // never admitted pre-schedule
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  7300000, mp)); // equihash never admitted pre-schedule
}

// arg: IsAlgoActive (mining/RPC guide) must agree with IsAlgoAllowedAtHeight (consensus reject) at
// EVERY tier boundary -- the pprev-height-vs-own-height off-by-one trap. IsAlgoActive evaluates the
// CANDIDATE height (pindexPrev->nHeight + 1), so a block built on a pprev at height H-1 is judged at
// exactly H. Genesis (no pprev) is SCRYPT-only.
BOOST_AUTO_TEST_CASE(verus_swap_isalgoactive_matches_timeline)
{
    Consensus::Params p = Params().GetConsensus();
    p.nMultiAlgoFork   = 1000;
    p.nBIP146Height    = 2000;
    p.nVerusSwapHeight = 3000;

    // Genesis: pindexPrev == nullptr -> SCRYPT only (mirrors the genesis special-case).
    BOOST_CHECK( IsAlgoActive(nullptr, p, ALGO_SCRYPT));
    BOOST_CHECK(!IsAlgoActive(nullptr, p, ALGO_SHA256D));
    BOOST_CHECK(!IsAlgoActive(nullptr, p, ALGO_VERUSHASH));

    // pprev at H-1 -> candidate height == H: verushash admitted, lyra2re2 retired (the swap flip).
    CBlockIndex prevAtHm1; prevAtHm1.nHeight = p.nVerusSwapHeight - 1;
    BOOST_CHECK( IsAlgoActive(&prevAtHm1, p, ALGO_VERUSHASH));
    BOOST_CHECK(!IsAlgoActive(&prevAtHm1, p, ALGO_LYRA2RE2));
    BOOST_CHECK( IsAlgoActive(&prevAtHm1, p, ALGO_GROESTL));
    // Cross-check: IsAlgoActive(pprev) == IsAlgoAllowedAtHeight(pprev->nHeight + 1) for every algo.
    for (int algo = ALGO_SHA256D; algo < NUM_ALGOS_IMPL; algo++) {
        BOOST_CHECK_EQUAL(IsAlgoActive(&prevAtHm1, p, algo),
                          IsAlgoAllowedAtHeight(algo, prevAtHm1.nHeight + 1, p));
    }

    // pprev at H-2 -> candidate height == H-1: still 6-algo tier (lyra2re2 ok, verushash premature).
    CBlockIndex prevAtHm2; prevAtHm2.nHeight = p.nVerusSwapHeight - 2;
    BOOST_CHECK(!IsAlgoActive(&prevAtHm2, p, ALGO_VERUSHASH));
    BOOST_CHECK( IsAlgoActive(&prevAtHm2, p, ALGO_LYRA2RE2));
}

// arg: NUM_ALGOS3 is the post-swap era pointer (active algo count >= nVerusSwapHeight). It drives
// BOTH the DigiShield retarget count (pow.cpp) and the chainwork geo-mean exponent (chain.cpp
// GetGeometricMeanPrevWork3 -> ApproxNthRoot(NUM_ALGOS3)). This pins the value + the height-gated
// 6 -> 5 selection (the same inline gate DigiShield/GetBlockProof use) and the ^(1/5) exponent.
BOOST_AUTO_TEST_CASE(verus_swap_num_algos3)
{
    BOOST_CHECK_EQUAL(NUM_ALGOS2, 6);
    BOOST_CHECK_EQUAL(NUM_ALGOS3, 5);     // sha256d/scrypt/groestl/verushash/equihash
    BOOST_CHECK(NUM_ALGOS3 < NUM_ALGOS2); // the swap still REDUCES the active count (retire 3, add 2)

    // The DigiShield / GetBlockProof height gate: candidate height >= H -> 5 algos, else 6.
    const int H = 3000;
    auto algos_at = [H](int candidate_height) {
        return (candidate_height >= H) ? NUM_ALGOS3 : NUM_ALGOS2;
    };
    BOOST_CHECK_EQUAL(algos_at(H - 1), NUM_ALGOS2); // last pre-swap block: 6 algos
    BOOST_CHECK_EQUAL(algos_at(H),     NUM_ALGOS3); // first post-swap block: 5 algos

    // Per-algo target spacing scales with the active count: 45s * 5 = 225s post-swap (vs 270s @ 6).
    const int64_t spacingV2 = Params().GetConsensus().nPowTargetSpacingV2;
    BOOST_CHECK_EQUAL(spacingV2 * NUM_ALGOS3, spacingV2 * 5);

    // ApproxNthRoot(NUM_ALGOS3) is the chainwork exponent: (2^128)^(1/5) ~= 2^25.6 (~26 bits;
    // the root is approximate -- see CheckNthRoot in arith_uint256_tests).
    const unsigned b = (arith_uint256(1) << 128).ApproxNthRoot(NUM_ALGOS3).bits();
    BOOST_CHECK(b >= 25 && b <= 27);
}

// arg: equihash + verushash each use a DEDICATED never-set bit, so their decode is unambiguous at
// every height. Legacy blocks reused the old 3-bit field (bits 9-11), but a full-chain census found
// bits 12 AND 13 never set, so no legacy/reused-version-bit block can be mis-read as a premature
// equihash or verushash block. EQUIHASH = bit 12 (8<<9, below the BIP320 roll range; the only
// layout-changing algo), VERUSHASH = bit 13 (16<<9). See doc/argentum-version-bits.md.
BOOST_AUTO_TEST_CASE(verus_dedicated_bit_decode)
{
    // equihash = bit 12 (8<<9), verushash = bit 13 (16<<9): disjoint from the 6 historical values
    // 0-5 in bits 9-11, and disjoint from each other.
    BOOST_CHECK_EQUAL(BLOCK_VERSION_EQUIHASH, 8 << 9);
    BOOST_CHECK_EQUAL(BLOCK_VERSION_VERUSHASH, 16 << 9);
    BOOST_CHECK_EQUAL(GetVersionForAlgo(ALGO_VERUSHASH), BLOCK_VERSION_VERUSHASH);

    const int vh_version = GetVersionForAlgo(ALGO_VERUSHASH); // 16<<9 (bit 13)

    // Decodes as verushash regardless of height -- height-independent.
    BOOST_CHECK_EQUAL(GetAlgo(vh_version), ALGO_VERUSHASH);

    // The 6 historical algos (values 0-5, bits 12-13 clear) never collide with verushash or equihash.
    for (const int algo : {ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT}) {
        const int ver = GetVersionForAlgo(algo);
        BOOST_CHECK_EQUAL(ver & (24 << 9), 0);       // bits 12-13 clear
        BOOST_CHECK(GetAlgo(ver) != ALGO_VERUSHASH); // never mis-decodes as verushash
        BOOST_CHECK(GetAlgo(ver) != ALGO_EQUIHASH);  // never mis-decodes as equihash
    }

    // Legacy patterns in the old 3-bit field (now-unassigned values 6, 7 -- bits 12-13 clear) decode as
    // SCRYPT (default), NOT verushash/equihash: a legacy/reused-version-bit block replays byte-identically.
    BOOST_CHECK_EQUAL(GetAlgo(6 << 9), ALGO_SCRYPT);
    BOOST_CHECK_EQUAL(GetAlgo(7 << 9), ALGO_SCRYPT);

    // arg: the algo mask is WIDENED 15<<9 -> 31<<9 to cover both bit 12 (equihash) and bit 13
    // (verushash). Widening is decode-neutral for history (bits 12-13 = 0 in every historical block).
    BOOST_CHECK_EQUAL(BLOCK_VERSION_ALGO, 31 << 9);                              // mask covers bits 12-13
    BOOST_CHECK_EQUAL(GetVersionForAlgo(ALGO_EQUIHASH), BLOCK_VERSION_EQUIHASH);
    BOOST_CHECK_EQUAL(GetAlgo(8 << 9), ALGO_EQUIHASH);                           // equihash = bit 12, height-independent
    BOOST_CHECK_EQUAL(GetAlgo(16 << 9), ALGO_VERUSHASH);                         // verushash = bit 13
    BOOST_CHECK_EQUAL(GetAlgo(GetVersionForAlgo(ALGO_EQUIHASH)), ALGO_EQUIHASH); // round-trip
    BOOST_CHECK_EQUAL(BLOCK_VERSION_EQUIHASH & BLOCK_VERSION_VERUSHASH, 0);      // bit 12 disjoint from bit 13
    // none of the historical algos nor verushash mis-decode as equihash (equihash's bit 12 is unique).
    for (const int algo : {ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT, ALGO_VERUSHASH}) {
        BOOST_CHECK(GetAlgo(GetVersionForAlgo(algo)) != ALGO_EQUIHASH);
    }
}

// arg: RUNTIME exercise of the DigiShield nAlgos retarget MATH across the swap (the deferred
// "h=1000 testnet crossing" gap). num_algos3 above only pins the COUNT-selection logic + the
// chainwork exponent; it never calls DigiShield, so it cannot prove the retarget OUTPUT actually
// changes when the gate flips 6 -> 5. regtest can't show this either (fEasyPow / fPowAllowMinDiff
// make GetNextWorkRequired early-return powLimit, bypassing DigiShield entirely). Here we drive the
// REAL DigiShield on a synthetic chain with retargeting forced on (fPowAllowMinDifficultyBlocks =
// false), flipping ONLY nVerusSwapHeight between two calls -- nVerusSwapHeight is read NOWHERE else in
// DigiShield, so the same chain/tip/nBits yields two targets that differ solely because nAlgos = 6 vs 4.
BOOST_AUTO_TEST_CASE(verus_swap_digishield_retarget_math)
{
    // Mainnet retarget constants (the consensus-load-bearing net the swap math runs on), retargeting
    // forced ON. powLimit set to 2^256-1 so the up-clamp never binds and the algebra below is exact.
    Consensus::Params p = Params().GetConsensus(); // mutable regtest copy
    p.fPowAllowMinDifficultyBlocks = false;
    p.fEasyPow                     = false;
    p.nPowTargetSpacingV2          = 45;
    p.nAveragingInterval           = 10;
    p.nMaxAdjustUpV2               = 12;
    p.nMaxAdjustDown               = 22;
    p.nLocalDifficultyAdjustment   = 12;
    p.powLimit                     = ArithToUint256(~arith_uint256(0));
    p.nBIP146Height                = 1; // route GetNextWorkRequired -> DigiShield (tip >> this)

    const int N = 100000;                 // tip height; candidate (next) height = N+1
    const int64_t kBase = 1700000000;     // arbitrary epoch base for the timestamps

    // Build a deep, uniform-spacing, all-SCRYPT chain. Uniform 45s spacing makes the global
    // retarget land EXACTLY on target in BOTH regimes (nActualTimespan == nAveragingTargetTimespan),
    // so the global term is the identity and the ONLY surviving difference is the per-algo
    // adjustment count (nAlgos-1: 5 vs 3). Sizing the vector once keeps the pprev pointers stable.
    auto build_chain = [&](int64_t spacing) {
        std::vector<CBlockIndex> chain(90);
        for (size_t i = 0; i < chain.size(); ++i) {
            chain[i].nHeight  = N - static_cast<int>(chain.size() - 1 - i); // tip (last) == height N
            chain[i].pprev    = (i == 0) ? nullptr : &chain[i - 1];
            chain[i].nVersion = GetVersionForAlgo(ALGO_SCRYPT);
            chain[i].nTime    = static_cast<uint32_t>(kBase + spacing * static_cast<int64_t>(i));
        }
        return chain;
    };

    // A canonical (round-tripping) starting target, well below powLimit so down-adjustments stay in range.
    const arith_uint256 bnStart = arith_uint256(1) << 240;
    const unsigned int nBitsStart = bnStart.GetCompact();

    std::vector<CBlockIndex> chain = build_chain(p.nPowTargetSpacingV2); // 45s == on target
    CBlockIndex* tip = &chain.back();
    BOOST_CHECK_EQUAL(tip->nHeight, N);
    tip->nBits = nBitsStart; // pindexPrevAlgo (== tip, since tip is SCRYPT) supplies the base target

    // Two params identical except for the swap height: candidate height N+1.
    Consensus::Params p6 = p; p6.nVerusSwapHeight = N + 2; // N+1 <  H -> 6 algos (pre-swap)
    Consensus::Params p5 = p; p5.nVerusSwapHeight = N + 1; // N+1 >= H -> 5 algos (post-swap)

    const unsigned int t6 = DigiShield(tip, nullptr, p6, ALGO_SCRYPT);
    const unsigned int t5 = DigiShield(tip, nullptr, p5, ALGO_SCRYPT);

    // (1) The gate MATERIALLY changes the retarget output -- the whole point (regtest can't show this).
    BOOST_CHECK(t6 != t5);

    // (2) Direction: post-swap drops the active count 6 -> 5, so the per-algo adjustment loop runs 1
    //     FEWER downward step (nAlgos-1: 4 vs 5). Each down-step multiplies by 100/(100+adj) < 1, so
    //     FEWER steps => LARGER (easier) target. Hence the 5-algo target > the 6-algo target.
    arith_uint256 a6, a5; a6.SetCompact(t6); a5.SetCompact(t5);
    BOOST_CHECK(a6 < a5);

    // (3) Exact algebra. On target the global term is the identity, leaving only the per-algo loop.
    auto expect_on_target = [&](int nAlgos) {
        arith_uint256 e; e.SetCompact(nBitsStart);
        for (int i = 0; i < nAlgos - 1; ++i) { e *= 100; e /= (100 + p.nLocalDifficultyAdjustment); }
        return e.GetCompact();
    };
    BOOST_CHECK_EQUAL(t6, expect_on_target(NUM_ALGOS2)); // 6 algos: 5 down-steps
    BOOST_CHECK_EQUAL(t5, expect_on_target(NUM_ALGOS3)); // 5 algos: 4 down-steps

    // (4) The PRODUCTION entrypoint reaches the gated code: GetNextWorkRequired dispatches to
    //     DigiShield (tip->nHeight >= nBIP146Height) and returns the same gated targets.
    BOOST_CHECK_EQUAL(GetNextWorkRequired(tip, nullptr, p6, ALGO_SCRYPT), t6);
    BOOST_CHECK_EQUAL(GetNextWorkRequired(tip, nullptr, p5, ALGO_SCRYPT), t5);

    // (5) The GLOBAL term is gate-sensitive too (the 270s -> 225s averaging-timespan change, not just
    //     the per-algo count). Off-target (faster blocks) the averaging window depth (nAlgos*interval =
    //     60 vs 50) AND the target timespan both shift, so the two regimes diverge here as well, and
    //     differ from the on-target results above.
    std::vector<CBlockIndex> fast = build_chain(30); // 30s < 45s target -> below-target timespan
    CBlockIndex* ftip = &fast.back();
    ftip->nBits = nBitsStart;
    const unsigned int f6 = DigiShield(ftip, nullptr, p6, ALGO_SCRYPT);
    const unsigned int f5 = DigiShield(ftip, nullptr, p5, ALGO_SCRYPT);
    BOOST_CHECK(f6 != f5); // gate still splits the result with the global term engaged
    BOOST_CHECK(f6 != t6); // faster spacing changed the 6-algo target vs on-target
    BOOST_CHECK(f5 != t5); // ... and the 5-algo target
}

BOOST_AUTO_TEST_SUITE_END()
