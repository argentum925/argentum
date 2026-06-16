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
// Not covered here (by design):
//  * auxpow accept/reject + the "merge-mining only on SHA256D/SCRYPT" gating -->
//    auxpow_tests.cpp.
//  * the sequential-algo rejection rule (validation.cpp ContextualCheckBlock) -->
//    bypassed on regtest via MineBlocksOnDemand(), so it cannot be exercised from a
//    regtest-based test; it is only active on main/testnet.
#include <chainparams.h>
#include <consensus/merkle.h>
#include <node/miner.h>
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

BOOST_AUTO_TEST_SUITE_END()
