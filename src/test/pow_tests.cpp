// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <chain.h>
#include <chainparams.h>
#include <common/args.h>
#include <pow.h>
#include <test/util/random.h>
#include <test/util/setup_common.h>
#include <util/chaintype.h>
#include <util/string.h>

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

// arg: GetBlockProofEquivalentTime must divide by the tip's tier work (GetBlockProof), not by the
// tip's own work. The two are the same below nMultiAlgoFork, where the test above runs. Here the tip
// is in the era where a block's work is the mean over the two algorithms, and the two last blocks
// have different targets. Each expected number is worked out by hand from the targets:
// target 0xffff * 2^208 gives work 0x100010001, target 0xffff * 2^200 gives 0x10001000100,
// their mean is 0x8080808080.
BOOST_AUTO_TEST_CASE(GetBlockProofEquivalentTime_tier_work)
{
    const Consensus::Params& params{Params().GetConsensus()};
    BOOST_REQUIRE_EQUAL(params.nPowTargetSpacing, 45);
    BOOST_REQUIRE_EQUAL(NUM_ALGOS, 2);

    CBlockIndex prev, tip;
    prev.nHeight = params.nMultiAlgoFork;
    prev.nVersion = GetVersionForAlgo(ALGO_SHA256D);
    prev.nBits = 0x1d00ffff;
    tip.pprev = &prev;
    tip.nHeight = prev.nHeight + 1;
    tip.nVersion = GetVersionForAlgo(ALGO_SCRYPT);
    tip.nBits = 0x1c00ffff;
    BOOST_REQUIRE(tip.nHeight < params.nGeoAvgWork_Start);
    BOOST_REQUIRE_EQUAL(prev.GetAlgo(), ALGO_SHA256D);
    BOOST_REQUIRE_EQUAL(tip.GetAlgo(), ALGO_SCRYPT);

    // A work difference of one million blocks of the tip's tier work is one million block intervals.
    CBlockIndex from, to;
    from.nChainWork = arith_uint256{0};
    to.nChainWork = arith_uint256{0x8080808080} * 1000000;
    BOOST_CHECK_EQUAL(GetBlockProofEquivalentTime(to, from, tip, params), 45000000);
    BOOST_CHECK_EQUAL(GetBlockProofEquivalentTime(from, to, tip, params), -45000000);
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
    // arg: no chain turns the bypass off by default; only regtest's -enforcesequentialalgo does.
    BOOST_CHECK(!chainParams->EnforceSequentialAlgo());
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

// arg: the regtest height switches take a whole number from 0 up to, not including, INT_MAX, as
// -testactivationheight does. Text, a negative number, an empty value or the -no form must stop
// startup instead of reading as 0 or passing through.
BOOST_AUTO_TEST_CASE(ChainParams_REGTEST_height_switches)
{
    const std::vector<std::pair<std::string, int Consensus::Params::*>> switches{
        {"-verusswapheight", &Consensus::Params::nVerusSwapHeight},
        {"-digitalsilverheight", &Consensus::Params::nDigitalSilverHeight},
        {"-strictalgofieldheight", &Consensus::Params::nStrictAlgoFieldHeight},
        {"-strictchainidheight", &Consensus::Params::nStrictChainIdHeight},
        {"-startauxpowheight", &Consensus::Params::nStartAuxPow},
        {"-consensuscleanupheight", &Consensus::Params::nConsensusCleanupHeight},
        {"-bip146height", &Consensus::Params::nBIP146Height},
        {"-powwindowstart", &Consensus::Params::nPowWindowStart},
        {"-powwindowend", &Consensus::Params::nPowWindowEnd},
    };
    const auto parse = [](const std::string& name, const std::string& given) {
        ArgsManager args;
        args.AddArg(name + "=<n>", "", ArgsManager::ALLOW_ANY, OptionsCategory::OPTIONS);
        const char* argv[] = {"argentumd", given.c_str()};
        std::string error;
        BOOST_REQUIRE_MESSAGE(args.ParseParameters(2, argv, error), error);
        return CreateChainParams(args, ChainType::REGTEST);
    };
    const auto refused = [](const std::runtime_error& e) {
        return std::string{e.what()}.find("Invalid height value") != std::string::npos;
    };
    for (const auto& [name, field] : switches) {
        BOOST_TEST_MESSAGE(name);
        for (const std::string bad : {"abc", "12abc", "", "-1", "2147483647", "99999999999"}) {
            BOOST_CHECK_EXCEPTION(parse(name, name + "=" + bad), std::runtime_error, refused);
        }
        BOOST_CHECK_EXCEPTION(parse(name, "-no" + name.substr(1)), std::runtime_error, refused);
        for (const int good : {0, 250, 2147483646}) {
            BOOST_CHECK_EQUAL(parse(name, name + "=" + ToString(good))->GetConsensus().*field, good);
        }
    }
}

// arg: -enforcesequentialalgo reaches the regtest params; its -no form and its absence leave the bypass in place.
BOOST_AUTO_TEST_CASE(ChainParams_REGTEST_enforce_sequential_algo)
{
    const auto parse = [](const std::vector<const char*>& given) {
        ArgsManager args;
        args.AddArg("-enforcesequentialalgo", "", ArgsManager::ALLOW_ANY, OptionsCategory::OPTIONS);
        std::vector<const char*> argv{"argentumd"};
        argv.insert(argv.end(), given.begin(), given.end());
        std::string error;
        BOOST_REQUIRE_MESSAGE(args.ParseParameters(argv.size(), argv.data(), error), error);
        return CreateChainParams(args, ChainType::REGTEST)->EnforceSequentialAlgo();
    };
    BOOST_CHECK(!parse({}));
    BOOST_CHECK(parse({"-enforcesequentialalgo"}));
    BOOST_CHECK(parse({"-enforcesequentialalgo=1"}));
    BOOST_CHECK(!parse({"-enforcesequentialalgo=0"}));
    BOOST_CHECK(!parse({"-noenforcesequentialalgo"}));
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
// DGW3 24-block window) so the asserted blocks have full context within the run. LEGACY_VEC,
// further down, has its own note.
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

// arg: real mainnet headers from the time of the legacy rule, heights 1,499,999 to 1,500,501. The
// other three rules have the arrays above. The legacy rule sets a new target at every height that
// divides by 250, and looks 250 blocks back. So the first retarget this array can check is
// 1,500,250: the one at 1,500,000 has no history here. The heights are below nBlockDiffAdjustV2
// (1,635,000) and in the newest tier of limits. Two retargets are asserted: 1,500,250
// (0x1c54fdab -> 0x1c597c1a, a timespan of 8,423 s, inside the limits) and 1,500,500
// (0x1c597c1a -> 0x1c6fdb20, a timespan of 38,618 s, cut to the upper limit of 10,000 s). The
// other 499 heights from 1,500,001 on pin the other half of the rule: between retargets the
// target does not change.
static const RetargetHdr LEGACY_VEC[] = {
    {1499999, 1447300354u, 0x1c567322u, 1},
    {1500000, 1447300401u, 0x1c54fdabu, 1},
    {1500001, 1447300465u, 0x1c54fdabu, 1},
    {1500002, 1447300483u, 0x1c54fdabu, 1},
    {1500003, 1447300523u, 0x1c54fdabu, 1},
    {1500004, 1447300541u, 0x1c54fdabu, 1},
    {1500005, 1447300548u, 0x1c54fdabu, 1},
    {1500006, 1447300591u, 0x1c54fdabu, 1},
    {1500007, 1447300604u, 0x1c54fdabu, 1},
    {1500008, 1447300638u, 0x1c54fdabu, 1},
    {1500009, 1447300646u, 0x1c54fdabu, 1},
    {1500010, 1447300659u, 0x1c54fdabu, 1},
    {1500011, 1447300705u, 0x1c54fdabu, 1},
    {1500012, 1447300765u, 0x1c54fdabu, 1},
    {1500013, 1447300864u, 0x1c54fdabu, 1},
    {1500014, 1447300940u, 0x1c54fdabu, 1},
    {1500015, 1447300964u, 0x1c54fdabu, 1},
    {1500016, 1447301029u, 0x1c54fdabu, 1},
    {1500017, 1447301099u, 0x1c54fdabu, 1},
    {1500018, 1447301133u, 0x1c54fdabu, 1},
    {1500019, 1447301158u, 0x1c54fdabu, 1},
    {1500020, 1447301163u, 0x1c54fdabu, 1},
    {1500021, 1447301205u, 0x1c54fdabu, 1},
    {1500022, 1447301230u, 0x1c54fdabu, 1},
    {1500023, 1447301302u, 0x1c54fdabu, 1},
    {1500024, 1447301348u, 0x1c54fdabu, 1},
    {1500025, 1447301516u, 0x1c54fdabu, 1},
    {1500026, 1447301526u, 0x1c54fdabu, 1},
    {1500027, 1447301585u, 0x1c54fdabu, 1},
    {1500028, 1447301623u, 0x1c54fdabu, 1},
    {1500029, 1447301670u, 0x1c54fdabu, 1},
    {1500030, 1447301771u, 0x1c54fdabu, 1},
    {1500031, 1447301864u, 0x1c54fdabu, 1},
    {1500032, 1447301896u, 0x1c54fdabu, 1},
    {1500033, 1447301901u, 0x1c54fdabu, 1},
    {1500034, 1447301937u, 0x1c54fdabu, 1},
    {1500035, 1447301962u, 0x1c54fdabu, 1},
    {1500036, 1447302026u, 0x1c54fdabu, 1},
    {1500037, 1447302040u, 0x1c54fdabu, 1},
    {1500038, 1447302063u, 0x1c54fdabu, 1},
    {1500039, 1447302094u, 0x1c54fdabu, 1},
    {1500040, 1447302099u, 0x1c54fdabu, 1},
    {1500041, 1447302126u, 0x1c54fdabu, 1},
    {1500042, 1447302138u, 0x1c54fdabu, 1},
    {1500043, 1447302161u, 0x1c54fdabu, 1},
    {1500044, 1447302193u, 0x1c54fdabu, 1},
    {1500045, 1447302197u, 0x1c54fdabu, 1},
    {1500046, 1447302277u, 0x1c54fdabu, 1},
    {1500047, 1447302287u, 0x1c54fdabu, 1},
    {1500048, 1447302301u, 0x1c54fdabu, 1},
    {1500049, 1447302320u, 0x1c54fdabu, 1},
    {1500050, 1447302444u, 0x1c54fdabu, 1},
    {1500051, 1447302471u, 0x1c54fdabu, 1},
    {1500052, 1447302481u, 0x1c54fdabu, 1},
    {1500053, 1447302580u, 0x1c54fdabu, 1},
    {1500054, 1447302643u, 0x1c54fdabu, 1},
    {1500055, 1447302655u, 0x1c54fdabu, 1},
    {1500056, 1447302669u, 0x1c54fdabu, 1},
    {1500057, 1447302690u, 0x1c54fdabu, 1},
    {1500058, 1447302704u, 0x1c54fdabu, 1},
    {1500059, 1447302713u, 0x1c54fdabu, 1},
    {1500060, 1447302725u, 0x1c54fdabu, 1},
    {1500061, 1447302756u, 0x1c54fdabu, 1},
    {1500062, 1447302761u, 0x1c54fdabu, 1},
    {1500063, 1447302789u, 0x1c54fdabu, 1},
    {1500064, 1447302800u, 0x1c54fdabu, 1},
    {1500065, 1447302812u, 0x1c54fdabu, 1},
    {1500066, 1447302855u, 0x1c54fdabu, 1},
    {1500067, 1447302894u, 0x1c54fdabu, 1},
    {1500068, 1447302900u, 0x1c54fdabu, 1},
    {1500069, 1447302935u, 0x1c54fdabu, 1},
    {1500070, 1447302949u, 0x1c54fdabu, 1},
    {1500071, 1447302952u, 0x1c54fdabu, 1},
    {1500072, 1447303029u, 0x1c54fdabu, 1},
    {1500073, 1447303078u, 0x1c54fdabu, 1},
    {1500074, 1447303083u, 0x1c54fdabu, 1},
    {1500075, 1447303204u, 0x1c54fdabu, 1},
    {1500076, 1447303258u, 0x1c54fdabu, 1},
    {1500077, 1447303260u, 0x1c54fdabu, 1},
    {1500078, 1447303330u, 0x1c54fdabu, 1},
    {1500079, 1447303348u, 0x1c54fdabu, 1},
    {1500080, 1447303358u, 0x1c54fdabu, 1},
    {1500081, 1447303372u, 0x1c54fdabu, 1},
    {1500082, 1447303420u, 0x1c54fdabu, 1},
    {1500083, 1447303426u, 0x1c54fdabu, 1},
    {1500084, 1447303439u, 0x1c54fdabu, 1},
    {1500085, 1447303447u, 0x1c54fdabu, 1},
    {1500086, 1447303586u, 0x1c54fdabu, 1},
    {1500087, 1447303606u, 0x1c54fdabu, 1},
    {1500088, 1447303625u, 0x1c54fdabu, 1},
    {1500089, 1447303663u, 0x1c54fdabu, 1},
    {1500090, 1447303668u, 0x1c54fdabu, 1},
    {1500091, 1447303677u, 0x1c54fdabu, 1},
    {1500092, 1447303684u, 0x1c54fdabu, 1},
    {1500093, 1447303689u, 0x1c54fdabu, 1},
    {1500094, 1447303747u, 0x1c54fdabu, 1},
    {1500095, 1447303782u, 0x1c54fdabu, 1},
    {1500096, 1447303789u, 0x1c54fdabu, 1},
    {1500097, 1447303817u, 0x1c54fdabu, 1},
    {1500098, 1447303832u, 0x1c54fdabu, 1},
    {1500099, 1447303839u, 0x1c54fdabu, 1},
    {1500100, 1447303878u, 0x1c54fdabu, 1},
    {1500101, 1447303907u, 0x1c54fdabu, 1},
    {1500102, 1447303919u, 0x1c54fdabu, 1},
    {1500103, 1447303926u, 0x1c54fdabu, 1},
    {1500104, 1447303931u, 0x1c54fdabu, 1},
    {1500105, 1447303934u, 0x1c54fdabu, 1},
    {1500106, 1447303994u, 0x1c54fdabu, 1},
    {1500107, 1447304005u, 0x1c54fdabu, 1},
    {1500108, 1447304021u, 0x1c54fdabu, 1},
    {1500109, 1447304025u, 0x1c54fdabu, 1},
    {1500110, 1447304077u, 0x1c54fdabu, 1},
    {1500111, 1447304103u, 0x1c54fdabu, 1},
    {1500112, 1447304114u, 0x1c54fdabu, 1},
    {1500113, 1447304120u, 0x1c54fdabu, 1},
    {1500114, 1447304145u, 0x1c54fdabu, 1},
    {1500115, 1447304202u, 0x1c54fdabu, 1},
    {1500116, 1447304242u, 0x1c54fdabu, 1},
    {1500117, 1447304282u, 0x1c54fdabu, 1},
    {1500118, 1447304289u, 0x1c54fdabu, 1},
    {1500119, 1447304364u, 0x1c54fdabu, 1},
    {1500120, 1447304425u, 0x1c54fdabu, 1},
    {1500121, 1447304440u, 0x1c54fdabu, 1},
    {1500122, 1447304472u, 0x1c54fdabu, 1},
    {1500123, 1447304495u, 0x1c54fdabu, 1},
    {1500124, 1447304598u, 0x1c54fdabu, 1},
    {1500125, 1447304634u, 0x1c54fdabu, 1},
    {1500126, 1447304707u, 0x1c54fdabu, 1},
    {1500127, 1447304738u, 0x1c54fdabu, 1},
    {1500128, 1447304760u, 0x1c54fdabu, 1},
    {1500129, 1447304786u, 0x1c54fdabu, 1},
    {1500130, 1447304797u, 0x1c54fdabu, 1},
    {1500131, 1447304809u, 0x1c54fdabu, 1},
    {1500132, 1447304827u, 0x1c54fdabu, 1},
    {1500133, 1447304831u, 0x1c54fdabu, 1},
    {1500134, 1447304882u, 0x1c54fdabu, 1},
    {1500135, 1447304889u, 0x1c54fdabu, 1},
    {1500136, 1447304893u, 0x1c54fdabu, 1},
    {1500137, 1447304900u, 0x1c54fdabu, 1},
    {1500138, 1447304943u, 0x1c54fdabu, 1},
    {1500139, 1447305017u, 0x1c54fdabu, 1},
    {1500140, 1447305033u, 0x1c54fdabu, 1},
    {1500141, 1447305065u, 0x1c54fdabu, 1},
    {1500142, 1447305081u, 0x1c54fdabu, 1},
    {1500143, 1447305091u, 0x1c54fdabu, 1},
    {1500144, 1447305122u, 0x1c54fdabu, 1},
    {1500145, 1447305189u, 0x1c54fdabu, 1},
    {1500146, 1447305228u, 0x1c54fdabu, 1},
    {1500147, 1447305287u, 0x1c54fdabu, 1},
    {1500148, 1447305302u, 0x1c54fdabu, 1},
    {1500149, 1447305307u, 0x1c54fdabu, 1},
    {1500150, 1447305323u, 0x1c54fdabu, 1},
    {1500151, 1447305339u, 0x1c54fdabu, 1},
    {1500152, 1447305345u, 0x1c54fdabu, 1},
    {1500153, 1447305405u, 0x1c54fdabu, 1},
    {1500154, 1447305423u, 0x1c54fdabu, 1},
    {1500155, 1447305437u, 0x1c54fdabu, 1},
    {1500156, 1447305485u, 0x1c54fdabu, 1},
    {1500157, 1447305516u, 0x1c54fdabu, 1},
    {1500158, 1447305526u, 0x1c54fdabu, 1},
    {1500159, 1447305585u, 0x1c54fdabu, 1},
    {1500160, 1447305787u, 0x1c54fdabu, 1},
    {1500161, 1447305809u, 0x1c54fdabu, 1},
    {1500162, 1447306003u, 0x1c54fdabu, 1},
    {1500163, 1447306030u, 0x1c54fdabu, 1},
    {1500164, 1447306053u, 0x1c54fdabu, 1},
    {1500165, 1447306269u, 0x1c54fdabu, 1},
    {1500166, 1447306284u, 0x1c54fdabu, 1},
    {1500167, 1447306291u, 0x1c54fdabu, 1},
    {1500168, 1447306326u, 0x1c54fdabu, 1},
    {1500169, 1447306340u, 0x1c54fdabu, 1},
    {1500170, 1447306352u, 0x1c54fdabu, 1},
    {1500171, 1447306392u, 0x1c54fdabu, 1},
    {1500172, 1447306394u, 0x1c54fdabu, 1},
    {1500173, 1447306504u, 0x1c54fdabu, 1},
    {1500174, 1447306522u, 0x1c54fdabu, 1},
    {1500175, 1447306538u, 0x1c54fdabu, 1},
    {1500176, 1447306542u, 0x1c54fdabu, 1},
    {1500177, 1447306610u, 0x1c54fdabu, 1},
    {1500178, 1447306731u, 0x1c54fdabu, 1},
    {1500179, 1447306759u, 0x1c54fdabu, 1},
    {1500180, 1447306800u, 0x1c54fdabu, 1},
    {1500181, 1447306835u, 0x1c54fdabu, 1},
    {1500182, 1447306866u, 0x1c54fdabu, 1},
    {1500183, 1447306873u, 0x1c54fdabu, 1},
    {1500184, 1447306921u, 0x1c54fdabu, 1},
    {1500185, 1447306933u, 0x1c54fdabu, 1},
    {1500186, 1447306952u, 0x1c54fdabu, 1},
    {1500187, 1447306959u, 0x1c54fdabu, 1},
    {1500188, 1447307018u, 0x1c54fdabu, 1},
    {1500189, 1447307092u, 0x1c54fdabu, 1},
    {1500190, 1447307190u, 0x1c54fdabu, 1},
    {1500191, 1447307275u, 0x1c54fdabu, 1},
    {1500192, 1447307284u, 0x1c54fdabu, 1},
    {1500193, 1447307313u, 0x1c54fdabu, 1},
    {1500194, 1447307349u, 0x1c54fdabu, 1},
    {1500195, 1447307406u, 0x1c54fdabu, 1},
    {1500196, 1447307418u, 0x1c54fdabu, 1},
    {1500197, 1447307423u, 0x1c54fdabu, 1},
    {1500198, 1447307429u, 0x1c54fdabu, 1},
    {1500199, 1447307448u, 0x1c54fdabu, 1},
    {1500200, 1447307510u, 0x1c54fdabu, 1},
    {1500201, 1447307517u, 0x1c54fdabu, 1},
    {1500202, 1447307541u, 0x1c54fdabu, 1},
    {1500203, 1447307565u, 0x1c54fdabu, 1},
    {1500204, 1447307588u, 0x1c54fdabu, 1},
    {1500205, 1447307592u, 0x1c54fdabu, 1},
    {1500206, 1447307601u, 0x1c54fdabu, 1},
    {1500207, 1447307621u, 0x1c54fdabu, 1},
    {1500208, 1447307627u, 0x1c54fdabu, 1},
    {1500209, 1447307632u, 0x1c54fdabu, 1},
    {1500210, 1447307670u, 0x1c54fdabu, 1},
    {1500211, 1447307699u, 0x1c54fdabu, 1},
    {1500212, 1447307716u, 0x1c54fdabu, 1},
    {1500213, 1447307741u, 0x1c54fdabu, 1},
    {1500214, 1447307761u, 0x1c54fdabu, 1},
    {1500215, 1447307768u, 0x1c54fdabu, 1},
    {1500216, 1447307798u, 0x1c54fdabu, 1},
    {1500217, 1447307807u, 0x1c54fdabu, 1},
    {1500218, 1447307838u, 0x1c54fdabu, 1},
    {1500219, 1447307872u, 0x1c54fdabu, 1},
    {1500220, 1447307890u, 0x1c54fdabu, 1},
    {1500221, 1447307920u, 0x1c54fdabu, 1},
    {1500222, 1447308073u, 0x1c54fdabu, 1},
    {1500223, 1447308088u, 0x1c54fdabu, 1},
    {1500224, 1447308101u, 0x1c54fdabu, 1},
    {1500225, 1447308110u, 0x1c54fdabu, 1},
    {1500226, 1447308114u, 0x1c54fdabu, 1},
    {1500227, 1447308129u, 0x1c54fdabu, 1},
    {1500228, 1447308194u, 0x1c54fdabu, 1},
    {1500229, 1447308203u, 0x1c54fdabu, 1},
    {1500230, 1447308328u, 0x1c54fdabu, 1},
    {1500231, 1447308354u, 0x1c54fdabu, 1},
    {1500232, 1447308364u, 0x1c54fdabu, 1},
    {1500233, 1447308400u, 0x1c54fdabu, 1},
    {1500234, 1447308455u, 0x1c54fdabu, 1},
    {1500235, 1447308498u, 0x1c54fdabu, 1},
    {1500236, 1447308532u, 0x1c54fdabu, 1},
    {1500237, 1447308536u, 0x1c54fdabu, 1},
    {1500238, 1447308553u, 0x1c54fdabu, 1},
    {1500239, 1447308562u, 0x1c54fdabu, 1},
    {1500240, 1447308587u, 0x1c54fdabu, 1},
    {1500241, 1447308592u, 0x1c54fdabu, 1},
    {1500242, 1447308599u, 0x1c54fdabu, 1},
    {1500243, 1447308606u, 0x1c54fdabu, 1},
    {1500244, 1447308662u, 0x1c54fdabu, 1},
    {1500245, 1447308670u, 0x1c54fdabu, 1},
    {1500246, 1447308686u, 0x1c54fdabu, 1},
    {1500247, 1447308758u, 0x1c54fdabu, 1},
    {1500248, 1447308762u, 0x1c54fdabu, 1},
    {1500249, 1447308777u, 0x1c54fdabu, 1},
    {1500250, 1447308798u, 0x1c597c1au, 1},
    {1500251, 1447308804u, 0x1c597c1au, 1},
    {1500252, 1447308814u, 0x1c597c1au, 1},
    {1500253, 1447308819u, 0x1c597c1au, 1},
    {1500254, 1447308836u, 0x1c597c1au, 1},
    {1500255, 1447308847u, 0x1c597c1au, 1},
    {1500256, 1447308867u, 0x1c597c1au, 1},
    {1500257, 1447308890u, 0x1c597c1au, 1},
    {1500258, 1447308898u, 0x1c597c1au, 1},
    {1500259, 1447308902u, 0x1c597c1au, 1},
    {1500260, 1447308967u, 0x1c597c1au, 1},
    {1500261, 1447308979u, 0x1c597c1au, 1},
    {1500262, 1447309024u, 0x1c597c1au, 1},
    {1500263, 1447309047u, 0x1c597c1au, 1},
    {1500264, 1447309108u, 0x1c597c1au, 1},
    {1500265, 1447309146u, 0x1c597c1au, 1},
    {1500266, 1447309192u, 0x1c597c1au, 1},
    {1500267, 1447309253u, 0x1c597c1au, 1},
    {1500268, 1447309273u, 0x1c597c1au, 1},
    {1500269, 1447309284u, 0x1c597c1au, 1},
    {1500270, 1447309378u, 0x1c597c1au, 1},
    {1500271, 1447309393u, 0x1c597c1au, 1},
    {1500272, 1447309472u, 0x1c597c1au, 1},
    {1500273, 1447309487u, 0x1c597c1au, 1},
    {1500274, 1447309619u, 0x1c597c1au, 1},
    {1500275, 1447309670u, 0x1c597c1au, 1},
    {1500276, 1447309690u, 0x1c597c1au, 1},
    {1500277, 1447309730u, 0x1c597c1au, 1},
    {1500278, 1447309769u, 0x1c597c1au, 1},
    {1500279, 1447309795u, 0x1c597c1au, 1},
    {1500280, 1447309804u, 0x1c597c1au, 1},
    {1500281, 1447309812u, 0x1c597c1au, 1},
    {1500282, 1447309824u, 0x1c597c1au, 1},
    {1500283, 1447309837u, 0x1c597c1au, 1},
    {1500284, 1447309915u, 0x1c597c1au, 1},
    {1500285, 1447309923u, 0x1c597c1au, 1},
    {1500286, 1447309926u, 0x1c597c1au, 1},
    {1500287, 1447309941u, 0x1c597c1au, 1},
    {1500288, 1447309995u, 0x1c597c1au, 1},
    {1500289, 1447310021u, 0x1c597c1au, 1},
    {1500290, 1447310042u, 0x1c597c1au, 1},
    {1500291, 1447310162u, 0x1c597c1au, 1},
    {1500292, 1447310177u, 0x1c597c1au, 1},
    {1500293, 1447310201u, 0x1c597c1au, 1},
    {1500294, 1447310209u, 0x1c597c1au, 1},
    {1500295, 1447310220u, 0x1c597c1au, 1},
    {1500296, 1447310228u, 0x1c597c1au, 1},
    {1500297, 1447310235u, 0x1c597c1au, 1},
    {1500298, 1447310256u, 0x1c597c1au, 1},
    {1500299, 1447310341u, 0x1c597c1au, 1},
    {1500300, 1447310370u, 0x1c597c1au, 1},
    {1500301, 1447310382u, 0x1c597c1au, 1},
    {1500302, 1447310457u, 0x1c597c1au, 1},
    {1500303, 1447310466u, 0x1c597c1au, 1},
    {1500304, 1447310475u, 0x1c597c1au, 1},
    {1500305, 1447310480u, 0x1c597c1au, 1},
    {1500306, 1447310503u, 0x1c597c1au, 1},
    {1500307, 1447310580u, 0x1c597c1au, 1},
    {1500308, 1447310637u, 0x1c597c1au, 1},
    {1500309, 1447310641u, 0x1c597c1au, 1},
    {1500310, 1447310650u, 0x1c597c1au, 1},
    {1500311, 1447310736u, 0x1c597c1au, 1},
    {1500312, 1447310758u, 0x1c597c1au, 1},
    {1500313, 1447310765u, 0x1c597c1au, 1},
    {1500314, 1447310802u, 0x1c597c1au, 1},
    {1500315, 1447310825u, 0x1c597c1au, 1},
    {1500316, 1447310846u, 0x1c597c1au, 1},
    {1500317, 1447310881u, 0x1c597c1au, 1},
    {1500318, 1447310921u, 0x1c597c1au, 1},
    {1500319, 1447310982u, 0x1c597c1au, 1},
    {1500320, 1447310990u, 0x1c597c1au, 1},
    {1500321, 1447311002u, 0x1c597c1au, 1},
    {1500322, 1447311006u, 0x1c597c1au, 1},
    {1500323, 1447311016u, 0x1c597c1au, 1},
    {1500324, 1447311026u, 0x1c597c1au, 1},
    {1500325, 1447337253u, 0x1c597c1au, 1},
    {1500326, 1447342887u, 0x1c597c1au, 1},
    {1500327, 1447342952u, 0x1c597c1au, 1},
    {1500328, 1447342972u, 0x1c597c1au, 1},
    {1500329, 1447342996u, 0x1c597c1au, 1},
    {1500330, 1447343022u, 0x1c597c1au, 1},
    {1500331, 1447343032u, 0x1c597c1au, 1},
    {1500332, 1447343115u, 0x1c597c1au, 1},
    {1500333, 1447343135u, 0x1c597c1au, 1},
    {1500334, 1447343148u, 0x1c597c1au, 1},
    {1500335, 1447343152u, 0x1c597c1au, 1},
    {1500336, 1447343153u, 0x1c597c1au, 1},
    {1500337, 1447343167u, 0x1c597c1au, 1},
    {1500338, 1447343173u, 0x1c597c1au, 1},
    {1500339, 1447343191u, 0x1c597c1au, 1},
    {1500340, 1447343239u, 0x1c597c1au, 1},
    {1500341, 1447343254u, 0x1c597c1au, 1},
    {1500342, 1447343264u, 0x1c597c1au, 1},
    {1500343, 1447343323u, 0x1c597c1au, 1},
    {1500344, 1447343330u, 0x1c597c1au, 1},
    {1500345, 1447343380u, 0x1c597c1au, 1},
    {1500346, 1447343432u, 0x1c597c1au, 1},
    {1500347, 1447343437u, 0x1c597c1au, 1},
    {1500348, 1447343491u, 0x1c597c1au, 1},
    {1500349, 1447343513u, 0x1c597c1au, 1},
    {1500350, 1447343533u, 0x1c597c1au, 1},
    {1500351, 1447343539u, 0x1c597c1au, 1},
    {1500352, 1447343581u, 0x1c597c1au, 1},
    {1500353, 1447343591u, 0x1c597c1au, 1},
    {1500354, 1447343626u, 0x1c597c1au, 1},
    {1500355, 1447343656u, 0x1c597c1au, 1},
    {1500356, 1447343666u, 0x1c597c1au, 1},
    {1500357, 1447343733u, 0x1c597c1au, 1},
    {1500358, 1447343744u, 0x1c597c1au, 1},
    {1500359, 1447343786u, 0x1c597c1au, 1},
    {1500360, 1447343793u, 0x1c597c1au, 1},
    {1500361, 1447343813u, 0x1c597c1au, 1},
    {1500362, 1447343835u, 0x1c597c1au, 1},
    {1500363, 1447343894u, 0x1c597c1au, 1},
    {1500364, 1447343912u, 0x1c597c1au, 1},
    {1500365, 1447343944u, 0x1c597c1au, 1},
    {1500366, 1447343957u, 0x1c597c1au, 1},
    {1500367, 1447344149u, 0x1c597c1au, 1},
    {1500368, 1447344194u, 0x1c597c1au, 1},
    {1500369, 1447344244u, 0x1c597c1au, 1},
    {1500370, 1447344265u, 0x1c597c1au, 1},
    {1500371, 1447344300u, 0x1c597c1au, 1},
    {1500372, 1447344309u, 0x1c597c1au, 1},
    {1500373, 1447344405u, 0x1c597c1au, 1},
    {1500374, 1447344420u, 0x1c597c1au, 1},
    {1500375, 1447344476u, 0x1c597c1au, 1},
    {1500376, 1447344489u, 0x1c597c1au, 1},
    {1500377, 1447344503u, 0x1c597c1au, 1},
    {1500378, 1447344510u, 0x1c597c1au, 1},
    {1500379, 1447344601u, 0x1c597c1au, 1},
    {1500380, 1447344614u, 0x1c597c1au, 1},
    {1500381, 1447344665u, 0x1c597c1au, 1},
    {1500382, 1447344683u, 0x1c597c1au, 1},
    {1500383, 1447344747u, 0x1c597c1au, 1},
    {1500384, 1447344758u, 0x1c597c1au, 1},
    {1500385, 1447344762u, 0x1c597c1au, 1},
    {1500386, 1447344773u, 0x1c597c1au, 1},
    {1500387, 1447344857u, 0x1c597c1au, 1},
    {1500388, 1447344868u, 0x1c597c1au, 1},
    {1500389, 1447344926u, 0x1c597c1au, 1},
    {1500390, 1447344936u, 0x1c597c1au, 1},
    {1500391, 1447344948u, 0x1c597c1au, 1},
    {1500392, 1447344955u, 0x1c597c1au, 1},
    {1500393, 1447344959u, 0x1c597c1au, 1},
    {1500394, 1447344966u, 0x1c597c1au, 1},
    {1500395, 1447345006u, 0x1c597c1au, 1},
    {1500396, 1447345025u, 0x1c597c1au, 1},
    {1500397, 1447345039u, 0x1c597c1au, 1},
    {1500398, 1447345064u, 0x1c597c1au, 1},
    {1500399, 1447345075u, 0x1c597c1au, 1},
    {1500400, 1447345080u, 0x1c597c1au, 1},
    {1500401, 1447345084u, 0x1c597c1au, 1},
    {1500402, 1447345094u, 0x1c597c1au, 1},
    {1500403, 1447345099u, 0x1c597c1au, 1},
    {1500404, 1447345101u, 0x1c597c1au, 1},
    {1500405, 1447345118u, 0x1c597c1au, 1},
    {1500406, 1447345123u, 0x1c597c1au, 1},
    {1500407, 1447345127u, 0x1c597c1au, 1},
    {1500408, 1447345142u, 0x1c597c1au, 1},
    {1500409, 1447345154u, 0x1c597c1au, 1},
    {1500410, 1447345188u, 0x1c597c1au, 1},
    {1500411, 1447345218u, 0x1c597c1au, 1},
    {1500412, 1447345226u, 0x1c597c1au, 1},
    {1500413, 1447345244u, 0x1c597c1au, 1},
    {1500414, 1447345284u, 0x1c597c1au, 1},
    {1500415, 1447345289u, 0x1c597c1au, 1},
    {1500416, 1447345294u, 0x1c597c1au, 1},
    {1500417, 1447345307u, 0x1c597c1au, 1},
    {1500418, 1447345311u, 0x1c597c1au, 1},
    {1500419, 1447345313u, 0x1c597c1au, 1},
    {1500420, 1447345318u, 0x1c597c1au, 1},
    {1500421, 1447345331u, 0x1c597c1au, 1},
    {1500422, 1447345338u, 0x1c597c1au, 1},
    {1500423, 1447345347u, 0x1c597c1au, 1},
    {1500424, 1447345404u, 0x1c597c1au, 1},
    {1500425, 1447345429u, 0x1c597c1au, 1},
    {1500426, 1447345497u, 0x1c597c1au, 1},
    {1500427, 1447345610u, 0x1c597c1au, 1},
    {1500428, 1447345667u, 0x1c597c1au, 1},
    {1500429, 1447345673u, 0x1c597c1au, 1},
    {1500430, 1447345786u, 0x1c597c1au, 1},
    {1500431, 1447345826u, 0x1c597c1au, 1},
    {1500432, 1447345832u, 0x1c597c1au, 1},
    {1500433, 1447345848u, 0x1c597c1au, 1},
    {1500434, 1447345855u, 0x1c597c1au, 1},
    {1500435, 1447345858u, 0x1c597c1au, 1},
    {1500436, 1447345884u, 0x1c597c1au, 1},
    {1500437, 1447345902u, 0x1c597c1au, 1},
    {1500438, 1447345936u, 0x1c597c1au, 1},
    {1500439, 1447345971u, 0x1c597c1au, 1},
    {1500440, 1447346025u, 0x1c597c1au, 1},
    {1500441, 1447346058u, 0x1c597c1au, 1},
    {1500442, 1447346064u, 0x1c597c1au, 1},
    {1500443, 1447346087u, 0x1c597c1au, 1},
    {1500444, 1447346096u, 0x1c597c1au, 1},
    {1500445, 1447346134u, 0x1c597c1au, 1},
    {1500446, 1447346150u, 0x1c597c1au, 1},
    {1500447, 1447346310u, 0x1c597c1au, 1},
    {1500448, 1447346330u, 0x1c597c1au, 1},
    {1500449, 1447346378u, 0x1c597c1au, 1},
    {1500450, 1447346441u, 0x1c597c1au, 1},
    {1500451, 1447346453u, 0x1c597c1au, 1},
    {1500452, 1447346524u, 0x1c597c1au, 1},
    {1500453, 1447346545u, 0x1c597c1au, 1},
    {1500454, 1447346551u, 0x1c597c1au, 1},
    {1500455, 1447346560u, 0x1c597c1au, 1},
    {1500456, 1447346569u, 0x1c597c1au, 1},
    {1500457, 1447346577u, 0x1c597c1au, 1},
    {1500458, 1447346590u, 0x1c597c1au, 1},
    {1500459, 1447346601u, 0x1c597c1au, 1},
    {1500460, 1447346609u, 0x1c597c1au, 1},
    {1500461, 1447346614u, 0x1c597c1au, 1},
    {1500462, 1447346624u, 0x1c597c1au, 1},
    {1500463, 1447346627u, 0x1c597c1au, 1},
    {1500464, 1447346639u, 0x1c597c1au, 1},
    {1500465, 1447346645u, 0x1c597c1au, 1},
    {1500466, 1447346704u, 0x1c597c1au, 1},
    {1500467, 1447346734u, 0x1c597c1au, 1},
    {1500468, 1447346742u, 0x1c597c1au, 1},
    {1500469, 1447346750u, 0x1c597c1au, 1},
    {1500470, 1447346785u, 0x1c597c1au, 1},
    {1500471, 1447346793u, 0x1c597c1au, 1},
    {1500472, 1447346804u, 0x1c597c1au, 1},
    {1500473, 1447346829u, 0x1c597c1au, 1},
    {1500474, 1447346843u, 0x1c597c1au, 1},
    {1500475, 1447346866u, 0x1c597c1au, 1},
    {1500476, 1447346870u, 0x1c597c1au, 1},
    {1500477, 1447346889u, 0x1c597c1au, 1},
    {1500478, 1447346899u, 0x1c597c1au, 1},
    {1500479, 1447346916u, 0x1c597c1au, 1},
    {1500480, 1447346945u, 0x1c597c1au, 1},
    {1500481, 1447346954u, 0x1c597c1au, 1},
    {1500482, 1447346964u, 0x1c597c1au, 1},
    {1500483, 1447347003u, 0x1c597c1au, 1},
    {1500484, 1447347013u, 0x1c597c1au, 1},
    {1500485, 1447347084u, 0x1c597c1au, 1},
    {1500486, 1447347094u, 0x1c597c1au, 1},
    {1500487, 1447347110u, 0x1c597c1au, 1},
    {1500488, 1447347119u, 0x1c597c1au, 1},
    {1500489, 1447347143u, 0x1c597c1au, 1},
    {1500490, 1447347167u, 0x1c597c1au, 1},
    {1500491, 1447347173u, 0x1c597c1au, 1},
    {1500492, 1447347181u, 0x1c597c1au, 1},
    {1500493, 1447347197u, 0x1c597c1au, 1},
    {1500494, 1447347235u, 0x1c597c1au, 1},
    {1500495, 1447347248u, 0x1c597c1au, 1},
    {1500496, 1447347260u, 0x1c597c1au, 1},
    {1500497, 1447347311u, 0x1c597c1au, 1},
    {1500498, 1447347322u, 0x1c597c1au, 1},
    {1500499, 1447347395u, 0x1c597c1au, 1},
    {1500500, 1447347431u, 0x1c6fdb20u, 1},
    {1500501, 1447347469u, 0x1c6fdb20u, 1},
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
    // asserted from 1,500,001: a height between retargets needs only the block before it
    check_run(LEGACY_VEC,     sizeof(LEGACY_VEC) / sizeof(LEGACY_VEC[0]),         2, "Legacy");
}

// arg: when an algorithm has gone `gap` blocks without a block, DigiShield makes its target easier once per
// block past the expected spacing. On testnet each easier step stops at powLimit, so a long gap cannot
// overflow the 256-bit target and come out harder; on mainnet the loop is unchanged. Reached through
// GetNextWorkRequired, the entry point block validation and the miner call, with the real network params.
BOOST_AUTO_TEST_CASE(arg_digishield_easier_steps_stop_at_pow_limit_on_testnet)
{
    // A chain at 45 s spacing whose only scrypt block, with target start_bits, lies `gap` blocks below the tip.
    // At that spacing the global term is the identity, so the result is start_bits after gap - 5 easier steps.
    auto next_scrypt_target = [](const Consensus::Params& params, int tip_height, int gap, unsigned int start_bits, int spacing = 45) {
        const int len{gap + 100}; // more than the 60-block averaging window behind the scrypt block
        std::vector<CBlockIndex> idx(len);
        for (int i = 0; i < len; ++i) {
            idx[i].pprev = i ? &idx[i - 1] : nullptr;
            idx[i].nHeight = tip_height - (len - 1) + i;
            idx[i].nTime = 1700000000 + spacing * i;
            idx[i].nBits = start_bits;
            idx[i].nVersion = GetVersionForAlgo(idx[i].nHeight == tip_height - gap ? ALGO_SCRYPT : ALGO_SHA256D);
            if (idx[i].pprev) {
                for (unsigned a = 0; a < NUM_ALGOS_IMPL; ++a) idx[i].lastAlgoBlocks[a] = idx[i].pprev->lastAlgoBlocks[a];
            }
            idx[i].lastAlgoBlocks[idx[i].GetAlgo()] = &idx[i];
        }
        CBlockHeader next;
        next.nVersion = GetVersionForAlgo(ALGO_SCRYPT);
        next.nTime = idx.back().nTime + 45; // on time, so testnet's minimum-difficulty rule does not apply
        return GetNextWorkRequired(&idx.back(), &next, params, ALGO_SCRYPT);
    };
    // The loop written out: with cap, each easier step stops at powLimit (DigiByte's loop); without, a step
    // can overflow and only the end result is held to powLimit (the v14 loop).
    auto loop_target = [](const Consensus::Params& params, int gap, unsigned int start_bits, bool cap) {
        const arith_uint256 limit{UintToArith256(params.powLimit)};
        arith_uint256 bn;
        bn.SetCompact(start_bits);
        for (int i = 0; i < gap - 5; ++i) {
            bn *= 100 + params.nLocalDifficultyAdjustment;
            bn /= 100;
            if (cap && bn > limit) {
                bn = limit;
                break;
            }
        }
        if (bn > limit) bn = limit;
        return bn.GetCompact();
    };

    const auto test_params{CreateChainParams(*m_node.args, ChainType::TESTNET)->GetConsensus()};
    const auto main_params{CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus()};
    for (const auto* p : {&test_params, &main_params}) {
        BOOST_REQUIRE_EQUAL(p->nPowTargetSpacingV2, 45); // the identity global term above needs these
        BOOST_REQUIRE_EQUAL(p->nAveragingInterval, 10);
    }
    const int main_tip{main_params.nBIP146Height + 100000}; // in mainnet's DigiShield era
    BOOST_REQUIRE(main_tip + 1 < main_params.nVerusSwapHeight);

    // Two starting targets: powLimit, and 2^188, a harder one. Measured with this loop: from powLimit the
    // overflow first shows at gap 335 on testnet and at no gap up to 2,100 on mainnet; from 2^188 it shows
    // on mainnet from gap 1,959.
    struct Net { const Consensus::Params* params; int tip; bool cap; };
    for (const Net& net : {Net{&test_params, 5000, true}, Net{&main_params, main_tip, false}}) {
        for (const unsigned int start : {UintToArith256(net.params->powLimit).GetCompact(), arith_uint256{arith_uint256{1} << 188}.GetCompact()}) {
            int wrong{0}, overflow_shows{0};
            for (int gap = 6; gap <= 2100; ++gap) {
                const unsigned int got{next_scrypt_target(*net.params, net.tip, gap, start)};
                if (got != loop_target(*net.params, gap, start, net.cap)) {
                    if (!wrong) BOOST_TEST_MESSAGE((net.cap ? "testnet" : "mainnet") << " start " << start << ": first wrong gap " << gap);
                    ++wrong;
                }
                if (loop_target(*net.params, gap, start, true) != loop_target(*net.params, gap, start, false)) ++overflow_shows;
            }
            BOOST_CHECK_MESSAGE(wrong == 0, (net.cap ? "testnet" : "mainnet") << " start " << start << ": " << wrong << " gaps");
            BOOST_TEST_MESSAGE((net.cap ? "testnet" : "mainnet") << " start " << start << ": overflow shows at " << overflow_shows << " gaps");
            if (start != UintToArith256(net.params->powLimit).GetCompact() || net.cap) {
                // control: in these cases capped and uncapped differ at some gap, so the check above can fail
                BOOST_CHECK_GT(overflow_shows, 0);
            }
        }
    }

    // The cap acts on easier steps only. Blocks 90 s apart (slow, yet not late enough for testnet's
    // minimum-difficulty rule) push the global term above powLimit; a gap under 5 then gives harder steps,
    // which bring the target back down. Testnet's result must equal its result with the cap off.
    Consensus::Params test_uncapped{test_params};
    test_uncapped.fCapEasierStepsAtPowLimit = false;
    const unsigned int test_limit{UintToArith256(test_params.powLimit).GetCompact()};
    int harder_differs{0}, below_limit{0};
    for (int gap = 1; gap <= 5; ++gap) {
        const unsigned int capped{next_scrypt_target(test_params, 5000, gap, test_limit, 90)};
        const unsigned int uncapped{next_scrypt_target(test_uncapped, 5000, gap, test_limit, 90)};
        if (capped != uncapped) ++harder_differs;
        if (uncapped != test_limit) ++below_limit;
    }
    BOOST_CHECK_EQUAL(harder_differs, 0);
    BOOST_CHECK_GT(below_limit, 0); // control: some harder results land below powLimit, where a cap on harder steps would show
}

BOOST_AUTO_TEST_SUITE_END()
