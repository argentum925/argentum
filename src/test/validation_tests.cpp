// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <chainparams.h>
#include <consensus/amount.h>
#include <consensus/merkle.h>
#include <core_io.h>
#include <hash.h>
#include <net.h>
#include <signet.h>
#include <uint256.h>
#include <util/chaintype.h>
#include <validation.h>

#include <string>

#include <test/util/setup_common.h>

#include <boost/test/unit_test.hpp>

BOOST_FIXTURE_TEST_SUITE(validation_tests, TestingSetup)

// arg: Argentum's BELOW-fork (pre-DigitalSilver) block subsidy — a pure function of height (and, in the
// random window, the previous block hash); no Bitcoin-style halving. Schedule (GetBlockSubsidy below
// nDigitalSilverHeight):
//   h == 1                 -> 200,000 ARG premine
//   2 <= h < 500           -> 0
//   500 <= h < 1000        -> 1 ARG
//   1000 <= h < 1500       -> 2 ARG
//   1500 <= h <= nStartAuxPow -> random 1..5 ARG, MT-seeded from prevHash
//   h > nStartAuxPow        -> flat 3 ARG
// The post-fork DigitalSilver step schedule (>= nDigitalSilverHeight) is covered by
// digitalsilver_subsidy_test below.
static void TestBlockSubsidyArgentum(const Consensus::Params& consensusParams)
{
    const int nStartAuxPow = consensusParams.nStartAuxPow;

    // Height 1: the 200,000 ARG premine.
    BOOST_CHECK_EQUAL(GetBlockSubsidy(1, consensusParams), 200000 * COIN);

    // The fixed pre-auxpow ramp only exists when nStartAuxPow reaches into it
    // (mainnet/testnet); on regtest nStartAuxPow == 1 so heights >= 2 are flat.
    if (nStartAuxPow >= 1500) {
        BOOST_CHECK_EQUAL(GetBlockSubsidy(2, consensusParams), 0);
        BOOST_CHECK_EQUAL(GetBlockSubsidy(499, consensusParams), 0);
        BOOST_CHECK_EQUAL(GetBlockSubsidy(500, consensusParams), 1 * COIN);
        BOOST_CHECK_EQUAL(GetBlockSubsidy(999, consensusParams), 1 * COIN);
        BOOST_CHECK_EQUAL(GetBlockSubsidy(1000, consensusParams), 2 * COIN);
        BOOST_CHECK_EQUAL(GetBlockSubsidy(1499, consensusParams), 2 * COIN);

        // Random window [1500, nStartAuxPow]: always 1..5 ARG, deterministic in
        // (height, prevHash). Both fixed prevHashes give seed 0: the seed comes from characters
        // that are zero in them. The known answers in the next case use real seeds.
        const uint256 prevA{uint256S("0x00000000000000000000000000000000000000000000000000000000abcdef12")};
        const uint256 prevB{uint256S("0x0000000000000000000000000000000000000000000000000000000034567890")};
        for (int h : {1500, 1000000, nStartAuxPow}) {
            const CAmount sA = GetBlockSubsidy(h, consensusParams, prevA);
            const CAmount sB = GetBlockSubsidy(h, consensusParams, prevB);
            BOOST_CHECK(sA >= 1 * COIN && sA <= 5 * COIN);
            BOOST_CHECK(sB >= 1 * COIN && sB <= 5 * COIN);
            // Determinism: same height + same prevHash => same subsidy.
            BOOST_CHECK_EQUAL(sA, GetBlockSubsidy(h, consensusParams, prevA));
        }
    }

    // Post-auxpow, below nDigitalSilverHeight: flat 3 ARG.
    BOOST_CHECK_EQUAL(GetBlockSubsidy(nStartAuxPow + 1, consensusParams), 3 * COIN);
    BOOST_CHECK_EQUAL(GetBlockSubsidy(nStartAuxPow + 1000000, consensusParams), 3 * COIN);
}

BOOST_AUTO_TEST_CASE(block_subsidy_test)
{
    // Every height exercised below is under each net's nDigitalSilverHeight (main 7,300,000; regtest
    // parked), so this covers the legacy path only. The forward schedule is digitalsilver_subsidy_test.
    TestBlockSubsidyArgentum(CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus());    // pre-auxpow ramp + random window + flat tail
    TestBlockSubsidyArgentum(CreateChainParams(*m_node.args, ChainType::REGTEST)->GetConsensus()); // nStartAuxPow == 1: premine then flat
}

// arg: known answers for the random window, from the real chain. Each row is a mainnet block with one
// transaction, so it carried no fees: height, previous block hash, the coins its coinbase paid. The
// draw is boost::mt19937, seeded from seven characters of the previous block hash and mapped to
// 1..100000 by boost::uniform_int. Five brackets turn the draw into 1 to 5 coins. The range checks
// above accept every seed and every mapping that stays in range. These rows pin 48 seeds.
BOOST_AUTO_TEST_CASE(block_subsidy_random_window_known_answers)
{
    const Consensus::Params params{CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus()};
    struct Row {
        int height;
        const char* prev_hash;
        int coins;
    };
    static const Row ROWS[]{
        {1500, "93b326f483d867284cd1f7976e50b3386f63f1903e9a4e9e7d25e69233a389fd", 5},
        {1501, "a256bf3730193c4082b047c24dd17778af2890f77e04af8ce75c6c0a376497c6", 3},
        {13632, "31a89b7f98ede16065841522cbd05c32ce402c6d6e4c9ab30f2cd5902c387557", 2},
        {20785, "eb00edfa8f5c2adc9f984e3b499ca74120743fa6ca8f08919af2dcdd82c43010", 1},
        {66323, "69f403db0f2dd36ef3da6c9c864f7b5fbe33dcf44942ddab968c93b9b91d84c4", 2},
        {119155, "f78d9e41116dca00fcd8dfdd4b31f8c2141dcc4f65b004225336ff4ea2b00af3", 4},
        {154899, "a92968574b307c6911ad76a13914f6e1843ff902fa463787a2e2ff9bf9f45d95", 3},
        {252438, "0daca0e4512dc9ef7e8ac27b5e6c15b1c9b97fc129941cbff0d0a0aac6007879", 4},
        {262301, "241c6ea3b433f83a5581106780cb269851fdfaa6e8107e2920792f5d7e6f8163", 1},
        {332364, "f081ae95bcec4c2d99403cb862f6a7324c52a9f99802285c3200e7895c8fd329", 5},
        {397511, "31e4d5b89e8be568e7f36d0a5c352fad9c5f84abedc9b6951e3c61fbbb5a0a92", 4},
        {429167, "b34ffd055c3f0c77c0d7e5bd1f946b181422b1062268a91b1b157870c0b6d253", 3},
        {441043, "4c1543cd6ae1cdab18d1a32232de252b54ede8b9ca19a8728c19352809850895", 1},
        {497225, "13d181a8aca9ec3845427ff10afa5bf6af60881b2ed1ec8fea36f2354180711c", 4},
        {513340, "64bb879fe85595b4e74959ef22f88b93612ce3f9a1a06643858035b220a2af5c", 2},
        {541109, "497fc244cb4ffbb15b0ef8dba2a57ce3170e3323e5e5da2d87e050dc1d566253", 5},
        {643355, "c9cff47c82d98a2306f14d9016b45cabdc383e1acbfdaf132c5f877ad0f474ce", 3},
        {659885, "7224cce8d5cfbfbd0478d209eaa1da1c5bf0440c0f41ae5f8d48e1f7fc2b2218", 1},
        {805526, "34f2a024d6996905b36b975f27d070976af2b70f2276d60480ccd07f06b02ca5", 2},
        {809800, "2222841842cf1ac1f85733d1299e84ed18ff264858be1a00d4f6d183660a8215", 1},
        {833116, "c9e24ca86059b8f3917e0e129a50a11d809ed1448882164b8bea19f25ec96ea9", 4},
        {913136, "f56de6c7d67bee305dcbffb3250d0f93f5d078590ebf9ef6fa6e3b995e2b96c0", 2},
        {918188, "5ee4073c8cd64120a7f7022880cc9a621e852dd868a2f6e6956689d2223510ba", 5},
        {1027633, "c2d11b066c387cb0d22af7695128225f8ed41343cbc42903e95ed71d8ca2c4b0", 1},
        {1054857, "4da9e7bd81de758459beabda48b904ad8fc018c814c407b3283d9ab440a705d5", 3},
        {1099747, "2327de1500c4617d2304bf7bffe1f295c4e4b5713841b710f92967f6c0e829d1", 3},
        {1120716, "9d4df998aaabb22bf3a4073efe7467eb4aeec10f5204a3271d8cf6ca845d49c2", 4},
        {1160470, "102de05121f863569aa196ab9ed08664f46243eeef5a86cdc65d806aaa45d284", 1},
        {1171009, "3a0d523fe79f08d5de283e22e8c9d36c802907a681ccf8f9ea6814eaa89507e8", 2},
        {1202727, "9ec0db6fb19178eea8405c8481db650efad53c1b1dcc239d47058ef1c785a2e9", 5},
        {1207476, "dbbff69a49034528065aa2f476f10ff12b485496710078568dcf73936537e915", 3},
        {1248688, "b69aef126d6ed4b548f2b8d229c38863308730867dbb70f17b134ab8cf03ad0b", 4},
        {1318818, "7ea147ce720b1f3b266754a41df1bc9f18b0dd69153590bdb6224b51f1367da1", 2},
        {1319519, "c110176122f0526c936191d9811e6fb0122f1540ff7ccb1a9d2483258cdceb42", 5},
        {1483138, "1352be82a4a9fd927eb4006bbf66dea09ecc8deb8565e6cf7ffe9ba1d4134b21", 5},
        {1824999, "752605aedd9cc7252dff2e8d1d9da49fa8e290989910cc32f174aea441943a51", 5},
        {1825000, "56c5c424bd6bd6a4f1dc99be8780eb117178a0664384de45fb3468020d9ec09f", 2},
    };
    // The draws on both sides of every bracket limit, the lowest and the highest draw, and a block
    // whose first draw was above the range, so that the generator was asked again.
    static const Row EDGES[]{
        {78092, "fe909cbdeaf0308e393a46c32a6f67ee87181f3b5bb110f764574fe1e71a2991", 1},  // draw 1
        {39909, "4e76189de58c9cc084edefda6d8339717a88145e7c06bb8e5bfdcb03872e058a", 1},  // 19999
        {28048, "f09fd2926215a1d3fa97e287b3ed543250756386efefaff06fbdba88d483a542", 2},  // 20000
        {95591, "2e92c57e2b800eb0e26ee9865fa732cc144a20afee74edfe6726a10a4197bb4f", 2},  // 39999
        {189060, "7c4cf60024cb12985f1594d513688152d62abe34c8b6fe3294bd87efb0ca9508", 3}, // 40000
        {56156, "c4911f7899e3241b7264cd7c5608333315b2f5c30c05afb8a47df0f6fcda451c", 3},  // 59999
        {93518, "1f6b42744781885d48ed62f9192359961a4f5d1a913bb3d731f48705fd6cbd78", 4},  // 60000
        {34735, "622e2ed35bfc60bdc7b115e0e67d6604e82316794d3ac70d65b1115cfa7b2c9a", 4},  // 79999
        {77445, "53104e61254967c4c7e8c99c3153a1d5620d17964cbfeaa61d5dde3e1dcc493b", 5},  // 80000
        {229434, "de2b94209c5f0a6ab6e9dd1430075e303199cfb752883036ce61f5ad6bd886e4", 5}, // 100000
        {13340, "6d9d3f4b21d87210e338567112c55439a8394e8e288cd47a7a34d8a63dfe40e8", 1},  // drawn twice: 19122
    };
    // The blocks next to the range. 1499 paid the fixed 2 coins, where a draw would give 5.
    // 1,825,001 paid the flat 3 coins, where a draw would give 2.
    static const Row OUTSIDE[]{
        {1499, "370538f1e8c53a90ce1bef2cdb89ea654f8aee01e69d5c5b5b1234a12cd164a5", 2},
        {1825001, "7c85b1842fdc312131a937d79b47e249b59c698daf201d571d3cc23e29452e63", 3},
    };
    auto check = [&](const Row& row) {
        const CAmount paid{GetBlockSubsidy(row.height, params, uint256S(row.prev_hash))};
        BOOST_CHECK_MESSAGE(paid == row.coins * COIN,
                            "block " << row.height << " must pay " << row.coins * COIN << ", not " << paid);
    };
    int rows_with[6]{};
    for (const Row& row : ROWS) {
        check(row);
        BOOST_REQUIRE(row.coins >= 1 && row.coins <= 5);
        ++rows_with[row.coins];
    }
    for (const Row& row : EDGES) check(row);
    for (const Row& row : OUTSIDE) check(row);
    // every outcome of the draw has at least seven rows in the first table
    for (int coins = 1; coins <= 5; ++coins) BOOST_CHECK_GE(rows_with[coins], 7);
}

// arg: DigitalSilver economics — the forward step schedule active at height >= nDigitalSilverHeight.
// Synthetic params (a fork height H well above nStartAuxPow, mainnet bootstrap/step lengths); asserts
// continuity with the legacy flat-3 just below H, then every step boundary, then the perpetual floor.
BOOST_AUTO_TEST_CASE(digitalsilver_subsidy_test)
{
    Consensus::Params p = CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus();
    const int H    = 3000000;            // representative fork height (> nStartAuxPow = 1,825,000)
    const int boot = 350000;             // mainnet bootstrap length (half a year @ 45s)
    const int step = 700000;             // mainnet step length (about 1 yr @ 45s)
    p.nDigitalSilverHeight = H;
    p.nDsBootstrapBlocks   = boot;
    p.nDsStepBlocks        = step;

    // Continuity: legacy flat-3 just below the fork, and bootstrap 3.0 at/after it (no discontinuity).
    BOOST_CHECK_EQUAL(GetBlockSubsidy(H - 1, p), 3 * COIN);            // legacy flat-3 (H-1 > nStartAuxPow)
    BOOST_CHECK_EQUAL(GetBlockSubsidy(H,     p), 3 * COIN);            // bootstrap == 3.0 (== 300000000)
    BOOST_CHECK_EQUAL(GetBlockSubsidy(H + boot - 1, p), 3 * COIN);     // last bootstrap block, still 3.0

    // The 4 explicit steps (each `step` blocks); check the first and last block of each step.
    const CAmount expect[4] = {2 * COIN, 150000000, 100000000, 50000000}; // 2.0/1.5/1.0/0.5
    for (int s = 0; s < 4; ++s) {
        BOOST_CHECK_EQUAL(GetBlockSubsidy(H + boot + s * step,            p), expect[s]); // first block of step s+1
        BOOST_CHECK_EQUAL(GetBlockSubsidy(H + boot + s * step + step - 1, p), expect[s]); // last block of step s+1
    }

    // Perpetual floor 0.25 ARG from the 5th step onward, forever.
    const int floorStart = H + boot + 4 * step;
    BOOST_CHECK_EQUAL(GetBlockSubsidy(floorStart,                p), 25000000);  // first floor block
    BOOST_CHECK_EQUAL(GetBlockSubsidy(floorStart + 10000000,     p), 25000000);  // far into the tail

    // The forward helper's defensive guard (n < 0 -> 0); never hit via the GetBlockSubsidy gate.
    BOOST_CHECK_EQUAL(GetDigitalSilverSubsidy(H - 1, p), 0);

    // Above H the schedule is height-only — independent of prevHash (no MT-random above the fork).
    const uint256 anyPrev{uint256S("0x00000000000000000000000000000000000000000000000000000000abcdef12")};
    BOOST_CHECK_EQUAL(GetBlockSubsidy(H + boot, p, anyPrev), 2 * COIN);
}

// arg: the SHIPPED mainnet schedule, asserted on the real parameters and heights. Pinned deliberately:
// changing a shipped mainnet schedule value must fail a test, not pass silently.
BOOST_AUTO_TEST_CASE(digitalsilver_mainnet_schedule_test)
{
    const Consensus::Params mn = CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus();
    BOOST_CHECK_EQUAL(mn.nDigitalSilverHeight, 7300000);
    BOOST_CHECK_EQUAL(mn.nDsBootstrapBlocks, 350000);
    BOOST_CHECK_EQUAL(mn.nDsStepBlocks, 700000);

    // The first and last block of each regime, at the real heights.
    const std::pair<int, CAmount> expect[] = {
        {7299999, 3 * COIN}, {7300000, 3 * COIN}, {7649999, 3 * COIN}, // legacy flat 3, then the bootstrap
        {7650000, 2 * COIN}, {8349999, 2 * COIN},                      // step 1, from the first step-down
        {8350000, 150000000}, {9049999, 150000000},                     // step 2
        {9050000, 100000000}, {9749999, 100000000},                     // step 3
        {9750000, 50000000}, {10449999, 50000000},                      // step 4
        {10450000, 25000000}, {30000000, 25000000},                     // the perpetual floor
    };
    for (const auto& [height, subsidy] : expect) {
        BOOST_CHECK_EQUAL(GetBlockSubsidy(height, mn), subsidy);
    }
}

// arg: the SHIPPED testnet schedule, asserted on the real parameters rather than synthetic ones.
// Testnet exists to exercise the whole curve before mainnet reaches it, so its regime lengths are
// scaled to testnet's day unit (1,920 blocks = 86,400 / 45), the same unit nMinerConfirmationWindow
// uses -- one testnet day per phase where a mainnet step takes about a year. Carrying mainnet's
// regimes here (350,000 and 700,000 blocks) would put the first step boundary half a year of
// wall-clock away and the floor about four and a half years away, so no step-down and no floor block
// could ever be mined on testnet.
BOOST_AUTO_TEST_CASE(digitalsilver_testnet_schedule_test)
{
    const Consensus::Params tn = CreateChainParams(*m_node.args, ChainType::TESTNET)->GetConsensus();

    // Pinned deliberately: changing a shipped testnet schedule value must fail a test, not pass silently.
    BOOST_CHECK_EQUAL(tn.nDigitalSilverHeight, 1000);
    BOOST_CHECK_EQUAL(tn.nDsBootstrapBlocks, 1920);
    BOOST_CHECK_EQUAL(tn.nDsStepBlocks, 1920);

    const int H = tn.nDigitalSilverHeight;
    const int boot = tn.nDsBootstrapBlocks;
    const int step = tn.nDsStepBlocks;

    // Bootstrap pays a flat 3.0 for its whole length.
    BOOST_CHECK_EQUAL(GetBlockSubsidy(H, tn), 3 * COIN);
    BOOST_CHECK_EQUAL(GetBlockSubsidy(H + boot - 1, tn), 3 * COIN);

    // The same four steps as mainnet -- only the regime length differs, never the amounts.
    const CAmount expect[4] = {2 * COIN, 150000000, 100000000, 50000000}; // 2.0/1.5/1.0/0.5
    for (int s = 0; s < 4; ++s) {
        BOOST_CHECK_EQUAL(GetBlockSubsidy(H + boot + s * step, tn), expect[s]);
        BOOST_CHECK_EQUAL(GetBlockSubsidy(H + boot + s * step + step - 1, tn), expect[s]);
    }

    // Perpetual floor, and it must be REACHABLE: the property the mainnet-sized regimes broke.
    const int floorStart = H + boot + 4 * step;
    BOOST_CHECK_EQUAL(floorStart, 10600);
    BOOST_CHECK_EQUAL(GetBlockSubsidy(floorStart, tn), 25000000);
    BOOST_CHECK_EQUAL(GetBlockSubsidy(floorStart + 1000000, tn), 25000000);

    // A testnet day is 1,920 blocks at 45s; the entire curve must be minable inside a week.
    constexpr int TESTNET_BLOCKS_PER_DAY = 86400 / 45;
    BOOST_CHECK_EQUAL(boot, TESTNET_BLOCKS_PER_DAY);
    BOOST_CHECK_EQUAL(step, TESTNET_BLOCKS_PER_DAY);
    BOOST_CHECK(floorStart <= H + 7 * TESTNET_BLOCKS_PER_DAY);
}

BOOST_AUTO_TEST_CASE(subsidy_limit_test)
{
    // arg: MAX_MONEY is 47M unconditionally (consensus/amount.h) — it is NOT gated on any fork. Bounded
    // supply holds *because* the DigitalSilver schedule caps emission: the legacy flat 3 ARG alone would
    // cross 47M in roughly 12 years. Asserted against the SHIPPED mainnet height and, so the property is
    // not accidentally tied to one value, against a later synthetic height as well.
    const Consensus::Params main_params = CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus();

    // The shipped mainnet activation height. Pinned deliberately: changing a scheduled consensus height
    // must fail a test rather than pass silently.
    BOOST_CHECK_EQUAL(main_params.nDigitalSilverHeight, 7300000);

    for (const int H : {main_params.nDigitalSilverHeight, 8000000}) {
        Consensus::Params p = main_params;
        p.nDigitalSilverHeight = H;

        CAmount nSum = 0;
        // Sample across 30 million heights: legacy below the fork, then bootstrap + 5 steps + a long floor
        // tail above it. The per-block ceiling is the 200,000 ARG premine; every sampled height is <= 5 ARG.
        for (int nHeight = 0; nHeight < 30000000; nHeight += 1000) {
            CAmount nSubsidy = GetBlockSubsidy(nHeight, p);
            BOOST_CHECK(nSubsidy <= 200000 * COIN);
            nSum += nSubsidy * 1000;
            BOOST_CHECK(MoneyRange(nSum));
        }
        BOOST_CHECK(nSum < MAX_MONEY); // < 47M
    }
}

BOOST_AUTO_TEST_CASE(signet_parse_tests)
{
    ArgsManager signet_argsman;
    signet_argsman.ForceSetArg("-signetchallenge", "51"); // set challenge to OP_TRUE
    const auto signet_params = CreateChainParams(signet_argsman, ChainType::SIGNET);
    CBlock block;
    BOOST_CHECK(signet_params->GetConsensus().signet_challenge == std::vector<uint8_t>{OP_TRUE});
    CScript challenge{OP_TRUE};

    // empty block is invalid
    BOOST_CHECK(!SignetTxs::Create(block, challenge));
    BOOST_CHECK(!CheckSignetBlockSolution(block, signet_params->GetConsensus()));

    // no witness commitment
    CMutableTransaction cb;
    cb.vout.emplace_back(0, CScript{});
    block.vtx.push_back(MakeTransactionRef(cb));
    block.vtx.push_back(MakeTransactionRef(cb)); // Add dummy tx to exercise merkle root code
    BOOST_CHECK(!SignetTxs::Create(block, challenge));
    BOOST_CHECK(!CheckSignetBlockSolution(block, signet_params->GetConsensus()));

    // no header is treated valid
    std::vector<uint8_t> witness_commitment_section_141{0xaa, 0x21, 0xa9, 0xed};
    for (int i = 0; i < 32; ++i) {
        witness_commitment_section_141.push_back(0xff);
    }
    cb.vout.at(0).scriptPubKey = CScript{} << OP_RETURN << witness_commitment_section_141;
    block.vtx.at(0) = MakeTransactionRef(cb);
    BOOST_CHECK(SignetTxs::Create(block, challenge));
    BOOST_CHECK(CheckSignetBlockSolution(block, signet_params->GetConsensus()));

    // no data after header, valid
    std::vector<uint8_t> witness_commitment_section_325{0xec, 0xc7, 0xda, 0xa2};
    cb.vout.at(0).scriptPubKey = CScript{} << OP_RETURN << witness_commitment_section_141 << witness_commitment_section_325;
    block.vtx.at(0) = MakeTransactionRef(cb);
    BOOST_CHECK(SignetTxs::Create(block, challenge));
    BOOST_CHECK(CheckSignetBlockSolution(block, signet_params->GetConsensus()));

    // Premature end of data, invalid
    witness_commitment_section_325.push_back(0x01);
    witness_commitment_section_325.push_back(0x51);
    cb.vout.at(0).scriptPubKey = CScript{} << OP_RETURN << witness_commitment_section_141 << witness_commitment_section_325;
    block.vtx.at(0) = MakeTransactionRef(cb);
    BOOST_CHECK(!SignetTxs::Create(block, challenge));
    BOOST_CHECK(!CheckSignetBlockSolution(block, signet_params->GetConsensus()));

    // has data, valid
    witness_commitment_section_325.push_back(0x00);
    cb.vout.at(0).scriptPubKey = CScript{} << OP_RETURN << witness_commitment_section_141 << witness_commitment_section_325;
    block.vtx.at(0) = MakeTransactionRef(cb);
    BOOST_CHECK(SignetTxs::Create(block, challenge));
    BOOST_CHECK(CheckSignetBlockSolution(block, signet_params->GetConsensus()));

    // Extraneous data, invalid
    witness_commitment_section_325.push_back(0x00);
    cb.vout.at(0).scriptPubKey = CScript{} << OP_RETURN << witness_commitment_section_141 << witness_commitment_section_325;
    block.vtx.at(0) = MakeTransactionRef(cb);
    BOOST_CHECK(!SignetTxs::Create(block, challenge));
    BOOST_CHECK(!CheckSignetBlockSolution(block, signet_params->GetConsensus()));
}

//! Test retrieval of valid assumeutxo values.
BOOST_AUTO_TEST_CASE(test_assumeutxo)
{
    const auto params = CreateChainParams(*m_node.args, ChainType::REGTEST);

    // These heights don't have assumeutxo configurations associated, per the contents
    // of kernel/chainparams.cpp.
    std::vector<int> bad_heights{0, 100, 111, 115, 209, 211, 298, 300};

    for (auto empty : bad_heights) {
        const auto out = params->AssumeutxoForHeight(empty);
        BOOST_CHECK(!out);
    }

    // arg: values for ARG's regtest m_assumeutxo_data (kernel/chainparams.cpp),
    // from the deterministic TestChain100Setup + 10-block chain (height 110) that the
    // snapshot activation tests build (byte-reproducible: fixed coinbase key + mocktime).
    const auto out110 = *params->AssumeutxoForHeight(110);
    BOOST_CHECK_EQUAL(out110.hash_serialized.ToString(), "7cafffa54305c78b22328db23f937cda24b19347a20d8fd3aafde91c7edd66c7");
    BOOST_CHECK_EQUAL(out110.nChainTx, 111U);

    const auto out110_2 = *params->AssumeutxoForBlockhash(uint256S("0x80d2286a194895cd80b8165693518861d9fc8bb911d5aafec5a00614490670eb"));
    BOOST_CHECK_EQUAL(out110_2.hash_serialized.ToString(), "7cafffa54305c78b22328db23f937cda24b19347a20d8fd3aafde91c7edd66c7");
    BOOST_CHECK_EQUAL(out110_2.nChainTx, 111U);

    // arg: height-299 entry for the deterministic functional-test chain
    // (feature_assumeutxo.py), regenerated for this chain the same way.
    const auto out299 = *params->AssumeutxoForHeight(299);
    BOOST_CHECK_EQUAL(out299.hash_serialized.ToString(), "518d81afa9b5b75c5301dfb71e008addb08c3dec67e68d99e24d206d4ce2cb25");
    BOOST_CHECK_EQUAL(out299.nChainTx, 300U);

    const auto out299_2 = *params->AssumeutxoForBlockhash(uint256S("0x990ec6435aac14688278f2cb85868a439c5b1859c749ae712e9e2d5d1e464315"));
    BOOST_CHECK_EQUAL(out299_2.hash_serialized.ToString(), "518d81afa9b5b75c5301dfb71e008addb08c3dec67e68d99e24d206d4ce2cb25");
    BOOST_CHECK_EQUAL(out299_2.nChainTx, 300U);

    // arg: the networks people run ship no values in this release, so loadtxoutset refuses
    // every snapshot file there. The heights checked are the ones that used to carry values.
    BOOST_CHECK(!CreateChainParams(*m_node.args, ChainType::MAIN)->AssumeutxoForHeight(7'200'000));
    BOOST_CHECK(!CreateChainParams(*m_node.args, ChainType::SIGNET)->AssumeutxoForHeight(160'000));
    BOOST_CHECK(!CreateChainParams(*m_node.args, ChainType::TESTNET)->AssumeutxoForHeight(2'500'000));
}

BOOST_AUTO_TEST_CASE(block_malleation)
{
    // Test utilities that calls `IsBlockMutated` and then clears the validity
    // cache flags on `CBlock`.
    auto is_mutated = [](CBlock& block, bool check_witness_root) {
        bool mutated{IsBlockMutated(block, check_witness_root)};
        block.fChecked = false;
        block.m_checked_witness_commitment = false;
        block.m_checked_merkle_root = false;
        return mutated;
    };
    auto is_not_mutated = [&is_mutated](CBlock& block, bool check_witness_root) {
        return !is_mutated(block, check_witness_root);
    };

    // Test utilities to create coinbase transactions and insert witness
    // commitments.
    //
    // Note: this will not include the witness stack by default to avoid
    // triggering the "no witnesses allowed for blocks that don't commit to
    // witnesses" rule when testing other malleation vectors.
    auto create_coinbase_tx = [](bool include_witness = false) {
        CMutableTransaction coinbase;
        coinbase.vin.resize(1);
        if (include_witness) {
            coinbase.vin[0].scriptWitness.stack.resize(1);
            coinbase.vin[0].scriptWitness.stack[0] = std::vector<unsigned char>(32, 0x00);
        }

        coinbase.vout.resize(1);
        coinbase.vout[0].scriptPubKey.resize(MINIMUM_WITNESS_COMMITMENT);
        coinbase.vout[0].scriptPubKey[0] = OP_RETURN;
        coinbase.vout[0].scriptPubKey[1] = 0x24;
        coinbase.vout[0].scriptPubKey[2] = 0xaa;
        coinbase.vout[0].scriptPubKey[3] = 0x21;
        coinbase.vout[0].scriptPubKey[4] = 0xa9;
        coinbase.vout[0].scriptPubKey[5] = 0xed;

        auto tx = MakeTransactionRef(coinbase);
        assert(tx->IsCoinBase());
        return tx;
    };
    auto insert_witness_commitment = [](CBlock& block, uint256 commitment) {
        assert(!block.vtx.empty() && block.vtx[0]->IsCoinBase() && !block.vtx[0]->vout.empty());

        CMutableTransaction mtx{*block.vtx[0]};
        CHash256().Write(commitment).Write(std::vector<unsigned char>(32, 0x00)).Finalize(commitment);
        memcpy(&mtx.vout[0].scriptPubKey[6], commitment.begin(), 32);
        block.vtx[0] = MakeTransactionRef(mtx);
    };

    {
        CBlock block;

        // Empty block is expected to have merkle root of 0x0.
        BOOST_CHECK(block.vtx.empty());
        block.hashMerkleRoot = uint256{1};
        BOOST_CHECK(is_mutated(block, /*check_witness_root=*/false));
        block.hashMerkleRoot = uint256{};
        BOOST_CHECK(is_not_mutated(block, /*check_witness_root=*/false));

        // Block with a single coinbase tx is mutated if the merkle root is not
        // equal to the coinbase tx's hash.
        block.vtx.push_back(create_coinbase_tx());
        BOOST_CHECK(block.vtx[0]->GetHash() != block.hashMerkleRoot);
        BOOST_CHECK(is_mutated(block, /*check_witness_root=*/false));
        block.hashMerkleRoot = block.vtx[0]->GetHash();
        BOOST_CHECK(is_not_mutated(block, /*check_witness_root=*/false));

        // Block with two transactions is mutated if the merkle root does not
        // match the double sha256 of the concatenation of the two transaction
        // hashes.
        block.vtx.push_back(MakeTransactionRef(CMutableTransaction{}));
        BOOST_CHECK(is_mutated(block, /*check_witness_root=*/false));
        HashWriter hasher;
        hasher.write(Span(reinterpret_cast<const std::byte*>(block.vtx[0]->GetHash().data()), 32));
        hasher.write(Span(reinterpret_cast<const std::byte*>(block.vtx[1]->GetHash().data()), 32));
        block.hashMerkleRoot = hasher.GetHash();
        BOOST_CHECK(is_not_mutated(block, /*check_witness_root=*/false));

        // Block with two transactions is mutated if any node is duplicate.
        {
            block.vtx[1] = block.vtx[0];
            BOOST_CHECK(is_mutated(block, /*check_witness_root=*/false));
            HashWriter hasher;
            hasher.write(Span(reinterpret_cast<const std::byte*>(block.vtx[0]->GetHash().data()), 32));
            hasher.write(Span(reinterpret_cast<const std::byte*>(block.vtx[1]->GetHash().data()), 32));
            block.hashMerkleRoot = hasher.GetHash();
            BOOST_CHECK(is_mutated(block, /*check_witness_root=*/false));
        }

        // Blocks with 64-byte coinbase transactions are not considered mutated
        block.vtx.clear();
        {
            CMutableTransaction mtx;
            mtx.vin.resize(1);
            mtx.vout.resize(1);
            mtx.vout[0].scriptPubKey.resize(4);
            block.vtx.push_back(MakeTransactionRef(mtx));
            block.hashMerkleRoot = block.vtx.back()->GetHash();
            assert(block.vtx.back()->IsCoinBase());
            assert(GetSerializeSize(block.vtx.back(), PROTOCOL_VERSION | SERIALIZE_TRANSACTION_NO_WITNESS) == 64);
        }
        BOOST_CHECK(is_not_mutated(block, /*check_witness_root=*/false));
    }

    {
        // Test merkle root malleation

        // Pseudo code to mine transactions tx{1,2,3}:
        //
        // ```
        // loop {
        //   tx1 = random_tx()
        //   tx2 = random_tx()
        //   tx3 = deserialize_tx(txid(tx1) || txid(tx2));
        //   if serialized_size_without_witness(tx3) == 64 {
        //     print(hex(tx3))
        //     break
        //   }
        // }
        // ```
        //
        // The `random_tx` function used to mine the txs below simply created
        // empty transactions with a random version field.
        CMutableTransaction tx1;
        BOOST_CHECK(DecodeHexTx(tx1, "ff204bd0000000000000", /*try_no_witness=*/true, /*try_witness=*/false));
        CMutableTransaction tx2;
        BOOST_CHECK(DecodeHexTx(tx2, "8ae53c92000000000000", /*try_no_witness=*/true, /*try_witness=*/false));
        CMutableTransaction tx3;
        BOOST_CHECK(DecodeHexTx(tx3, "cdaf22d00002c6a7f848f8ae4d30054e61dcf3303d6fe01d282163341f06feecc10032b3160fcab87bdfe3ecfb769206ef2d991b92f8a268e423a6ef4d485f06", /*try_no_witness=*/true, /*try_witness=*/false));
        {
            // Verify that double_sha256(txid1||txid2) == txid3
            HashWriter hasher;
            hasher.write(Span(reinterpret_cast<const std::byte*>(tx1.GetHash().data()), 32));
            hasher.write(Span(reinterpret_cast<const std::byte*>(tx2.GetHash().data()), 32));
            assert(hasher.GetHash() == tx3.GetHash());
            // Verify that tx3 is 64 bytes in size (without witness).
            assert(GetSerializeSize(tx3, PROTOCOL_VERSION | SERIALIZE_TRANSACTION_NO_WITNESS) == 64);
        }

        CBlock block;
        block.vtx.push_back(MakeTransactionRef(tx1));
        block.vtx.push_back(MakeTransactionRef(tx2));
        uint256 merkle_root = block.hashMerkleRoot = BlockMerkleRoot(block);
        BOOST_CHECK(is_not_mutated(block, /*check_witness_root=*/false));

        // Mutate the block by replacing the two transactions with one 64-byte
        // transaction that serializes into the concatenation of the txids of
        // the transactions in the unmutated block.
        block.vtx.clear();
        block.vtx.push_back(MakeTransactionRef(tx3));
        BOOST_CHECK(!block.vtx.back()->IsCoinBase());
        BOOST_CHECK(BlockMerkleRoot(block) == merkle_root);
        BOOST_CHECK(is_mutated(block, /*check_witness_root=*/false));
    }

    {
        CBlock block;
        block.vtx.push_back(create_coinbase_tx(/*include_witness=*/true));
        {
            CMutableTransaction mtx;
            mtx.vin.resize(1);
            mtx.vin[0].scriptWitness.stack.resize(1);
            mtx.vin[0].scriptWitness.stack[0] = {0};
            block.vtx.push_back(MakeTransactionRef(mtx));
        }
        block.hashMerkleRoot = BlockMerkleRoot(block);
        // Block with witnesses is considered mutated if the witness commitment
        // is not validated.
        BOOST_CHECK(is_mutated(block, /*check_witness_root=*/false));
        // Block with invalid witness commitment is considered mutated.
        BOOST_CHECK(is_mutated(block, /*check_witness_root=*/true));

        // Block with valid commitment is not mutated
        {
            auto commitment{BlockWitnessMerkleRoot(block)};
            insert_witness_commitment(block, commitment);
            block.hashMerkleRoot = BlockMerkleRoot(block);
        }
        BOOST_CHECK(is_not_mutated(block, /*check_witness_root=*/true));

        // Malleating witnesses should be caught by `IsBlockMutated`.
        {
            CMutableTransaction mtx{*block.vtx[1]};
            assert(!mtx.vin[0].scriptWitness.stack[0].empty());
            ++mtx.vin[0].scriptWitness.stack[0][0];
            block.vtx[1] = MakeTransactionRef(mtx);
        }
        // Without also updating the witness commitment, the merkle root should
        // not change when changing one of the witnesses.
        BOOST_CHECK(block.hashMerkleRoot == BlockMerkleRoot(block));
        BOOST_CHECK(is_mutated(block, /*check_witness_root=*/true));
        {
            auto commitment{BlockWitnessMerkleRoot(block)};
            insert_witness_commitment(block, commitment);
            block.hashMerkleRoot = BlockMerkleRoot(block);
        }
        BOOST_CHECK(is_not_mutated(block, /*check_witness_root=*/true));

        // Test malleating the coinbase witness reserved value
        {
            CMutableTransaction mtx{*block.vtx[0]};
            mtx.vin[0].scriptWitness.stack.resize(0);
            block.vtx[0] = MakeTransactionRef(mtx);
            block.hashMerkleRoot = BlockMerkleRoot(block);
        }
        BOOST_CHECK(is_mutated(block, /*check_witness_root=*/true));
    }
}

BOOST_AUTO_TEST_SUITE_END()
