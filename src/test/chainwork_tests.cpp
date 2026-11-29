// Copyright (c) 2026 The argentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// The work of a block in the geometric-mean tiers (chain.cpp GetBlockProof) on runs of real
// mainnet blocks. In the mainnet tiers each expected value is the work v4.14.5 gives the block:
// the block's own work times each other algo's decayed last work, multiplied exactly, then one
// exact floor root of the product. Every root was checked against v4.14.5's own CBigNum::nthRoot.
// v4.14.5 has no post-swap tier: swap_tier pins this client's own rule for it (root 4, << 4).
// The averaging tier below them (heights 1,930,000 to 2,387,837) is tested on a run of real blocks and on
// made blocks; its expected values are described at the block lists.

#include <arith_uint256.h>
#include <chain.h>
#include <primitives/block.h>
#include <uint256.h>
#include <util/chaintype.h>

#include <test/util/setup_common.h>

#include <boost/test/unit_test.hpp>

#include <cstdint>
#include <string>
#include <vector>

namespace {
//! A block of the main chain. An empty work marks a block that is only there as history.
struct RealBlock {
    int height;
    int32_t version;
    uint32_t bits;
    std::string work;
};

// first geometric tier (heights 2,387,838 to 2,976,999): root 2 of two works, no shift
const std::vector<RealBlock> tier1{
    {2400381, 77792004, 0x19133ebf, ""},
    {2400382, 77791492, 0x1b0d50f0, ""},
    {2400383, 77792004, 0x191328d9, ""},
    {2400384, 77792004, 0x191129ed, ""},
    {2400385, 77791492, 0x1b0eea02, ""},
    {2400386, 77791492, 0x1b0d54b9, ""},
    {2400387, 77791492, 0x1b0be712, ""},
    {2400388, 77792004, 0x191593fd, ""},
    {2400389, 77791492, 0x1b0bdce9, "feba23b9af4d6"},
    {2400390, 77791492, 0x1b0a7f6c, "10d69bea290708"},
    {2400391, 77792004, 0x1917c3c0, "10206b8f4e0513"},
    {2400392, 77792004, 0x1914e975, "111aba0f84a7b1"},
    {2400393, 77792004, 0x1912abdf, "12024e529a3003"},
    {2400394, 77792004, 0x1910b07b, "12f32e86eb0d28"},
    {2400395, 77791492, 0x1b0ec3d4, "1039f39718006b"},
    {2400396, 77791492, 0x1b0d3a18, "110e9993d40d34"},
    {2400397, 77792004, 0x1912d114, "10254aed406085"},
    {2400398, 77791492, 0x1b0d1fc1, "103576927effa3"},
    {2400399, 77791492, 0x1b0ba71d, "111d5520a34ab9"},
    {2400400, 77791492, 0x1b0a677e, "12050cea76f1b3"},
};

// across height 2,977,000: root 2 without a shift below it, root 6 and << 8 from it
const std::vector<RealBlock> tier1_to_tier2{
    {2976984, 614662916, 0x1924707e, ""},
    {2976985, 614662916, 0x191e7981, ""},
    {2976986, 614662404, 0x1b0087ba, ""},
    {2976987, 614662404, 0x1a720c4a, ""},
    {2976988, 614662404, 0x1a5f6122, ""},
    {2976989, 614662404, 0x1a4f4b29, ""},
    {2976990, 614662916, 0x1927e9ab, ""},
    {2976991, 614662916, 0x19212450, ""},
    {2976992, 614662404, 0x1a539437, ""},
    {2976993, 614662404, 0x1a464ffd, ""},
    {2976994, 614662916, 0x19228fd1, ""},
    {2976995, 614662916, 0x191c9883, ""},
    {2976996, 614662404, 0x1a47ecc9, "59dd40c19d715b"},
    {2976997, 614662916, 0x191a15ee, "5e16ac38a0802e"},
    {2976998, 614662404, 0x1a422bc3, "621817bcf6b6e3"},
    {2976999, 614662916, 0x1918071d, "663560054ae1ad"},
    {2977000, 614662916, 0x1913bcb3, "4d2bb00"},
    {2977001, 614662404, 0x1a2f966d, "51aae00"},
    {2977002, 614663172, 0x1e0fffff, "33463f00"},
    {2977003, 614662404, 0x1a1e6ee6, "37257000"},
    {2977004, 614662916, 0x190fd25b, "39507900"},
    {2977005, 614662404, 0x1a137843, "3da37500"},
    {2977006, 614663172, 0x1e0c7fff, "40565900"},
    {2977007, 614663172, 0x1e07130e, "467ffb00"},
    {2977008, 614663172, 0x1e040529, "4d329b00"},
    {2977009, 614663172, 0x1e024cbb, "546f6f00"},
    {2977010, 614663172, 0x1e0150c8, "5c592000"},
    {2977011, 614663172, 0x1e00c0cc, "64fc8200"},
    {2977012, 614662404, 0x1a164227, "636f8d00"},
};

// 6-algorithm tier with all six works: root 6, << 8
const std::vector<RealBlock> tier2{
    {2977161, 614662404, 0x1a1cea6d, ""},
    {2977162, 614662404, 0x1a10ca57, ""},
    {2977163, 614663172, 0x1d017f49, ""},
    {2977164, 614662916, 0x190781a4, ""},
    {2977165, 614663172, 0x1d00f88b, ""},
    {2977166, 614663684, 0x1e00f41e, ""},
    {2977167, 614662916, 0x19057731, ""},
    {2977168, 614662404, 0x1a113039, ""},
    {2977169, 614662404, 0x1a09ffaf, ""},
    {2977170, 614662404, 0x1a05d3b3, ""},
    {2977171, 614663684, 0x1e00e178, ""},
    {2977172, 614663684, 0x1e0084d1, ""},
    {2977173, 614663172, 0x1d014403, ""},
    {2977174, 614663172, 0x1d00bf00, ""},
    {2977175, 614664196, 0x1e0fffff, ""},
    {2977176, 614664708, 0x1e0cfcae, ""},
    {2977177, 614662916, 0x190921d4, ""},
    {2977178, 614662404, 0x1a07cbee, ""},
    {2977179, 614663684, 0x1e009aec, ""},
    {2977180, 614663684, 0x1d5b42a4, ""},
    {2977181, 614662916, 0x19078ecc, ""},
    {2977182, 614662404, 0x1a067e73, ""},
    {2977183, 614663172, 0x1d011693, ""},
    {2977184, 614662404, 0x1a04499a, ""},
    {2977185, 614662404, 0x1a028a07, ""},
    {2977186, 614664708, 0x1e0fffff, ""},
    {2977187, 614664708, 0x1e096889, ""},
    {2977188, 614663172, 0x1d0106a3, ""},
    {2977189, 614662916, 0x190a01d7, ""},
    {2977190, 614662916, 0x1905e37e, ""},
    {2977191, 614662404, 0x1a02a5f4, "c4a84a29d00"},
    {2977192, 614662916, 0x1903e78d, "d10de8a1300"},
    {2977193, 614663172, 0x1d00f96f, "d26288d3700"},
    {2977194, 614663172, 0x1d0096dd, "e2b0c94e100"},
    {2977195, 614664708, 0x1e0c9116, "d8a7b5f0200"},
    {2977196, 614663684, 0x1e012ca8, "b4dd55cd700"},
    {2977197, 614663684, 0x1e00b6db, "c2b9e0d5100"},
    {2977198, 614663684, 0x1d6f4a02, "d19ab01af00"},
    {2977199, 614663684, 0x1d43cd7d, "e18ea900300"},
    {2977200, 614664708, 0x1e0c2051, "e25804c1600"},
};

// the same blocks as tier2 at heights 980.., on regtest with a swap height of 1,014:
// root 6 << 8 below it, root 4 << 4 from it
const std::vector<RealBlock> swap_blocks{
    {980, 614662404, 0x1a1cea6d, ""},
    {981, 614662404, 0x1a10ca57, ""},
    {982, 614663172, 0x1d017f49, ""},
    {983, 614662916, 0x190781a4, ""},
    {984, 614663172, 0x1d00f88b, ""},
    {985, 614663684, 0x1e00f41e, ""},
    {986, 614662916, 0x19057731, ""},
    {987, 614662404, 0x1a113039, ""},
    {988, 614662404, 0x1a09ffaf, ""},
    {989, 614662404, 0x1a05d3b3, ""},
    {990, 614663684, 0x1e00e178, ""},
    {991, 614663684, 0x1e0084d1, ""},
    {992, 614663172, 0x1d014403, ""},
    {993, 614663172, 0x1d00bf00, ""},
    {994, 614664196, 0x1e0fffff, ""},
    {995, 614664708, 0x1e0cfcae, ""},
    {996, 614662916, 0x190921d4, ""},
    {997, 614662404, 0x1a07cbee, ""},
    {998, 614663684, 0x1e009aec, ""},
    {999, 614663684, 0x1d5b42a4, ""},
    {1000, 614662916, 0x19078ecc, ""},
    {1001, 614662404, 0x1a067e73, ""},
    {1002, 614663172, 0x1d011693, ""},
    {1003, 614662404, 0x1a04499a, ""},
    {1004, 614662404, 0x1a028a07, ""},
    {1005, 614664708, 0x1e0fffff, ""},
    {1006, 614664708, 0x1e096889, ""},
    {1007, 614663172, 0x1d0106a3, ""},
    {1008, 614662916, 0x190a01d7, ""},
    {1009, 614662916, 0x1905e37e, ""},
    {1010, 614662404, 0x1a02a5f4, "c4a84a29d00"},
    {1011, 614662916, 0x1903e78d, "d10de8a1300"},
    {1012, 614663172, 0x1d00f96f, "d26288d3700"},
    {1013, 614663172, 0x1d0096dd, "e2b0c94e100"},
    {1014, 614664708, 0x1e0c9116, "31d3f7d8a0e3040"},
    {1015, 614663684, 0x1e012ca8, "26017ed01ce0b50"},
    {1016, 614663684, 0x1e00b6db, "2a752a5584b3e90"},
    {1017, 614663684, 0x1d6f4a02, "2f6a5ce5a98b2e0"},
    {1018, 614663684, 0x1d43cd7d, "34ee2f5c6f5f560"},
    {1019, 614664708, 0x1e0c2051, "35351fdb1d83860"},
};

// averaging tier (heights 1,930,000 to 2,387,837): the block's own work plus the other algorithm's last
// work, divided by 2. These blocks are made for the test, not real ones. Versions: 2 is scrypt, 514 is sha256d.
// Own work, 2**256 / (target + 1), worked out by hand: 133989c5055a for bits 0x1b0d50f0 and d4d55814207ad7c for
// bits 0x19133ebf.

// no sha256d block anywhere below: the other algorithm adds nothing, so the work is half the block's own
const std::vector<RealBlock> averaging_no_sha256d{
    {1929999, 2, 0x1b0d50f0, "133989c5055a"},
    {1930000, 2, 0x1b0d50f0, "99cc4e282ad"},
    {1930001, 2, 0x1b0d50f0, "99cc4e282ad"},
};

// control: with a sha256d block below, its work is added before the division
const std::vector<RealBlock> averaging_with_sha256d{
    {1929998, 514, 0x19133ebf, "d4d55814207ad7c"},
    {1929999, 2, 0x1b0d50f0, "133989c5055a"},
    {1930000, 2, 0x1b0d50f0, "6a6b45d65e6596b"},
    {1930001, 514, 0x19133ebf, "6a6b45d65e6596b"},
};

// across height 1,930,000 on the main chain: the block's own work below it, the average from it. The first
// row is the last scrypt-coded block below the run. Each expected value is the step of this client's chain
// work on the main chain; the values at 1,929,999, 1,930,000 and 1,930,001 were also worked out by hand.
const std::vector<RealBlock> base_to_averaging{
    {1926751, 77791491, 0x1a1c57c6, ""},
    {1929996, 77792003, 0x1a71d710, "23faf4a50b8c6"},
    {1929997, 77792003, 0x1a768d50, "228cdc765af0a"},
    {1929998, 77792003, 0x1b00806f, "1fe457fbb3ba2"},
    {1929999, 77792003, 0x1b0080d0, "1fcc53f78db9b"},
    {1930000, 77792003, 0x1b00825b, "57f80be029c4a"},
    {1930001, 77791491, 0x1e0fffff, "fb5fcac2f34a"},
    {1930002, 77791491, 0x1e0effff, "fb5fcac37bd2"},
    {1930003, 77791491, 0x1e0e1b6c, "fb5fcac40616"},
    {1930004, 77792003, 0x1b00ac0e, "be73799cf1ec"},
    {1930005, 77791491, 0x1e0ea3da, "be73799c9d5e"},
    {1930006, 77791491, 0x1e0d7e1f, "be73799d5bb4"},
    {1930007, 77791491, 0x1e0c53ff, "be73799e411d"},
    {1930008, 77792003, 0x1b00daf1, "95aa65b881c9"},
    {1930009, 77791491, 0x1e0c6909, "95aa65b8702f"},
    {1930010, 77791491, 0x1e0b0b2e, "95aa65b9b6ed"},
    {1930011, 77791491, 0x1e09747d, "95aa65bba976"},
    {1930012, 77792003, 0x1b00ff6a, "804b2c195895"},
};

void CheckWork(const std::vector<RealBlock>& blocks)
{
    std::vector<CBlockIndex> chain(blocks.size());
    for (size_t i = 0; i < blocks.size(); i++) {
        chain[i].nHeight = blocks[i].height;
        chain[i].nVersion = blocks[i].version;
        chain[i].nBits = blocks[i].bits;
        chain[i].pprev = i == 0 ? nullptr : &chain[i - 1];
    }
    size_t checked = 0;
    for (size_t i = 0; i < blocks.size(); i++) {
        if (blocks[i].work.empty()) continue;
        BOOST_CHECK_MESSAGE(GetBlockProof(chain[i]) == UintToArith256(uint256S(blocks[i].work)),
                            "height " << blocks[i].height << ": work " << GetBlockProof(chain[i]).GetHex()
                                      << ", expected " << blocks[i].work);
        checked++;
    }
    BOOST_CHECK(checked > 0);
}

struct SwapHeightSetup : BasicTestingSetup {
    SwapHeightSetup() : BasicTestingSetup(ChainType::REGTEST, {"-verusswapheight=1014"}) {}
};
} // namespace

BOOST_AUTO_TEST_SUITE(chainwork_tests)

BOOST_FIXTURE_TEST_CASE(averaging_tier_without_other_algo, BasicTestingSetup)
{
    CheckWork(base_to_averaging);
    CheckWork(averaging_no_sha256d);
    CheckWork(averaging_with_sha256d);
}

// the header-sync work counter on the same made blocks: a scrypt header on a chain with no sha256d block
BOOST_FIXTURE_TEST_CASE(averaging_tier_headers_counter_without_other_algo, BasicTestingSetup)
{
    CBlockIndex start;
    start.nHeight = 1929999;
    start.nVersion = 2;
    start.nBits = 0x1b0d50f0;
    HeadersWorkState work{start};
    CBlockHeader header;
    header.nVersion = 2;
    header.nBits = 0x1b0d50f0;
    const arith_uint256 counted{work.AddHeader(header)};
    BOOST_CHECK_MESSAGE(counted == UintToArith256(uint256S("99cc4e282ad")), "counted " << counted.GetHex());
}

BOOST_FIXTURE_TEST_CASE(first_geometric_tier, BasicTestingSetup)
{
    CheckWork(tier1);
}

BOOST_FIXTURE_TEST_CASE(six_algo_tier_start, BasicTestingSetup)
{
    CheckWork(tier1_to_tier2);
}

BOOST_FIXTURE_TEST_CASE(six_algo_tier, BasicTestingSetup)
{
    CheckWork(tier2);
}

BOOST_FIXTURE_TEST_CASE(swap_tier, SwapHeightSetup)
{
    CheckWork(swap_blocks);
}

BOOST_AUTO_TEST_SUITE_END()
