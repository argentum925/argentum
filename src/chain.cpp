// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <chain.h>
#include <node/blockstorage.h>
#include <chainparams.h>
#include <validation.h>
#include <tinyformat.h>
#include <util/chaintype.h>
#include <util/time.h>
#include <logging.h>

/**
 * CBlockIndex default constructor
 */
CBlockIndex::CBlockIndex()
{
    for (unsigned i = 0; i < NUM_ALGOS_IMPL; i++) {
        lastAlgoBlocks[i] = nullptr;
    }
}

/**
 * CBlockIndex constructor that copies from a block header.
 * We can safely call LogPrintf here because we are in a .cpp file that includes logging.
 */
CBlockIndex::CBlockIndex(const CBlockHeader& block)
    : nVersion(block.nVersion),
      hashMerkleRoot(block.hashMerkleRoot),
      nTime(block.nTime),
      nBits(block.nBits),
      nNonce(block.nNonce)
{
    // Initialize lastAlgoBlocks to null.
    for (unsigned i = 0; i < NUM_ALGOS_IMPL; i++) {
        lastAlgoBlocks[i] = nullptr;
    }

    // Determine raw algo index from version bits:
    int rawAlgo = block.GetAlgo(); // This returns ALGO_UNKNOWN if it doesn't match recognized bits
    if (rawAlgo >= 0 && rawAlgo < NUM_ALGOS_IMPL) {
        lastAlgoBlocks[rawAlgo] = this;
    } else {
        // We can log this occurrence:
        LogPrintf("CBlockIndex ctor: ALGO_UNKNOWN in block version=0x%08x\n", block.nVersion);
    }
}

std::string CBlockFileInfo::ToString() const
{
    return strprintf("CBlockFileInfo(blocks=%u, size=%u, heights=%u...%u, time=%s...%s)", nBlocks, nSize, nHeightFirst, nHeightLast, FormatISO8601Date(nTimeFirst), FormatISO8601Date(nTimeLast));
}

std::string CBlockIndex::ToString() const
{
    return strprintf("CBlockIndex(pprev=%p, nHeight=%d, merkle=%s, hashBlock=%s)",
                     pprev, nHeight, hashMerkleRoot.ToString(), GetBlockHash().ToString());
}

/* Out-of-line (needs node::BlockManager + auxpow). A CBlockIndex stores no auxpow
   payload, so for a merge-mined block we read the actual header (80 bytes + auxpow)
   back from disk; non-auxpow blocks keep the cheap in-memory path. On disk-read
   failure (pruned / not on disk yet) the header is returned null -- serving callers
   check IsNull() and drop the request. Ported from Namecoin (chain.cpp). */
CBlockHeader CBlockIndex::GetBlockHeader(const node::BlockManager& blockman) const
{
    CBlockHeader block;
    block.nVersion = nVersion;

    if (block.IsAuxpow()) {
        if (!blockman.ReadBlockHeader(block, *this)) {
            block.SetNull();
        }
        return block;
    }

    if (pprev)
        block.hashPrevBlock = pprev->GetBlockHash();
    block.hashMerkleRoot = hashMerkleRoot;
    block.nTime = nTime;
    block.nBits = nBits;
    block.nNonce = nNonce;
    return block;
}

/* arg: multi-algo PoW hash over this block's own 80-byte header (out-of-line so we
   can reach Params()). Used by the index-load PoW re-check (blockstorage). */
uint256 CBlockIndex::GetBlockPoWHash() const
{
    const CPureBlockHeader header = GetPureHeader();
    // arg: use the index's HEIGHT-GATED algo (not header.GetAlgo()) so a legacy value-6 block
    // below nVerusSwapHeight hashes as SCRYPT, matching v14 (see CBlockIndex::GetAlgo).
    return header.GetPoWHash(GetAlgo(), Params().GetConsensus());
}

void CChain::SetTip(CBlockIndex& block) {
    CBlockIndex* pindex = &block;
    vChain.resize(pindex->nHeight + 1);
    while (pindex && vChain[pindex->nHeight] != pindex) {
        vChain[pindex->nHeight] = pindex;
        pindex = pindex->pprev;
    }
}

std::vector<uint256> LocatorEntries(const CBlockIndex* index)
{
    int step = 1;
    std::vector<uint256> have;
    if (index == nullptr) return have;

    have.reserve(32);
    while (index) {
        have.emplace_back(index->GetBlockHash());
        if (index->nHeight == 0) break;
        // Exponentially larger steps back, plus the genesis block.
        int height = std::max(index->nHeight - step, 0);
        // Use skiplist.
        index = index->GetAncestor(height);
        if (have.size() > 10) step *= 2;
    }
    return have;
}

CBlockLocator GetLocator(const CBlockIndex* index)
{
    return CBlockLocator{LocatorEntries(index)};
}

CBlockLocator CChain::GetLocator() const
{
    return ::GetLocator(Tip());
}

const CBlockIndex *CChain::FindFork(const CBlockIndex *pindex) const {
    if (pindex == nullptr) {
        return nullptr;
    }
    if (pindex->nHeight > Height())
        pindex = pindex->GetAncestor(Height());
    while (pindex && !Contains(pindex))
        pindex = pindex->pprev;
    return pindex;
}

CBlockIndex* CChain::FindEarliestAtLeast(int64_t nTime, int height) const
{
    std::pair<int64_t, int> blockparams = std::make_pair(nTime, height);
    std::vector<CBlockIndex*>::const_iterator lower = std::lower_bound(vChain.begin(), vChain.end(), blockparams,
        [](CBlockIndex* pBlock, const std::pair<int64_t, int>& blockparams) -> bool { return pBlock->GetBlockTimeMax() < blockparams.first || pBlock->nHeight < blockparams.second; });
    return (lower == vChain.end() ? nullptr : *lower);
}

/**
 * Return recognized mining algo for this block, forcibly mapping blocks
 * below height 145,000 to ALGO_SCRYPT. If none recognized, logs a warning.
 */
int CBlockIndex::GetAlgo() const
{
    // arg: HEIGHT-GATED decode (this index knows its own nHeight). Identical to the raw
    // nVersion decode for values 0-5/7; the verushash value (6) only reads as VERUSHASH at/
    // above nVerusSwapHeight and as SCRYPT below it -- byte-faithful to v14/ARG v2.4, whose
    // algo field (7<<9) was reused over time (see GetAlgo in pureheader.cpp +
    // doc/argentum-oddities.md). This is the chokepoint for every per-algo difficulty /
    // chainwork / sequential-algo lookup that iterates CBlockIndex, so the gate is uniform.
    return ::GetAlgo(nVersion, nHeight, Params().GetConsensus());
}

// arg: kept for rpc/blockchain.cpp. HEIGHT-GATED decode (value-6 reads as VERUSHASH only
// at/above nVerusSwapHeight, else SCRYPT) so RPC reports the same algo the consensus path sees.
int GetAlgoForBlockIndex(const CBlockIndex* blockindex, const Consensus::Params& consensus)
{
    if (!blockindex)
        return ALGO_SCRYPT;
    return ::GetAlgo(blockindex->nVersion, blockindex->nHeight, consensus);
}


/** Turn the lowest '1' bit in the binary representation of a number into '0'. */
int static inline InvertLowestOne(int n) { return n & (n - 1); }

/** Compute what height to jump back to with the CBlockIndex::pskip pointer. */
int static inline GetSkipHeight(int height) {
    if (height < 2)
        return 0;

    return (height & 1)
         ? InvertLowestOne(InvertLowestOne(height - 1)) + 1
         : InvertLowestOne(height);
}

const CBlockIndex* CBlockIndex::GetAncestor(int height) const
{
    if (height > nHeight || height < 0) {
        return nullptr;
    }

    const CBlockIndex* pindexWalk = this;
    int heightWalk = nHeight;
    while (heightWalk > height) {
        int heightSkip = GetSkipHeight(heightWalk);
        int heightSkipPrev = GetSkipHeight(heightWalk - 1);
        if (pindexWalk->pskip != nullptr &&
            (heightSkip == height ||
             (heightSkip > height && !(heightSkipPrev < heightSkip - 2 &&
                                       heightSkipPrev >= height)))) {
            // Only follow pskip if pprev->pskip isn't better than pskip->pprev.
            pindexWalk = pindexWalk->pskip;
            heightWalk = heightSkip;
        } else {
            assert(pindexWalk->pprev);
            pindexWalk = pindexWalk->pprev;
            heightWalk--;
        }
    }
    return pindexWalk;
}

CBlockIndex* CBlockIndex::GetAncestor(int height)
{
    return const_cast<CBlockIndex*>(static_cast<const CBlockIndex*>(this)->GetAncestor(height));
}

void CBlockIndex::BuildSkip()
{
    if (pprev)
        pskip = pprev->GetAncestor(GetSkipHeight(nHeight));
}

// arg: GetAlgoWorkFactor (DGB-only per-algo work multipliers) removed -- Argentum's
// GetBlockProof has no work-factor tier.

arith_uint256 GetBlockProofBase(const CBlockIndex& block)
{
    arith_uint256 bnTarget;
    bool fNegative;
    bool fOverflow;
    bnTarget.SetCompact(block.nBits, &fNegative, &fOverflow);
    if (fNegative || fOverflow || bnTarget == 0)
        return 0;

    // 2**256 / (bnTarget+1)
    return (~bnTarget / (bnTarget + 1)) + 1;
}

// arg: per-algo work helpers (v14 reference tree chain.cpp:164-200). GetPrevWorkForAlgo
// walks back to the most recent block of `algo`; the WithDecay3 variant linearly
// decays the work by distance (capped at 100 blocks) for the geomean tiers.
arith_uint256 GetPrevWorkForAlgo(const CBlockIndex& block, int algo)
{
    const CBlockIndex* pindex = &block;
    while (pindex != nullptr) {
        if (pindex->GetAlgo() == algo)
            return GetBlockProofBase(*pindex);
        pindex = pindex->pprev;
    }
    return UintToArith256(Params().GetConsensus().powLimit);
}

arith_uint256 GetPrevWorkForAlgoWithDecay3(const CBlockIndex& block, int algo)
{
    int nDistance = 0;
    const CBlockIndex* pindex = &block;
    while (pindex != nullptr) {
        if (nDistance > 100)
            return arith_uint256(0);
        if (pindex->GetAlgo() == algo) {
            arith_uint256 nWork = GetBlockProofBase(*pindex);
            nWork *= (100 - nDistance);
            nWork /= 100;
            return nWork;
        }
        pindex = pindex->pprev;
        nDistance++;
    }
    return arith_uint256(0);
}

// arg: geometric-mean work over the era's algos. The v14 reference tree multiplied all
// per-algo works in a wide CBigNum then took ONE nthRoot. Following DGB's lead
// (nChainWork is a LOCAL fork-choice metric, never serialized between nodes), we
// take the nthRoot of EACH factor first then multiply -- identical in exact
// reals, approximate in integers, and keeps every intermediate <= 256-bit. No
// bignum / wide int required.
arith_uint256 GetGeometricMeanPrevWork(const CBlockIndex& block)
{
    int nAlgo = block.GetAlgo();
    arith_uint256 bnRes = GetBlockProofBase(block).ApproxNthRoot(NUM_ALGOS);
    for (int algo = 0; algo < NUM_ALGOS_IMPL; algo++) {
        if (algo != nAlgo) {
            arith_uint256 nBlockWorkAlt = GetPrevWorkForAlgoWithDecay3(block, algo);
            if (nBlockWorkAlt != 0)
                bnRes *= nBlockWorkAlt.ApproxNthRoot(NUM_ALGOS);
        }
    }
    return bnRes;
}

arith_uint256 GetGeometricMeanPrevWork2(const CBlockIndex& block)
{
    int nAlgo = block.GetAlgo();
    arith_uint256 bnRes = GetBlockProofBase(block).ApproxNthRoot(NUM_ALGOS2);
    for (int algo = 0; algo < NUM_ALGOS_IMPL; algo++) {
        if (algo != nAlgo) {
            arith_uint256 nBlockWorkAlt = GetPrevWorkForAlgoWithDecay3(block, algo);
            if (nBlockWorkAlt != 0)
                bnRes *= nBlockWorkAlt.ApproxNthRoot(NUM_ALGOS2);
        }
    }
    bnRes <<= 8; // arg: scale to roughly match old work calc (v14 reference tree)
    return bnRes;
}

// arg: post-swap chainwork geo-mean over the 4 active algos (NUM_ALGOS3 =
// sha256d/scrypt/groestl/verushash; lyra2re2/argon2d/yescrypt retired at nVerusSwapHeight).
// Identical to GetGeometricMeanPrevWork2 but with ^(1/4) and a SMALLER trailing shift (<<4,
// not <<8): v14 scaled the shift with the active-algo count -- NONE at 2 algos, <<8 at 6
// -- so the 2n-4 trend gives <<4 at n=4, and an empirical continuity computation on the real
// per-algo work spread agrees (s = 8 + log2(GM6/GM4) ~= 4-5 for a low-difficulty CPU algo like
// verushash). nChainWork is a LOCAL fork-choice metric (never serialized) -> non-consensus. The
// retired-3 fall out of the loop within <=100 blocks (GetPrevWorkForAlgoWithDecay3 -> 0 once no
// recent block of that algo exists; the != 0 guard then skips them) -> the mean is over the 4 active.
arith_uint256 GetGeometricMeanPrevWork3(const CBlockIndex& block)
{
    int nAlgo = block.GetAlgo();
    arith_uint256 bnRes = GetBlockProofBase(block).ApproxNthRoot(NUM_ALGOS3);
    for (int algo = 0; algo < NUM_ALGOS_IMPL; algo++) {
        if (algo != nAlgo) {
            arith_uint256 nBlockWorkAlt = GetPrevWorkForAlgoWithDecay3(block, algo);
            if (nBlockWorkAlt != 0)
                bnRes *= nBlockWorkAlt.ApproxNthRoot(NUM_ALGOS3);
        }
    }
    bnRes <<= 4; // arg: count-scaled shift (2n-4 @ n=4; ~continuity for low-diff verushash)
    return bnRes;
}

// arg: height-tiered chainwork (v14 reference tree chain.cpp GetBlockProof). Base work
// below nMultiAlgoFork; 256-bit arithmetic mean over NUM_ALGOS in the StabilX
// era; geometric mean from nGeoAvgWork_Start; the NUM_ALGOS2 variant from
// nBIP146Height; the NUM_ALGOS3 variant from nVerusSwapHeight (post-swap).
arith_uint256 GetBlockProof(const CBlockIndex& block)
{
    const Consensus::Params& params = Params().GetConsensus();
    int nHeight = block.nHeight;
    int nAlgo = block.GetAlgo();
    arith_uint256 bnTarget;

    if (nHeight >= params.nVerusSwapHeight) {
        bnTarget = GetGeometricMeanPrevWork3(block);
    } else if (nHeight >= params.nBIP146Height) {
        bnTarget = GetGeometricMeanPrevWork2(block);
    } else if (nHeight >= params.nGeoAvgWork_Start) {
        bnTarget = GetGeometricMeanPrevWork(block);
    } else if (nHeight >= params.nMultiAlgoFork) {
        arith_uint256 nBlockWork = GetBlockProofBase(block);
        for (int algo = 0; algo < NUM_ALGOS; algo++) {
            if (algo != nAlgo)
                nBlockWork += GetPrevWorkForAlgo(block, algo);
        }
        bnTarget = nBlockWork / NUM_ALGOS;
    } else {
        bnTarget = GetBlockProofBase(block);
    }
    return bnTarget;
}

// arg: per-algo work (most recent block of `algo`); v26-only overload used by
// rpc/mining hashrate estimates.
arith_uint256 GetBlockProof(const CBlockIndex& block, int algo)
{
    return GetPrevWorkForAlgo(block, algo);
}

int64_t GetBlockProofEquivalentTime(const CBlockIndex& to, const CBlockIndex& from,
                                    const CBlockIndex& tip, const Consensus::Params& params)
{
    arith_uint256 r;
    int sign = 1;
    if (to.nChainWork > from.nChainWork) {
        r = to.nChainWork - from.nChainWork;
    } else {
        r = from.nChainWork - to.nChainWork;
        sign = -1;
    }
    r = r * arith_uint256(params.nPowTargetSpacing) / GetBlockProof(tip);
    if (r.bits() > 63) {
        return sign * std::numeric_limits<int64_t>::max();
    }
    return sign * int64_t(r.GetLow64());
}

const CBlockIndex* LastCommonAncestor(const CBlockIndex* pa, const CBlockIndex* pb)
{
    if (pa->nHeight > pb->nHeight) {
        pa = pa->GetAncestor(pb->nHeight);
    } else if (pb->nHeight > pa->nHeight) {
        pb = pb->GetAncestor(pa->nHeight);
    }

    while (pa != pb && pa && pb) {
        pa = pa->pprev;
        pb = pb->pprev;
    }

    // Eventually all chain branches meet at the genesis block.
    assert(pa == pb);
    return pa;
}
