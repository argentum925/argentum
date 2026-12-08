// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// arg: multi-algo PoW coverage. Argentum mines with six interchangeable PoW
// algorithms; each must produce a block that the node accepts, and the block's
// nVersion must round-trip the algo id and name. This is the unit-level
// guard that catches algo-specific PoW regressions -- e.g. the lyra2re2
// strict-aliasing miscompile (non-deterministic BMW finalisation) that made every
// lyra2re2 block fail validation; with that bug present, all_algos_accepted fails
// on the LYRA2RE2 iteration.
//
// Also covered here (positive-rejection, via the extracted pure predicates): the sequential-algo
// "algo-toomany" rule and the "early-algo" rule -- both are enforced in ContextualCheckBlockHeader but
// cannot be provoked from a default regtest accept path (MineBlocksOnDemand swallows the seq-algo
// reject; the early-algo window is empty under default regtest params), so they are exercised through
// IsSequentialAlgoViolation / IsEarlyAlgoViolation with synthetic params + a synthetic block-index
// chain. ContextualCheckBlockHeader calls IsSequentialAlgoViolation, but enforces the early-algo
// window through IsAlgoAllowedAtHeight, not IsEarlyAlgoViolation.
//
// arg: the algo-swap fork (verushash branch) is covered the same way -- IsAlgoAllowedAtHeight (the
// single source-of-truth timeline) + its IsAlgoActive mirror + the NUM_ALGOS3 retarget/chainwork
// era pointer, all exercised with synthetic per-net heights (the swap is far-future on mainnet).
//
// arg: the retarget_* cases at the end of the file cover the limits and the powLimit cap of the
// three retarget rules before DigiShield, and DigiShield's limits with mainnet's values.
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

#include <algorithm>
#include <limits>
#include <set>
#include <string>
#include <utility>
#include <vector>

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
    // GenerateBlock in rpc/mining.cpp); do the same before grinding.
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

// arg: the same rule through the node. For every algo, a block whose hash under its own algo is
// above its target is handed to ProcessNewBlock and must not become the tip. The case above checks
// the comparison function alone; this one fails if block validation skips the check for an algo.
BOOST_AUTO_TEST_CASE(all_algos_high_hash_block_refused)
{
    ChainstateManager& chainman = *Assert(m_node.chainman);
    const Consensus::Params& params = chainman.GetConsensus();

    for (const int algo : ALL_ALGOS) {
        auto block = std::make_shared<CBlock>(*MineAlgoBlock(chainman, algo));
        while (CheckProofOfWork(GetPoWAlgoHash(*block), block->nBits, params)) {
            ++block->nNonce;
            assert(block->nNonce != 0);
        }
        BOOST_CHECK_EQUAL(block->GetAlgo(), algo);

        const uint256 tip_before = WITH_LOCK(chainman.GetMutex(), return chainman.ActiveChain().Tip()->GetBlockHash());
        bool new_block = false;
        const bool processed = chainman.ProcessNewBlock(block, /*force_processing=*/true, /*min_pow_checked=*/true, &new_block);
        BOOST_CHECK_MESSAGE(!processed, "high-hash block was processed for algo " << GetAlgoName(algo));
        BOOST_CHECK_MESSAGE(!new_block, "high-hash block was stored for algo " << GetAlgoName(algo));

        LOCK(chainman.GetMutex());
        BOOST_CHECK(chainman.ActiveChain().Tip()->GetBlockHash() == tip_before);
        BOOST_CHECK(chainman.m_blockman.LookupBlockIndex(block->GetHash()) == nullptr);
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

// arg: -algo and the mining RPCs read an algorithm name through GetAlgoByName. Every name the 4.14.x client
// accepted for -algo selects the same algorithm here, in any case; "lyra2" and "argon" are its short names.
BOOST_AUTO_TEST_CASE(algo_names_of_the_4_14_client)
{
    constexpr int FALLBACK{-1};
    const std::vector<std::pair<std::string, int>> v14_names{
        {"sha", ALGO_SHA256D}, {"sha256", ALGO_SHA256D}, {"sha256d", ALGO_SHA256D},
        {"scrypt", ALGO_SCRYPT},
        {"lyra2re2", ALGO_LYRA2RE2}, {"lyra2", ALGO_LYRA2RE2},
        {"groestl", ALGO_GROESTL}, {"groestlsha2", ALGO_GROESTL},
        {"argon2d", ALGO_ARGON2D}, {"argon", ALGO_ARGON2D},
        {"yescrypt", ALGO_YESCRYPT},
    };
    for (const auto& [name, algo] : v14_names) {
        BOOST_CHECK_MESSAGE(GetAlgoByName(name, FALLBACK) == algo, name);
        std::string upper{name};
        std::transform(upper.begin(), upper.end(), upper.begin(), ::toupper);
        BOOST_CHECK_MESSAGE(GetAlgoByName(upper, FALLBACK) == algo, upper);
    }
    // the names this client added beside them keep their algorithm
    BOOST_CHECK_EQUAL(GetAlgoByName("lyra", FALLBACK), ALGO_LYRA2RE2);
    BOOST_CHECK_EQUAL(GetAlgoByName("lyra2rev2", FALLBACK), ALGO_LYRA2RE2);
    BOOST_CHECK_EQUAL(GetAlgoByName("argon2", FALLBACK), ALGO_ARGON2D);
    // a name close to them that no client accepts gives the fallback
    for (const std::string name : {"lyra2z", "lyra3", "argon2i", "argo", ""}) {
        BOOST_CHECK_MESSAGE(GetAlgoByName(name, FALLBACK) == FALLBACK, name);
    }
}

// arg: positive-rejection coverage for the two ARG-specific algo consensus rules in
// ContextualCheckBlockHeader that a default regtest accept path does not provoke -- early-algo's
// window is empty on default regtest (nMultiAlgoFork==nBIP146Height==0) and the sequential-algo reject is
// swallowed by MineBlocksOnDemand(). The rules are extracted as pure predicates
// (IsEarlyAlgoViolation / IsSequentialAlgoViolation), unit-tested here with synthetic consensus
// params + a synthetic block-index chain. Consensus calls IsSequentialAlgoViolation directly but
// enforces the early-algo window through IsAlgoAllowedAtHeight, not IsEarlyAlgoViolation.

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

    // arg: the window rule is written twice -- IsAlgoAllowedAtHeight enforces it, this is the v14
    // reference form. Inside the window and below the swap height they are exact complements, so
    // they must agree for every algo. Scoped to inside: outside the window they are not
    // complements, because verushash and equihash are disallowed below the swap height while this
    // rule reports no violation.
    for (int h : {1001, 1500, 1999}) {
        for (int algo : {ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL,
                         ALGO_ARGON2D, ALGO_YESCRYPT, ALGO_VERUSHASH, ALGO_EQUIHASH}) {
            BOOST_CHECK_EQUAL(IsEarlyAlgoViolation(algo, h, p), !IsAlgoAllowedAtHeight(algo, h, p));
        }
    }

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

// arg: the algo-swap timeline (IsAlgoAllowedAtHeight) -- the SINGLE source-of-truth predicate that
// both the consensus reject (ContextualCheckBlockHeader) and the mining/RPC guide (IsAlgoActive)
// read. It is byte-faithful to v14's consensus rule (the inline early-algo check): the ONLY historical
// restriction is the early-algo WINDOW (nMultiAlgoFork, nBIP146Height) = SHA256D + SCRYPT; OUTSIDE
// that window any (historical) algo is allowed -- extended algos legitimately appear BELOW the fork
// (mainnet block 1,796,711 is lyra2re2). The post-swap tier (>= nVerusSwapHeight) RETIRES
// lyra2re2/groestl/argon2d/yescrypt and ADMITS verushash + equihash, dropping the active set 6 -> 4. None of this can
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
    // reindex caught -- lyra2re2 below the fork must NOT be rejected). verushash + equihash excluded < H.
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

    // [nBIP146Height, nVerusSwapHeight): the 6 historical algos; verushash + equihash NOT yet admitted.
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   2000, p)); // == nBIP146Height (window is open-ended)
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SCRYPT,    2000, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  2000, p)); // extended algos valid again
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_GROESTL,   2500, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_ARGON2D,   2999, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_YESCRYPT,  2999, p));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 2000, p)); // premature verushash
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 2999, p));

    // Post-swap (>= nVerusSwapHeight): {SHA256D, SCRYPT, VERUSHASH, EQUIHASH}; retired-4 refused.
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   3000, p)); // == H
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SCRYPT,    3000, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 3000, p)); // verushash admitted at H
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  3000, p)); // equihash admitted at H
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  3000, p)); // retired
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_GROESTL,   3000, p)); // retired
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_ARGON2D,   3000, p)); // retired
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_YESCRYPT,  3000, p)); // retired
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 9999, p));
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  9999, p));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  9999, p));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_GROESTL,   9999, p));

    // The exact swap flip at the H boundary (H-1 vs H): lyra2re2/groestl <-> verushash trade places.
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  2999, p)); // H-1: still valid
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_GROESTL,   2999, p)); // H-1: still valid
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 2999, p)); // H-1: not yet
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  2999, p)); // H-1: equihash not yet
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  3000, p)); // H:   retired
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_GROESTL,   3000, p)); // H:   retired
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_VERUSHASH, 3000, p)); // H:   admitted
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_EQUIHASH,  3000, p)); // H:   equihash admitted

    // Mainnet placeholder (H = 0x7FFFFFFF): reduces EXACTLY to v14's early-algo check. The
    // sub-fork extended-algo block that the reindex flagged (lyra2re2 @ 1,796,711, below nMultiAlgoFork
    // 1,930,000) MUST be allowed; the early-algo window stays SHA256D+SCRYPT; verushash + equihash
    // never admitted.
    Consensus::Params mp = Params().GetConsensus();
    mp.nMultiAlgoFork   = 1930000;
    mp.nBIP146Height    = 2977000;
    mp.nVerusSwapHeight = 0x7FFFFFFF;
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  1796711, mp)); // sub-fork extended algo (the bug)
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_GROESTL,   1796711, mp));
    BOOST_CHECK(!IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  2000000, mp)); // inside the window -> refused
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_SHA256D,   2000000, mp)); // window allows sha256d/scrypt
    BOOST_CHECK( IsAlgoAllowedAtHeight(ALGO_LYRA2RE2,  7300000, mp)); // above nBIP146Height: valid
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

    // pprev at H-1 -> candidate height == H: verushash admitted, lyra2re2/groestl retired (the swap flip).
    CBlockIndex prevAtHm1; prevAtHm1.nHeight = p.nVerusSwapHeight - 1;
    BOOST_CHECK( IsAlgoActive(&prevAtHm1, p, ALGO_VERUSHASH));
    BOOST_CHECK(!IsAlgoActive(&prevAtHm1, p, ALGO_LYRA2RE2));
    BOOST_CHECK(!IsAlgoActive(&prevAtHm1, p, ALGO_GROESTL));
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
// GetGeometricMeanPrevWork3 -> NthRootOfProduct(.., NUM_ALGOS3)). This pins the value + the height-gated
// 6 -> 4 selection (the same inline gate DigiShield/GetBlockProof use) and the ^(1/4) exponent.
BOOST_AUTO_TEST_CASE(verus_swap_num_algos3)
{
    BOOST_CHECK_EQUAL(NUM_ALGOS2, 6);
    BOOST_CHECK_EQUAL(NUM_ALGOS3, 4);     // sha256d/scrypt/verushash/equihash
    BOOST_CHECK(NUM_ALGOS3 < NUM_ALGOS2); // the swap still REDUCES the active count (retire 4, add 2)

    // The DigiShield / GetBlockProof height gate: candidate height >= H -> 4 algos, else 6.
    const int H = 3000;
    auto algos_at = [H](int candidate_height) {
        return (candidate_height >= H) ? NUM_ALGOS3 : NUM_ALGOS2;
    };
    BOOST_CHECK_EQUAL(algos_at(H - 1), NUM_ALGOS2); // last pre-swap block: 6 algos
    BOOST_CHECK_EQUAL(algos_at(H),     NUM_ALGOS3); // first post-swap block: 4 algos

    // Per-algo target spacing scales with the active count: 45s * 4 = 180s post-swap (vs 270s @ 6).
    const int64_t spacingV2 = Params().GetConsensus().nPowTargetSpacingV2;
    BOOST_CHECK_EQUAL(spacingV2 * NUM_ALGOS3, spacingV2 * 4);

    // NUM_ALGOS3 is the chainwork root: (2^128)^(1/4) == 2^32.
    BOOST_CHECK(NthRootOfProduct({arith_uint256(1) << 128}, NUM_ALGOS3) == arith_uint256(1) << 32);
}

// arg: the algo field is bits 9-11 (7<<9); values 6-7 are reserved for the upgrade algos
// (verushash, equihash) and are not decoded. See doc/argentum-version-bits.md.
BOOST_AUTO_TEST_CASE(reserved_algo_values_are_not_decoded)
{
    // The algo field is bits 9-11 only; values 6-7 are reserved for the upgrade algos and have
    // no case in GetAlgo.
    BOOST_CHECK_EQUAL(BLOCK_VERSION_ALGO, 7 << 9);
    BOOST_CHECK_EQUAL(BLOCK_VERSION_VERUSHASH, 6 << 9);
    BOOST_CHECK_EQUAL(BLOCK_VERSION_EQUIHASH, 7 << 9);

    BOOST_CHECK_EQUAL(GetAlgo(6 << 9), ALGO_SCRYPT);
    BOOST_CHECK_EQUAL(GetAlgo(7 << 9), ALGO_SCRYPT);

    // This client cannot emit a reserved value: GetVersionForAlgo has no case for either, so
    // both fall to its default (no algo bits set).
    BOOST_CHECK_EQUAL(GetVersionForAlgo(ALGO_VERUSHASH), 0);
    BOOST_CHECK_EQUAL(GetVersionForAlgo(ALGO_EQUIHASH), 0);

    // Bits 12-15 are outside the algo field: setting any of them cannot change the decode.
    // Checked against every assigned value so the mask width is proven, not assumed.
    for (int v = 0; v <= 7; ++v) {
        const int base = GetAlgo(v << 9);
        for (const int stray : {1 << 12, 1 << 13, 1 << 14, 1 << 15,
                                (1 << 12) | (1 << 13), (1 << 12) | (1 << 13) | (1 << 14) | (1 << 15)}) {
            BOOST_CHECK_EQUAL(GetAlgo((v << 9) | stray), base);
        }
    }

    // The 6 assigned algos still round-trip, and none decodes to a reserved id.
    for (const int algo : {ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT}) {
        BOOST_CHECK_EQUAL(GetAlgo(GetVersionForAlgo(algo)), algo);
        BOOST_CHECK(GetAlgo(GetVersionForAlgo(algo)) != ALGO_VERUSHASH);
        BOOST_CHECK(GetAlgo(GetVersionForAlgo(algo)) != ALGO_EQUIHASH);
    }
}

// arg: which values of the algo field are assigned. Six are; bits outside the field make no difference.
BOOST_AUTO_TEST_CASE(algo_value_assigned)
{
    for (int value{0}; value < 8; ++value) {
        const bool assigned{value <= 5};
        BOOST_CHECK_EQUAL(IsAlgoValueAssigned(value << 9), assigned);
        for (const int other : {0x20000004, 1 << 8, 1 << 12, 1 << 13, (1 << 14) | (1 << 15), 0x1FFF0000, std::numeric_limits<int>::min()}) {
            BOOST_CHECK_EQUAL(IsAlgoValueAssigned((value << 9) | other), assigned);
        }
    }
}

// arg: on mainnet the rule comes with the first subsidy step-down; testnet has it from the start; on signet
// and regtest it is parked.
BOOST_AUTO_TEST_CASE(strict_algo_field_height)
{
    BOOST_CHECK_EQUAL(CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus().nStrictAlgoFieldHeight, 7650000);
    BOOST_CHECK_EQUAL(CreateChainParams(*m_node.args, ChainType::TESTNET)->GetConsensus().nStrictAlgoFieldHeight, 0);
    for (const ChainType chain : {ChainType::SIGNET, ChainType::REGTEST}) {
        BOOST_CHECK_EQUAL(CreateChainParams(*m_node.args, chain)->GetConsensus().nStrictAlgoFieldHeight, 0x7FFFFFFF);
    }
}

// arg: testnet runs today's rules from block 1: no two-algorithm window, so all six algorithms are allowed
// at block 1; the BIP146 height is 0, as on regtest; and every block's target comes from DigiShield, so
// StabilX is never used on testnet.
BOOST_AUTO_TEST_CASE(testnet_rules_from_block_one)
{
    const Consensus::Params p{CreateChainParams(*m_node.args, ChainType::TESTNET)->GetConsensus()};
    BOOST_CHECK_EQUAL(p.nBIP146Height, 0);
    for (const int algo : {ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT}) {
        BOOST_CHECK_MESSAGE(IsAlgoAllowedAtHeight(algo, 1, p), GetAlgoName(algo));
    }

    // Blocks 0-149, all scrypt, 30 s apart (faster than the 45 s spacing, so the target moves). For each
    // tip, the next block's target must be DigiShield's.
    std::vector<CBlockIndex> idx(150);
    const unsigned int limit_bits{UintToArith256(p.powLimit).GetCompact()};
    for (size_t i = 0; i < idx.size(); ++i) {
        idx[i].pprev = i ? &idx[i - 1] : nullptr;
        idx[i].nHeight = static_cast<int>(i);
        idx[i].nTime = 1700000000 + 30 * static_cast<uint32_t>(i);
        idx[i].nBits = limit_bits;
        idx[i].nVersion = GetVersionForAlgo(ALGO_SCRYPT);
        if (idx[i].pprev) {
            for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a) idx[i].lastAlgoBlocks[a] = idx[i].pprev->lastAlgoBlocks[a];
        }
        idx[i].lastAlgoBlocks[ALGO_SCRYPT] = &idx[i];
    }
    int not_digishield{0}, stabilx_differs{0};
    for (const CBlockIndex& tip : idx) {
        CBlockHeader next;
        next.nVersion = GetVersionForAlgo(ALGO_SCRYPT);
        next.nTime = tip.nTime + 30; // on time, so testnet's minimum-difficulty rule does not apply
        const unsigned int digishield{DigiShield(&tip, &next, p, ALGO_SCRYPT)};
        if (GetNextWorkRequired(&tip, &next, p, ALGO_SCRYPT) != digishield) ++not_digishield;
        if (StabilX(&tip, &next, p, ALGO_SCRYPT) != digishield) ++stabilx_differs;
    }
    BOOST_CHECK_EQUAL(not_digishield, 0);
    BOOST_CHECK_GT(stabilx_differs, 0); // control: StabilX gives other targets here, so the check above can fail
}

// arg: testnet has no chain yet, so it carries no sync-progress figures, as Core's regtest.
BOOST_AUTO_TEST_CASE(testnet_chain_tx_data_empty)
{
    const ChainTxData data{CreateChainParams(*m_node.args, ChainType::TESTNET)->TxData()};
    BOOST_CHECK_EQUAL(data.nTime, 0);
    BOOST_CHECK_EQUAL(data.nTxCount, 0);
    BOOST_CHECK_EQUAL(data.dTxRate, 0);
}

// arg: RUNTIME exercise of the DigiShield nAlgos retarget MATH across the swap (the deferred
// "h=1000 testnet crossing" gap). num_algos3 above only pins the COUNT-selection logic + the
// chainwork exponent; it never calls DigiShield, so it cannot prove the retarget OUTPUT actually
// changes when the gate flips 6 -> 4. regtest can't show this either (fEasyPow / fPowAllowMinDiff
// make GetNextWorkRequired early-return powLimit, bypassing DigiShield entirely). Here we drive the
// REAL DigiShield on a synthetic chain with retargeting forced on (fPowAllowMinDifficultyBlocks =
// false), flipping ONLY nVerusSwapHeight between two calls. That height is read once in DigiShield,
// at the fPostSwap gate, which selects BOTH the algo count and the clamp pair -- so the two targets
// differ by nAlgos = 6 vs 4 alone only while the clamps stay off the result. The spacings used below
// keep them off: the damped timespan lands inside both eras' bounds. verus_swap_digishield_clamp_era
// is the case that drives the clamp half of the same gate.
BOOST_AUTO_TEST_CASE(verus_swap_digishield_retarget_math)
{
    // Mainnet retarget constants (the consensus-load-bearing net the swap math runs on), retargeting
    // forced ON. powLimit set to 2^256-1 so the final powLimit ceiling never caps the target and the
    // algebra below is exact. (Distinct from the nMaxAdjustUp/Down timespan clamps used below.)
    Consensus::Params p = Params().GetConsensus(); // mutable regtest copy
    p.fPowAllowMinDifficultyBlocks = false;
    p.fEasyPow                     = false;
    p.nPowTargetSpacingV2          = 45;
    p.nAveragingInterval           = 10;
    p.nMaxAdjustUpV2               = 12;
    p.nMaxAdjustDown               = 22;
    p.nMaxAdjustUpV3               = 20; // post-swap clamps; non-binding on-target, set for determinism
    p.nMaxAdjustDownV2             = 35;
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
    Consensus::Params p4 = p; p4.nVerusSwapHeight = N + 1; // N+1 >= H -> 4 algos (post-swap)

    const unsigned int t6 = DigiShield(tip, nullptr, p6, ALGO_SCRYPT);
    const unsigned int t4 = DigiShield(tip, nullptr, p4, ALGO_SCRYPT);

    // (1) The gate MATERIALLY changes the retarget output -- the whole point (regtest can't show this).
    BOOST_CHECK(t6 != t4);

    // (2) Direction: post-swap drops the active count 6 -> 4, so the per-algo adjustment loop runs 2
    //     FEWER downward steps (nAlgos-1: 3 vs 5). Each down-step multiplies by 100/(100+adj) < 1, so
    //     FEWER steps => LARGER (easier) target. Hence the 4-algo target > the 6-algo target.
    arith_uint256 a6, a4; a6.SetCompact(t6); a4.SetCompact(t4);
    BOOST_CHECK(a6 < a4);

    // (3) Exact algebra. On target the global term is the identity, leaving only the per-algo loop.
    auto expect_on_target = [&](int nAlgos) {
        arith_uint256 e; e.SetCompact(nBitsStart);
        for (int i = 0; i < nAlgos - 1; ++i) { e *= 100; e /= (100 + p.nLocalDifficultyAdjustment); }
        return e.GetCompact();
    };
    BOOST_CHECK_EQUAL(t6, expect_on_target(NUM_ALGOS2)); // 6 algos: 5 down-steps
    BOOST_CHECK_EQUAL(t4, expect_on_target(NUM_ALGOS3)); // 4 algos: 3 down-steps

    // (4) The PRODUCTION entrypoint reaches the gated code: GetNextWorkRequired dispatches to
    //     DigiShield (tip->nHeight >= nBIP146Height) and returns the same gated targets.
    BOOST_CHECK_EQUAL(GetNextWorkRequired(tip, nullptr, p6, ALGO_SCRYPT), t6);
    BOOST_CHECK_EQUAL(GetNextWorkRequired(tip, nullptr, p4, ALGO_SCRYPT), t4);

    // (5) The GLOBAL term is gate-sensitive too (the 270s -> 180s averaging-timespan change, not just
    //     the per-algo count). Off-target (faster blocks) the averaging window depth (nAlgos*interval =
    //     60 vs 40) AND the target timespan both shift, so the two regimes diverge here as well, and
    //     differ from the on-target results above.
    std::vector<CBlockIndex> fast = build_chain(30); // 30s < 45s target -> below-target timespan
    CBlockIndex* ftip = &fast.back();
    ftip->nBits = nBitsStart;
    const unsigned int f6 = DigiShield(ftip, nullptr, p6, ALGO_SCRYPT);
    const unsigned int f4 = DigiShield(ftip, nullptr, p4, ALGO_SCRYPT);
    BOOST_CHECK(f6 != f4); // gate still splits the result with the global term engaged
    BOOST_CHECK(f6 != t6); // faster spacing changed the 6-algo target vs on-target
    BOOST_CHECK(f4 != t4); // ... and the 4-algo target
}

BOOST_AUTO_TEST_CASE(verus_swap_digishield_clamp_era)
{
    // The retarget clamps step at the swap height: pre-swap nMaxAdjustUpV2/nMaxAdjustDown (12/22),
    // post-swap nMaxAdjustUpV3/nMaxAdjustDownV2 (20/35 -- wider so difficulty can track rental /
    // coin-hop hashrate swings). Saturate BOTH clamp directions on either side of H and check the
    // exact algebra; pre-swap heights must keep the old clamps for replay.
    Consensus::Params p = Params().GetConsensus(); // mutable regtest copy
    p.fPowAllowMinDifficultyBlocks = false;
    p.fEasyPow                     = false;
    p.nPowTargetSpacingV2          = 45;
    p.nAveragingInterval           = 10;
    p.nMaxAdjustUpV2               = 12;
    p.nMaxAdjustDown               = 22;
    p.nMaxAdjustUpV3               = 20;
    p.nMaxAdjustDownV2             = 35;
    p.nLocalDifficultyAdjustment   = 12;
    p.powLimit                     = ArithToUint256(~arith_uint256(0));
    p.nBIP146Height                = 1;

    const int N = 100000;
    const int64_t kBase = 1700000000;
    auto build_chain = [&](int64_t spacing) {
        std::vector<CBlockIndex> chain(90);
        for (size_t i = 0; i < chain.size(); ++i) {
            chain[i].nHeight  = N - static_cast<int>(chain.size() - 1 - i);
            chain[i].pprev    = (i == 0) ? nullptr : &chain[i - 1];
            chain[i].nVersion = GetVersionForAlgo(ALGO_SCRYPT);
            chain[i].nTime    = static_cast<uint32_t>(kBase + spacing * static_cast<int64_t>(i));
            if (chain[i].pprev) {
                for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a)
                    chain[i].lastAlgoBlocks[a] = chain[i].pprev->lastAlgoBlocks[a];
            }
            chain[i].lastAlgoBlocks[chain[i].GetAlgo()] = &chain[i];
        }
        return chain;
    };
    const arith_uint256 bnStart = arith_uint256(1) << 240;
    const unsigned int nBitsStart = bnStart.GetCompact();

    // Replicates DigiShield's arithmetic exactly (uniform spacing -> the median offsets cancel and
    // the measured timespan is spacing * window depth). Returns {expected nBits, clamp engaged?}.
    auto expected = [&](int nAlgos, int64_t spacing, int64_t up, int64_t down) {
        const int64_t avg = p.nAveragingInterval * p.nPowTargetSpacingV2 * nAlgos;
        int64_t actual = spacing * p.nAveragingInterval * nAlgos;
        actual = avg + (actual - avg) / 4; // damping, exactly as DigiShield applies it
        const int64_t lo = avg * (100 - up) / 100, hi = avg * (100 + down) / 100;
        const bool bound = actual < lo || actual > hi;
        if (actual < lo) actual = lo;
        if (actual > hi) actual = hi;
        arith_uint256 e; e.SetCompact(nBitsStart);
        e *= actual; e /= avg;
        for (int i = 0; i < nAlgos - 1; ++i) { e *= 100; e /= (100 + p.nLocalDifficultyAdjustment); }
        return std::make_pair(e.GetCompact(), bound);
    };

    Consensus::Params p6 = p; p6.nVerusSwapHeight = N + 2; // candidate N+1 <  H -> pre-swap clamps
    Consensus::Params p4 = p; p4.nVerusSwapHeight = N + 1; // candidate N+1 >= H -> post-swap clamps

    for (const int64_t spacing : {int64_t{450}, int64_t{1}}) { // 10x slow -> down-clamp; 45x fast -> up-clamp
        std::vector<CBlockIndex> chain = build_chain(spacing);
        CBlockIndex* tip = &chain.back();
        tip->nBits = nBitsStart;
        const auto [e6, bound6] = expected(NUM_ALGOS2, spacing, p.nMaxAdjustUpV2, p.nMaxAdjustDown);
        const auto [e4, bound4] = expected(NUM_ALGOS3, spacing, p.nMaxAdjustUpV3, p.nMaxAdjustDownV2);
        BOOST_CHECK(bound6); // non-vacuous: the clamp actually engaged in both eras
        BOOST_CHECK(bound4);
        BOOST_CHECK_EQUAL(DigiShield(tip, nullptr, p6, ALGO_SCRYPT), e6);
        BOOST_CHECK_EQUAL(DigiShield(tip, nullptr, p4, ALGO_SCRYPT), e4);
        // production entrypoint reaches the era-gated clamps
        BOOST_CHECK_EQUAL(GetNextWorkRequired(tip, nullptr, p4, ALGO_SCRYPT), e4);
        // mutation guard: had the post-swap era kept the OLD clamps, the output would differ
        const auto [e4_old, bound4_old] = expected(NUM_ALGOS3, spacing, p.nMaxAdjustUpV2, p.nMaxAdjustDown);
        BOOST_CHECK(bound4_old);
        BOOST_CHECK(e4 != e4_old);
    }
}

BOOST_AUTO_TEST_CASE(last_algo_lookup_fast_matches_linear)
{
    // GetLastBlockIndexForAlgoFast (cached lastAlgoBlocks hops; used by the StabilX and DigiShield retargets
    // and the difficulty RPCs) must return EXACTLY the block the linear pprev walk returns -- for every
    // suffix of the chain and every algo, including algos with no block on the chain (verushash/
    // equihash pre-swap) and blocks skipped by the min-difficulty testnet clause. Any divergence
    // silently changes retarget outputs, so the equivalence is consensus-load-bearing.
    Consensus::Params p = Params().GetConsensus(); // mutable regtest copy
    p.fPowAllowMinDifficultyBlocks = false;
    p.nTargetSpacing = 45;

    // Mixed-algo chain with lastAlgoBlocks maintained exactly as blockstorage maintains it
    // (copy pprev's array, then self-point the block's own algo).
    const int algos[] = {ALGO_SCRYPT, ALGO_SHA256D, ALGO_SCRYPT, ALGO_GROESTL, ALGO_LYRA2RE2,
                         ALGO_SCRYPT, ALGO_SHA256D, ALGO_GROESTL, ALGO_SCRYPT, ALGO_ARGON2D,
                         ALGO_YESCRYPT, ALGO_SCRYPT, ALGO_SHA256D, ALGO_SCRYPT, ALGO_GROESTL};
    const size_t n = sizeof(algos) / sizeof(algos[0]);
    std::vector<CBlockIndex> chain(n);
    for (size_t i = 0; i < n; ++i) {
        chain[i].nHeight  = static_cast<int>(i);
        chain[i].pprev    = (i == 0) ? nullptr : &chain[i - 1];
        chain[i].nVersion = GetVersionForAlgo(algos[i]);
        chain[i].nTime    = 1700000000u + 45u * static_cast<uint32_t>(i);
        if (chain[i].pprev) {
            for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a)
                chain[i].lastAlgoBlocks[a] = chain[i].pprev->lastAlgoBlocks[a];
        }
        chain[i].lastAlgoBlocks[chain[i].GetAlgo()] = &chain[i];
    }

    // (1) Equivalence over every suffix x every algo (verushash/equihash never mined -> both nullptr).
    for (size_t i = 0; i < n; ++i)
        for (int algo = 0; algo < NUM_ALGOS_IMPL; ++algo)
            BOOST_CHECK_EQUAL(GetLastBlockIndexForAlgo(&chain[i], p, algo),
                              GetLastBlockIndexForAlgoFast(&chain[i], p, algo));

    // (2) Same sweep with the min-difficulty testnet skip clause ARMED: stamp a SCRYPT block as a
    // "special min-difficulty" block (nTime > pprev->nTime + 2*spacing); both walks must skip it
    // identically and land on the previous SCRYPT block.
    p.fPowAllowMinDifficultyBlocks = true;
    chain[11].nTime = chain[10].nTime + static_cast<uint32_t>(p.nTargetSpacing) * 2 + 1; // chain[11] is SCRYPT
    for (size_t i = 0; i < n; ++i)
        for (int algo = 0; algo < NUM_ALGOS_IMPL; ++algo)
            BOOST_CHECK_EQUAL(GetLastBlockIndexForAlgo(&chain[i], p, algo),
                              GetLastBlockIndexForAlgoFast(&chain[i], p, algo));
    BOOST_CHECK_EQUAL(GetLastBlockIndexForAlgoFast(&chain[11], p, ALGO_SCRYPT), &chain[8]); // skipped 11 -> landed on 8
}

BOOST_AUTO_TEST_CASE(last_algo_lookup_genesis_reload_slot)
{
    // Reader-semantics check + demonstration for the genesis lastAlgoBlocks reload asymmetry. NB this does
    // NOT drive the production writer (node/blockstorage.cpp AddToBlockIndex/LoadBlockIndex); it reimplements
    // their index-maintenance loop locally (the `build` lambda below) and exercises only the READERS
    // GetLastBlockIndexForAlgo / GetLastBlockIndexForAlgoFast over both forms -- so a revert of the writer
    // fix would NOT fail it. It documents the asymmetry, it is not a regression guard on the shipped path.
    //
    // The asymmetry: the disk-reload path builds genesis via the default CBlockIndex ctor (all slots null),
    // so the maintenance loop must set genesis's OWN-algo slot even though genesis has no pprev; otherwise a
    // genesis-only algo (its algo never recurs) resolves to genesis on a freshly-synced node but to nullptr
    // after a restart, so GetLastBlockIndexForAlgoFast would diverge fresh-vs-restart. The shipped fix
    // (own-slot write outside the `if (pprev)` guard, both sites) closes it.
    //
    // Consensus-INERT on every real net -- no stronger guard warranted. The CONSENSUS readers of the
    // Fast lookup are StabilX and DigiShield, which on mainnet first run at height >= nMultiAlgoFork
    // (1,930,000) -- far past genesis, min-diff off -- and on regtest are short-circuited by fEasyPow;
    // only on the fresh testnet/signet (nMultiAlgoFork 0, fEasyPow off) are they live from low heights. A
    // display-only RPC (GetDifficulty, via getdifficulty / getblockchaininfo / getmininginfo) also reads the
    // Fast lookup on any net. So the genesis-seeded SCRYPT slot CAN be read on the fresh dev nets (not only
    // under a synthetic chain); the shipped writer fix keeps that read consistent fresh-vs-restart, and the
    // effect stays consensus-inert (SCRYPT recurs within a few blocks).
    // Genesis is SCRYPT (nVersion=1, the no-algo-bits default); the chain below never recurs SCRYPT, so the
    // linear walk returns genesis for SCRYPT from every height.
    Consensus::Params p = Params().GetConsensus();
    p.fPowAllowMinDifficultyBlocks = false;

    const int algos[] = {ALGO_SCRYPT /*genesis*/, ALGO_SHA256D, ALGO_GROESTL, ALGO_SHA256D,
                         ALGO_GROESTL, ALGO_SHA256D, ALGO_GROESTL, ALGO_SHA256D};
    const size_t n = sizeof(algos) / sizeof(algos[0]);

    // Reimplements node/blockstorage.cpp's index maintenance locally (this does NOT call into it),
    // parameterized on whether the own-algo slot is set for the pprev==null (genesis) block.
    // fixGenesis=true mirrors the shipped code; fixGenesis=false is the pre-fix form (own-slot assignment
    // trapped inside the `if (pprev)`).
    auto build = [&](std::vector<CBlockIndex>& chain, bool fixGenesis) {
        for (size_t i = 0; i < n; ++i) {
            chain[i].nHeight  = static_cast<int>(i);
            chain[i].pprev    = (i == 0) ? nullptr : &chain[i - 1];
            chain[i].nVersion = GetVersionForAlgo(algos[i]);
            chain[i].nTime    = 1700000000u + 45u * static_cast<uint32_t>(i);
            for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a) chain[i].lastAlgoBlocks[a] = nullptr; // default ctor
            if (chain[i].pprev) {
                for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a)
                    chain[i].lastAlgoBlocks[a] = chain[i].pprev->lastAlgoBlocks[a];
                chain[i].lastAlgoBlocks[chain[i].GetAlgo()] = &chain[i];
            } else if (fixGenesis) {
                chain[i].lastAlgoBlocks[chain[i].GetAlgo()] = &chain[i];
            }
        }
    };

    // Linear walk (GetLastBlockIndexForAlgo) returns genesis for SCRYPT from the tip regardless of cache state.
    std::vector<CBlockIndex> ref(n);
    build(ref, /*fixGenesis=*/true);
    BOOST_CHECK_EQUAL(GetLastBlockIndexForAlgo(&ref.back(), p, ALGO_SCRYPT), &ref[0]);

    // Shipped maintenance: Fast == linear (both find genesis) from every height.
    std::vector<CBlockIndex> fixed(n);
    build(fixed, /*fixGenesis=*/true);
    for (size_t i = 0; i < n; ++i)
        BOOST_CHECK_EQUAL(GetLastBlockIndexForAlgoFast(&fixed[i], p, ALGO_SCRYPT),
                          GetLastBlockIndexForAlgo(&fixed[i], p, ALGO_SCRYPT));
    BOOST_CHECK_EQUAL(GetLastBlockIndexForAlgoFast(&fixed.back(), p, ALGO_SCRYPT), &fixed[0]);

    // Pre-fix maintenance: the cache would return nullptr for SCRYPT at the tip (genesis slot lost),
    // diverging from the linear walk -- this is the split the fix closes.
    std::vector<CBlockIndex> buggy(n);
    build(buggy, /*fixGenesis=*/false);
    BOOST_CHECK(GetLastBlockIndexForAlgoFast(&buggy.back(), p, ALGO_SCRYPT) == nullptr);
    BOOST_CHECK(GetLastBlockIndexForAlgoFast(&buggy.back(), p, ALGO_SCRYPT)
                != GetLastBlockIndexForAlgo(&buggy.back(), p, ALGO_SCRYPT));
}

// arg: fPowNoRetargeting must stay difficulty-NEUTRAL here. Bitcoin and DigiByte read it in
// CalculateNextWorkRequired; Argentum has no such function and retargets through the four regimes in
// pow.cpp, none of which consults it, so its only reader is MineBlocksOnDemand(). That is why testnet
// was able to carry the flag while still retargeting normally, and why clearing it there changes no
// difficulty at all -- the flag's whole effect is the sequential-algo bypass and two mining guards.
// Pinned, because nothing asserted it: if a regime is ever written to honour the flag, or the deleted
// function comes back, this fails and says the parameter has regained a meaning the chainparams
// comments deny it.
// arg: mainnet params, because mainnet is the only network that uses all four regimes. Testnet, signet
// and regtest (unless overridden) set nBIP146Height to 0, so every run on them reaches DigiShield alone.
BOOST_AUTO_TEST_CASE(pow_no_retargeting_is_difficulty_neutral)
{
    const auto mn = CreateChainParams(*m_node.args, ChainType::MAIN);
    Consensus::Params on{mn->GetConsensus()};
    Consensus::Params off{mn->GetConsensus()};
    on.fPowNoRetargeting = true;
    off.fPowNoRetargeting = false;
    // the min-difficulty short circuit returns powLimit before the dispatch is reached. Mainnet has it
    // off already; it is switched off on BOTH copies so that what gets compared stays the regimes, not
    // the escape hatch, even if the mainnet value changes
    on.fPowAllowMinDifficultyBlocks = off.fPowAllowMinDifficultyBlocks = false;

    using Regime = unsigned int (*)(const CBlockIndex*, const CBlockHeader*, const Consensus::Params&, int);
    const Regime regimes[4]{GetNextWorkRequired_Legacy, DarkGravityWave3, StabilX, DigiShield};
    const char* const names[4]{"Legacy", "DarkGravityWave3", "StabilX", "DigiShield"};
    // first height of each regime, and the end of the last one, as the dispatch in pow.cpp reads them
    const int first[5]{0, off.nBlockDiffAdjustV2, off.nMultiAlgoFork, off.nBIP146Height, std::numeric_limits<int>::max()};

    const int algos[6]{ALGO_SCRYPT, ALGO_SHA256D, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT};
    // a target harder than powLimit. At powLimit, Legacy and DarkGravityWave3 want an easier target,
    // are clamped back to powLimit, and so return the last block's target -- the value a regime that
    // honoured the flag would return, which would hide it
    const unsigned start_bits{arith_uint256{UintToArith256(on.powLimit) >> 8}.GetCompact()};
    int compared{0};
    int differing[4]{}, reached[4]{}, sole[4]{}, moved[4]{};
    std::set<unsigned> seen;

    // one synthetic run per regime. Each base is 200 above a multiple of 250, so the one Legacy retarget
    // in the compared window (a tip whose height + 1 is a multiple of 250) is the last tip, which has
    // the 250 earlier blocks Legacy reads; at a lower tip Legacy would abort on its assert
    const int bases[4]{950, 1700200, 2400200, 7000200};
    for (int r = 0; r < 4; r++) {
        const int base{bases[r]};
        const size_t n{300};
        // the compared tips (base + 100 to base + 299) must all lie in regime r
        BOOST_REQUIRE_MESSAGE(base + 100 >= first[r] && base + static_cast<int>(n) - 1 < first[r + 1], names[r]);
        std::vector<CBlockIndex> chain(n);
        for (size_t i = 0; i < n; i++) {
            chain[i].nHeight = base + static_cast<int>(i);
            chain[i].pprev = (i == 0) ? nullptr : &chain[i - 1];
            chain[i].nVersion = GetVersionForAlgo(algos[i % 6]);
            chain[i].nTime = 1700000000u + 45u * static_cast<uint32_t>(i);
            chain[i].nBits = start_bits;
            // lastAlgoBlocks maintained as blockstorage maintains it: copy pprev's array, then
            // self-point this block's own algo
            if (chain[i].pprev) {
                for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a) {
                    chain[i].lastAlgoBlocks[a] = chain[i].pprev->lastAlgoBlocks[a];
                }
            }
            chain[i].lastAlgoBlocks[chain[i].GetAlgo()] = &chain[i];
        }
        for (size_t i = 100; i < n; i++) {   // 100 blocks of warm-up so each regime has its window
            for (int algo = 0; algo < 6; algo++) {
                CBlockHeader hdr;
                hdr.nVersion = GetVersionForAlgo(algo);
                hdr.nTime = chain[i].nTime + 45;
                const unsigned a{GetNextWorkRequired(&chain[i], &hdr, on, algo)};
                const unsigned b{GetNextWorkRequired(&chain[i], &hdr, off, algo)};
                compared++;
                if (a != b) differing[r]++;
                // the dispatch reached regime r: its answer is regime r's, and at "sole" tips no other
                // regime gives that answer
                bool alone{true};
                for (int q = 0; q < 4; q++) {
                    const unsigned direct{regimes[q](&chain[i], &hdr, off, algo)};
                    if (q == r && direct == b) reached[r]++;
                    if (q != r && direct == b) alone = false;
                }
                if (alone) sole[r]++;
                // the regime computed a new target instead of keeping the last block's
                if (b != chain[i].nBits) moved[r]++;
                seen.insert(b);
            }
        }
    }

    for (int r = 0; r < 4; r++) {
        BOOST_TEST_MESSAGE(names[r] << ": reached " << reached[r] << ", sole " << sole[r] << ", moved " << moved[r]
                           << ", differing " << differing[r]);
        BOOST_CHECK_MESSAGE(differing[r] == 0, names[r] << " gives a different target when fPowNoRetargeting is set");
        BOOST_CHECK_MESSAGE(reached[r] == 1200, names[r] << " reached at " << reached[r] << " of 1200 calls");
        BOOST_CHECK_MESSAGE(sole[r] > 0, names[r] << " never told apart from the other regimes");
        // the equality above would be VACUOUS if a regime only ever kept the last block's target, which
        // is what one that honoured the flag would return: prove each regime moved it
        BOOST_CHECK_MESSAGE(moved[r] > 0, names[r] << " never moved the target");
    }
    BOOST_CHECK(seen.size() > 1);
    BOOST_CHECK_EQUAL(compared, 4800);   // 4 regimes * 200 heights * 6 algos; pins a loop that stops early
}

// A chain of c.size() blocks that ends at height `top`, for the retarget cases below: one spacing,
// one target, and the given algos in turn. Filled in place, because pprev points into c.
static void FillRetargetChain(std::vector<CBlockIndex>& c, int top, int64_t spacing, unsigned bits, const std::vector<int>& algos)
{
    const size_t n = c.size();
    for (size_t i = 0; i < n; i++) {
        c[i].nHeight = top - static_cast<int>(n - 1 - i);
        c[i].pprev = (i == 0) ? nullptr : &c[i - 1];
        c[i].nVersion = GetVersionForAlgo(algos[i % algos.size()]);
        c[i].nTime = static_cast<uint32_t>(1700000000LL + spacing * static_cast<int64_t>(i));
        c[i].nBits = bits;
        if (c[i].pprev) {
            for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a) {
                c[i].lastAlgoBlocks[a] = c[i].pprev->lastAlgoBlocks[a];
            }
        }
        c[i].lastAlgoBlocks[c[i].GetAlgo()] = &c[i];
    }
}

// the target that the block after `tip` must have
static unsigned NextBits(const Consensus::Params& p, const CBlockIndex& tip, int algo)
{
    CBlockHeader hdr;
    hdr.nVersion = GetVersionForAlgo(algo);
    hdr.nTime = tip.nTime + 1;
    return GetNextWorkRequired(&tip, &hdr, p, algo);
}

// arg: the retarget limits of the three rules before DigiShield. Each rule limits the timespan
// factor of one retarget. A case gives the rule a chain whose blocks came far too fast or far too
// slow, and expects the target that the limit gives; one more case shows how many blocks the first
// retarget looks back. The expected targets are written out, not computed here: they follow from
// the start target 0x1d00ffff and the limits in the v14 rules, so a limit or a tier edge that
// changes fails this case.
BOOST_AUTO_TEST_CASE(retarget_clamps_legacy_dgw3_stabilx)
{
    const Consensus::Params main_params{CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus()};
    const unsigned START_BITS{0x1d00ffffu};
    const int NEVER{1 << 30};
    struct Want {
        int64_t spacing;
        unsigned bits;
    };
    auto check = [](const char* rule, int next_height, const Want& w, unsigned got) {
        BOOST_CHECK_MESSAGE(got == w.bits, rule << ", next height " << next_height << ", spacing " << w.spacing
                                                << ": got " << got << ", expected " << w.bits);
    };

    // ---- the legacy rule: 250 blocks, target 8000 s, five tiers of limits ----------------------
    // The tier is chosen by the height of the block that gets the new target. The table holds the
    // retarget heights on both sides of every tier edge. A spacing of 1 s gives 250 s for the
    // window and a spacing of 4000 s gives 1,000,000 s: outside every limit.
    {
        Consensus::Params p{main_params};
        p.nBlockDiffAdjustV2 = NEVER;       // the legacy rule at every height
        p.nMultiAlgoFork = NEVER;
        p.nBIP146Height = NEVER;
        struct Tier {
            int next_height;
            unsigned fast;
            unsigned slow;
        };
        static const Tier TIERS[]{
            {5000, 0x1c0ffff0u, 0x1d03fffcu},   // up to 5000: 1/16 and 4
            {5250, 0x1c1fffe0u, 0x1d03fffcu},   // above 5000: 1/8 and 4
            {10000, 0x1c1fffe0u, 0x1d03fffcu},
            {10250, 0x1c3fffc0u, 0x1d03fffcu},  // above 10000: 1/4 and 4
            {78750, 0x1c3fffc0u, 0x1d03fffcu},
            {79000, 0x1c7fff80u, 0x1d01fffeu},  // from 79000: 1/2 and 2
            {111250, 0x1c7fff80u, 0x1d01fffeu},
            {111500, 0x1d00c0dcu, 0x1d013ffeu}, // from 111500: 55/73 and 75/60
        };
        for (const Tier& t : TIERS) {
            for (const Want& w : {Want{1, t.fast}, Want{4000, t.slow}}) {
                std::vector<CBlockIndex> c(260);
                FillRetargetChain(c, t.next_height - 1, w.spacing, START_BITS, {ALGO_SCRYPT});
                check("legacy rule", t.next_height, w, NextBits(p, c.back(), ALGO_SCRYPT));
            }
        }
        // The first retarget, at height 250, has 249 gaps behind it, not 250. A spacing of 40 s is
        // inside the limits, so the result shows the count: 9960 s gives this target, and 10000 s
        // would give 0x1d013ffe.
        std::vector<CBlockIndex> c(250);
        FillRetargetChain(c, 249, 40, START_BITS, {ALGO_SCRYPT});
        BOOST_CHECK_EQUAL(NextBits(p, c.back(), ALGO_SCRYPT), 0x1d013eb7u);
    }

    // ---- DarkGravityWave3: 24 blocks, 23 gaps, target 768 s, limits 1/3 and 3 ------------------
    {
        Consensus::Params p{main_params};
        p.nBlockDiffAdjustV2 = 0;           // DarkGravityWave3 from the start
        p.nMultiAlgoFork = NEVER;
        p.nBIP146Height = NEVER;
        for (const Want& w : {Want{1, 0x1c555500u}, Want{1000, 0x1d02fffdu}}) {
            std::vector<CBlockIndex> c(40);
            FillRetargetChain(c, 3000, w.spacing, START_BITS, {ALGO_SCRYPT});
            check("DarkGravityWave3", 3001, w, NextBits(p, c.back(), ALGO_SCRYPT));
        }
    }

    // ---- StabilX with mainnet's values: target 900 s, limits 774 s (14 %) and 1098 s (22 %) ----
    // The rule first takes one sixth of the difference from 900 s: a spacing of 1 s gives 754 s
    // and a spacing of 180 s gives 1350 s, both outside the limits.
    {
        Consensus::Params p{main_params};
        p.nBlockDiffAdjustV2 = 0;
        p.nMultiAlgoFork = 0;               // StabilX from the start
        p.nBIP146Height = NEVER;            // and never DigiShield
        for (const Want& w : {Want{1, 0x1d00dc28u}, Want{180, 0x1d013850u}}) {
            std::vector<CBlockIndex> c(60);
            FillRetargetChain(c, 3000, w.spacing, START_BITS, {ALGO_SCRYPT, ALGO_SHA256D});
            // The tip is sha256d and the block behind it is scrypt. Asking for scrypt leaves no
            // per-algo step, so the result is the limited timespan factor alone.
            const CBlockIndex* prev_algo{GetLastBlockIndexForAlgoFast(&c.back(), p, ALGO_SCRYPT)};
            BOOST_REQUIRE(prev_algo != nullptr);
            BOOST_REQUIRE_EQUAL(prev_algo->nHeight, c.back().nHeight - 1);
            check("StabilX", 3001, w, NextBits(p, c.back(), ALGO_SCRYPT));
        }
    }
}

// arg: DigiShield's limits with mainnet's own values. verus_swap_digishield_clamp_era above sets
// its own values, and the real headers in pow_tests reach neither limit, so nothing else fails
// when a mainnet value changes. Before the algo swap: six algos, target 2700 s, limits 2376 s
// (12 %) and 3294 s (22 %). After it: four algos, target 1800 s, limits 1440 s (20 %) and 2430 s
// (35 %). The rule first takes one quarter of the difference from the target. The algos come in
// turn and the algo asked for is the one whose turn is next, so there is no per-algo step.
BOOST_AUTO_TEST_CASE(retarget_clamps_digishield_mainnet_values)
{
    const Consensus::Params main_params{CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus()};
    const unsigned START_BITS{0x1d00ffffu};
    struct Era {
        const char* name;
        int swap_height;
        std::vector<int> algos;
        unsigned fast;
        unsigned slow;
    };
    const std::vector<int> six{ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT};
    const std::vector<int> four{ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL};
    const Era ERAS[]{
        {"before the swap", 1 << 30, six, 0x1d00e146u, 0x1d013850u},
        {"after the swap", 0, four, 0x1d00ccccu, 0x1d015998u},
    };
    for (const Era& era : ERAS) {
        Consensus::Params p{main_params};
        p.nBIP146Height = 0;                // DigiShield from the start
        p.nVerusSwapHeight = era.swap_height;
        const int nalgos{static_cast<int>(era.algos.size())};
        for (const auto& [spacing, want] : {std::pair<int64_t, unsigned>{1, era.fast},
                                            std::pair<int64_t, unsigned>{180, era.slow}}) {
            std::vector<CBlockIndex> c(80);
            FillRetargetChain(c, 3000, spacing, START_BITS, era.algos);
            const int algo{era.algos[c.size() % era.algos.size()]};   // the algo whose turn is next
            const CBlockIndex* prev_algo{GetLastBlockIndexForAlgoFast(&c.back(), p, algo)};
            BOOST_REQUIRE(prev_algo != nullptr);
            BOOST_REQUIRE_EQUAL(prev_algo->nHeight, c.back().nHeight - (nalgos - 1));
            const unsigned got{NextBits(p, c.back(), algo)};
            BOOST_CHECK_MESSAGE(got == want, "DigiShield " << era.name << ", spacing " << spacing
                                                           << ": got " << got << ", expected " << want);
        }
    }
}

// arg: every rule ends by capping the new target at powLimit, the easiest target a block may have.
// DigiShield's cap is reached by a real block in pow_tests (mainnet 7,000,080). These cases reach
// the caps of the other three rules with mainnet's limit. Each rule gets the same slow chain
// twice. From a quarter of the limit the eased target stays below the limit, so the rule did
// compute it. From closer to the limit the eased target would pass it and is capped.
BOOST_AUTO_TEST_CASE(retarget_caps_at_pow_limit)
{
    const Consensus::Params main_params{CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus()};
    const unsigned LIMIT_BITS{0x1e0fffffu};
    const unsigned HALF_LIMIT_BITS{0x1e07ffffu};
    const unsigned QUARTER_LIMIT_BITS{0x1e03ffffu};
    const int NEVER{1 << 30};
    BOOST_REQUIRE_EQUAL(UintToArith256(main_params.powLimit).GetCompact(), LIMIT_BITS);

    {   // the legacy rule eases four-fold (the upper limit of the tier at 10250)
        Consensus::Params p{main_params};
        p.nBlockDiffAdjustV2 = NEVER;
        p.nMultiAlgoFork = NEVER;
        p.nBIP146Height = NEVER;
        std::vector<CBlockIndex> c(260);
        FillRetargetChain(c, 10249, 4000, QUARTER_LIMIT_BITS, {ALGO_SCRYPT});
        BOOST_CHECK_EQUAL(NextBits(p, c.back(), ALGO_SCRYPT), 0x1e0ffffcu);
        FillRetargetChain(c, 10249, 4000, HALF_LIMIT_BITS, {ALGO_SCRYPT});
        BOOST_CHECK_EQUAL(NextBits(p, c.back(), ALGO_SCRYPT), LIMIT_BITS);
    }
    {   // DarkGravityWave3 eases three-fold
        Consensus::Params p{main_params};
        p.nBlockDiffAdjustV2 = 0;
        p.nMultiAlgoFork = NEVER;
        p.nBIP146Height = NEVER;
        std::vector<CBlockIndex> c(40);
        FillRetargetChain(c, 3000, 1000, QUARTER_LIMIT_BITS, {ALGO_SCRYPT});
        BOOST_CHECK_EQUAL(NextBits(p, c.back(), ALGO_SCRYPT), 0x1e0bfffdu);
        FillRetargetChain(c, 3000, 1000, HALF_LIMIT_BITS, {ALGO_SCRYPT});
        BOOST_CHECK_EQUAL(NextBits(p, c.back(), ALGO_SCRYPT), LIMIT_BITS);
    }
    {   // StabilX eases by 22 %; the second start is nine tenths of the limit
        Consensus::Params p{main_params};
        p.nBlockDiffAdjustV2 = 0;
        p.nMultiAlgoFork = 0;
        p.nBIP146Height = NEVER;
        std::vector<CBlockIndex> c(60);
        FillRetargetChain(c, 3000, 180, QUARTER_LIMIT_BITS, {ALGO_SCRYPT, ALGO_SHA256D});
        BOOST_CHECK_EQUAL(NextBits(p, c.back(), ALGO_SCRYPT), 0x1e04e146u);
        FillRetargetChain(c, 3000, 180, 0x1e0e6666u, {ALGO_SCRYPT, ALGO_SHA256D});
        BOOST_CHECK_EQUAL(NextBits(p, c.back(), ALGO_SCRYPT), LIMIT_BITS);
    }
}

BOOST_AUTO_TEST_SUITE_END()
