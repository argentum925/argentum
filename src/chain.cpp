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

#include <limits>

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
      nNonce(block.nNonce),
      // arg: equihash nonce/solution (empty for every other algo; see CBlockIndex members). nHeight +
      // nReserved are NOT stored here -- reconstructed from the chain height + zeros (both consensus-fixed).
      nNonce256(block.nNonce256),
      nSolution(block.nSolution)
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
    // arg: equihash is native-only (auxpow is disallowed on it), so it always takes this cheap
    // in-memory serve path -- rebuild the committed header fields or the served header mis-hashes.
    // nHeight == this index's chain height (equal by consensus), nReserved all-zero.
    block.nHeight = static_cast<uint32_t>(nHeight);
    block.nReserved.fill(0);
    block.nNonce256 = nNonce256;
    block.nSolution = nSolution;
    return block;
}

/* arg: multi-algo PoW hash over this block's own header (out-of-line so we
   can reach Params()). Used by the index-load PoW re-check (blockstorage). */
uint256 CBlockIndex::GetBlockPoWHash() const
{
    const CPureBlockHeader header = GetPureHeader();
    // arg: decode this block's algo from its nVersion (see CBlockIndex::GetAlgo).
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

int CBlockIndex::GetAlgo() const
{
    // arg: raw nVersion decode at EVERY height -- deliberately NO pre-fork height override (some
    // multi-algo chains force early blocks to one algo; this chain never did, so an override would
    // corrupt byte-exact replay). The raw decode reproduces the chain's own history; equihash (value 7)
    // and verushash (value 6) are reserved and not decoded, so they cannot disturb it. This is the chokepoint
    // for every per-algo difficulty / chainwork / sequential-algo lookup that iterates CBlockIndex.
    return ::GetAlgo(nVersion);
}

// arg: kept for rpc/blockchain.cpp. Raw nVersion decode (values 6-7 are reserved and not decoded,
// so they read as scrypt) so RPC reports the same algo the consensus path sees.
int GetAlgoForBlockIndex(const CBlockIndex* blockindex, [[maybe_unused]] const Consensus::Params& consensus)
{
    if (!blockindex)
        return ALGO_SCRYPT;
    return ::GetAlgo(blockindex->nVersion);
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
// decays the work by distance (capped at PREV_WORK_DECAY_BLOCKS, chain.h) for the geomean tiers.
// HeadersWorkState (chain.h) keeps that many headers to count incoming headers' work, so a change here
// changes it too.
arith_uint256 GetPrevWorkForAlgo(const CBlockIndex& block, int algo)
{
    const CBlockIndex* pindex = &block;
    while (pindex != nullptr) {
        if (pindex->GetAlgo() == algo)
            return GetBlockProofBase(*pindex);
        pindex = pindex->pprev;
    }
    // arg: no block of this algorithm below: it adds no work, as in GetPrevWorkForAlgoWithDecay3.
    return arith_uint256(0);
}

arith_uint256 GetPrevWorkForAlgoWithDecay3(const CBlockIndex& block, int algo)
{
    int nDistance = 0;
    const CBlockIndex* pindex = &block;
    while (pindex != nullptr) {
        if (nDistance > PREV_WORK_DECAY_BLOCKS)
            return arith_uint256(0);
        if (pindex->GetAlgo() == algo) {
            arith_uint256 nWork = GetBlockProofBase(*pindex);
            nWork *= (PREV_WORK_DECAY_BLOCKS - nDistance);
            nWork /= PREV_WORK_DECAY_BLOCKS;
            return nWork;
        }
        pindex = pindex->pprev;
        nDistance++;
    }
    return arith_uint256(0);
}

// arg: geometric-mean work over the era's algos: the block's own work times each other algo's
// decayed last work, multiplied exactly, then ONE exact floor n-th root of the product. This is
// how v4.14.5 computes its two tiers (CBigNum::nthRoot; here NthRootOfProduct); the post-swap
// tier uses the same method. A root taken for each factor before the multiplication gives a
// different number, and so a different chain work.
static std::vector<arith_uint256> GetGeometricMeanFactors(const CBlockIndex& block)
{
    int nAlgo = block.GetAlgo();
    std::vector<arith_uint256> factors{GetBlockProofBase(block)};
    for (int algo = 0; algo < NUM_ALGOS_IMPL; algo++) {
        if (algo != nAlgo) {
            arith_uint256 nBlockWorkAlt = GetPrevWorkForAlgoWithDecay3(block, algo);
            if (nBlockWorkAlt != 0)
                factors.push_back(nBlockWorkAlt);
        }
    }
    return factors;
}

arith_uint256 GetGeometricMeanPrevWork(const CBlockIndex& block)
{
    return NthRootOfProduct(GetGeometricMeanFactors(block), NUM_ALGOS);
}

arith_uint256 GetGeometricMeanPrevWork2(const CBlockIndex& block)
{
    arith_uint256 bnRes = NthRootOfProduct(GetGeometricMeanFactors(block), NUM_ALGOS2);
    bnRes <<= 8; // arg: v14's exact <<8 chainwork shift for the 6-algo era (v14 reference tree pow/chain)
    return bnRes;
}

// arg: post-swap chainwork geo-mean over the 4 active algos (NUM_ALGOS3 = sha256d/scrypt/
// verushash/equihash; lyra2re2/groestl/argon2d/yescrypt retired at nVerusSwapHeight). Identical to
// GetGeometricMeanPrevWork2 but with ^(1/4) and a trailing shift <<4 (vs v14's <<8 for the 6-algo
// era): v14 scaled the shift with the active-algo count -- NONE at 2 algos, <<8 at 6 -- so the
// 2n-4 trend self-scales to <<4 at n=4.
// RECALC: the EXACT continuity shift is s = 8 + log2(GM6/GM4) -- it keeps chainwork-per-
// block continuous across the swap boundary (GM6<<8 == GM4<<s) -- so <<4 is exact IFF GM4 = 16*GM6.
// GM4 includes verushash + equihash, BOTH inert on mainnet (never mined historically; they
// activate only at nVerusSwapHeight, placeholder 0x7FFFFFFF), so GM4 -- and thus the exact s -- is
// COUPLED to their upgrade DIFFICULTY regime and is NOT measurable from history. <<4 is the principled
// self-scaling default; recompute GM4 and confirm/adjust the shift once the upgrade difficulties are
// set (upgrade-calibration gate).
// nChainWork is never serialized (it is recomputed at load), but it picks the best chain, so every
// node must compute it the same way. INERT below nVerusSwapHeight.
// The retired-4 fall out of the loop within <=100 blocks (GetPrevWorkForAlgoWithDecay3
// -> 0 once no recent block of that algo exists; the != 0 guard then skips them) -> mean over the 4 active.
arith_uint256 GetGeometricMeanPrevWork3(const CBlockIndex& block)
{
    arith_uint256 bnRes = NthRootOfProduct(GetGeometricMeanFactors(block), NUM_ALGOS3);
    bnRes <<= (2 * NUM_ALGOS3 - 4); // arg: count-scaled shift (2n-4; self-scales with NUM_ALGOS3 -> <<4 @ n=4)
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

/** The fields GetBlockProof reads, copied from a block index entry, with no links into the index. */
static void CopyWorkFields(CBlockIndex& to, const CBlockIndex& from)
{
    to.nHeight = from.nHeight;
    to.nVersion = from.nVersion;
    to.nBits = from.nBits;
}

HeadersWorkState::HeadersWorkState(const CBlockIndex& chain_start)
{
    for (const CBlockIndex* index{&chain_start}; index && m_window.size() < WINDOW; index = index->pprev) {
        CopyWorkFields(m_window.emplace_front(), *index);
    }
    CBlockIndex* prev{nullptr};
    for (CBlockIndex& entry : m_window) {
        entry.pprev = prev;
        prev = &entry;
    }
    // lastAlgoBlocks gives each algorithm's last block at or before the chain start. Keep the ones older than
    // the window: those are what the averaging rule finds when a walk passes the window.
    const int oldest{m_window.front().nHeight};
    for (int algo{0}; algo < NUM_ALGOS_IMPL; ++algo) {
        const CBlockIndex* last{chain_start.lastAlgoBlocks[algo]};
        if (last && last->nHeight < oldest) CopyWorkFields(m_kept.emplace_back(), *last);
    }
    m_kept.sort([](const CBlockIndex& a, const CBlockIndex& b) { return a.nHeight > b.nHeight; });
    LinkKept();
}

void HeadersWorkState::LinkKept()
{
    CBlockIndex* next{nullptr};
    for (auto it{m_kept.rbegin()}; it != m_kept.rend(); ++it) {
        it->pprev = next;
        next = &*it;
    }
    m_window.front().pprev = next;
}

arith_uint256 HeadersWorkState::AddHeader(const CBlockHeader& header)
{
    CBlockIndex& prev{m_window.back()};
    // A height past the int range cannot be stored either; count nothing.
    if (prev.nHeight == std::numeric_limits<int>::max()) return arith_uint256{0};
    CBlockIndex& entry{m_window.emplace_back(header)};
    entry.pprev = &prev;
    entry.nHeight = prev.nHeight + 1;
    if (m_window.size() > WINDOW) {
        // The oldest entry leaves the window and becomes its algorithm's last one kept.
        const int algo{m_window.front().GetAlgo()};
        m_kept.remove_if([algo](const CBlockIndex& kept) { return kept.GetAlgo() == algo; });
        m_kept.splice(m_kept.begin(), m_window, m_window.begin());
        LinkKept();
    }
    return GetBlockProof(entry);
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
