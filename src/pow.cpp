// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <pow.h>
#include <logging.h>
#include <arith_uint256.h>
#include <chain.h>
#include <primitives/block.h>
#include <uint256.h>
#include <chainparams.h>

// arg: legacy retarget constants (v14 reference tree pow.cpp:17-19) -- file-local, NOT
// Consensus::Params. Used only by GetNextWorkRequired_Legacy / DarkGravityWave3.
static const int64_t nTargetTimespan = 32 * 250; // Argentum: every 250 blocks
static const int64_t nTargetSpacing = 32;        // Argentum: 32 sec
static const int64_t nInterval = nTargetTimespan / nTargetSpacing;

inline unsigned int PowLimit(const Consensus::Params& params)
{
    return UintToArith256(params.powLimit).GetCompact();
}

// arg: Argentum has no per-algo initialTarget map -- the difficulty floor is the
// single shared powLimit. Kept (rpc/blockchain.cpp calls it).
unsigned int InitialDifficulty(const Consensus::Params& params, int /*algo*/)
{
    return PowLimit(params);
}

// arg: regime 1 -- legacy 250-block retarget with tiered clamps. Ported verbatim
// from v14 reference tree pow.cpp GetNextWorkRequired_Legacy (debug logging dropped).
unsigned int GetNextWorkRequired_Legacy(const CBlockIndex* pindexLast, const CBlockHeader * /*pblock*/, const Consensus::Params& params, int /*algo*/)
{
    const arith_uint256 nProofOfWorkLimit = UintToArith256(params.powLimit);

    if (pindexLast == nullptr)
        return nProofOfWorkLimit.GetCompact();

    int nHeight = pindexLast->nHeight + 1;

    // Only change once per interval
    if ((pindexLast->nHeight + 1) % nInterval != 0)
        return pindexLast->nBits;

    // arg: go back the full period unless this is the first retarget after genesis.
    int blockstogoback = nInterval - 1;
    if ((pindexLast->nHeight + 1) != nInterval)
        blockstogoback = nInterval;

    const CBlockIndex* pindexFirst = pindexLast;
    for (int i = 0; pindexFirst && i < blockstogoback; i++)
        pindexFirst = pindexFirst->pprev;
    assert(pindexFirst);

    int64_t nActualTimespan = pindexLast->GetBlockTime() - pindexFirst->GetBlockTime();

    // arg: tiered clamp boundaries at heights 5000/10000/79000/111500 (v14 reference tree).
    if (nHeight >= 111500) {
        if (nActualTimespan < ((nTargetTimespan*55)/73)) nActualTimespan = ((nTargetTimespan*55)/73);
        if (nActualTimespan > ((nTargetTimespan*75)/60)) nActualTimespan = ((nTargetTimespan*75)/60);
    } else if (nHeight >= 79000) {
        if (nActualTimespan < nTargetTimespan/2) nActualTimespan = nTargetTimespan/2;
        if (nActualTimespan > nTargetTimespan*2) nActualTimespan = nTargetTimespan*2;
    } else if (nHeight > 10000) {
        if (nActualTimespan < nTargetTimespan/4) nActualTimespan = nTargetTimespan/4;
        if (nActualTimespan > nTargetTimespan*4) nActualTimespan = nTargetTimespan*4;
    } else if (nHeight > 5000) {
        if (nActualTimespan < nTargetTimespan/8) nActualTimespan = nTargetTimespan/8;
        if (nActualTimespan > nTargetTimespan*4) nActualTimespan = nTargetTimespan*4;
    } else {
        if (nActualTimespan < nTargetTimespan/16) nActualTimespan = nTargetTimespan/16;
        if (nActualTimespan > nTargetTimespan*4) nActualTimespan = nTargetTimespan*4;
    }

    arith_uint256 bnNew;
    bnNew.SetCompact(pindexLast->nBits);
    bnNew *= nActualTimespan;
    bnNew /= nTargetTimespan;

    if (bnNew > nProofOfWorkLimit)
        bnNew = nProofOfWorkLimit;

    return bnNew.GetCompact();
}

// arg: regime 2 -- DarkGravityWave v3 (24-block window). Ported verbatim from
// v14 reference tree pow.cpp DarkGravityWave3.
unsigned int DarkGravityWave3(const CBlockIndex* pindexLast, const CBlockHeader * /*pblock*/, const Consensus::Params& params, int /*algo*/)
{
    const arith_uint256 nProofOfWorkLimit = UintToArith256(params.powLimit);

    const CBlockIndex* BlockLastSolved = pindexLast;
    const CBlockIndex* BlockReading = pindexLast;
    int64_t nActualTimespan = 0;
    int64_t LastBlockTime = 0;
    int64_t PastBlocksMin = 24;
    int64_t PastBlocksMax = 24;
    int64_t CountBlocks = 0;
    arith_uint256 PastDifficultyAverage;
    arith_uint256 PastDifficultyAveragePrev;

    if (BlockLastSolved == nullptr || BlockLastSolved->nHeight == 0 || BlockLastSolved->nHeight < PastBlocksMin)
        return nProofOfWorkLimit.GetCompact();

    for (unsigned int i = 1; BlockReading && BlockReading->nHeight > 0; i++) {
        if (PastBlocksMax > 0 && i > PastBlocksMax) break;
        CountBlocks++;

        if (CountBlocks <= PastBlocksMin) {
            if (CountBlocks == 1) { PastDifficultyAverage.SetCompact(BlockReading->nBits); }
            else { PastDifficultyAverage = ((PastDifficultyAveragePrev * CountBlocks) + (arith_uint256().SetCompact(BlockReading->nBits))) / (CountBlocks + 1); }
            PastDifficultyAveragePrev = PastDifficultyAverage;
        }

        if (LastBlockTime > 0) {
            int64_t Diff = (LastBlockTime - BlockReading->GetBlockTime());
            nActualTimespan += Diff;
        }
        LastBlockTime = BlockReading->GetBlockTime();

        if (BlockReading->pprev == nullptr) { assert(BlockReading); break; }
        BlockReading = BlockReading->pprev;
    }

    arith_uint256 bnNew(PastDifficultyAverage);

    int64_t nTargetTimespanLocal = CountBlocks * nTargetSpacing; // arg: local (not the file-static)

    if (nActualTimespan < nTargetTimespanLocal/3) nActualTimespan = nTargetTimespanLocal/3;
    if (nActualTimespan > nTargetTimespanLocal*3) nActualTimespan = nTargetTimespanLocal*3;

    bnNew *= nActualTimespan;
    bnNew /= nTargetTimespanLocal;

    if (bnNew > nProofOfWorkLimit)
        bnNew = nProofOfWorkLimit;

    return bnNew.GetCompact();
}

// arg: regime 3 -- StabilX (multi-algo, NUM_ALGOS=2 era, 45s spacing). Ported
// verbatim from v14 reference tree pow.cpp StabilX (debug logging dropped).
unsigned int StabilX(const CBlockIndex* pindexLast, const CBlockHeader * /*pblock*/, const Consensus::Params& params, int algo)
{
    const arith_uint256 nProofOfWorkLimit = UintToArith256(params.powLimit);

    int64_t nTargetSpacingPerAlgo = params.nPowTargetSpacingV2 * NUM_ALGOS; // 90s (NUM_ALGOS * 45s)
    int64_t nAveragingTargetTimespan = params.nAveragingInterval * nTargetSpacingPerAlgo; // 10 * 90 = 900s
    int64_t nMinActualTimespan = nAveragingTargetTimespan * (100 - params.nMaxAdjustUp) / 100;
    int64_t nMaxActualTimespan = nAveragingTargetTimespan * (100 + params.nMaxAdjustDown) / 100;

    if (pindexLast == nullptr)
        return nProofOfWorkLimit.GetCompact();

    // find first block in averaging interval (NUM_ALGOS * nAveragingInterval blocks back)
    const CBlockIndex* pindexFirst = pindexLast;
    for (int i = 0; pindexFirst && i < NUM_ALGOS*params.nAveragingInterval; i++)
        pindexFirst = pindexFirst->pprev;

    // arg: cached O(1) last-algo lookup, as DigiShield uses. The linear pprev walk it replaces is
    // unbounded: for an algo with no block below this height it runs to genesis, and the caller
    // reaches here before the header's proof of work has been checked.
    const CBlockIndex* pindexPrevAlgo = GetLastBlockIndexForAlgoFast(pindexLast, params, algo);
    if (pindexPrevAlgo == nullptr || pindexFirst == nullptr)
        return nProofOfWorkLimit.GetCompact(); // not enough blocks available

    // Limit adjustment step. Use medians to prevent time-warp attacks.
    int64_t nActualTimespan = pindexLast->GetMedianTimePast() - pindexFirst->GetMedianTimePast();
    nActualTimespan = nAveragingTargetTimespan + (nActualTimespan - nAveragingTargetTimespan)/6;
    if (nActualTimespan < nMinActualTimespan) nActualTimespan = nMinActualTimespan;
    if (nActualTimespan > nMaxActualTimespan) nActualTimespan = nMaxActualTimespan;

    // Global retarget
    arith_uint256 bnNew;
    bnNew.SetCompact(pindexPrevAlgo->nBits);
    bnNew *= nActualTimespan;
    bnNew /= nAveragingTargetTimespan;

    // Per-algo retarget
    int nAdjustments = pindexPrevAlgo->nHeight - pindexLast->nHeight + NUM_ALGOS - 1;
    if (nAdjustments > 0) {
        for (int i = 0; i < nAdjustments; i++) {
            bnNew *= 100;
            bnNew /= (100 + params.nLocalDifficultyAdjustment);
        }
    } else if (nAdjustments < 0) {
        for (int i = 0; i < -nAdjustments; i++) {
            bnNew *= (100 + params.nLocalDifficultyAdjustment);
            bnNew /= 100;
        }
    }

    if (bnNew > nProofOfWorkLimit)
        bnNew = nProofOfWorkLimit;

    return bnNew.GetCompact();
}

// arg: regime 4 -- "DigiShield" (multi-algo, NUM_ALGOS2=6 era). v14 named this DigiSpeed;
// it is a customized DigiShield, so we use that name. Ported from v14 pow.cpp DigiSpeed
// @ 5758d17458 -- but NOT verbatim, and the difference is consensus-bearing. Divergence,
// taken from a token-wise comparison forgiving comments, whitespace, NULL->nullptr and
// logging statements:
//   - ADDED, no v14 counterpart: a post-swap tier. fPostSwap = height >= nVerusSwapHeight
//     selects nAlgos = NUM_ALGOS3 (else NUM_ALGOS2) and the V3/V2 adjustment bounds
//     (nMaxAdjustUpV3/nMaxAdjustDownV2) in place of V2/V1. Below nVerusSwapHeight every
//     selector takes the v14 branch, so historical replay is unaffected;
//   - the last-algo lookup uses the cached index (same block returned);
//   - fDebug/LogPrintf dropped.
// The retarget arithmetic itself -- the /4 median clamp and the nAdjustments formula --
// is unchanged from v14.
unsigned int DigiShield(const CBlockIndex* pindexLast, const CBlockHeader * /*pblock*/, const Consensus::Params& params, int algo)
{
    unsigned int npowWorkLimit = UintToArith256(params.powLimit).GetCompact();

    // arg: post-swap (block height >= nVerusSwapHeight) the active algo count drops 6 -> 4
    // (NUM_ALGOS3): lyra2re2/groestl/argon2d/yescrypt retired + verushash + equihash added. The
    // DigiShield formula is unchanged; the count scales -- per-algo spacing 45s*4 = 180s, the
    // averaging window, and the per-algo adjustment all follow the active count -- and the retarget
    // clamps step to the wider V3/V2 pair (20%/35%, from 12%/22%) so difficulty can track the large
    // hashrate swings of miner rentals / coin-hopping (sharpest on sha256d/scrypt). Same era pointer
    // idiom as NUM_ALGOS (StabilX) / NUM_ALGOS2 (DigiShield); pre-swap heights keep the old clamps
    // for replay.
    const bool fPostSwap = pindexLast && pindexLast->nHeight + 1 >= params.nVerusSwapHeight;
    const int nAlgos = fPostSwap ? NUM_ALGOS3 : NUM_ALGOS2;

    const int64_t nAdjustUp = fPostSwap ? params.nMaxAdjustUpV3 : params.nMaxAdjustUpV2;
    const int64_t nAdjustDown = fPostSwap ? params.nMaxAdjustDownV2 : params.nMaxAdjustDown;

    int64_t nTargetSpacingPerAlgo = params.nPowTargetSpacingV2 * nAlgos; // 270s (6 algos) / 180s (4 algos, post-swap)
    int64_t nAveragingTargetTimespan = params.nAveragingInterval * nTargetSpacingPerAlgo; // 2700s (6 algos) / 1800s (4 algos, post-swap)
    int64_t nMinActualTimespan = nAveragingTargetTimespan * (100 - nAdjustUp) / 100;
    int64_t nMaxActualTimespan = nAveragingTargetTimespan * (100 + nAdjustDown) / 100;

    if (pindexLast == nullptr)
        return npowWorkLimit;

    const CBlockIndex* pindexFirst = pindexLast;
    for (int i = 0; pindexFirst && i < nAlgos*params.nAveragingInterval; i++)
        pindexFirst = pindexFirst->pprev;

    // arg: cached O(1) last-algo lookup (lastAlgoBlocks hops) instead of the v14 linear pprev walk.
    // Returns the identical block (unit-proven equivalence, multialgo_tests), so retarget outputs are
    // unchanged; without the cache an algo with no block yet on the branch (the first VERUSHASH/
    // EQUIHASH blocks at the swap) walks the entire index to genesis per header, under cs_main.
    const CBlockIndex* pindexPrevAlgo = GetLastBlockIndexForAlgoFast(pindexLast, params, algo);
    if (pindexPrevAlgo == nullptr || pindexFirst == nullptr)
        return npowWorkLimit;

    // Limit adjustment step. Use medians to prevent time-warp attacks.
    int64_t nActualTimespan = pindexLast->GetMedianTimePast() - pindexFirst->GetMedianTimePast();
    nActualTimespan = nAveragingTargetTimespan + (nActualTimespan - nAveragingTargetTimespan)/4;
    if (nActualTimespan < nMinActualTimespan) nActualTimespan = nMinActualTimespan;
    if (nActualTimespan > nMaxActualTimespan) nActualTimespan = nMaxActualTimespan;

    // Global retarget
    arith_uint256 bnNew;
    bnNew.SetCompact(pindexPrevAlgo->nBits);
    bnNew *= nActualTimespan;
    bnNew /= nAveragingTargetTimespan;

    // Per-algo retarget
    int nAdjustments = pindexPrevAlgo->nHeight + nAlgos - 1 - pindexLast->nHeight;
    if (nAdjustments > 0) {
        for (int i = 0; i < nAdjustments; i++) {
            bnNew *= 100;
            bnNew /= (100 + params.nLocalDifficultyAdjustment);
        }
    } else if (nAdjustments < 0) {
        for (int i = 0; i < -nAdjustments; i++) {
            bnNew *= (100 + params.nLocalDifficultyAdjustment);
            bnNew /= 100;
            // arg: see fCapEasierStepsAtPowLimit (DigiByte's DigiShield V4 loop, testnet only)
            if (params.fCapEasierStepsAtPowLimit && bnNew > UintToArith256(params.powLimit)) {
                bnNew = UintToArith256(params.powLimit);
                break;
            }
        }
    }

    if (bnNew > UintToArith256(params.powLimit))
        bnNew = UintToArith256(params.powLimit);

    return bnNew.GetCompact();
}

// arg: height-dispatched retarget (v14 reference tree pow.cpp:21-36). The min-difficulty /
// easy-pow short circuit fires only on testnet/signet/regtest (fPowAllowMinDifficultyBlocks
// = true); mainnet has it false and goes straight to the height dispatch.
unsigned int GetNextWorkRequired(const CBlockIndex* pindexLast, const CBlockHeader *pblock, const Consensus::Params& params, int algo)
{
    // Genesis block
    if (pindexLast == nullptr)
        return PowLimit(params);

    if (params.fPowAllowMinDifficultyBlocks)
    {
        if (params.fEasyPow)
            return PowLimit(params);
        if (pblock && pblock->nTime > pindexLast->nTime + params.nTargetSpacing*2)
            return PowLimit(params);
    }

    if (pindexLast->nHeight >= params.nBIP146Height)
        return DigiShield(pindexLast, pblock, params, algo);
    else if (pindexLast->nHeight >= params.nMultiAlgoFork)
        return StabilX(pindexLast, pblock, params, algo);
    else if (pindexLast->nHeight >= params.nBlockDiffAdjustV2)
        return DarkGravityWave3(pindexLast, pblock, params, algo);
    return GetNextWorkRequired_Legacy(pindexLast, pblock, params, algo);
}

// Check that on difficulty adjustments, the new difficulty does not increase
// or decrease beyond the permitted limits.
bool PermittedDifficultyTransition(const Consensus::Params& params, int64_t height, uint32_t old_nbits, uint32_t new_nbits)
{
    if (params.fPowAllowMinDifficultyBlocks) return true;

    // arg: Argentum (like DigiByte) retargets difficulty in real time on EVERY
    // block across all four eras (Legacy/DGW3/StabilX/DigiShield), which is
    // fundamentally incompatible with Bitcoin's 2016-block transition check.
    // Bypass it entirely; the real difficulty validation happens through
    // GetNextWorkRequired in the block-acceptance pipeline. (Replaces the DGB
    // base's `nPowTargetSpacing == 15` literal, which would not fire for
    // Argentum's 45s spacing and would wrongly reject valid blocks.)
    (void)height; (void)old_nbits; (void)new_nbits;
    return true;
}

bool CheckProofOfWork(uint256 hash, unsigned int nBits, const Consensus::Params& params)
{
    bool fNegative;
    bool fOverflow;
    arith_uint256 bnTarget;

    bnTarget.SetCompact(nBits, &fNegative, &fOverflow);

    // Check range
    if (fNegative || bnTarget == 0 || fOverflow || bnTarget > UintToArith256(params.powLimit))
        return false;

    // arg: pure strict PoW primitive -- range + hash<=target are ALWAYS enforced here; this leaf has no
    // chain/height context of its own. A bounded defect in inherited pre-v14 code left hash<=target
    // unenforced for a period, so ~32,088 historical mainnet blocks in [1,796,711..2,387,742] do not meet
    // target under their declared algo. The height-aware rule CheckArgentumHeaderPoW (validation.cpp)
    // owns that: inside that closed window it also accepts a block whose sha256d meets target (32,023
    // native + 6 auxpow-parent, whose nVersion algo field was mis-set) or whose exact (height,hash) is
    // one of 59 pinned work-less blocks -- so the window is VALIDATED with real work (or a pin), not skipped.
    // This strict leaf is enforced at EVERY height, including below 1,796,711 and the 96 blocks
    // in [2,387,743..2,387,838]. Do NOT widen the window to a simple "nHeight > nCoinbaseMaturityV2Start"
    // bound -- that would silently re-open ~1.8M early heights to unchecked PoW; the window is only ~591k.
    // Full-tip IBD (genesis->7,205,554) found the window bounded: 32,088 blocks, all within
    // [1,796,711..2,387,742], ZERO failures elsewhere. Because the mining grind loop (rpc/mining.cpp)
    // calls this leaf directly, it enforces by default with no extra wiring. The auxpow-aware hash
    // selection (native own hash vs merge-mined parent hash) is done by the meetsTarget lambda in
    // CheckArgentumHeaderPoW / by CheckAuxPowProofOfWork before the chosen hash reaches this primitive.
    if (UintToArith256(hash) > bnTarget)
        return false;

    return true;
}

// arg: CheckAuxPowProofOfWork was MOVED to validation.cpp (Namecoin-style: the
// block-level auxpow PoW wrapper lives in validation, pow.cpp stays a pure leaf +
// retarget). See validation.cpp / validation.h.

const CBlockIndex* GetLastBlockIndexForAlgo(const CBlockIndex* pindex, const Consensus::Params& params, int algo)
{
    for (; pindex; pindex = pindex->pprev)
    {
        if (pindex->GetAlgo() != algo)
            continue;
        // ignore special min-difficulty testnet blocks
        if (params.fPowAllowMinDifficultyBlocks &&
            pindex->pprev &&
            pindex->nTime > pindex->pprev->nTime + params.nTargetSpacing*2)
        {
            continue;
        }
        return pindex;
    }
    return nullptr;
}

const CBlockIndex* GetLastBlockIndexForAlgoFast(const CBlockIndex* pindex, const Consensus::Params& params, int algo)
{
    for (; pindex; pindex = pindex->lastAlgoBlocks[algo])
    {
        if (pindex->GetAlgo() != algo)
            continue;
        if (params.fPowAllowMinDifficultyBlocks &&
            pindex->pprev &&
            pindex->nTime > pindex->pprev->nTime + params.nTargetSpacing*2)
        {
            pindex = pindex->pprev;
            continue;
        }
        return pindex;
    }

    return nullptr;
}

uint256 GetPoWAlgoHash(const CBlockHeader& block)
{
    return block.GetPoWAlgoHash(Params().GetConsensus());
}
