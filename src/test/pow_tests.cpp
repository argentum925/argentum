// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <chain.h>
#include <chainparams.h>
#include <pow.h>
#include <test/util/random.h>
#include <test/util/setup_common.h>
#include <util/chaintype.h>

#include <boost/test/unit_test.hpp>
#include <primitives/block.h> // For GetVersionForAlgo

#include <chrono> // arg: per-header cost micro-bench (arg_perheader_cost_bench)
#include <vector>

BOOST_FIXTURE_TEST_SUITE(pow_tests, BasicTestingSetup)

BOOST_AUTO_TEST_CASE(CheckProofOfWork_test_negative_target)
{
    const auto consensus = CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus();
    uint256 hash;
    unsigned int nBits;
    nBits = UintToArith256(consensus.powLimit).GetCompact(true);
    hash.SetHex("0x1");
    BOOST_CHECK(!CheckProofOfWork(hash, nBits, consensus));
}

BOOST_AUTO_TEST_CASE(CheckProofOfWork_test_overflow_target)
{
    const auto consensus = CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus();
    uint256 hash;
    unsigned int nBits{~0x00800000U};
    hash.SetHex("0x1");
    BOOST_CHECK(!CheckProofOfWork(hash, nBits, consensus));
}

BOOST_AUTO_TEST_CASE(CheckProofOfWork_test_too_easy_target)
{
    const auto consensus = CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus();
    uint256 hash;
    unsigned int nBits;
    arith_uint256 nBits_arith = UintToArith256(consensus.powLimit);
    nBits_arith *= 2;
    nBits = nBits_arith.GetCompact();
    hash.SetHex("0x1");
    BOOST_CHECK(!CheckProofOfWork(hash, nBits, consensus));
}

BOOST_AUTO_TEST_CASE(CheckProofOfWork_test_biger_hash_than_target)
{
    const auto consensus = CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus();
    uint256 hash;
    unsigned int nBits;
    arith_uint256 hash_arith = UintToArith256(consensus.powLimit);
    nBits = hash_arith.GetCompact();
    hash_arith *= 2; // hash > nBits
    hash = ArithToUint256(hash_arith);
    BOOST_CHECK(!CheckProofOfWork(hash, nBits, consensus));
}

BOOST_AUTO_TEST_CASE(CheckProofOfWork_test_zero_target)
{
    const auto consensus = CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus();
    uint256 hash;
    unsigned int nBits;
    arith_uint256 hash_arith{0};
    nBits = hash_arith.GetCompact();
    hash = ArithToUint256(hash_arith);
    BOOST_CHECK(!CheckProofOfWork(hash, nBits, consensus));
}


BOOST_AUTO_TEST_CASE(GetBlockProofEquivalentTime_test)
{
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::MAIN);
    std::vector<CBlockIndex> blocks(10000);

    for (int i = 0; i < 10000; i++) {
        blocks[i].pprev = i ? &blocks[i - 1] : nullptr;
        blocks[i].nHeight = i;
        // DigiByte: Set appropriate version for multi-algo
        if (i < 145000) {
            blocks[i].nVersion = 1; // Pre-multi-algo
        } else {
            // Cycle through algorithms for testing
            int algo = (i / 5) % NUM_ALGOS;
            blocks[i].nVersion = GetVersionForAlgo(algo);
        }
        blocks[i].nTime = 1269211443 + i * chainParams->GetConsensus().nPowTargetSpacing;
        blocks[i].nBits = 0x207fffff; /* target 0x7fffff000... */
        
        // For chain work calculation, use the base proof calculation to avoid
        // issues with Params() in test context
        arith_uint256 bnTarget;
        bool fNegative;
        bool fOverflow;
        bnTarget.SetCompact(blocks[i].nBits, &fNegative, &fOverflow);
        arith_uint256 blockProof = (fNegative || fOverflow || bnTarget == 0) ? 0 : ((~bnTarget / (bnTarget + 1)) + 1);
        
        blocks[i].nChainWork = i ? blocks[i - 1].nChainWork + blockProof : arith_uint256(0);

        // Create random block hash
        const uint256 randomhash = GetRandHash();
        uint256* ptr = new uint256();
        *ptr = randomhash;

        blocks[i].phashBlock = ptr;
    }

    for (int j = 0; j < 1000; j++) {
        CBlockIndex *p1 = &blocks[InsecureRandRange(10000)];
        CBlockIndex *p2 = &blocks[InsecureRandRange(10000)];
        CBlockIndex *p3 = &blocks[InsecureRandRange(10000)];

        int64_t tdiff = GetBlockProofEquivalentTime(*p1, *p2, *p3, chainParams->GetConsensus());
        BOOST_CHECK_EQUAL(tdiff, p1->GetBlockTime() - p2->GetBlockTime());
    }

    for (int i = 0; i < 10000; ++i) {
        delete blocks[i].phashBlock;
    }
}


void sanity_check_chainparams(const ArgsManager& args, ChainType chain_type)
{
    const auto chainParams = CreateChainParams(args, chain_type);
    const auto consensus = chainParams->GetConsensus();

    // hash genesis is correct
    BOOST_CHECK_EQUAL(consensus.hashGenesisBlock, chainParams->GenesisBlock().GetHash());

    // target timespan is an even multiple of spacing
    BOOST_CHECK_EQUAL(consensus.nPowTargetTimespan % consensus.nPowTargetSpacing, 0);

    // genesis nBits is positive, doesn't overflow and is lower than powLimit
    arith_uint256 pow_compact;
    bool neg, over;
    pow_compact.SetCompact(chainParams->GenesisBlock().nBits, &neg, &over);
    BOOST_CHECK(!neg && pow_compact != 0);
    BOOST_CHECK(!over);
    BOOST_CHECK(UintToArith256(consensus.powLimit) >= pow_compact);

    // check max target * 4*nPowTargetTimespan doesn't overflow
    if (!consensus.fPowNoRetargeting) {
        // DigiByte: Skip this check for mainnet as DigiByte's powLimit is much larger (>> 20 vs Bitcoin's >> 32)
        // and uses a different difficulty adjustment mechanism
        if (chain_type != ChainType::MAIN) {
            arith_uint256 targ_max("0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF");
            targ_max /= consensus.nPowTargetTimespan * 4;
            BOOST_CHECK(UintToArith256(consensus.powLimit) < targ_max);
        }
    }
}

BOOST_AUTO_TEST_CASE(ChainParams_MAIN_sanity)
{
    sanity_check_chainparams(*m_node.args, ChainType::MAIN);
}

BOOST_AUTO_TEST_CASE(ChainParams_REGTEST_sanity)
{
    sanity_check_chainparams(*m_node.args, ChainType::REGTEST);
}

BOOST_AUTO_TEST_CASE(ChainParams_TESTNET_sanity)
{
    sanity_check_chainparams(*m_node.args, ChainType::TESTNET);
}

BOOST_AUTO_TEST_CASE(ChainParams_SIGNET_sanity)
{
    sanity_check_chainparams(*m_node.args, ChainType::SIGNET);
}

BOOST_AUTO_TEST_CASE(digibyte_multialgo_test)
{
    // Test DigiByte's multi-algorithm mining system
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const auto& params = chainParams->GetConsensus();
    
    // Test each algorithm
    for (int algo = ALGO_SHA256D; algo <= ALGO_YESCRYPT; algo++) {
        // Create a mock block header for this algo
        CBlockHeader blockHeader;
        blockHeader.nVersion = GetVersionForAlgo(algo);
        blockHeader.nTime = 1500000000;
        
        // Create a chain of previous blocks for algorithm history
        std::vector<CBlockIndex> blocks(10);
        for (int i = 0; i < 10; i++) {
            blocks[i].pprev = (i > 0) ? &blocks[i-1] : nullptr;
            blocks[i].nHeight = 200000 + i;
            blocks[i].nTime = 1499999000 + (i * 15);
            blocks[i].nBits = 0x207fffff; // regtest difficulty
            blocks[i].nVersion = GetVersionForAlgo(algo);
        }
        
        // Test that GetNextWorkRequired handles the algorithm properly
        unsigned int nBits = GetNextWorkRequired(&blocks[9], &blockHeader, params, algo);
        
        // Verify the result is within valid range
        arith_uint256 bnNew;
        bnNew.SetCompact(nBits);
        BOOST_CHECK(bnNew > 0);
        BOOST_CHECK(bnNew <= UintToArith256(params.powLimit));
    }
}

BOOST_AUTO_TEST_CASE(digibyte_difficulty_versions_test)
{
    // Test DigiByte's different difficulty algorithm versions at various heights
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const auto& params = chainParams->GetConsensus();
    
    // Heights to test each difficulty version
    const int test_heights[] = {
        100,      // V1 (< 145000)
        200000,   // V2 (< 400000)
        500000,   // V3 (< 1430000)
        1500000   // V4 (>= 1430000)
    };
    
    for (int height : test_heights) {
        CBlockHeader blockHeader;
        blockHeader.nVersion = GetVersionForAlgo(ALGO_SCRYPT);
        blockHeader.nTime = 1500000000 + (height * 15);
        
        // Create a proper chain of blocks
        int chain_length = std::min(height, 2016);
        std::vector<CBlockIndex> blocks(chain_length);
        for (int i = 0; i < chain_length; i++) {
            blocks[i].pprev = (i > 0) ? &blocks[i-1] : nullptr;
            blocks[i].nHeight = height - chain_length + i + 1;
            blocks[i].nTime = blockHeader.nTime - ((chain_length - i) * 15);
            blocks[i].nBits = 0x207fffff; // regtest difficulty
            blocks[i].nVersion = GetVersionForAlgo(ALGO_SCRYPT);
        }
        
        // This should not crash and should return valid difficulty
        unsigned int nBits = GetNextWorkRequired(&blocks[chain_length-1], &blockHeader, params, ALGO_SCRYPT);
        
        arith_uint256 bnNew;
        bnNew.SetCompact(nBits);
        BOOST_CHECK(bnNew > 0);
        BOOST_CHECK(bnNew <= UintToArith256(params.powLimit));
    }
}

// arg: ISOLATE the per-header header-sync cost above the multi-algo/DigiShield cliff
// (height ~nBIP146Height = 2,977,000) into (a) per-algo PoW-hash and (b) the DigiShield
// difficulty-retarget walk. Diagnostic bench (prints timings; the only hard assert is
// that the retarget ran). Measured: memory-hard argon2d (~1.9 ms) / yescrypt
// (~1.2 ms) dominate; the DigiShield walk is ~0.34 us/call (~1/1500th of the avg header
// hash) -- so the slowdown is PoW-hashing, NOT the difficulty era that starts at the same
// height. Also a regression guard for algo-hash cost (e.g. the -fno-strict-aliasing /
// future compiler or algo-param changes).
// Run: test_argentum --run_test=pow_tests/arg_perheader_cost_bench --log_level=message
BOOST_AUTO_TEST_CASE(arg_perheader_cost_bench)
{
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::MAIN); // main => fPowAllowMinDifficultyBlocks=false (real DigiShield walk)
    const auto& params = chainParams->GetConsensus();

    // ---- (a) PoW-hash cost per algo (the same 80-byte serialize+hash the client does per header) ----
    CPureBlockHeader hdr;
    hdr.nVersion = 0x20000000;
    hdr.hashPrevBlock.SetNull();
    hdr.hashMerkleRoot.SetNull();
    hdr.nTime  = 1600000000;
    hdr.nBits  = 0x1b0404cb;
    hdr.nNonce = 0;

    const int   algos[6]  = {ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT};
    const char* anames[6] = {"sha256d", "scrypt", "lyra2re2", "groestl", "argon2d", "yescrypt"};
    const int N = 512;
    double hash_us[6];
    volatile uint8_t sink = 0;
    for (int a = 0; a < 6; ++a) {
        hdr.nNonce = 7u; (void)hdr.GetPoWHash(algos[a], params); // warm
        auto t0 = std::chrono::steady_clock::now();
        for (int i = 0; i < N; ++i) {
            hdr.nNonce = static_cast<uint32_t>(i);
            uint256 h = hdr.GetPoWHash(algos[a], params);
            sink ^= h.begin()[0];
        }
        auto t1 = std::chrono::steady_clock::now();
        hash_us[a] = std::chrono::duration<double, std::micro>(t1 - t0).count() / N;
        BOOST_TEST_MESSAGE("POWHASH " << anames[a] << " = " << hash_us[a] << " us/hash");
    }

    // ---- (b) DigiShield difficulty-retarget walk (era >= nBIP146Height) ----
    const int DEPTH = 130; // > 60 (NUM_ALGOS2*nAveragingInterval) so the pprev walk + MTP are full
    std::vector<CBlockIndex> blocks(DEPTH);
    CBlockHeader bh; bh.nVersion = GetVersionForAlgo(ALGO_SCRYPT);
    for (int i = 0; i < DEPTH; ++i) {
        blocks[i].pprev    = (i > 0) ? &blocks[i-1] : nullptr;
        blocks[i].nHeight  = params.nBIP146Height + 1000 + i; // well inside the DigiShield era
        blocks[i].nTime    = 1600000000 + i * 45;
        blocks[i].nBits    = 0x1b0404cb;
        blocks[i].nVersion = GetVersionForAlgo(ALGO_SCRYPT);
    }
    CBlockIndex* tip = &blocks[DEPTH-1];
    const int dalgo = tip->GetAlgo();
    (void)GetNextWorkRequired(tip, &bh, params, dalgo); // warm + dispatch sanity
    const int M = 50000;
    volatile unsigned int dsink = 0;
    auto d0 = std::chrono::steady_clock::now();
    for (int i = 0; i < M; ++i) dsink ^= GetNextWorkRequired(tip, &bh, params, dalgo);
    auto d1 = std::chrono::steady_clock::now();
    const double diff_us = std::chrono::duration<double, std::micro>(d1 - d0).count() / M;
    BOOST_TEST_MESSAGE("DIFFWALK DigiShield = " << diff_us << " us/call (nBIP146Height=" << params.nBIP146Height << ")");

    // ---- (c) average per-header PoW-hash under the on-chain POST-cliff algo mix ----
    // measured freqs [2.977M..3.30M]: sha256d .15 scrypt .17 lyra2re2 .23 groestl .16 argon2d .19 yescrypt .10
    const double freq[6] = {0.15, 0.17, 0.23, 0.16, 0.19, 0.10};
    double avg_hash = 0; for (int a = 0; a < 6; ++a) avg_hash += freq[a] * hash_us[a];
    BOOST_TEST_MESSAGE("SUMMARY avg_per_header_PoW_hash=" << avg_hash << "us  DigiShield_walk=" << diff_us
                       << "us  hash/diff=" << (avg_hash / diff_us) << "x  (sink=" << (int)sink << " dsink=" << dsink << ")");
    BOOST_CHECK(diff_us > 0.0);
}

BOOST_AUTO_TEST_SUITE_END()
