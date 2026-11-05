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
#include <string>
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

    // arg: the easiest allowed target must leave room for the retarget multiply.
    //
    // The inherited form of this check read powLimit < 2^256 / (nPowTargetTimespan * 4), which is
    // Bitcoin's bound for Bitcoin's CalculateNextWorkRequired. That function does not exist here,
    // and no Argentum retarget reads nPowTargetTimespan: the four regimes in pow.cpp
    // (GetNextWorkRequired_Legacy, DarkGravityWave3, StabilX, DigiShield) each form
    // powLimit * nActualTimespan from their own constants. The widest nActualTimespan any of them
    // can reach is the legacy regime's clamp, 4 * its 8000-second target timespan = 32'000; the
    // others are smaller (72 * 32 = 2'304 in DarkGravityWave3, nAveragingInterval * 45 *
    // NUM_ALGOS2 * 1.35 = 3'645 in DigiShield). The bound below is the next power of two above
    // that, so it is stricter than the code needs and does not have to move for a small clamp
    // change -- but it DOES have to move if a clamp is ever widened past it.
    //
    // Testnet is the tightest chain: its easiest target is 2^240 - 1 against a bound of 2^241 - 1,
    // so one doubling of that target trips this check. Measured, not assumed: raising the
    // multiplier one power of two makes testnet, and only testnet, fail.
    constexpr int64_t MAX_RETARGET_MULTIPLIER{32768};
    if (!consensus.fEasyPow) {
        // Exempt by CODE PATH, not by a flag: with fEasyPow (regtest) GetNextWorkRequired returns
        // powLimit before reaching any regime, so no product is ever formed and the bound cannot
        // apply -- regtest's powLimit is deliberately far above it.
        arith_uint256 targ_max("0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF");
        targ_max /= MAX_RETARGET_MULTIPLIER;
        BOOST_CHECK(UintToArith256(consensus.powLimit) < targ_max);
    }

    // arg: mining on demand is a regtest-only mode, and nothing but regtest may claim it. It is the
    // only thing fPowNoRetargeting drives in this tree, and it BYPASSES the sequential-algo rule in
    // ContextualCheckBlockHeader -- a consensus rule the chain has enforced since block 1,930,000 --
    // as well as relaxing the createauxblock peer and sync guards. The DigiByte base set it on
    // testnet too, so a testnet started on those values would not have enforced the rule; nothing
    // caught that, because no test asserted where the bypass may live. This is that assertion.
    BOOST_CHECK_EQUAL(chainParams->MineBlocksOnDemand(), chain_type == ChainType::REGTEST);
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
    // arg: regtest smoke check -- confirms GetNextWorkRequired accepts all six algos
    // without crashing. On regtest fEasyPow short-circuits it to PowLimit, so this does
    // NOT verify difficulty values; real per-era correctness is in
    // arg_difficulty_retarget_mainnet_vectors below.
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
// arg: digibyte_difficulty_versions_test removed -- it ran on regtest (fEasyPow ->
// GetNextWorkRequired short-circuits to PowLimit, never reaching an era function), only
// asserted the result was in range, and carried stale DGB era boundaries (145000/400000/
// 1430000). Real per-era retarget correctness is now arg_difficulty_retarget_mainnet_vectors.

// arg: ISOLATE the per-header header-sync cost above the multi-algo/DigiShield cliff
// (height ~nBIP146Height = 2,977,000) into (a) per-algo PoW-hash and (b) the DigiShield
// difficulty-retarget walk. Diagnostic bench (prints timings; the only hard assert is
// that the retarget ran). Measured: memory-hard argon2d (~1.9 ms) / yescrypt
// (~1.2 ms) dominate; the DigiShield walk is ~0.34 us/call (~1/1500th of the avg header
// hash) -- so the slowdown is PoW-hashing, NOT the difficulty era that starts at the same
// height. The per-algo timings are printed only; a hash-cost regression (e.g. from
// -fno-strict-aliasing or a compiler/algo-param change) shows in the log, not as a failure.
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


// arg: KAT for the ARG-specific difficulty retargets. The existing
// digibyte_multialgo_test runs on REGTEST, where
// fEasyPow short-circuits GetNextWorkRequired to PowLimit BEFORE any era function runs,
// so it never exercises DGW3/StabilX/DigiShield. This replays contiguous runs of REAL
// mainnet headers (extracted from a synced node at tip 7,209,038) and asserts
// GetNextWorkRequired reproduces each block's actual nBits -- the same computation
// full-IBD validates, isolated here as a fast regression guard. Vectors hold
// (nHeight, nTime, nBits, nVersion); a generous warmup covers each era's walk-back
// window (DigiShield NUM_ALGOS2*nAveragingInterval=60 + 11-block median; StabilX 20+11;
// DGW3 24-block window) so the asserted blocks have full context within the run.
struct RetargetHdr { int nHeight; uint32_t nTime; uint32_t nBits; int32_t nVersion; };
static const RetargetHdr DIGISHIELD_VEC[] = {
    {7000000, 1756691417u, 0x1d0ae1c4u, 614663684},
    {7000001, 1756691430u, 0x1d070eb3u, 614663684},
    {7000002, 1756691497u, 0x1d070db9u, 614663172},
    {7000003, 1756691560u, 0x1d0473fau, 614663172},
    {7000004, 1756691598u, 0x1c0d328eu, 614662404},
    {7000005, 1756691650u, 0x1a009a3eu, 614662916},
    {7000006, 1756691666u, 0x1d03669du, 614663172},
    {7000007, 1756691678u, 0x19680397u, 614662916},
    {7000008, 1756691766u, 0x1d086f27u, 614663684},
    {7000009, 1756691825u, 0x1e0fffffu, 614664196},
    {7000010, 1756691833u, 0x1c0e268fu, 614662404},
    {7000011, 1756691858u, 0x1958f829u, 614662916},
    {7000012, 1756691876u, 0x1d03a57du, 614663172},
    {7000013, 1756691954u, 0x1d080356u, 614663684},
    {7000014, 1756692071u, 0x1e0fffffu, 614664708},
    {7000015, 1756692092u, 0x1e0984f1u, 614664708},
    {7000016, 1756692143u, 0x1c0ece45u, 614662404},
    {7000017, 1756692255u, 0x1d0361e2u, 614663172},
    {7000018, 1756692293u, 0x19678553u, 614662916},
    {7000019, 1756692377u, 0x1e07d8e9u, 614664708},
    {7000020, 1756692408u, 0x1944590au, 614662916},
    {7000021, 1756692472u, 0x1d0a7513u, 614663684},
    {7000022, 1756692476u, 0x1c0f3e92u, 614662404},
    {7000023, 1756692550u, 0x193277ebu, 614662916},
    {7000024, 1756692580u, 0x1c0a0a2cu, 614662404},
    {7000025, 1756692659u, 0x192176a5u, 614662916},
    {7000026, 1756692740u, 0x1d04e6ccu, 614663172},
    {7000027, 1756692745u, 0x1e0a30a4u, 614664708},
    {7000028, 1756692802u, 0x1e0fffffu, 614664196},
    {7000029, 1756692845u, 0x1d03959eu, 614663172},
    {7000030, 1756692865u, 0x191ec916u, 614662916},
    {7000031, 1756692883u, 0x1c0ba3e0u, 614662404},
    {7000032, 1756692892u, 0x19142a8au, 614662916},
    {7000033, 1756693008u, 0x1c079bc5u, 614662404},
    {7000034, 1756693053u, 0x1d1780cbu, 614663684},
    {7000035, 1756693061u, 0x1c04ea03u, 614662404},
    {7000036, 1756693191u, 0x1d0f352cu, 614663684},
    {7000037, 1756693194u, 0x19122a61u, 614662916},
    {7000038, 1756693355u, 0x1e0fffffu, 614664708},
    {7000039, 1756693365u, 0x1c03f95du, 614662404},
    {7000040, 1756693510u, 0x1e0a5864u, 614664708},
    {7000041, 1756693608u, 0x1e05f624u, 614664708},
    {7000042, 1756693646u, 0x1d081be4u, 614663172},
    {7000043, 1756693673u, 0x1e0fffffu, 614664196},
    {7000044, 1756693709u, 0x1d053e3bu, 614663172},
    {7000045, 1756693826u, 0x1d15aca1u, 614663684},
    {7000046, 1756693835u, 0x1d036b20u, 614663172},
    {7000047, 1756694119u, 0x1e06250eu, 614664708},
    {7000048, 1756694394u, 0x1e0eb6dau, 614664196},
    {7000049, 1756694408u, 0x1c06733cu, 614662404},
    {7000050, 1756694555u, 0x19298a9cu, 614662916},
    {7000051, 1756694569u, 0x1e051e3au, 614664708},
    {7000052, 1756694572u, 0x1e0c1babu, 614664196},
    {7000053, 1756694620u, 0x1d1cc4ecu, 614663684},
    {7000054, 1756694626u, 0x19234fe5u, 614662916},
    {7000055, 1756694720u, 0x1d051c44u, 614663172},
    {7000056, 1756694837u, 0x1d160457u, 614663684},
    {7000057, 1756695099u, 0x1d03763du, 614663172},
    {7000058, 1756695118u, 0x1e061a91u, 614664708},
    {7000059, 1756695166u, 0x1d10a9ebu, 614663684},
    {7000060, 1756695168u, 0x1c0c1207u, 614662404},
    {7000061, 1756695240u, 0x1d0b47cau, 614663684},
    {7000062, 1756695244u, 0x1c084024u, 614662404},
    {7000063, 1756695341u, 0x1d07e0bau, 614663684},
    {7000064, 1756695439u, 0x1e06b3edu, 614664708},
    {7000065, 1756695457u, 0x1d04c60bu, 614663172},
    {7000066, 1756695488u, 0x194c7698u, 614662916},
    {7000067, 1756695710u, 0x1d03584eu, 614663172},
    {7000068, 1756695744u, 0x1c090c50u, 614662404},
    {7000069, 1756695768u, 0x1e0fffffu, 614664196},
    {7000070, 1756695801u, 0x1d09c127u, 614663684},
    {7000071, 1756695804u, 0x1c07193du, 614662404},
    {7000072, 1756695810u, 0x1954648du, 614662916},
    {7000073, 1756695822u, 0x1c051152u, 614662404},
    {7000074, 1756695851u, 0x193bf844u, 614662916},
    {7000075, 1756695947u, 0x1e0d2b40u, 614664708},
    {7000076, 1756696010u, 0x1d0ae656u, 614663684},
    {7000077, 1756696014u, 0x1e095546u, 614664708},
    {7000078, 1756696026u, 0x1e05e664u, 614664708},
    {7000079, 1756696062u, 0x1c059d9fu, 614662404},
    {7000080, 1756696066u, 0x1e0fffffu, 614664196},
    {7000081, 1756696215u, 0x1d092a54u, 614663172},
    {7000082, 1756696257u, 0x1d05c2dcu, 614663172},
    {7000083, 1756696297u, 0x195c7dc7u, 614662916},
    {7000084, 1756696447u, 0x1d0402ddu, 614663172},
    {7000085, 1756696474u, 0x194022aau, 614662916},
    {7000086, 1756696703u, 0x1d12ab4du, 614663684},
    {7000087, 1756696704u, 0x192caf25u, 614662916},
    {7000088, 1756696740u, 0x1e0a364au, 614664708},
    {7000089, 1756696826u, 0x1d03ed78u, 614663172},
    {7000090, 1756696847u, 0x1d027805u, 614663172},
    {7000091, 1756696890u, 0x1c0c39c7u, 614662404},
    {7000092, 1756697081u, 0x1e09173du, 614664708},
    {7000093, 1756697087u, 0x1931e179u, 614662916},
    {7000094, 1756697119u, 0x1d1a1944u, 614663684},
    {7000095, 1756697123u, 0x1c0ae6bfu, 614662404},
    {7000096, 1756697186u, 0x1e081b24u, 614664708},
    {7000097, 1756697190u, 0x1d14d1c9u, 614663684},
    {7000098, 1756697191u, 0x1d0d70f0u, 614663684},
    {7000099, 1756697310u, 0x1d08993du, 614663684},
    {7000100, 1756697415u, 0x193eec13u, 614662916},
    {7000101, 1756697470u, 0x19283322u, 614662916},
    {7000102, 1756697500u, 0x1d0574bbu, 614663172},
    {7000103, 1756697570u, 0x1e0a2b0eu, 614664708},
    {7000104, 1756697621u, 0x1e066067u, 614664708},
    {7000105, 1756697625u, 0x1c13211au, 614662404},
    {7000106, 1756697732u, 0x1d04d598u, 614663172},
    {7000107, 1756697751u, 0x1c0d7678u, 614662404},
    {7000108, 1756697818u, 0x1931d384u, 614662916},
    {7000109, 1756697828u, 0x1c0980d9u, 614662404},
    {7000110, 1756697855u, 0x1c05ff61u, 614662404},
    {7000111, 1756697905u, 0x1d12b1c6u, 614663684},
    {7000112, 1756697921u, 0x1d055ea5u, 614663172},
    {7000113, 1756697940u, 0x1e09bb52u, 614664708},
    {7000114, 1756697984u, 0x1d03a42cu, 614663172},
    {7000115, 1756698048u, 0x1d023433u, 614663172},
    {7000116, 1756698090u, 0x1d119e66u, 614663684},
    {7000117, 1756698097u, 0x194a1fe7u, 614662916},
    {7000118, 1756698282u, 0x1e0935dbu, 614664708},
    {7000119, 1756698300u, 0x1d01db98u, 614663172},
};
static const RetargetHdr STABILX_VEC[] = {
    {2400000, 1494868514u, 0x1b11e5a1u, 77791492},
    {2400001, 1494868569u, 0x190f600cu, 77792004},
    {2400002, 1494868592u, 0x190d50e5u, 77792004},
    {2400003, 1494868632u, 0x1b136bc7u, 77791492},
    {2400004, 1494868725u, 0x190cdb7au, 77792004},
    {2400005, 1494868765u, 0x190af834u, 77792004},
    {2400006, 1494868789u, 0x190990d1u, 77792004},
    {2400007, 1494868817u, 0x1b17fb95u, 77791492},
    {2400008, 1494868892u, 0x1b150e68u, 77791492},
    {2400009, 1494868955u, 0x1b128757u, 77791492},
    {2400010, 1494869025u, 0x1b10866bu, 77791492},
    {2400011, 1494869045u, 0x190d611eu, 77792004},
    {2400012, 1494869099u, 0x1b10739du, 77791492},
    {2400013, 1494869119u, 0x190d51e4u, 77792004},
    {2400014, 1494869195u, 0x190bfc39u, 77792004},
    {2400015, 1494869227u, 0x190ac2b4u, 77792004},
    {2400016, 1494869260u, 0x1909c48cu, 77792004},
    {2400017, 1494869265u, 0x1908cef5u, 77792004},
    {2400018, 1494869282u, 0x1b1a58deu, 77791492},
    {2400019, 1494869366u, 0x1b179a46u, 77791492},
    {2400020, 1494869389u, 0x190a07a4u, 77792004},
    {2400021, 1494869405u, 0x1b17bbd7u, 77791492},
    {2400022, 1494869437u, 0x1b156113u, 77791492},
    {2400023, 1494869480u, 0x1b1316acu, 77791492},
    {2400024, 1494869571u, 0x1b110ff2u, 77791492},
    {2400025, 1494869595u, 0x190e4370u, 77792004},
    {2400026, 1494869645u, 0x190cadb8u, 77792004},
    {2400027, 1494869746u, 0x190b31c3u, 77792004},
    {2400028, 1494869770u, 0x1909e520u, 77792004},
    {2400029, 1494869847u, 0x1b17c219u, 77791492},
    {2400030, 1494869880u, 0x1b150023u, 77791492},
    {2400031, 1494869967u, 0x1b128574u, 77791492},
    {2400032, 1494870026u, 0x1b106883u, 77791492},
    {2400033, 1494870038u, 0x1b0eb720u, 77791492},
    {2400034, 1494870117u, 0x1b0d184au, 77791492},
    {2400035, 1494870150u, 0x19116b45u, 77792004},
    {2400036, 1494870225u, 0x1b0cfe37u, 77791492},
    {2400037, 1494870270u, 0x1b0ba3bbu, 77791492},
    {2400038, 1494870279u, 0x1b0a704cu, 77791492},
    {2400039, 1494870425u, 0x1915ec5au, 77792004},
    {2400040, 1494870446u, 0x1b0a7934u, 77791492},
    {2400041, 1494870465u, 0x1b0961e9u, 77791492},
    {2400042, 1494870516u, 0x1b087864u, 77791492},
    {2400043, 1494870536u, 0x191c051du, 77792004},
    {2400044, 1494870546u, 0x1919766cu, 77792004},
    {2400045, 1494870655u, 0x1b09c2c1u, 77791492},
    {2400046, 1494870671u, 0x1b08f77bu, 77791492},
    {2400047, 1494870751u, 0x191d578au, 77792004},
    {2400048, 1494870784u, 0x191b0ad6u, 77792004},
    {2400049, 1494870806u, 0x1918d7abu, 77792004},
    {2400050, 1494870843u, 0x191679fcu, 77792004},
    {2400051, 1494870924u, 0x1b0cf626u, 77791492},
    {2400052, 1494870947u, 0x1917003eu, 77792004},
    {2400053, 1494871052u, 0x1b0d34d3u, 77791492},
    {2400054, 1494871075u, 0x19177c8cu, 77792004},
    {2400055, 1494871084u, 0x1b0d56a1u, 77791492},
    {2400056, 1494871094u, 0x1b0c0aa6u, 77791492},
    {2400057, 1494871135u, 0x191a9164u, 77792004},
    {2400058, 1494871141u, 0x1b0c14ecu, 77791492},
    {2400059, 1494871187u, 0x191b20f9u, 77792004},
    {2400060, 1494871203u, 0x191876e0u, 77792004},
    {2400061, 1494871376u, 0x1b0d9b51u, 77791492},
    {2400062, 1494871387u, 0x19185414u, 77792004},
    {2400063, 1494871498u, 0x191599e4u, 77792004},
    {2400064, 1494871577u, 0x1913287cu, 77792004},
    {2400065, 1494871606u, 0x1b10a1ceu, 77791492},
    {2400066, 1494871613u, 0x1912ab25u, 77792004},
    {2400067, 1494871628u, 0x1910afd5u, 77792004},
    {2400068, 1494871641u, 0x1b128b8bu, 77791492},
    {2400069, 1494871667u, 0x1b10bdf9u, 77791492},
    {2400070, 1494871692u, 0x1b0f4c0du, 77791492},
    {2400071, 1494871697u, 0x19151e37u, 77792004},
    {2400072, 1494871743u, 0x1b0f6a82u, 77791492},
    {2400073, 1494871809u, 0x1b0db7ecu, 77791492},
    {2400074, 1494871835u, 0x191777ddu, 77792004},
    {2400075, 1494871873u, 0x1914d067u, 77792004},
    {2400076, 1494871965u, 0x1b0f3a63u, 77791492},
    {2400077, 1494872021u, 0x1b0d477cu, 77791492},
    {2400078, 1494872062u, 0x1b0ba1ebu, 77791492},
    {2400079, 1494872160u, 0x19197122u, 77792004},
    {2400080, 1494872249u, 0x1b0b55d0u, 77791492},
    {2400081, 1494872304u, 0x1b09eb15u, 77791492},
    {2400082, 1494872325u, 0x1b08d0f6u, 77791492},
    {2400083, 1494872340u, 0x191fd7ebu, 77792004},
    {2400084, 1494872424u, 0x191c86c2u, 77792004},
    {2400085, 1494872428u, 0x1b0a0180u, 77791492},
    {2400086, 1494872471u, 0x191d497fu, 77792004},
    {2400087, 1494872473u, 0x191a43f1u, 77792004},
    {2400088, 1494872506u, 0x19179b8au, 77792004},
    {2400089, 1494872545u, 0x1b0c6d03u, 77791492},
};
static const RetargetHdr DGW3_VEC[] = {
    {1700000, 1463910785u, 0x1d008f09u, 1},
    {1700001, 1463910812u, 0x1d00910du, 1},
    {1700002, 1463910850u, 0x1d0094e6u, 1},
    {1700003, 1463910854u, 0x1d008f8eu, 1},
    {1700004, 1463910874u, 0x1d008d12u, 1},
    {1700005, 1463910900u, 0x1d008e8cu, 1},
    {1700006, 1463910925u, 0x1d0091c3u, 1},
    {1700007, 1463910937u, 0x1d009468u, 1},
    {1700008, 1463910975u, 0x1d00948bu, 1},
    {1700009, 1463910993u, 0x1c76721eu, 1},
    {1700010, 1463910999u, 0x1c6aa3c3u, 1},
    {1700011, 1463911072u, 0x1c5fba41u, 1},
    {1700012, 1463911111u, 0x1c6585bau, 1},
    {1700013, 1463911122u, 0x1c618320u, 1},
    {1700014, 1463911127u, 0x1c618ce4u, 1},
    {1700015, 1463911153u, 0x1c5eeef5u, 1},
    {1700016, 1463911247u, 0x1c582efcu, 1},
    {1700017, 1463911263u, 0x1c5cab53u, 1},
    {1700018, 1463911292u, 0x1c5790f5u, 1},
    {1700019, 1463911392u, 0x1c59a3e5u, 1},
    {1700020, 1463911444u, 0x1c66b89cu, 1},
    {1700021, 1463911467u, 0x1c6d1c0eu, 1},
    {1700022, 1463911472u, 0x1c6e3f86u, 1},
    {1700023, 1463911552u, 0x1c6c8bdbu, 1},
    {1700024, 1463911558u, 0x1c748159u, 1},
    {1700025, 1463911589u, 0x1c709807u, 1},
    {1700026, 1463911601u, 0x1c6e2336u, 1},
    {1700027, 1463911687u, 0x1c6db9eau, 1},
    {1700028, 1463911708u, 0x1c75f899u, 1},
    {1700029, 1463911746u, 0x1c749ed4u, 1},
    {1700030, 1463911772u, 0x1c755493u, 1},
    {1700031, 1463911775u, 0x1c762023u, 1},
    {1700032, 1463911777u, 0x1c6ff213u, 1},
    {1700033, 1463911791u, 0x1c6bf5bfu, 1},
    {1700034, 1463911989u, 0x1c6c76f2u, 1},
    {1700035, 1463912038u, 0x1c7db1d7u, 1},
    {1700036, 1463912042u, 0x1d008158u, 1},
    {1700037, 1463912050u, 0x1d0081e0u, 1},
    {1700038, 1463912132u, 0x1d0083e1u, 1},
    {1700039, 1463912142u, 0x1d008dbbu, 1},
    {1700040, 1463912145u, 0x1d008436u, 1},
    {1700041, 1463912150u, 0x1d0083e0u, 1},
    {1700042, 1463912157u, 0x1d008206u, 1},
    {1700043, 1463912162u, 0x1c758d13u, 1},
    {1700044, 1463912232u, 0x1c6ee804u, 1},
    {1700045, 1463912237u, 0x1c763a42u, 1},
    {1700046, 1463912241u, 0x1c76e1f0u, 1},
    {1700047, 1463912280u, 0x1c6b67c6u, 1},
    {1700048, 1463912317u, 0x1c70133au, 1},
    {1700049, 1463912326u, 0x1c7103fcu, 1},
    {1700050, 1463912327u, 0x1c7099edu, 1},
    {1700051, 1463912331u, 0x1c6377d3u, 1},
    {1700052, 1463912339u, 0x1c601123u, 1},
    {1700053, 1463912353u, 0x1c5aa8ccu, 1},
    {1700054, 1463912428u, 0x1c57e023u, 1},
    {1700055, 1463912457u, 0x1c61ab44u, 1},
    {1700056, 1463912525u, 0x1c65546au, 1},
    {1700057, 1463912584u, 0x1c6d1c52u, 1},
    {1700058, 1463912642u, 0x1c58b98au, 1},
    {1700059, 1463912814u, 0x1c58cdf6u, 1},
    {1700060, 1463912868u, 0x1c70066au, 1},
    {1700061, 1463912876u, 0x1c76f399u, 1},
    {1700062, 1463912883u, 0x1c6c0929u, 1},
    {1700063, 1463912940u, 0x1c6a4239u, 1},
    {1700064, 1463912968u, 0x1c7075bbu, 1},
    {1700065, 1463913026u, 0x1c7322dcu, 1},
    {1700066, 1463913039u, 0x1c79ad98u, 1},
    {1700067, 1463913055u, 0x1c7ab745u, 1},
    {1700068, 1463913097u, 0x1c736cfcu, 1},
    {1700069, 1463913119u, 0x1c787da9u, 1},
};

BOOST_AUTO_TEST_CASE(arg_difficulty_retarget_mainnet_vectors)
{
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::MAIN);
    const auto& params = chainParams->GetConsensus();

    auto check_run = [&](const RetargetHdr* v, size_t n, size_t warmup, const char* label) {
        std::vector<CBlockIndex> idx(n);
        for (size_t i = 0; i < n; i++) {
            idx[i].pprev = (i ? &idx[i - 1] : nullptr);
            idx[i].nHeight = v[i].nHeight;
            idx[i].nTime = v[i].nTime;
            idx[i].nBits = v[i].nBits;
            idx[i].nVersion = v[i].nVersion;
            // mirror blockstorage's lastAlgoBlocks maintenance: the DigiShield retarget resolves
            // the previous same-algo block through the cached index, not a pprev walk
            if (idx[i].pprev) {
                for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a)
                    idx[i].lastAlgoBlocks[a] = idx[i].pprev->lastAlgoBlocks[a];
            }
            idx[i].lastAlgoBlocks[idx[i].GetAlgo()] = &idx[i];
        }
        int checked = 0;
        for (size_t i = warmup; i < n; i++) {
            CBlockHeader hdr;
            hdr.nVersion = v[i].nVersion;
            hdr.nTime = v[i].nTime;
            hdr.nBits = v[i].nBits;
            unsigned int got = GetNextWorkRequired(&idx[i - 1], &hdr, params, idx[i].GetAlgo());
            BOOST_CHECK_MESSAGE(got == v[i].nBits,
                std::string(label) + " height " + std::to_string(v[i].nHeight) +
                ": GetNextWorkRequired=" + std::to_string(got) +
                " expected " + std::to_string(v[i].nBits));
            ++checked;
        }
        BOOST_CHECK_MESSAGE(checked > 20, std::string(label) + ": too few vectors checked");
    };

    check_run(DIGISHIELD_VEC, sizeof(DIGISHIELD_VEC) / sizeof(DIGISHIELD_VEC[0]), 80, "DigiShield");
    check_run(STABILX_VEC,    sizeof(STABILX_VEC) / sizeof(STABILX_VEC[0]),       40, "StabilX");
    check_run(DGW3_VEC,       sizeof(DGW3_VEC) / sizeof(DGW3_VEC[0]),             40, "DGW3");
}

BOOST_AUTO_TEST_SUITE_END()
