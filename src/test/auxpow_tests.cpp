// Copyright (c) 2014-2015 Daniel Kraft
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// arg: auxpow unit tests. Ported from v14's
// src/test/auxpow_tests.cpp and adapted to the v26 tree:
//  * CAuxPow is the modern standalone form (no CMerkleTx / InitMerkleBranch),
//    so the test builder computes the coinbase merkle branch locally and sets
//    the (private) fields directly via friendship.
//  * the PoW gate is the auxpow-aware CheckAuxPowProofOfWork(block, params) and
//    the primitive CheckProofOfWork(hash, nBits, params) is 3-arg (no algo), so
//    the auxpow_pow case is rewritten (v14 used a 4-arg block-unaware form).
//  * merge-mining cases use SHA256D (fast, and one of the two allowed algos), except
//    auxpow_pow_scrypt_parent, which covers SCRYPT (the other allowed algo), and the
//    GROESTL check in auxpow_pow, which asserts that merge-mining on it is rejected.

#include <auxpow.h>

#include <addresstype.h>
#include <arith_uint256.h>
#include <chainparams.h>
#include <consensus/merkle.h>
#include <hash.h>
#include <node/context.h>
#include <pow.h>
#include <primitives/block.h>
#include <rpc/auxpow_miner.h>
#include <script/script.h>
#include <streams.h>
#include <test/util/setup_common.h>
#include <txmempool.h>
#include <uint256.h>
#include <util/chaintype.h>
#include <util/time.h>
#include <validation.h>  // arg: CheckAuxPowProofOfWork moved here from pow.h

#include <boost/test/unit_test.hpp>

#include <algorithm>
#include <memory>
#include <vector>

using valtype = std::vector<unsigned char>;

BOOST_FIXTURE_TEST_SUITE(auxpow_tests, BasicTestingSetup)

/* ************************************************************************** */

/** Tamper with a uint256 (modify it in place). */
static void tamperWith(uint256& num)
{
    arith_uint256 modifiable = UintToArith256(num);
    modifiable += 1;
    num = ArithToUint256(modifiable);
}

/**
 * Compute the classic merkle branch of a block's transaction at the given
 * position. This pairs with CAuxPow::CheckMerkleBranch and BlockMerkleRoot
 * (which uses the same odd-element-duplication tree). The modern tree dropped
 * BlockMerkleBranch from consensus/merkle, so we keep this test-local.
 */
static std::vector<uint256> ComputeMerkleBranch(const CBlock& block, uint32_t position)
{
    std::vector<uint256> hashes;
    hashes.reserve(block.vtx.size());
    for (const auto& tx : block.vtx)
        hashes.push_back(tx->GetHash());

    std::vector<uint256> branch;
    uint32_t index = position;
    while (hashes.size() > 1) {
        if (hashes.size() & 1)
            hashes.push_back(hashes.back());
        branch.push_back(hashes[index ^ 1]);

        std::vector<uint256> next;
        next.reserve(hashes.size() / 2);
        for (size_t i = 0; i < hashes.size(); i += 2)
            next.push_back(Hash(hashes[i], hashes[i + 1]));
        hashes = std::move(next);
        index >>= 1;
    }
    return branch;
}

/**
 * Utility to construct auxpow's and manipulate them, to simulate various
 * (valid and adversarial) scenarios. A friend of CAuxPow (see auxpow.h) so it
 * can set the otherwise-private merkle fields directly.
 */
class CAuxpowBuilder
{
public:
    /** The parent block (with coinbase, not just header). */
    CBlock parentBlock;

    /** The auxpow's merkle branch (connecting it to the coinbase). */
    std::vector<uint256> auxpowChainMerkleBranch;
    /** The auxpow's merkle tree index. */
    int auxpowChainIndex;

    CAuxpowBuilder(int baseVersion, int chainId);

    /** Set the coinbase's script (rebuilds the single-tx parent block). */
    void setCoinbase(const CScript& scr);

    /**
     * Build the auxpow merkle branch. Sets the member variables accordingly;
     * must be done before constructing the coinbase (which contains the root).
     * @return The root hash, byte-reversed (as it appears in the coinbase).
     */
    valtype buildAuxpowChain(const uint256& hashAux, unsigned h, int index);

    /** Build the finished CAuxPow object from the given (parent coinbase) tx. */
    CAuxPow get(const CTransactionRef tx) const;

    /** Build the finished CAuxPow object from the parent block's coinbase. */
    CAuxPow get() const
    {
        assert(!parentBlock.vtx.empty());
        return get(parentBlock.vtx[0]);
    }

    /** Build a finished CAuxPow whose parent-block merkle branch has n entries
     *  and is VALID: the parent's merkle root is folded here from the coinbase
     *  and the branch with the plain Hash primitive (not CAuxPow's own fold), as
     *  a miner who makes up a parent block would do. With change_entry, one
     *  branch entry is changed after the root is set, so the branch no longer
     *  leads to the root. Friend access reaches the otherwise-private members. */
    CAuxPow getWithParentBranch(size_t n, bool change_entry = false) const
    {
        CAuxPow res = get();
        res.vMerkleBranch.clear();
        uint256 root = res.coinbaseTx->GetHash();
        for (size_t i = 0; i < n; ++i) {
            res.vMerkleBranch.push_back(ArithToUint256(arith_uint256(1000 + i)));
            root = Hash(root, res.vMerkleBranch.back());
        }
        res.parentBlock.hashMerkleRoot = root;
        if (change_entry) res.vMerkleBranch.at(n / 2) = ArithToUint256(arith_uint256(7));
        return res;
    }

    /**
     * Build a data vector to embed in the coinbase: optionally the merged-mining
     * header, then the aux root, the merkle tree size and the nonce (all LE32).
     */
    static valtype buildCoinbaseData(bool header, const valtype& auxRoot,
                                     unsigned h, int nonce);
};

CAuxpowBuilder::CAuxpowBuilder(int baseVersion, int chainId)
    : auxpowChainIndex(-1)
{
    parentBlock.SetBaseVersion(baseVersion, chainId);
}

void CAuxpowBuilder::setCoinbase(const CScript& scr)
{
    CMutableTransaction mtx;
    mtx.vin.resize(1);
    mtx.vin[0].prevout.SetNull();
    mtx.vin[0].scriptSig = scr;

    parentBlock.vtx.clear();
    parentBlock.vtx.push_back(MakeTransactionRef(std::move(mtx)));
    parentBlock.hashMerkleRoot = BlockMerkleRoot(parentBlock);
}

valtype CAuxpowBuilder::buildAuxpowChain(const uint256& hashAux, unsigned h, int index)
{
    auxpowChainIndex = index;

    /* Just use "something" for the branch. Doesn't really matter. */
    auxpowChainMerkleBranch.clear();
    for (unsigned i = 0; i < h; ++i)
        auxpowChainMerkleBranch.push_back(ArithToUint256(arith_uint256(i)));

    const uint256 hash
        = CAuxPow::CheckMerkleBranch(hashAux, auxpowChainMerkleBranch, index);

    valtype res = std::vector<unsigned char>(hash.begin(), hash.end());
    std::reverse(res.begin(), res.end());
    return res;
}

CAuxPow CAuxpowBuilder::get(const CTransactionRef tx) const
{
    CTransactionRef cb = tx;
    CAuxPow res(std::move(cb));
    /* The parent coinbase is always taken to be at position 0 (as in v14);
       passing a non-coinbase tx therefore yields a mismatching branch. */
    res.vMerkleBranch = ComputeMerkleBranch(parentBlock, 0);
    res.vChainMerkleBranch = auxpowChainMerkleBranch;
    res.nChainIndex = auxpowChainIndex;
    res.parentBlock = parentBlock; // slices CBlock -> CPureBlockHeader (the header)
    return res;
}

valtype CAuxpowBuilder::buildCoinbaseData(bool header, const valtype& auxRoot,
                                          unsigned h, int nonce)
{
    valtype res;

    if (header)
        res.insert(res.end(), pchMergedMiningHeader,
                   pchMergedMiningHeader + sizeof(pchMergedMiningHeader));
    res.insert(res.end(), auxRoot.begin(), auxRoot.end());

    const uint32_t size = (1u << h);
    for (int i = 0; i < 4; ++i)
        res.push_back((size >> (8 * i)) & 0xff);
    const uint32_t n = static_cast<uint32_t>(nonce);
    for (int i = 0; i < 4; ++i)
        res.push_back((n >> (8 * i)) & 0xff);

    return res;
}

/* ************************************************************************** */

BOOST_AUTO_TEST_CASE(check_auxpow)
{
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const Consensus::Params& params = chainParams->GetConsensus();

    CAuxpowBuilder builder(5, 42);
    CAuxPow auxpow;

    const uint256 hashAux = ArithToUint256(arith_uint256(12345));
    const int32_t ourChainId = params.nAuxpowChainId;
    const unsigned height = 30;
    const int nonce = 7;
    int index;

    valtype auxRoot, data;
    CScript scr;

    /* Build a correct auxpow. The height is the maximally allowed one. */
    index = CAuxPow::getExpectedIndex(nonce, ourChainId, height);
    auxRoot = builder.buildAuxpowChain(hashAux, height, index);
    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
    scr = CScript() << 2809 << 2013 << OP_2 << data;
    builder.setCoinbase(scr);
    BOOST_CHECK(builder.get().check(hashAux, ourChainId, params));

    /* Invalid if we change either the aux block's hash or the chain ID. */
    uint256 modifiedAux(hashAux);
    tamperWith(modifiedAux);
    BOOST_CHECK(!builder.get().check(modifiedAux, ourChainId, params));
    BOOST_CHECK(!builder.get().check(hashAux, ourChainId + 1, params));

    /* Non-coinbase parent tx should fail. Note that we can't just copy the
       coinbase literally, as we need a tx with a different hash. */
    const CTransactionRef oldCoinbase = builder.parentBlock.vtx[0];
    builder.setCoinbase(scr << 5);
    builder.parentBlock.vtx.push_back(oldCoinbase);
    builder.parentBlock.hashMerkleRoot = BlockMerkleRoot(builder.parentBlock);
    auxpow = builder.get(builder.parentBlock.vtx[0]);
    BOOST_CHECK(auxpow.check(hashAux, ourChainId, params));
    auxpow = builder.get(builder.parentBlock.vtx[1]);
    BOOST_CHECK(!auxpow.check(hashAux, ourChainId, params));

    /* With fStrictChainId false (Argentum, every net), CAuxPow::check accepts a
       parent that carries our chain ID. From its height, CheckStrictChainId refuses
       a parent that carries our folded chain ID. */
    CAuxpowBuilder builder2(builder);
    builder2.parentBlock.SetChainId(100);
    BOOST_CHECK(builder2.get().check(hashAux, ourChainId, params));
    builder2.parentBlock.SetChainId(ourChainId);
    // Removed for Argentum (fStrictChainId == false):
    // BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    /* Disallow too long merkle branches. */
    builder2 = builder;
    index = CAuxPow::getExpectedIndex(nonce, ourChainId, height + 1);
    auxRoot = builder2.buildAuxpowChain(hashAux, height + 1, index);
    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height + 1, nonce);
    scr = CScript() << 2809 << 2013 << OP_2 << data;
    builder2.setCoinbase(scr);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    /* arg: the PARENT-block merkle branch (vMerkleBranch) has no length limit, as
       in the old client and in Namecoin; only the chain merkle branch above is
       limited. The parent block is made by the miner and is not checked against
       another chain, so a proof with a longer branch is valid on the old client's
       network and must be valid here. A changed entry must still fail at every
       length: the branch is hashed and compared with the parent's merkle root.
       The largest length here is more than a block can carry (12.8 MB of
       entries); it shows only that check() has no length rule of its own. */
    for (const size_t n : std::initializer_list<size_t>{0, 1, 30, 31, 32, 1000, 400000}) {
        BOOST_CHECK_MESSAGE(builder.getWithParentBranch(n).check(hashAux, ourChainId, params),
                            "a valid parent branch of " << n << " entries is refused");
        if (n == 0) continue;
        BOOST_CHECK_MESSAGE(!builder.getWithParentBranch(n, /*change_entry=*/true).check(hashAux, ourChainId, params),
                            "a changed parent branch of " << n << " entries is accepted");
    }

    /* Verify that we compare correctly to the parent block's merkle root. */
    builder2 = builder;
    BOOST_CHECK(builder2.get().check(hashAux, ourChainId, params));
    tamperWith(builder2.parentBlock.hashMerkleRoot);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    /* Build a non-header legacy version and check that it is also accepted. */
    builder2 = builder;
    index = CAuxPow::getExpectedIndex(nonce, ourChainId, height);
    auxRoot = builder2.buildAuxpowChain(hashAux, height, index);
    data = CAuxpowBuilder::buildCoinbaseData(false, auxRoot, height, nonce);
    scr = CScript() << 2809 << 2013 << OP_2 << data;
    builder2.setCoinbase(scr);
    BOOST_CHECK(builder2.get().check(hashAux, ourChainId, params));

    /* However, various attempts at smuggling two roots in should be detected. */

    const valtype wrongAuxRoot
        = builder2.buildAuxpowChain(modifiedAux, height, index);
    valtype data2
        = CAuxpowBuilder::buildCoinbaseData(false, wrongAuxRoot, height, nonce);
    builder2.setCoinbase(CScript() << data << data2);
    BOOST_CHECK(builder2.get().check(hashAux, ourChainId, params));
    builder2.setCoinbase(CScript() << data2 << data);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    data2 = CAuxpowBuilder::buildCoinbaseData(true, wrongAuxRoot, height, nonce);
    builder2.setCoinbase(CScript() << data << data2);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));
    builder2.setCoinbase(CScript() << data2 << data);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
    builder2.setCoinbase(CScript() << data << data2);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));
    builder2.setCoinbase(CScript() << data2 << data);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    data2 = CAuxpowBuilder::buildCoinbaseData(false, wrongAuxRoot, height, nonce);
    builder2.setCoinbase(CScript() << data << data2);
    BOOST_CHECK(builder2.get().check(hashAux, ourChainId, params));
    builder2.setCoinbase(CScript() << data2 << data);
    BOOST_CHECK(builder2.get().check(hashAux, ourChainId, params));

    /* Verify that the appended nonce/size values are checked correctly. */

    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
    builder2.setCoinbase(CScript() << data);
    BOOST_CHECK(builder2.get().check(hashAux, ourChainId, params));

    data.pop_back();
    builder2.setCoinbase(CScript() << data);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height - 1, nonce);
    builder2.setCoinbase(CScript() << data);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce + 3);
    builder2.setCoinbase(CScript() << data);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    /* Put the aux hash in an invalid merkle tree position. */

    auxRoot = builder.buildAuxpowChain(hashAux, height, index + 1);
    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
    builder2.setCoinbase(CScript() << data);
    BOOST_CHECK(!builder2.get().check(hashAux, ourChainId, params));

    auxRoot = builder.buildAuxpowChain(hashAux, height, index);
    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
    builder2.setCoinbase(CScript() << data);
    BOOST_CHECK(builder2.get().check(hashAux, ourChainId, params));
}

/* ************************************************************************** */

/**
 * Mine a (parent) block header for the given algo, either to satisfy or to fail
 * the PoW target encoded by nBits.
 */
static void mineBlock(CPureBlockHeader& block, int algo, bool ok, uint32_t nBits,
                      const Consensus::Params& params)
{
    arith_uint256 target;
    target.SetCompact(nBits);

    block.nNonce = 0;
    while (true) {
        const bool nowOk
            = (UintToArith256(block.GetPoWHash(algo, params)) <= target);
        if (ok == nowOk)
            break;
        ++block.nNonce;
    }
}

BOOST_AUTO_TEST_CASE(auxpow_coinbase_no_inputs)
{
    /* A parent coinbase with no inputs at all. The guard that rejects it
       (auxpow.cpp, "Aux POW coinbase has no inputs") stands immediately in front
       of `coinbaseTx->vin[0]`, and everything it protects is peer-supplied: an
       attacker picks the parent block, so without the guard a forged header
       reads element 0 of an empty vector.

       Reaching the guard is the whole difficulty. It sits AFTER the check that
       the coinbase hashes into the parent's merkle root, so a vin-less
       transaction cannot simply be handed over -- it has to genuinely be the
       parent's only transaction, with the root recomputed over it. */
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const Consensus::Params& params = chainParams->GetConsensus();
    const int32_t ourChainId = params.nAuxpowChainId;

    const unsigned height = 3;
    const int nonce = 7;
    const int index = CAuxPow::getExpectedIndex(nonce, ourChainId, height);

    CBlockHeader block;
    block.SetBaseVersion(BLOCK_VERSION_DEFAULT | GetVersionForAlgo(ALGO_SHA256D), ourChainId);
    block.SetAuxpowVersion(true);

    CAuxpowBuilder builder(5, 42);
    builder.buildAuxpowChain(block.GetHash(), height, index);

    CMutableTransaction mtx;
    mtx.vout.emplace_back(0, CScript() << OP_TRUE);
    BOOST_REQUIRE(mtx.vin.empty());
    builder.parentBlock.vtx.clear();
    builder.parentBlock.vtx.push_back(MakeTransactionRef(std::move(mtx)));
    builder.parentBlock.hashMerkleRoot = BlockMerkleRoot(builder.parentBlock);

    const CAuxPow auxpow = builder.get();
    /* Single-transaction parent, so the branch is empty and the coinbase hashes
       straight to the root: the merkle check ahead of the guard passes, which is
       what proves the guard itself is what rejects this. */
    BOOST_REQUIRE(builder.parentBlock.vtx[0]->vin.empty());
    BOOST_CHECK(!auxpow.check(block.GetHash(), ourChainId, params));
}

/* ************************************************************************** */

BOOST_AUTO_TEST_CASE(auxpow_pow)
{
    /* Regtest parameters give an easy difficulty (powLimit ~ 2^255-1, so ~half
       of nonces meet/miss the target -- both ok and !ok mine in a few hashes). */
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const Consensus::Params& params = chainParams->GetConsensus();

    const int algo = ALGO_SHA256D;
    const uint32_t nBits = UintToArith256(params.powLimit).GetCompact();
    const int32_t ourChainId = params.nAuxpowChainId;

    /* ********** native (non-auxpow) block ********** */
    CBlockHeader block;
    block.nBits = nBits;
    block.SetBaseVersion(BLOCK_VERSION_DEFAULT | GetVersionForAlgo(algo), ourChainId);
    BOOST_CHECK(!block.IsAuxpow());
    BOOST_CHECK_EQUAL(block.GetAlgo(), ALGO_SHA256D);

    mineBlock(block, algo, true, nBits, params);
    BOOST_CHECK(CheckAuxPowProofOfWork(block, params));
    mineBlock(block, algo, false, nBits, params);
    BOOST_CHECK(!CheckAuxPowProofOfWork(block, params));

    /* Auxpow flag set but no auxpow data attached -> reject. */
    mineBlock(block, algo, true, nBits, params);
    block.SetAuxpowVersion(true);
    BOOST_CHECK(!CheckAuxPowProofOfWork(block, params));
    /* arg: setting the flag changes the header, so the call above can also fail on
       proof of work. With the hash check off (as CheckArgentumHeaderPoW calls it)
       only the flag rule can refuse the header. */
    BOOST_CHECK(!CheckAuxPowProofOfWork(block, params, /*fCheckHash=*/false));
    block.SetAuxpowVersion(false);
    BOOST_CHECK(CheckAuxPowProofOfWork(block, params, /*fCheckHash=*/false));

    /* ********** block carrying an auxpow ********** */
    CAuxpowBuilder builder(5, 42);
    const unsigned height = 3;
    const int nonce = 7;
    const int index = CAuxPow::getExpectedIndex(nonce, ourChainId, height);
    valtype auxRoot, data;

    /* Valid auxpow linkage, but the parent block's PoW is not solved -> reject. */
    block.SetAuxpowVersion(true);
    auxRoot = builder.buildAuxpowChain(block.GetHash(), height, index);
    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
    builder.setCoinbase(CScript() << data);
    mineBlock(builder.parentBlock, algo, false, nBits, params);
    block.SetAuxpow(std::make_unique<CAuxPow>(builder.get()));
    BOOST_CHECK(!CheckAuxPowProofOfWork(block, params));

    /* Solve the parent block's PoW -> accept. */
    mineBlock(builder.parentBlock, algo, true, nBits, params);
    block.SetAuxpow(std::make_unique<CAuxPow>(builder.get()));
    BOOST_CHECK(CheckAuxPowProofOfWork(block, params));

    /* Auxpow data present but the version flag cleared -> reject. The block hash
       must not change between the two states (the auxpow committed to the
       flag-set hash). */
    const uint256 hashWithAux = block.GetHash();
    block.SetAuxpowVersion(false);
    BOOST_CHECK(!CheckAuxPowProofOfWork(block, params));
    block.SetAuxpowVersion(true);
    BOOST_CHECK_EQUAL(block.GetHash().GetHex(), hashWithAux.GetHex());
    BOOST_CHECK(CheckAuxPowProofOfWork(block, params));

    /* The auxpow parent block must not itself carry the auxpow version. */
    {
        CAuxpowBuilder pbuilder(5, 42);
        pbuilder.parentBlock.SetAuxpowVersion(true);
        auxRoot = pbuilder.buildAuxpowChain(block.GetHash(), height, index);
        data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
        pbuilder.setCoinbase(CScript() << data);
        mineBlock(pbuilder.parentBlock, algo, true, nBits, params);
        block.SetAuxpow(std::make_unique<CAuxPow>(pbuilder.get()));
        BOOST_CHECK(!CheckAuxPowProofOfWork(block, params));
    }

    /* Merge-mining is only allowed on SHA256D or SCRYPT. A valid linkage on,
       say, GROESTL is rejected. arg: the parent here is not mined, so the default
       call can also fail on its proof of work; the call with the hash check off
       (as CheckArgentumHeaderPoW calls it) can only fail on the algo rule. The
       same header on SHA256D passes that call, so the algo is what differs. */
    {
        CBlockHeader gblock;
        gblock.nBits = nBits;
        gblock.SetBaseVersion(BLOCK_VERSION_DEFAULT | GetVersionForAlgo(ALGO_GROESTL),
                              ourChainId);
        gblock.SetAuxpowVersion(true);
        BOOST_CHECK_EQUAL(gblock.GetAlgo(), ALGO_GROESTL);

        CAuxpowBuilder gbuilder(5, 42);
        auxRoot = gbuilder.buildAuxpowChain(gblock.GetHash(), height, index);
        data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
        gbuilder.setCoinbase(CScript() << data);
        gblock.SetAuxpow(std::make_unique<CAuxPow>(gbuilder.get()));
        BOOST_CHECK(gblock.auxpow->check(gblock.GetHash(), gblock.GetChainId(), params));
        BOOST_CHECK(!CheckAuxPowProofOfWork(gblock, params));
        BOOST_CHECK(!CheckAuxPowProofOfWork(gblock, params, /*fCheckHash=*/false));

        CBlockHeader sblock;
        sblock.nBits = nBits;
        sblock.SetBaseVersion(BLOCK_VERSION_DEFAULT | GetVersionForAlgo(ALGO_SHA256D),
                              ourChainId);
        sblock.SetAuxpowVersion(true);
        CAuxpowBuilder sbuilder(5, 42);
        auxRoot = sbuilder.buildAuxpowChain(sblock.GetHash(), height, index);
        data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
        sbuilder.setCoinbase(CScript() << data);
        sblock.SetAuxpow(std::make_unique<CAuxPow>(sbuilder.get()));
        BOOST_CHECK(CheckAuxPowProofOfWork(sblock, params, /*fCheckHash=*/false));
    }

    /* Modifying the block invalidates the (otherwise valid) auxpow. */
    block.SetAuxpowVersion(true);
    auxRoot = builder.buildAuxpowChain(block.GetHash(), height, index);
    data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
    builder.setCoinbase(CScript() << data);
    mineBlock(builder.parentBlock, algo, true, nBits, params);
    block.SetAuxpow(std::make_unique<CAuxPow>(builder.get()));
    BOOST_CHECK(CheckAuxPowProofOfWork(block, params));
    tamperWith(block.hashMerkleRoot);
    BOOST_CHECK(!CheckAuxPowProofOfWork(block, params));
}

/* ************************************************************************** */

/**
 * Mine a parent header until its scrypt and its sha256d hash land on the two
 * requested sides of the target. The two judges only tell each other apart when
 * they disagree, so pinning WHICH one judges the parent means building that
 * disagreement on purpose. Roughly four tries at the regtest powLimit.
 *
 * The nonce is chosen through GetPoWHash, never through GetBasePoWHash, even
 * though the parent is judged by the latter. The two carry independent switch
 * statements, and a helper that shared the one under test would stop being able
 * to pose the question the moment that one broke: a mutant would fail this
 * search rather than the assertion it is supposed to fail. For a header that is
 * not equihash-layout the two agree byte for byte, which is asserted below
 * rather than assumed.
 */
static void mineParentSplit(CPureBlockHeader& parent, bool scryptOk, bool sha256Ok,
                            uint32_t nBits, const Consensus::Params& params)
{
    BOOST_REQUIRE(parent.GetAlgo() != ALGO_EQUIHASH);

    arith_uint256 target;
    target.SetCompact(nBits);

    for (parent.nNonce = 0; parent.nNonce < 10000; ++parent.nNonce) {
        const bool nowScrypt
            = (UintToArith256(parent.GetPoWHash(ALGO_SCRYPT, params)) <= target);
        const bool nowSha
            = (UintToArith256(parent.GetPoWHash(ALGO_SHA256D, params)) <= target);
        if (nowScrypt == scryptOk && nowSha == sha256Ok)
            return;
    }
    BOOST_FAIL("no nonce split the two parent hashes as requested");
}

BOOST_AUTO_TEST_CASE(auxpow_pow_scrypt_parent)
{
    /* auxpow_pow above proves the merge-mined path on SHA256D only. SCRYPT is the
       other algo merge-mining is allowed on, and it takes a different route: the
       parent is judged by GetBasePoWHash's scrypt arm rather than the base block
       id. That arm is easy to lose silently, because the switch falls through to
       `default: return GetBaseHash()` -- drop `case ALGO_SCRYPT:` and scrypt
       parents simply start being judged by sha256d, with nothing to say so. The
       property pinned here is therefore WHICH hash judges the parent, not that
       scrypt sits on the allow-list. */
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const Consensus::Params& params = chainParams->GetConsensus();

    const uint32_t nBits = UintToArith256(params.powLimit).GetCompact();
    const int32_t ourChainId = params.nAuxpowChainId;

    CBlockHeader block;
    block.nBits = nBits;
    block.SetBaseVersion(BLOCK_VERSION_DEFAULT | GetVersionForAlgo(ALGO_SCRYPT), ourChainId);
    block.SetAuxpowVersion(true);
    BOOST_CHECK_EQUAL(block.GetAlgo(), ALGO_SCRYPT);

    const unsigned height = 3;
    const int nonce = 7;
    const int index = CAuxPow::getExpectedIndex(nonce, ourChainId, height);

    CAuxpowBuilder builder(5, 42);
    const valtype auxRoot = builder.buildAuxpowChain(block.GetHash(), height, index);
    const valtype data = CAuxpowBuilder::buildCoinbaseData(true, auxRoot, height, nonce);
    builder.setCoinbase(CScript() << data);

    /* Parent solved under scrypt but NOT under sha256d: accepted only if the aux
       block's own algo picks the judge. */
    mineParentSplit(builder.parentBlock, /*scryptOk=*/true, /*sha256Ok=*/false, nBits, params);
    block.SetAuxpow(std::make_unique<CAuxPow>(builder.get()));
    BOOST_CHECK(CheckAuxPowProofOfWork(block, params));

    /* The converse. A sha256d-solved parent is worth nothing to a scrypt block,
       and this is the direction that catches a judge quietly falling back to the
       base block id. */
    mineParentSplit(builder.parentBlock, /*scryptOk=*/false, /*sha256Ok=*/true, nBits, params);
    block.SetAuxpow(std::make_unique<CAuxPow>(builder.get()));
    BOOST_CHECK(!CheckAuxPowProofOfWork(block, params));
}

/* ************************************************************************** */

BOOST_AUTO_TEST_CASE(auxpow_create)
{
    /* Exercise the createAuxPow / initAuxPow construction helpers: the auxpow
       they build must already verify (merkle linkage) against the header, and
       mining its parent must make the full PoW valid. */
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const Consensus::Params& params = chainParams->GetConsensus();

    CBlockHeader header;
    header.nBits = UintToArith256(params.powLimit).GetCompact();
    header.SetBaseVersion(BLOCK_VERSION_DEFAULT | GetVersionForAlgo(ALGO_SHA256D),
                          params.nAuxpowChainId);

    CPureBlockHeader& parent = CAuxPow::initAuxPow(header);
    BOOST_CHECK(header.IsAuxpow());
    BOOST_CHECK(header.auxpow != nullptr);

    /* Merkle linkage is already valid; only the parent PoW is missing. (At the
       easy regtest target an unmined parent may meet it by chance, so mine the
       parent explicitly to fail before asserting rejection.) */
    BOOST_CHECK(header.auxpow->check(header.GetHash(), header.GetChainId(), params));
    mineBlock(parent, ALGO_SHA256D, false, header.nBits, params);
    BOOST_CHECK(!CheckAuxPowProofOfWork(header, params));

    mineBlock(parent, ALGO_SHA256D, true, header.nBits, params);
    BOOST_CHECK(CheckAuxPowProofOfWork(header, params));
}

/* ************************************************************************** */

BOOST_AUTO_TEST_CASE(auxpow_serialization)
{
    /* Round-trip a full header (incl. auxpow) through a versionless DataStream,
       exercising the CBlockHeader/CAuxPow (de)serialization and the
       DataStream::GetVersion shim that keys the embedded coinbase tx. */
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const Consensus::Params& params = chainParams->GetConsensus();

    CBlockHeader header;
    header.nBits = UintToArith256(params.powLimit).GetCompact();
    header.SetBaseVersion(BLOCK_VERSION_DEFAULT | GetVersionForAlgo(ALGO_SHA256D),
                          params.nAuxpowChainId);
    CPureBlockHeader& parent = CAuxPow::initAuxPow(header);
    mineBlock(parent, ALGO_SHA256D, true, header.nBits, params);
    BOOST_CHECK(CheckAuxPowProofOfWork(header, params));

    DataStream ss;
    ss << header;
    CBlockHeader header2;
    ss >> header2;

    BOOST_CHECK(header2.IsAuxpow());
    BOOST_CHECK(header2.auxpow != nullptr);
    BOOST_CHECK_EQUAL(header.GetHash().GetHex(), header2.GetHash().GetHex());
    BOOST_CHECK(CheckAuxPowProofOfWork(header2, params));
}

/* ************************************************************************** */

// arg: a witness in the proof's coinbase is covered by nothing, so it is dropped on reading, on every input. What comes
// back is the proof without it, byte for byte, and it still checks.
BOOST_AUTO_TEST_CASE(auxpow_coinbase_witness_dropped_on_read)
{
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const Consensus::Params& params = chainParams->GetConsensus();
    const int ourChainId = params.nAuxpowChainId;
    const uint256 hashAux = ArithToUint256(arith_uint256(12345));

    CAuxpowBuilder builder(5, 42);
    const valtype auxRoot = builder.buildAuxpowChain(hashAux, 0, 0);
    const valtype data = builder.buildCoinbaseData(true, auxRoot, 0, 0);
    builder.setCoinbase(CScript() << data);

    CMutableTransaction plain{*builder.parentBlock.vtx[0]};
    plain.vin.emplace_back(COutPoint{ArithToUint256(arith_uint256(1)), 0});
    // None of these is the default, so that losing one on the way shows.
    plain.vin[1].nSequence = 7;
    plain.vout.emplace_back(1000, CScript() << OP_TRUE);
    plain.nLockTime = 12345;
    builder.parentBlock.vtx[0] = MakeTransactionRef(plain);
    builder.parentBlock.hashMerkleRoot = BlockMerkleRoot(builder.parentBlock);
    CMutableTransaction witnessed{plain};
    witnessed.vin[0].scriptWitness.stack.emplace_back(1000, 0x01);
    witnessed.vin[1].scriptWitness.stack.emplace_back(1000, 0x02);

    const CAuxPow without{builder.get(MakeTransactionRef(plain))};
    const CAuxPow with{builder.get(MakeTransactionRef(witnessed))};
    BOOST_CHECK(with.check(hashAux, ourChainId, params));

    DataStream sent, expected;
    sent << with;
    expected << without;
    BOOST_CHECK_GT(sent.size(), expected.size() + 2000);

    CAuxPow received;
    sent >> received;
    BOOST_CHECK(sent.empty());
    DataStream again;
    again << received;
    BOOST_CHECK(again.str() == expected.str());
    BOOST_CHECK(received.check(hashAux, ourChainId, params));
}

BOOST_AUTO_TEST_CASE(auxpow_parent_header_equihash_algo_stays_base)
{
    // arg: RESTORE-WITH-ALGO-SWAP -- HIGH PRIORITY. This guards a real regression that stalled
    // mainnet IBD at height 3,328,000. It cannot run while no algo changes the header layout
    // (base and extended forms are identical, so the "hashes differ" assertion is unprovable).
    // It MUST be re-enabled in the same change that wires up the upgrade algo values.
    BOOST_TEST_MESSAGE("SKIPPED (algo values reserved): no layout-changing algo exists to collide");
    return;
    /* arg: regression for the equihash x auxpow-parent-header collision -- the bug that stalled the
       mainnet network IBD at height 3,328,000. An auxpow PARENT is a FOREIGN chain header whose version
       bits are outside our control (BIP320 version-rolling sets bits 13-28, above the algo field at bits
       9-11, and the reserved equihash algo value can land in a parent's version). The parent MUST always
       (de)serialize + hash as the base 80-byte header, NEVER the equihash extended layout. Pre-fix the
       parent went through the algo-gated CPureBlockHeader::SERIALIZE_METHODS, so a parent whose version
       carried the reserved equihash algo value was read as the extended layout -> 'bad equihash solution
       size' throw + wrong parent PoW. */
    const auto chainParams = CreateChainParams(*m_node.args, ChainType::REGTEST);
    const Consensus::Params& params = chainParams->GetConsensus();

    // A parent header whose version decodes as ALGO_EQUIHASH -- exactly the trigger condition.
    CAuxpowBuilder builder(BLOCK_VERSION_DEFAULT | BLOCK_VERSION_EQUIHASH, 0x00);
    builder.setCoinbase(CScript() << 5);
    const CAuxPow auxpow = builder.get();
    BOOST_CHECK_EQUAL(auxpow.getParentBlock().GetAlgo(), ALGO_EQUIHASH);

    // The base path genuinely diverges from the (buggy) algo-gated path for this bit-set parent.
    BOOST_CHECK(auxpow.getParentBlock().GetBaseHash() != auxpow.getParentBlock().GetHash());
    // getParentBlockHash / PoW are taken over the BASE 80-byte header (never the equihash layout).
    BOOST_CHECK(auxpow.getParentBlockHash() == auxpow.getParentBlock().GetBaseHash());
    BOOST_CHECK(auxpow.getParentBlockPoWHash(ALGO_SHA256D, params) == auxpow.getParentBlock().GetBaseHash());

    // Round-trip the CAuxPow through serialization: must NOT throw, and the parent must come back as an
    // 80-byte base header (no equihash extension fields populated), stream consumed exactly.
    DataStream ss;
    ss << auxpow;
    CAuxPow auxpow2;
    BOOST_REQUIRE_NO_THROW(ss >> auxpow2);          // pre-fix: threw 'bad equihash solution size'
    BOOST_CHECK(ss.empty());                        // parent read as base 80 bytes, not the extended layout
    BOOST_CHECK(auxpow2.getParentBlock().nSolution.empty());
    BOOST_CHECK_EQUAL(auxpow2.getParentBlock().nVersion, auxpow.getParentBlock().nVersion);
    BOOST_CHECK(auxpow2.getParentBlockHash() == auxpow.getParentBlockHash());
}

/* ************************************************************************** */

/**
 * Subclass that opens AuxpowMiner's template cache to the tests (see the friend
 * declaration in rpc/auxpow_miner.h). Both cases below turn on what the cache
 * holds after a rebuild that the clock triggered. createauxblock itself cannot
 * hold the clock still across two calls; on regtest the setmocktime RPC can,
 * since it calls the same SetMockTime these cases use.
 */
class AuxpowMinerForTest : public AuxpowMiner
{
private:
    const node::NodeContext& m_node;

public:
    explicit AuxpowMinerForTest(const node::NodeContext& n) : m_node(n) {}

    using AuxpowMiner::cs;

    const CBlock* getCurrentBlock(const CScript& scriptPubKey, int algo, uint256& target)
    {
        return AuxpowMiner::getCurrentBlock(*m_node.chainman, *m_node.mempool,
                                            scriptPubKey, algo, target);
    }
};

/** Spend the block-1 premine into the mempool, leaving a 1 COIN fee. */
static void FundMempool(TestChain100Setup& setup)
{
    setup.CreateValidMempoolTransaction(
        /*input_transaction=*/setup.m_coinbase_txns[0], /*input_vout=*/0,
        /*input_height=*/0, /*input_signing_key=*/setup.coinbaseKey,
        /*output_destination=*/GetScriptForDestination(PKHash(setup.coinbaseKey.GetPubKey())),
        /*output_amount=*/CAmount(199999 * COIN), /*submit=*/true);
}

BOOST_FIXTURE_TEST_CASE(auxpow_miner_blockRegeneration, TestChain100Setup)
{
    AuxpowMinerForTest miner(m_node);
    LOCK(miner.cs);

    /* The rebuild decision reads GetTime(), so the clock is pinned for the whole
       case. The base is the clock the fixture left behind, never the tip's median
       time: moving it backwards would make the block mined below unacceptable,
       and the tip-change arm would then silently assert nothing. */
    const int64_t baseTime = GetTime();
    SetMockTime(baseTime);

    const CScript scriptPubKey = CScript() << OP_TRUE;
    uint256 target;

    const CBlock* pblock1 = miner.getCurrentBlock(scriptPubKey, ALGO_SHA256D, target);
    BOOST_REQUIRE(pblock1 != nullptr);
    const uint256 hash1 = pblock1->GetHash();
    /* fEasyPow hands every algo the same powLimit on regtest, so nBits cannot
       witness the algo -- read it off the version instead. */
    BOOST_CHECK_EQUAL(pblock1->GetAlgo(), ALGO_SHA256D);
    BOOST_CHECK(pblock1->IsAuxpow());

    /* The returned target is the template's own nBits. */
    arith_uint256 expected;
    expected.SetCompact(pblock1->nBits);
    BOOST_CHECK(target == ArithToUint256(expected));

    /* Time alone does not age out a template while the mempool is unchanged. */
    SetMockTime(baseTime + 100);
    const CBlock* pblock = miner.getCurrentBlock(scriptPubKey, ALGO_SHA256D, target);
    BOOST_CHECK(pblock == pblock1);
    BOOST_CHECK(pblock->GetHash() == hash1);

    /* A new tip empties the cache, so the next call must rebuild. The allocation
       can be reused once the old blocks are freed, so only the hash is a reliable
       witness here -- not the pointer. */
    const int heightBefore = WITH_LOCK(cs_main, return m_node.chainman->ActiveHeight());
    CreateAndProcessBlock({}, scriptPubKey);
    BOOST_REQUIRE_EQUAL(WITH_LOCK(cs_main, return m_node.chainman->ActiveHeight()), heightBefore + 1);

    const CBlock* pblock2 = miner.getCurrentBlock(scriptPubKey, ALGO_SHA256D, target);
    BOOST_REQUIRE(pblock2 != nullptr);
    const uint256 hash2 = pblock2->GetHash();
    BOOST_CHECK(hash2 != hash1);

    /* A mempool change alone is not enough either: it only forces a rebuild once
       60s have passed since the cached template was built, which was at
       baseTime + 100. */
    const unsigned int updatedBefore = m_node.mempool->GetTransactionsUpdated();
    FundMempool(*this);
    BOOST_REQUIRE(m_node.mempool->GetTransactionsUpdated() != updatedBefore);

    SetMockTime(baseTime + 160);  // exactly 60s later, still cached
    pblock = miner.getCurrentBlock(scriptPubKey, ALGO_SHA256D, target);
    BOOST_CHECK(pblock == pblock2);
    BOOST_CHECK(pblock->GetHash() == hash2);

    SetMockTime(baseTime + 161);  // one second past the bound, rebuilt
    const CBlock* pblock3 = miner.getCurrentBlock(scriptPubKey, ALGO_SHA256D, target);
    BOOST_REQUIRE(pblock3 != nullptr);
    BOOST_CHECK(pblock3 != pblock2);
    BOOST_CHECK(pblock3->GetHash() != hash2);
}

BOOST_FIXTURE_TEST_CASE(auxpow_miner_cacheOverwriteAfterRefresh, TestChain100Setup)
{
    AuxpowMinerForTest miner(m_node);
    LOCK(miner.cs);

    const int64_t baseTime = GetTime();
    SetMockTime(baseTime);

    const CScript scriptPubKey = CScript() << OP_TRUE;
    uint256 target;

    const CBlock* pblock1 = miner.getCurrentBlock(scriptPubKey, ALGO_SHA256D, target);
    BOOST_REQUIRE(pblock1 != nullptr);
    const uint256 hash1 = pblock1->GetHash();

    /* Change the mempool and step past the 60s bound. The next call rebuilds for
       a tip that has NOT changed, which is the only path that writes a cache key
       that is already present -- a tip change clears the map first. */
    FundMempool(*this);
    SetMockTime(baseTime + 61);

    const CBlock* pblock2 = miner.getCurrentBlock(scriptPubKey, ALGO_SHA256D, target);
    BOOST_REQUIRE(pblock2 != nullptr);
    BOOST_CHECK(pblock2 != pblock1);
    const uint256 hash2 = pblock2->GetHash();
    BOOST_CHECK(hash2 != hash1);

    /* That call handed back its own local pointer, so it reads the same whether
       or not the cache took the new template. Ask once more with nothing changed:
       the rebuild condition is false now, so this answer comes from the cache and
       nowhere else. An insert that declines to overwrite an existing key leaves
       pblock1 in the map, and every later poll gets the stale template until the
       tip moves. */
    const CBlock* pblock3 = miner.getCurrentBlock(scriptPubKey, ALGO_SHA256D, target);
    BOOST_REQUIRE(pblock3 != nullptr);
    BOOST_CHECK(pblock3 == pblock2);
    BOOST_CHECK(pblock3->GetHash() == hash2);
}

/* ************************************************************************** */

// arg: strict chain ID (CheckStrictChainId): the value our blocks carry and the heights on every network, the
// version the miner builds, the header half and the proof half around the height, and real mainnet versions.

static CBlockHeader HeaderWithVersion(int32_t nVersion)
{
    CBlockHeader header;
    header.nVersion = nVersion;
    return header;
}

/** A merge-mined header with version ownVersion whose proof header has version parentVersion. */
static CBlockHeader MergeMinedHeader(int32_t ownVersion, int32_t parentVersion)
{
    CAuxpowBuilder builder(4, 0);
    builder.parentBlock.nVersion = parentVersion;
    builder.setCoinbase(CScript() << OP_TRUE);
    CBlockHeader header;
    header.SetAuxpow(std::make_unique<CAuxPow>(builder.get()));
    header.nVersion = ownVersion;
    return header;
}

static void CheckStrict(const CBlockHeader& header, const Consensus::Params& p, int nHeight, const std::string& reason)
{
    BlockValidationState state;
    const bool ok{CheckStrictChainId(header, state, p, nHeight)};
    BOOST_CHECK_MESSAGE(ok == reason.empty(), "version " << std::hex << header.nVersion << " at height " << std::dec << nHeight);
    if (!reason.empty()) {
        BOOST_CHECK_EQUAL(state.GetRejectReason(), reason);
        // The kind decides the sender's punishment: a header refusal is punished even by compact block
        // (MaybePunishNodeForBlock).
        BOOST_CHECK(state.GetResult() == BlockValidationResult::BLOCK_INVALID_HEADER);
    }
}

BOOST_AUTO_TEST_CASE(strict_chain_id_params)
{
    const auto params = [&](ChainType chain) { return CreateChainParams(*m_node.args, chain)->GetConsensus(); };
    BOOST_CHECK_EQUAL(params(ChainType::MAIN).nStrictChainIdHeight, 7650000);
    BOOST_CHECK_EQUAL(params(ChainType::TESTNET).nStrictChainIdHeight, 0);
    BOOST_CHECK_EQUAL(params(ChainType::SIGNET).nStrictChainIdHeight, 0);
    BOOST_CHECK_EQUAL(params(ChainType::REGTEST).nStrictChainIdHeight, 0x7FFFFFFF);
    BOOST_CHECK_EQUAL(StrictChainIdField(params(ChainType::MAIN)), 0x24A3);
    BOOST_CHECK_EQUAL(StrictChainIdField(params(ChainType::TESTNET)), 0x24A3);
    BOOST_CHECK_EQUAL(StrictChainIdField(params(ChainType::SIGNET)), 0x24A3);
    BOOST_CHECK_EQUAL(StrictChainIdField(params(ChainType::REGTEST)), 0x205A);
    ArgsManager args;
    args.ForceSetArg("-strictchainidheight", "123");
    BOOST_CHECK_EQUAL(CreateChainParams(args, ChainType::REGTEST)->GetConsensus().nStrictChainIdHeight, 123);
    // arg: on mainnet the rule starts with the algo field rule, at the first subsidy step-down.
    const auto mainnet{params(ChainType::MAIN)};
    BOOST_CHECK_EQUAL(mainnet.nStrictChainIdHeight, mainnet.nStrictAlgoFieldHeight);
    BOOST_CHECK_EQUAL(mainnet.nStrictChainIdHeight, mainnet.nDigitalSilverHeight + mainnet.nDsBootstrapBlocks);
}

// arg: the miner's version (ComputeBlockVersion, then SetBaseVersion with nAuxpowChainId, as node/miner.cpp builds it)
// carries exactly StrictChainIdField, for every algorithm, on every network.
BOOST_AUTO_TEST_CASE(strict_chain_id_miner_version)
{
    for (const ChainType chain : {ChainType::MAIN, ChainType::TESTNET, ChainType::SIGNET, ChainType::REGTEST}) {
        const auto chainparams{CreateChainParams(*m_node.args, chain)};
        const Consensus::Params& p{chainparams->GetConsensus()};
        VersionBitsCache cache;
        for (const int algo : {ALGO_SHA256D, ALGO_SCRYPT, ALGO_LYRA2RE2, ALGO_GROESTL, ALGO_ARGON2D, ALGO_YESCRYPT}) {
            CBlockHeader header;
            header.nVersion = cache.ComputeBlockVersion(nullptr, p, algo);
            header.SetBaseVersion(header.nVersion, p.nAuxpowChainId);
            BOOST_CHECK_EQUAL(header.GetChainId(), StrictChainIdField(p));
        }
    }
}

BOOST_FIXTURE_TEST_CASE(strict_chain_id_template, TestChain100Setup)
{
    const CBlock block{CreateBlock({}, CScript() << OP_TRUE, m_node.chainman->ActiveChainstate())};
    BOOST_CHECK_EQUAL(block.GetChainId(), StrictChainIdField(m_node.chainman->GetConsensus()));
}

BOOST_AUTO_TEST_CASE(strict_chain_id_header)
{
    Consensus::Params p{CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus()};
    const int H{1000};
    p.nStrictChainIdHeight = H;
    // The twelve distinct versions of mainnet blocks 7,300,000 to 7,416,008.
    for (const uint32_t v : {0x24a30104u, 0x24a30a04u, 0x24a30404u, 0x24a30604u, 0x24a30304u, 0x24a30804u}) {
        CheckStrict(HeaderWithVersion(v), p, H - 1, "");
        CheckStrict(HeaderWithVersion(v), p, H, "");
        CheckStrict(HeaderWithVersion(v), p, H + 1, "");
    }
    for (const uint32_t v : {0x23df0304u, 0x23df0604u, 0x23df0404u, 0x23df0a04u, 0x23df0804u, 0x23df0004u}) {
        CheckStrict(HeaderWithVersion(v), p, H - 1, "");
        CheckStrict(HeaderWithVersion(v), p, H, "bad-chain-id");
        CheckStrict(HeaderWithVersion(v), p, H + 1, "bad-chain-id");
    }
    CheckStrict(HeaderWithVersion(1), p, H, "");                        // version 1 is exempt
    CheckStrict(HeaderWithVersion(4), p, H, "bad-chain-id");            // chain ID field 0
    CheckStrict(HeaderWithVersion(0x04a30004), p, H, "bad-chain-id");   // the bare nAuxpowChainId, top bits not folded in
    CheckStrict(HeaderWithVersion(0x04a30004), p, H - 1, "");
    CheckStrict(HeaderWithVersion(0x20000004), p, H, "bad-chain-id");
    CheckStrict(HeaderWithVersion(0x34a30004), p, H, "bad-chain-id");   // one more top bit
    CheckStrict(HeaderWithVersion(0xa4a30004u), p, H, "bad-chain-id");  // negative
    CheckStrict(HeaderWithVersion(0x24a3e004), p, H, "");               // bits 13-15 lie outside the field
}

BOOST_AUTO_TEST_CASE(strict_chain_id_parent)
{
    Consensus::Params p{CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus()};
    const int H{1000};
    p.nStrictChainIdHeight = H;
    // The proof headers of mainnet blocks 7,231,552 to 7,416,654 whose rolled version showed our chain ID.
    for (const uint32_t v : {0x24a3a000u, 0x24a30000u, 0x24a3e000u, 0x24a34000u, 0x24a32000u}) {
        CheckStrict(MergeMinedHeader(0x24a30304, v), p, H - 1, "");
        CheckStrict(MergeMinedHeader(0x24a30304, v), p, H, "bad-parent-chain-id");
        CheckStrict(MergeMinedHeader(0x24a30104, v), p, H + 1, "bad-parent-chain-id");
    }
    // Proof headers that do not carry our chain ID.
    for (const uint32_t v : {0x04a30000u, 0x23df0000u, 0x20000000u, 0x00000000u, 0xa4a30000u, 0x20000202u, 0x205a0000u}) {
        CheckStrict(MergeMinedHeader(0x24a30304, v), p, H, "");
    }
    // A wrong own chain ID is reported first.
    CheckStrict(MergeMinedHeader(0x23df0304, 0x24a32000), p, H, "bad-chain-id");
}

// arg: from nStrictChainIdHeight the chain ID field (bits 16-31) is fixed, and bits 8-11 hold the auxpow flag and the
// algo field: no deployment that can signal may use either, on any network.
BOOST_AUTO_TEST_CASE(strict_chain_id_deployment_bits)
{
    for (const ChainType chain : {ChainType::MAIN, ChainType::TESTNET, ChainType::SIGNET, ChainType::REGTEST}) {
        const auto chainparams{CreateChainParams(*m_node.args, chain)};
        for (const auto& dep : chainparams->GetConsensus().vDeployments) {
            if (dep.nStartTime == Consensus::BIP9Deployment::NEVER_ACTIVE ||
                dep.nStartTime == Consensus::BIP9Deployment::ALWAYS_ACTIVE) continue;
            BOOST_CHECK_MESSAGE(dep.bit < 8 || (dep.bit >= 12 && dep.bit < 16), "deployment bit " << dep.bit);
        }
    }
}

// arg: CheckStrictChainId exempts version 1 (IsLegacy), as Namecoin's chain ID check does. The exemption must never
// admit a block: BIP34 refuses version 1 (bad-version) at every height the rule covers, on every network. The genesis
// block never reaches the header checks, so the first covered height is 1.
BOOST_AUTO_TEST_CASE(strict_chain_id_legacy_version_refused)
{
    for (const ChainType chain : {ChainType::MAIN, ChainType::TESTNET, ChainType::SIGNET, ChainType::REGTEST}) {
        const auto chainparams{CreateChainParams(*m_node.args, chain)};
        const Consensus::Params& p{chainparams->GetConsensus()};
        BOOST_CHECK_LE(p.DeploymentHeight(Consensus::DEPLOYMENT_HEIGHTINCB), std::max(p.nStrictChainIdHeight, 1));
    }
}

/* ************************************************************************** */

// arg: early merge-mined blocks (CheckAuxpowStartHeight). Below nStartAuxPow a block with the auxpow flag is refused as a
// header, with its proof or without it (a header whose proof a headers sync dropped); from the height it passes. A native
// block passes at every height.

static void CheckStart(const CBlockHeader& header, const Consensus::Params& p, int nHeight, bool refused)
{
    BlockValidationState state;
    const bool ok{CheckAuxpowStartHeight(header, state, p, nHeight)};
    BOOST_CHECK_MESSAGE(ok == !refused, "version " << std::hex << header.nVersion << " at height " << std::dec << nHeight);
    if (refused) {
        BOOST_CHECK_EQUAL(state.GetRejectReason(), "early-auxpow-block");
        // The kind decides the sender's punishment, as for the strict chain ID.
        BOOST_CHECK(state.GetResult() == BlockValidationResult::BLOCK_INVALID_HEADER);
    } else {
        BOOST_CHECK(state.IsValid());
    }
}

BOOST_AUTO_TEST_CASE(auxpow_start_height_params)
{
    const auto params = [&](ChainType chain) { return CreateChainParams(*m_node.args, chain)->GetConsensus(); };
    BOOST_CHECK_EQUAL(params(ChainType::MAIN).nStartAuxPow, 1825000);
    BOOST_CHECK_EQUAL(params(ChainType::TESTNET).nStartAuxPow, 1);
    BOOST_CHECK_EQUAL(params(ChainType::SIGNET).nStartAuxPow, 1);
    BOOST_CHECK_EQUAL(params(ChainType::REGTEST).nStartAuxPow, 1);
    ArgsManager args;
    args.ForceSetArg("-startauxpowheight", "123");
    BOOST_CHECK_EQUAL(CreateChainParams(args, ChainType::REGTEST)->GetConsensus().nStartAuxPow, 123);
    BOOST_CHECK_EQUAL(CreateChainParams(args, ChainType::MAIN)->GetConsensus().nStartAuxPow, 1825000); // regtest only
}

BOOST_AUTO_TEST_CASE(auxpow_start_height)
{
    Consensus::Params p{CreateChainParams(*m_node.args, ChainType::MAIN)->GetConsensus()};
    for (const int H : {p.nStartAuxPow, 1000}) {
        p.nStartAuxPow = H;
        const CBlockHeader merged{MergeMinedHeader(0x24a30304, 1)}; // merge-mined sha256d, with its proof
        const CBlockHeader flagged{HeaderWithVersion(0x24a30304)};  // the same flag, no proof
        const CBlockHeader native{HeaderWithVersion(0x24a30204)};   // native sha256d
        BOOST_REQUIRE(merged.IsAuxpow() && merged.auxpow);
        BOOST_REQUIRE(flagged.IsAuxpow() && !flagged.auxpow);
        BOOST_REQUIRE(!native.IsAuxpow());
        for (const CBlockHeader* header : {&merged, &flagged}) {
            CheckStart(*header, p, 1, true);
            CheckStart(*header, p, H - 1, true);
            CheckStart(*header, p, H, false);
            CheckStart(*header, p, H + 1, false);
        }
        for (const int height : {0, 1, H - 1, H, H + 1}) {
            CheckStart(native, p, height, false);
        }
    }
}

/* ************************************************************************** */

BOOST_AUTO_TEST_SUITE_END()
