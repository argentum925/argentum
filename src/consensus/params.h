// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_CONSENSUS_PARAMS_H
#define DIGIBYTE_CONSENSUS_PARAMS_H

#include <uint256.h>

#include <chrono>
#include <limits>
#include <map>
#include <vector>

namespace Consensus {

/**
 * A buried deployment is one where the height of the activation has been hardcoded into
 * the client implementation long after the consensus change has activated. See BIP 90.
 */
enum BuriedDeployment : int16_t {
    // buried deployments get negative values to avoid overlap with DeploymentPos
    DEPLOYMENT_HEIGHTINCB = std::numeric_limits<int16_t>::min(),
    DEPLOYMENT_CLTV,
    DEPLOYMENT_DERSIG,
    DEPLOYMENT_CSV, // Deployment of BIP68, BIP112, and BIP113.
    // arg: DEPLOYMENT_SEGWIT lives in DeploymentPos below: on Argentum SegWit
    // activates by BIP9 miner signaling, never by a height -- a height deadline cannot be
    // made safe when the mining/pool ecosystem cannot be forced to upgrade by block H.
    DEPLOYMENT_NVERSIONBIPS, // Deployment of BIP34, BIP65, and BIP66.
    // arg: DEPLOYMENT_RESERVEALGO / DEPLOYMENT_ODO removed (DigiByte-only, never
    // evaluated on Argentum -- no DeploymentActiveAt callers). See the deployment cleanup.
};
constexpr bool ValidDeployment(BuriedDeployment dep) { return dep <= DEPLOYMENT_NVERSIONBIPS; }

enum DeploymentPos : uint16_t {
    DEPLOYMENT_TESTDUMMY,
    DEPLOYMENT_TAPROOT, // Deployment of Schnorr/Taproot (BIPs 340-342)
    DEPLOYMENT_SEGWIT, // Deployment of BIP141, BIP143, and BIP147. arg: BIP9 signaling,
                       // NOT buried -- moved out of BuriedDeployment (see note there).
    // NOTE: Also add new deployments to VersionBitsDeploymentInfo in deploymentinfo.cpp
    MAX_VERSION_BITS_DEPLOYMENTS
};
constexpr bool ValidDeployment(DeploymentPos dep) { return dep < MAX_VERSION_BITS_DEPLOYMENTS; }

/**
 * Struct for each individual consensus rule change using BIP9.
 */
struct BIP9Deployment {
    /** Bit position to select the particular bit in nVersion. */
    int bit{28};
    /** Start MedianTime for version bits miner confirmation. Can be a date in the past */
    int64_t nStartTime{NEVER_ACTIVE};
    /** Timeout/expiry MedianTime for the deployment attempt. */
    int64_t nTimeout{NEVER_ACTIVE};
    /** If lock in occurs, delay activation until at least this block
     *  height.  Note that activation will only occur on a retarget
     *  boundary.
     */
    int min_activation_height{0};
    /** arg: per-deployment signaling threshold (signalling blocks required per
     *  nMinerConfirmationWindow). 0 = inherit the chain-wide
     *  nRuleChangeActivationThreshold. Lets SegWit demand a 95% supermajority while
     *  other deployments keep the inherited default. */
    uint32_t threshold{0};

    /** Constant for nTimeout very far in the future. */
    static constexpr int64_t NO_TIMEOUT = std::numeric_limits<int64_t>::max();

    /** Special value for nStartTime indicating that the deployment is always active.
     *  This is useful for testing, as it means tests don't need to deal with the activation
     *  process (which takes at least 3 BIP9 intervals). Only tests that specifically test the
     *  behaviour during activation cannot use this. */
    static constexpr int64_t ALWAYS_ACTIVE = -1;

    /** Special value for nStartTime indicating that the deployment is never active.
     *  This is useful for integrating the code changes for a new feature
     *  prior to deploying it on some or all networks. */
    static constexpr int64_t NEVER_ACTIVE = -2;
};

/**
 * Parameters that influence chain consensus.
 */
struct Params {
    uint256 hashGenesisBlock;
    /**
     * Hashes of blocks that
     * - are known to be consensus valid, and
     * - buried in the chain, and
     * - fail if the default script verify flags are applied.
     */
    std::map<uint256, uint32_t> script_flag_exceptions;
    /** Block height and hash at which BIP34 becomes active */
    int BIP34Height;
    uint256 BIP34Hash;
    /** Block height at which BIP65 becomes active */
    int BIP65Height;
    /** Block height at which BIP66 becomes active */
    int BIP66Height;
    /** Block height at which CSV (BIP68, BIP112 and BIP113) becomes active */
    int CSVHeight;
    // arg: no SegwitHeight field -- SegWit is a BIP9 versionbits deployment on Argentum
    // (vDeployments[DEPLOYMENT_SEGWIT]), never a buried height. See the enum notes above.
    /** Don't warn about unknown BIP 9 activations below this height.
     * This prevents us from warning about the CSV and segwit activations. */
    int MinBIP9WarningHeight;
    /** arg: BeginTime of the unknown-BIP9-warning checker -- stops its history walk
     * descending below this instead of going to genesis (set just under the MTP of
     * MinBIP9WarningHeight; 0 = full walk). Warning-only, non-consensus. */
    int64_t MinBIP9WarningTime{0};
    /**
     * Minimum blocks including miner confirmation of the total of 2016 blocks in a retargeting period,
     * (nPowTargetTimespan / nPowTargetSpacing) which is also used for BIP9 deployments.
     * Examples: 1916 for 95%, 1512 for testchains.
     */
    uint32_t nRuleChangeActivationThreshold;
    uint32_t nMinerConfirmationWindow;
    BIP9Deployment vDeployments[MAX_VERSION_BITS_DEPLOYMENTS];
    /** Proof of work parameters */
    uint256 powLimit;
    // arg: Argentum has NO per-algo initialTarget map -- a single shared powLimit
    // governs every algo (v14 reference tree src/consensus/params.h has no initialTarget).
    bool fPowAllowMinDifficultyBlocks;
    bool fEasyPow;
    bool fPowNoRetargeting;
    int64_t nPowTargetSpacing;
    int64_t nPowTargetTimespan;
    std::chrono::seconds PowTargetSpacing() const
    {
        return std::chrono::seconds{nPowTargetSpacing};
    }
    int64_t DifficultyAdjustmentInterval() const { return nPowTargetTimespan / nPowTargetSpacing; }
    
    // DigiByte-specific difficulty adjustment parameters
    int64_t nTargetSpacing;

    int64_t nAveragingInterval;

    int64_t nMaxAdjustDown;
    int64_t nMaxAdjustUp;

    int64_t nLocalDifficultyAdjustment;
    // arg: DigiShield stops each easier per-algorithm step at powLimit, as DigiByte does, so a long gap
    // since an algorithm's last block cannot overflow the target. Testnet only; mainnet keeps the v14 loop.
    bool fCapEasierStepsAtPowLimit{false};

    // arg: Argentum-specific consensus heights/params (v14 reference tree
    // src/consensus/params.h + src/chainparams.cpp). Argentum's retarget (pow.cpp)
    // and chainwork (chain.cpp) use the fields above (nTargetSpacing/
    // nAveragingInterval/nMaxAdjustDown/Up/nLocalDifficultyAdjustment) plus the
    // heights below. The DigiByte-only dead difficulty/Odo/ReserveAlgo fields + the
    // DEPLOYMENT_ODO/RESERVEALGO slots were removed during cleanup.
    int nStartAuxPow;                   // subsidy boundary + AuxPoW start (main 1,825,000)
    int64_t nCoinbaseMaturityV2Start;   // coinbase maturity 10->100 gate (main 2,387,838)
    int nPowWindowStart;           // arg: historical PoW window (inclusive). Most of the
    int nPowWindowEnd;             // chain is properly PoW-checked, but a bounded defect in inherited
                                        // pre-v14 code left hash<=target unenforced for a period, and
                                        // 32,088 blocks in [1,796,711 .. 2,387,742] fail it under their
                                        // declared algo -- real history that must replay. Nearly all of
                                        // them DO carry real work: they meet target under sha256d (the
                                        // algo field in nVersion was set wrong at production; for the
                                        // merge-mined ones the parent meets sha256d). Only the 59 pinned
                                        // below have no reconstructable work at all. In-window blocks are
                                        // therefore VALIDATED (declared algo, or sha256d, or the pin), not skipped;
                                        // hash<=target is enforced normally at EVERY other
                                        // height. Empty (end<start) on fresh nets. Full verifier + SPV
                                        // rule: doc/argentum-pow-verification.md.
    std::map<int, uint256> mapPowPinnedBlocks; // arg: the work-less residual of the window (main: 59
                                        // blocks in [1,801,975..1,802,065]) with no reconstructable PoW
                                        // under any algo. A block at one of these heights that meets
                                        // target under neither its declared algo nor sha256d is accepted
                                        // iff (height,hash) matches exactly. Empty on fresh nets.
    int64_t nPowTargetSpacingV2;        // StabilX/DigiShield spacing (45s main)
    int nBlockDiffAdjustV2;             // DarkGravityWave3 dispatch height (1,635,000)
    int nMultiAlgoFork;                 // StabilX dispatch + spacing V1->V2 switch (1,930,000)
    int nGeoAvgWork_Start;              // GetBlockProof geometric-mean tier (2,387,838)
    int nBIP146Height;                  // DigiShield dispatch + GetBlockProof2 (2,977,000)
    int nVerusSwapHeight;               // arg: VerusHash+Equihash algo-swap fork. >= H: retire lyra2re2/
                                        // groestl/argon2d/yescrypt, admit verushash + equihash; active
                                        // count 6->4 (NUM_ALGOS2->NUM_ALGOS3). main = far-future placeholder.
    int nDigitalSilverHeight;           // arg: DigitalSilver economics fork. >= H: new subsidy curve.
                                        // Its OWN height, independent of nVerusSwapHeight — the subsidy
                                        // path reads only this field, so it is scheduled (main 7,300,000)
                                        // while the algo swap stays parked. MAX_MONEY (47M) is NOT gated
                                        // on it: consensus/amount.h sets it unconditionally.
    int nConsensusCleanupHeight;        // arg: BIP54 "consensus cleanup" fork. >= H: 64-byte tx ban
                                        // (BIP53) + per-tx legacy sigop cap (BIP54, MAX_TX_LEGACY_SIGOPS).
                                        // Own field, decoupled from the algo swap (may activate on a
                                        // different height). main = far-future placeholder until scheduled.
    int nDsBootstrapBlocks;             // arg: DigitalSilver bootstrap length (main 350,000 = 0.5yr@45s; flat 3.0 for miners)
    int nDsStepBlocks;                  // arg: DigitalSilver step length (main 700,000 = about 1yr@45s)
    int nStrictAlgoFieldHeight;         // arg: >= H a block's algo field (nVersion bits 9-11) must hold an
                                        // assigned value. Below H any other value reads as scrypt, as on the
                                        // v14 reference tree, which still makes blocks there.
    int nStrictChainIdHeight;           // arg: >= H every block but a version-1 one must carry the chain ID our
                                        // blocks carry on the wire (StrictChainIdField), and a merge-mining
                                        // proof whose header carries it is refused. Below H any value passes.
    int nBlockSequentialAlgoRuleStart1; // sequential-algo mining rule (validation)
    int nBlockSequentialAlgoRuleStart2;
    int nBlockSequentialAlgoMaxCount1;
    int nBlockSequentialAlgoMaxCount2;
    int64_t nMaxAdjustUpV2;             // DigiShield up-clamp (12)
    int64_t nMaxAdjustUpV3;             // arg: DigiShield up-clamp >= nVerusSwapHeight (20). Wider with
                                        // nMaxAdjustDownV2 to track the large hashrate swings of miner
                                        // rentals / coin-hopping (sharpest on sha256d/scrypt).
    int64_t nMaxAdjustDownV2;           // arg: DigiShield down-clamp >= nVerusSwapHeight (35); pre-swap
                                        // heights keep nMaxAdjustDown (22) for replay.
    int nAuxpowChainId;                 // auxpow chain ID (read in CheckAuxPowProofOfWork, the miner and StrictChainIdField)
    bool fStrictChainId;                // auxpow strict chain-ID (read in CheckAuxPowProofOfWork / CAuxPow::check)

    /** The best chain should have at least this much work */
    uint256 nMinimumChainWork;
    /** By default assume that the signatures in ancestors of this block are valid */
    uint256 defaultAssumeValid;

    /**
     * If true, witness commitments contain a payload equal to a DigiByte Script solution
     * to the signet challenge. See BIP325.
     */
    bool signet_blocks{false};
    std::vector<uint8_t> signet_challenge;

    int DeploymentHeight(BuriedDeployment dep) const
    {
        switch (dep) {
        case DEPLOYMENT_HEIGHTINCB:
            return BIP34Height;
        case DEPLOYMENT_CLTV:
            return BIP65Height;
        case DEPLOYMENT_DERSIG:
            return BIP66Height;
        case DEPLOYMENT_CSV:
            return CSVHeight;
        case DEPLOYMENT_NVERSIONBIPS:
            // In DigiByte DEPLOYMENT_CSV and DEPLOYMENT_NVERSIONBIPS
            // got activated simultaneously
            return CSVHeight;
        } // no default case, so the compiler can warn about missing cases
        return std::numeric_limits<int>::max();
    }
};

} // namespace Consensus

#endif // DIGIBYTE_CONSENSUS_PARAMS_H
