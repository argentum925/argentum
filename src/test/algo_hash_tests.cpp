// Copyright (c) 2026 The Argentum Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <chainparams.h>
#include <consensus/params.h>
#include <primitives/block.h>
#include <primitives/pureheader.h>
#include <streams.h>
#include <uint256.h>
#include <test/util/setup_common.h>

#include <boost/test/unit_test.hpp>

#include <algorithm>
#include <cstddef>
#include <string>
#include <utility>

BOOST_FIXTURE_TEST_SUITE(algo_hash_tests, BasicTestingSetup)

namespace {
//! One fixed header, hashed under every algorithm. Arbitrary but deterministic.
CBlockHeader FixedHeader()
{
    CBlockHeader hdr;
    hdr.nVersion = 0x20000000;
    hdr.hashPrevBlock = uint256S("00000000000000000001a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7");
    hdr.hashMerkleRoot = uint256S("0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0");
    hdr.nTime = 1700000000;
    hdr.nBits = 0x1e0fffff;
    hdr.nNonce = 2083236893;
    return hdr;
}

struct AlgoVector {
    int algo;
    const char* expected;
};
} // namespace

/** Known-answer test for every proof-of-work algorithm.
 *
 * These pin the BYTES `GetPoWHash` produces. They are a regression guard, not a proof of
 * correctness -- what establishes correctness is that the mainnet chain replays: 7.2M real blocks
 * are accepted only if each of these functions reproduces the hash its miner committed to. This
 * test locks that behaviour in place so a later edit cannot change it silently.
 *
 * The need is concrete. `src/crypto/yescryptcommon.c` carried twenty debug `printf`s inherited from
 * v14; removing them touched a consensus-critical crypto file with nothing in the suite
 * pinning its output, so the only evidence the hash was unchanged was reading the diff. Every algo
 * gets a vector here so that is never the case again.
 *
 * A changed value means the proof-of-work function changed, which is a hard fork -- treat a failure
 * here as a consensus incident, not a test to update. The only legitimate reason to edit these
 * strings is adding an algorithm.
 */
BOOST_AUTO_TEST_CASE(pow_hash_known_answers)
{
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::MAIN);
    const Consensus::Params& params = chainParams->GetConsensus();
    const CBlockHeader hdr = FixedHeader();

    const AlgoVector vectors[] = {
        {ALGO_SHA256D,  "d842972bea31c6f4ff3c159a59d323d65628e9c1062183e669ba6b7f411408ed"},
        {ALGO_SCRYPT,   "6f71ddb42cfade1560774e8f947c3bc21e1b3d074d4aa361be134955b608323c"},
        {ALGO_LYRA2RE2, "9d7ff4203fef8c671a1d2ea40216a2aef640182a50eb6581c5ed49e2e02c44b3"},
        {ALGO_GROESTL,  "0b79af4e9f23e7b48c8dea87da82ca03147094af85a668d054058c20b8c6d583"},
        {ALGO_ARGON2D,  "afe1902c0ca77b2962f209ba52eb297684714fb27456b0246cac2a84a667c487"},
        {ALGO_YESCRYPT, "f795207dcd74f57107f9afa0c8304bb4d60757ab7529024d35b2b4fcda45c499"},
    };

    for (const AlgoVector& v : vectors) {
        BOOST_CHECK_MESSAGE(hdr.GetPoWHash(v.algo, params).ToString() == v.expected,
                            "GetPoWHash changed for " + GetAlgoName(v.algo) + ": got " +
                            hdr.GetPoWHash(v.algo, params).ToString() + ", expected " + v.expected);
    }

    // Non-vacuity: the vectors must actually discriminate. A different header must not produce any
    // of them -- otherwise the loop above could pass against a stub that ignores its input.
    CBlockHeader other = hdr;
    other.nNonce += 1;
    for (const AlgoVector& v : vectors) {
        BOOST_CHECK_MESSAGE(other.GetPoWHash(v.algo, params).ToString() != v.expected,
                            "changing nNonce did not change the " + GetAlgoName(v.algo) +
                            " hash -- the vector proves nothing");
    }

    // Every algorithm must be distinct from every other on the same input.
    for (size_t i = 0; i < std::size(vectors); ++i) {
        for (size_t j = i + 1; j < std::size(vectors); ++j) {
            BOOST_CHECK_MESSAGE(hdr.GetPoWHash(vectors[i].algo, params) != hdr.GetPoWHash(vectors[j].algo, params),
                                GetAlgoName(vectors[i].algo) + " and " + GetAlgoName(vectors[j].algo) +
                                " produced the same hash");
        }
    }
}

/** The same pin on two more headers -- every serialized byte 0x00, and every serialized byte 0xff --
 * for lyra2re2, argon2d and yescrypt, whose code was compiled as C before it moved to C++. The
 * expected values come from the C build. VerusHash pins these two inputs in verushash_tests.cpp.
 */
BOOST_AUTO_TEST_CASE(pow_hash_known_answers_uniform_headers)
{
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::MAIN);
    const Consensus::Params& params = chainParams->GetConsensus();

    const CBlockHeader zeros; // the constructor sets every field to zero
    CBlockHeader ones;
    ones.nVersion = -1;
    ones.hashPrevBlock = uint256S("ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff");
    ones.hashMerkleRoot = ones.hashPrevBlock;
    ones.nTime = 0xffffffff;
    ones.nBits = 0xffffffff;
    ones.nNonce = 0xffffffff;

    // GetPoWHash hashes the serialized header. nVersion -1 sets every algo bit, so the all-0xff header
    // stays the plain 80 bytes only while that bit pattern does not decode as ALGO_EQUIHASH.
    for (const auto& [hdr, fill] : {std::pair{zeros, std::byte{0x00}}, std::pair{ones, std::byte{0xff}}}) {
        DataStream ss{};
        ss << static_cast<const CPureBlockHeader&>(hdr);
        BOOST_REQUIRE_EQUAL(ss.size(), 80U);
        BOOST_REQUIRE(std::all_of(ss.begin(), ss.end(), [fill = fill](std::byte b) { return b == fill; }));
    }

    const AlgoVector zero_vectors[] = {
        {ALGO_LYRA2RE2, "0ca9ba9510e7fc3e962c551cb3611cdb8de129b1d415f527874c2791d9c897a2"},
        {ALGO_ARGON2D,  "a840f28ce71a0af91bd54c5fdc8db64b8e85802b3dbc71cbc621d37f2cd54c17"},
        {ALGO_YESCRYPT, "684896fba56c7ff6b9cc0b4ca8491e950be8cd6a3465586dd99e8c0195c18031"},
    };
    const AlgoVector ff_vectors[] = {
        {ALGO_LYRA2RE2, "aef60e7f896ace0334419acd21bbeab771219d014418509cd22c52b10c0e7d14"},
        {ALGO_ARGON2D,  "9eab59db2b6353a4f7ea9700b333ccb04b2977e092931f4c05e813dae6568ae6"},
        {ALGO_YESCRYPT, "589d50da3af895d80a2da0b02743c47ebe8b6df4a5b637a389991c1457e5bdb9"},
    };
    const auto check = [&](const CBlockHeader& hdr, const std::string& name, const AlgoVector& v) {
        BOOST_CHECK_MESSAGE(hdr.GetPoWHash(v.algo, params).ToString() == v.expected,
                            "GetPoWHash changed for " + GetAlgoName(v.algo) + " on the " + name + " header: got " +
                            hdr.GetPoWHash(v.algo, params).ToString() + ", expected " + v.expected);
    };
    for (const AlgoVector& v : zero_vectors) check(zeros, "all-0x00", v);
    for (const AlgoVector& v : ff_vectors) check(ones, "all-0xff", v);
}

BOOST_AUTO_TEST_SUITE_END()
