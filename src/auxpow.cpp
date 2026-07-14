// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2011 Vince Durham
// Copyright (c) 2009-2014 The Bitcoin developers
// Copyright (c) 2014-2023 Daniel Kraft
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <auxpow.h>

#include <consensus/merkle.h>
#include <consensus/params.h>
#include <hash.h>
#include <logging.h>
#include <primitives/block.h>
#include <script/script.h>

#include <algorithm>
#include <cassert>

namespace {

/** Decodes a 32-bit little-endian integer from raw bytes. */
uint32_t DecodeLE32(const unsigned char* bytes)
{
    uint32_t res = 0;
    for (int i = 0; i < 4; ++i) {
        res <<= 8;
        res |= bytes[3 - i];
    }
    return res;
}

} // anonymous namespace

bool CAuxPow::check(const uint256& hashAuxBlock, int nChainId,
                    const Consensus::Params& params) const
{
    if (params.fStrictChainId && parentBlock.GetChainId() == nChainId)
        return error("Aux POW parent has our chain ID");

    if (vChainMerkleBranch.size() > 30)
        return error("Aux POW chain merkle branch too long");

    // arg: bound the parent-block branch too. It is peer-supplied and hashed below
    // (CheckMerkleBranch) before any proof-of-work is verified, so its length is CPU a
    // peer can spend with no work done first. The 64 MiB message envelope (MAX_SIZE) would
    // otherwise let one forged header carry a multi-million-entry branch; this cap rejects
    // that up front. Depth 30 admits a parent of 2^30 transactions -- unreachable by any
    // real block, so it rejects nothing legitimate; matches the vChainMerkleBranch bound above.
    if (vMerkleBranch.size() > 30)
        return error("Aux POW parent block merkle branch too long");

    // Check that the chain merkle root is in the coinbase
    const uint256 nRootHash
        = CheckMerkleBranch(hashAuxBlock, vChainMerkleBranch, nChainIndex);
    std::vector<unsigned char> vchRootHash(nRootHash.begin(), nRootHash.end());
    std::reverse(vchRootHash.begin(), vchRootHash.end()); // correct endian

    // Check that we are in the parent block merkle tree. The parent coinbase is
    // always at index 0 (the legacy nIndex field is discarded on read).
    if (CheckMerkleBranch(coinbaseTx->GetHash(), vMerkleBranch, 0)
            != parentBlock.hashMerkleRoot)
        return error("Aux POW merkle root incorrect");

    // Check that there is at least one input.
    if (coinbaseTx->vin.empty())
        return error("Aux POW coinbase has no inputs");

    const CScript script = coinbaseTx->vin[0].scriptSig;

    // Check that the same work is not submitted twice to our chain.
    const unsigned char* const mmHeaderBegin = pchMergedMiningHeader;
    const unsigned char* const mmHeaderEnd
        = mmHeaderBegin + sizeof(pchMergedMiningHeader);
    CScript::const_iterator pcHead =
        std::search(script.begin(), script.end(), mmHeaderBegin, mmHeaderEnd);

    CScript::const_iterator pc =
        std::search(script.begin(), script.end(), vchRootHash.begin(), vchRootHash.end());

    if (pc == script.end())
        return error("Aux POW missing chain merkle root in parent coinbase");

    if (pcHead != script.end())
    {
        // Enforce only one chain merkle root by checking that a single instance
        // of the merged mining header exists just before.
        if (script.end() != std::search(pcHead + 1, script.end(),
                                        mmHeaderBegin, mmHeaderEnd))
            return error("Multiple merged mining headers in coinbase");
        if (pcHead + sizeof(pchMergedMiningHeader) != pc)
            return error("Merged mining header is not just before chain merkle root");
    }
    else
    {
        // For backward compatibility.
        // Enforce only one chain merkle root by checking that it starts early in
        // the coinbase. 8-12 bytes are enough to encode extraNonce and nBits.
        if (pc - script.begin() > 20)
            return error("Aux POW chain merkle root must start in the first 20 bytes of the parent coinbase");
    }

    // Ensure we are at a deterministic point in the merkle leaves by hashing a
    // nonce and our chain ID and comparing to the index.
    pc += vchRootHash.size();
    if (script.end() - pc < 8)
        return error("Aux POW missing chain merkle tree size and nonce in parent coinbase");

    const uint32_t nSize = DecodeLE32(&pc[0]);
    const unsigned merkleHeight = vChainMerkleBranch.size();
    if (nSize != (1u << merkleHeight))
        return error("Aux POW merkle branch size does not match parent coinbase");

    const uint32_t nNonce = DecodeLE32(&pc[4]);
    if (nChainIndex != getExpectedIndex(nNonce, nChainId, merkleHeight))
        return error("Aux POW wrong index");

    return true;
}

int CAuxPow::getExpectedIndex(uint32_t nNonce, int nChainId, unsigned h)
{
    // Choose a pseudo-random slot in the chain merkle tree but have it be fixed
    // for a size/nonce/chain combination. This prevents the same work from being
    // used twice for the same chain while reducing the chance that two chains
    // clash for the same slot.
    //
    // arg: ported VERBATIM from v14 (uint32, overflow wraps, single final
    // mod against the power-of-two 1<<h) -- this is what validated Argentum's
    // chain. Modern Namecoin's uint64 + intermediate %mod form is mathematically
    // equivalent (reduction mod 2^h commutes with the +/* used, and h <= 30 so 32
    // bits suffice), but we keep the historical computation to remove all doubt.
    uint32_t rand = nNonce;
    rand = rand * 1103515245 + 12345;
    rand += nChainId;
    rand = rand * 1103515245 + 12345;

    return rand % (1u << h);
}

uint256 CAuxPow::CheckMerkleBranch(uint256 hash,
                                   const std::vector<uint256>& vMerkleBranch,
                                   int nIndex)
{
    if (nIndex == -1)
        return uint256();
    for (std::vector<uint256>::const_iterator it(vMerkleBranch.begin());
         it != vMerkleBranch.end(); ++it)
    {
        if (nIndex & 1)
            hash = Hash(*it, hash);
        else
            hash = Hash(hash, *it);
        nIndex >>= 1;
    }
    return hash;
}

std::unique_ptr<CAuxPow> CAuxPow::createAuxPow(const CPureBlockHeader& header)
{
    assert(header.IsAuxpow());

    // Build a minimal coinbase script input committing to the aux block hash.
    // The format mirrors check()'s backward-compatible path (no merged-mining
    // header): the chain merkle root (= the aux hash, since the chain branch is
    // empty) is stored byte-reversed in the first bytes of the script, followed
    // by the merkle tree size (1 = 1<<0) and the nonce (0). getExpectedIndex(
    // nonce=0, chainId, h=0) % 1 == 0, matching nChainIndex == 0 below.
    const uint256 blockHash = header.GetHash();
    std::vector<unsigned char> inputData(blockHash.begin(), blockHash.end());
    std::reverse(inputData.begin(), inputData.end());
    inputData.push_back(1);            // merkle tree size, little-endian (1<<0)
    inputData.insert(inputData.end(), 7, 0); // 3 more size bytes + 4 nonce bytes

    // Fake a parent-block coinbase with just the required input script.
    CMutableTransaction coinbase;
    coinbase.vin.resize(1);
    coinbase.vin[0].prevout.SetNull();
    coinbase.vin[0].scriptSig = (CScript() << inputData);
    assert(coinbase.vout.empty());
    CTransactionRef coinbaseRef = MakeTransactionRef(coinbase);

    // Fake a parent block holding that coinbase as its only transaction.
    CBlock parent;
    parent.nVersion = 1;
    parent.vtx.resize(1);
    parent.vtx[0] = coinbaseRef;
    parent.hashMerkleRoot = BlockMerkleRoot(parent);

    // Assemble the auxpow: empty merkle branches, parent coinbase at index 0.
    std::unique_ptr<CAuxPow> auxpow(new CAuxPow(std::move(coinbaseRef)));
    assert(auxpow->vMerkleBranch.empty());
    assert(auxpow->vChainMerkleBranch.empty());
    auxpow->nChainIndex = 0;
    auxpow->parentBlock = parent;

    return auxpow;
}

CPureBlockHeader& CAuxPow::initAuxPow(CBlockHeader& header)
{
    // Set the auxpow flag first: createAuxPow takes the block hash below, and
    // the flag is part of nVersion (so it must be in place before hashing).
    header.SetAuxpowVersion(true);

    std::unique_ptr<CAuxPow> apow = createAuxPow(header);
    CPureBlockHeader& result = apow->parentBlock;
    header.SetAuxpow(std::move(apow));

    return result;
}
