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
// Not covered here (by design):
//  * auxpow accept/reject + the "merge-mining only on SHA256D/SCRYPT" gating -->
//    auxpow_tests.cpp.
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

BOOST_AUTO_TEST_SUITE_END()
