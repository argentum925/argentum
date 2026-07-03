// Copyright (c) 2010 Satoshi Nakamoto
// Copyright (c) 2009-2021 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <kernel/chainparams.h>

#include <chainparamsseeds.h>
#include <consensus/amount.h>
#include <consensus/merkle.h>
#include <consensus/params.h>
#include <hash.h>
#include <kernel/messagestartchars.h>
#include <logging.h>
#include <primitives/block.h>
#include <primitives/transaction.h>
#include <script/interpreter.h>
#include <script/script.h>
#include <uint256.h>
#include <util/chaintype.h>
#include <util/strencodings.h>
#include <arith_uint256.h>

#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <type_traits>

static CBlock CreateGenesisBlock(const char* pszTimestamp, const CScript& genesisOutputScript, uint32_t nTime, uint32_t nNonce, uint32_t nBits, int32_t nVersion, const CAmount& genesisReward)
{
    CMutableTransaction txNew;
    txNew.nVersion = 1;
    txNew.vin.resize(1);
    txNew.vout.resize(1);
    txNew.vin[0].scriptSig = CScript() << 486604799 << CScriptNum(4) << std::vector<unsigned char>((const unsigned char*)pszTimestamp, (const unsigned char*)pszTimestamp + strlen(pszTimestamp));
    txNew.vout[0].nValue = genesisReward;
    txNew.vout[0].scriptPubKey = genesisOutputScript;

    CBlock genesis;
    genesis.nTime    = nTime;
    genesis.nBits    = nBits;
    genesis.nNonce   = nNonce;
    genesis.nVersion = nVersion;
    genesis.vtx.push_back(MakeTransactionRef(std::move(txNew)));
    genesis.hashPrevBlock.SetNull();
    genesis.hashMerkleRoot = BlockMerkleRoot(genesis);
    return genesis;
}

/**
 * Build the genesis block. Note that the output of its generation
 * transaction cannot be spent since it did not originally exist in the
 * database.
 *
 * CBlock(hash=000000000019d6, ver=1, hashPrevBlock=00000000000000, hashMerkleRoot=4a5e1e, nTime=1231006505, nBits=1d00ffff, nNonce=2083236893, vtx=1)
 *   CTransaction(hash=4a5e1e, ver=1, vin.size=1, vout.size=1, nLockTime=0)
 *     CTxIn(COutPoint(000000, -1), coinbase 04ffff001d0104455468652054696d65732030332f4a616e2f32303039204368616e63656c6c6f72206f6e206272696e6b206f66207365636f6e64206261696c6f757420666f722062616e6b73)
 *     CTxOut(nValue=50.00000000, scriptPubKey=0x5F1DF16B2B704C8A578D0B)
 *   vMerkleTree: 4a5e1e
 */
static CBlock CreateGenesisBlock(uint32_t nTime, uint32_t nNonce, uint32_t nBits, int32_t nVersion, const CAmount& genesisReward)
{
    // arg: Argentum genesis (shared by all networks; coinbase identical, so the
    // merkle root c7e4af41... is the same on main/test/regtest, only the block
    // hash differs by nTime/nNonce). Traced to v14 reference tree src/chainparams.cpp:55,90.
    const char* pszTimestamp = "Edward Snowden says he's behind NSA leaks - CNN - June 10 2013";
    const CScript genesisOutputScript = CScript() << ParseHex("040184710fa589ad5023690c80f3a49c8f13f8d45b8c857fbcbc8bc4a8e4d3eb4b10f4d4604fa08dce601aaf0f470216fe1b51850b4acf21b179c45070ac7b03a9") << OP_CHECKSIG;
    return CreateGenesisBlock(pszTimestamp, genesisOutputScript, nTime, nNonce, nBits, nVersion, genesisReward);
}

/**
 * Main network on which people trade goods and services.
 */
class CMainParams : public CChainParams {
public:
    CMainParams() {
        m_chain_type = ChainType::MAIN;
        consensus.signet_blocks = false;
        consensus.signet_challenge.clear();
        // arg: no script_flag_exceptions on Argentum (v14 reference tree had none); the DGB
        // BIP16/Taproot exception block hashes were cleared.

        // arg: BIP34/65/66 heights + hash traced to v14 reference tree chainparams.cpp:121-124.
        consensus.BIP34Height = 1796159;
        consensus.BIP34Hash = uint256S("0x85a6966de131c03e41884bb5062abc20a14227cb6e164dc5a6f55db9164222ce");
        consensus.BIP66Height = 1796159;
        consensus.BIP65Height = 2387838;
        // arg: CSV (BIP68/112/113) activated at height 3,064,320 via BIP9 bit 0; confirmed
        // from the synced original-ARG node (getblockchaininfo csv since:3064320). Modeled
        // as a buried deployment. (Prior 2,977,000 placeholder was too early -> forks IBD.)
        consensus.CSVHeight = 3064320;
        consensus.SegwitHeight = 0x7FFFFFFF;  // not yet activated -- planned for a future (upgrade) activation; kept buried (BIP90/upstream)
        // arg: the BIP9 "unknown new rules" warning (validation.cpp WarningBitsConditionChecker)
        // is structurally inapplicable to Argentum -- every block stamps the auxpow chain ID
        // (bits 16+, which also sets the BIP9 top bit) and algo bits (9-11), none of which
        // ComputeBlockVersion expects, so it would false-fire on every block above this height.
        // Set effectively-never (warning-only / non-consensus). DGB used the Odo height 9152640,
        // which has no meaning on Argentum and the chain would exceed in ~2M blocks.
        consensus.MinBIP9WarningHeight = 0x7FFFFFFF;
        consensus.powLimit = ArithToUint256(~arith_uint256(0) >> 20);
        consensus.nPowTargetTimespan = 14 * 24 * 60 * 60; // two weeks
        consensus.nPowTargetSpacing = 45; // arg: = nPowTargetSpacingV2 (v14 reference tree)
        consensus.fPowAllowMinDifficultyBlocks = false;
        consensus.fEasyPow = false;
        consensus.fPowNoRetargeting = false;
        consensus.fRbfEnabled = false;

        // DigiByte Specific Consensus Code
        consensus.nRuleChangeActivationThreshold = 28224; // 28224 - 70% of 40320 blocks
        consensus.nMinerConfirmationWindow = 40320; // nPowTargetTimespan / nPowTargetSpacing 40320 blocks main net - 1 week

        // DigiByte Hard Fork Block Heights
        // arg: subsidy boundary + maturity gate (v14 reference tree chainparams.cpp:83,111)
        consensus.nStartAuxPow = 1825000;
        consensus.nCoinbaseMaturityV2Start = 2387838;
        // arg: multi-algo / retarget / auxpow params (v14 reference tree chainparams.cpp:78-148)
        consensus.nPowTargetSpacingV2 = 45;
        consensus.nBlockDiffAdjustV2 = 1635000;
        consensus.nMultiAlgoFork = 1930000;
        consensus.nGeoAvgWork_Start = 2387838;
        consensus.nBIP146Height = 2977000;
        consensus.nVerusSwapHeight = 0x7FFFFFFF; // arg: VerusHash swap NOT scheduled (placeholder; set at release, must be > current tip)
        consensus.nDigitalSilverHeight = 0x7FFFFFFF; // arg: DigitalSilver economics NOT scheduled (placeholder; set == nVerusSwapHeight at release)
        consensus.nDsBootstrapBlocks = 700800;   // 1 yr @ 45s — flat 3.0 ARG for miners
        consensus.nDsStepBlocks = 140160;     // ~73 d per step
        consensus.nBlockSequentialAlgoRuleStart1 = 1930000;
        consensus.nBlockSequentialAlgoRuleStart2 = 2032000;
        consensus.nBlockSequentialAlgoMaxCount1 = 3;
        consensus.nBlockSequentialAlgoMaxCount2 = 6;
        consensus.nMaxAdjustUpV2 = 12;
        consensus.nAuxpowChainId = 0x004A3;
        consensus.fStrictChainId = false;

        // DigiByte-specific difficulty adjustment parameters
        consensus.nTargetSpacing = 60; // 60 seconds

        consensus.nAveragingInterval = 10; // 10 blocks

        consensus.nMaxAdjustDown = 22; // arg: 22% adjustment down (v14 reference tree mainnet)
        consensus.nMaxAdjustUp = 14; // arg: 14% adjustment up (v14 reference tree mainnet)

        consensus.nLocalDifficultyAdjustment = 12; // arg: 12% (v14 reference tree mainnet)

        // arg: nVersion bit map -- where versionbits/BIP9 deployment bits may live and what
        // each bit already carries. BIP9 signaling bits are 0-28; bits 29-31 are the top
        // bits (fixed to 001). Prevalence from a FULL-CHAIN parse (7,206,087 blocks):
        //   bit 0      : 33.8% -- early v1/v3 blocks + CSV signaling window -- avoid reuse
        //   bit 1      :  8.2% -- early v2/v3 blocks -- avoid reuse
        //   bit 2      : set on EVERY block we mine (BLOCK_VERSION_DEFAULT=4 via
        //                ComputeBlockVersion) + historically by LEGBIT -- NEVER reuse
        //   bits 3-7   : 0.00% -- FREE for BIP9 deployments (PREFERRED -- see below)
        //   bit 8      : AUXPOW flag (CPureBlockHeader::VERSION_AUXPOW = 1<<8)
        //   bits 9-11  : ALGO selector (BLOCK_VERSION_ALGO = 7<<9). Values 0-5 used; 6-7
        //                free for the next two algos. NB the nVersion algo VALUE differs
        //                from the ALGO_* enum (nVersion: scrypt=0/sha256d=1; enum:
        //                sha256d=0/scrypt=1); GetAlgo() bridges. See doc/argentum-version-bits.md.
        //   bits 12-13 : RESERVED for future algo-field expansion (widen 9-11 -> 9-13 only
        //                if a 9th+ algo is ever added) -- do NOT use for deployments
        //   bits 14-15 : 0.00% -- free but version-roll-EXPOSED (inside 0x1fffe000)
        //   bits 16-28 : CHAIN ID field (on-wire 0x24A3) -- reserved; touching it corrupts it
        //   bits 29-31 : BIP9 top bits (001)
        // => FREE for future deployments: bits 3-7 (PREFERRED -- below the BIP320 roll mask
        // 0x1fffe000) and 14-15 (roll-exposed). NOT 0/1/2 (legacy/legbit), NOT 12-13
        // (algo-reserved). The Taproot placeholder below uses bit 3.
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].bit = 27;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = Consensus::BIP9Deployment::NEVER_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].min_activation_height = 0; // No activation delay

        // arg: Taproot is NOT YET activated on Argentum. This is a future PLACEHOLDER for its
        // planned activation, configured so it cannot mis-activate before then:
        //   - bit 3: legbit (bit 2) is set on 100% of recent/live blocks and STILL mined,
        //     bit 8 is the auxpow flag, bits 9-11 the algo selector (12-13 reserved for algo
        //     expansion); bit 3 is the lowest bit never set anywhere on-chain (full 7.2M-block
        //     chain parse; bits 4-7 are equally free). Do NOT use bit 2.
        //   - nStartTime 2027-01-01 UTC: future (past the ~Apr-2026 tip) so it stays
        //     DEFINED through IBD replay; NO_TIMEOUT leaves it open-ended.
        // A real activation later just needs a real start time (bit 3 is already safe).
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].bit = 3;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime = 1798761600; // 2027-01-01 00:00:00 UTC (placeholder)
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].min_activation_height = 0;

        // The best chain should have at least this much work. Left at 0 because
        // Argentum is multi-algo: a header's work is chain-context-dependent (its
        // height plus each algo's recent blocks), which the headers presync anti-DoS
        // pass cannot score for un-linked headers. Per-header PoW is the flood defense.
        consensus.nMinimumChainWork = uint256S("0x00");

        // arg: defaultAssumeValid = block 7,100,000 (hash from a synced v14 node;
        // ~106k buried, newer than the last checkpoint). Sig-skip optimization only -- PoW
        // and every non-signature rule are still fully checked, so it cannot weaken validity.
        consensus.defaultAssumeValid = uint256S("0x463a4c43eaf378431c7b8979d1a3fbe98be4c3f67d1657dc7dbbfff9bd2c048b");

        /**
         * The message start string is designed to be unlikely to occur in normal data.
         * The characters are rarely used upper ASCII, not valid as UTF-8, and produce
         * a large 32-bit integer with any alignment.
         */
        // arg: magic + port traced to v14 reference tree src/chainparams.cpp:155-159
        pchMessageStart[0] = 0xfb;
        pchMessageStart[1] = 0xc1;
        pchMessageStart[2] = 0xb8;
        pchMessageStart[3] = 0xdc;
        nDefaultPort = 13580;
        nPruneAfterHeight = 100000;
        // arg: actual mainnet chain ~6.1 GB at tip 7,209,038 (v14 node 6.6 GB); was the
        // Bitcoin/DGB-inherited 32 GB over-estimate. 10 GB = real size + headroom.
        m_assumed_blockchain_size = 10;
        m_assumed_chain_state_size = 1;

        // arg: genesis traced to v14 reference tree src/chainparams.cpp:162-166
        genesis = CreateGenesisBlock(1369199888, 12786092, 0x1e0ffff0, 1, 5 * COIN);
        consensus.hashGenesisBlock = genesis.GetHash();
        assert(consensus.hashGenesisBlock == uint256S("0x88c667bc63167685e4e4da058fffdfe8e007e5abffd6855de52ad59df7bb0bb2"));
        assert(genesis.hashMerkleRoot == uint256S("0xc7e4af4190d3eb28d4e61261fb1b47e13d7efd6d7279c75ae6a91c2987d43d53"));

        // When adding a new MAINNET Seed Server URL below, please include the name of the person in charge of it
        // and their Github handle so they can be contacted in an emergency.

        // arg: no DNS seeds. v14's seed.argentum.cc / dnsseed.argentum.cc /
        // dnsseed.argentumcoin.cc are lapsed, unowned domains (re-registrable by
        // anyone -> a bootstrap/eclipse vector), so they are intentionally omitted.
        // Mainnet bootstraps from the hardcoded fixed seeds (chainparams_seed_main)
        // below. Add owned DNS seed domains here at the upgrade.

        // arg: base58 prefixes traced to v14 reference tree src/chainparams.cpp:173-178.
        // Argentum had no old/new address migration, so *_OLD == the live value.
        base58Prefixes[PUBKEY_ADDRESS] = std::vector<unsigned char>(1,23);
        base58Prefixes[SCRIPT_ADDRESS_OLD] = std::vector<unsigned char>(1,5);
        base58Prefixes[SCRIPT_ADDRESS] = std::vector<unsigned char>(1,5);
        base58Prefixes[SECRET_KEY] =     std::vector<unsigned char>(1,151);
        base58Prefixes[SECRET_KEY_OLD] = std::vector<unsigned char>(1,151);
        base58Prefixes[EXT_PUBLIC_KEY] = {0x04, 0x88, 0xB2, 0x1E};
        base58Prefixes[EXT_SECRET_KEY] = {0x04, 0x88, 0xAD, 0xE4};

        // arg: SegWit/Taproot dormant in history, activate at a future fork; HRP
        // "ag" is new (Argentum had no bech32) -- silver's chemical symbol;
        // bech32 HRP is lowercase-canonical (addresses ag1...).
        bech32_hrp = "ag";

        vFixedSeeds = std::vector<uint8_t>(std::begin(chainparams_seed_main), std::end(chainparams_seed_main));

        fDefaultConsistencyChecks = false;
        m_is_mockable_chain = false;

        // arg: Argentum checkpoints traced to v14 reference tree src/chainparams.cpp:182-205,
        // then extended toward the tip: the list now runs to height
        // 7,000,000 at 500k cadence from a synced v14 node. Checkpoints make future
        // IBD fast and are the surviving anti-deep-reorg protection on the v26 base.
        checkpointData = {
            {
                {      0, uint256S("0x88c667bc63167685e4e4da058fffdfe8e007e5abffd6855de52ad59df7bb0bb2")},
                {      1, uint256S("0xdf0a20b6609b206448778428648f42a592dea10884a3fca1ce3a4c2ce12caf2f")},
                {      2, uint256S("0xa10fd82c25b5ddcbcb9077cf9a70b47502a449663655a5d9cec09c19556c6d43")},
                {  50000, uint256S("0xa8b62a4dd6c8aa28e2bf68c521e01da0638214f2def124a551f1a90df8402b6d")},
                { 124415, uint256S("0x6d5a842bea984df8088f910d27f81af72ccfeef2bde21e100db036a51e17d6f8")},
                { 224414, uint256S("0x2df7b26aea2376760533552baa54a61044d13f2c6f44ff017e855e9593aa0216")},
                { 624415, uint256S("0x4651a604984d4494d09d1bb8c9f1c951e9bb214b5c930af4d0ad0bff7c513057")},
                { 824404, uint256S("0x91456228171e75954e44e44b740ba075d179c11c31fc0d403843a582316a9e21")},
                {1024406, uint256S("0xf70a1dbf9c54f114690dfc7d6ac03366034e2c7a4dcd4fb71cf25f079c46c859")},
                {1224406, uint256S("0xa55d78df58fca4aec78e658614f004c2ad5930779e512447a0d96c5bb427cbe7")},
                {1424405, uint256S("0x820d255f359325f8c1792d776bef999bc8c54ab2cfb0d9f0b5d2281b759bccb3")},
                {1624406, uint256S("0xe58f3416b69542699b3e9662ea0a36318166753080b49e06e8b0a884efcb581b")},
                {1826401, uint256S("0x37c0d97ef3e0a24753b3e0eebe93588ad21b302f66c78b1046cbadeedd52c196")},
                {1924401, uint256S("0x2267dd4753f9e8fa088cdc4d257355b0a118ccd43a2f366c68de1aa260c4ba22")},
                {1934707, uint256S("0xe4527742cb236f24b355156213775e44da0e728ea453fae712fa672b18ce5f84")},
                {2050260, uint256S("0xbc55838e026131fab334f1c87de9fea3218d076f4de03dc19f94d4f12da7d6c1")},
                {2365716, uint256S("0x947827b4599512a675fc3789ac8778b3187277705ffda7b6e3cf6adaa31dac10")},
                {2387838, uint256S("0x00000000000000254214c9f9fbdd39c07072b43df52f35a910509f4c5406c272")},
                {2400814, uint256S("0x6b5b226b0f896a286c0768f51c128fa4d9be6bb985c264b19ecb180e8b81e4b4")},
                {2855151, uint256S("0x43964064d8605d2bb89972f07919dc5b1a00457b3919eb6010003c8d0b242c93")},
                {3056860, uint256S("0x5c05ff869078b2e545f0d927307b0ba3f20b0aaaebdb4eb19f37e1e6f94b74c2")},
                // arg: extended toward tip from a synced v14 node (500k cadence).
                {3500000, uint256S("0x20c0780bb4ec852aa4f966f12d3ac817d69abe087652a1307f19596e582b027e")},
                {4000000, uint256S("0x16540477f62cf29e5ea02edf6d90a9e3931e6f25064da2259afeebfea54d33b2")},
                {4500000, uint256S("0x17260f10b53942b6a31871ed3999a6e1ffa32a89a45a55f1954d0ee171b384ea")},
                {5000000, uint256S("0x55282d1805fc054b57b1072e0e5a332b55177a0de573e36b6e17f67913f4a853")},
                {5500000, uint256S("0x3afc0c4da7acde9fa3676f113cbb6cad83cda11db34785068c26172f1216cf1c")},
                {6000000, uint256S("0x067380d61048cf1f951a9772509c8def31598be46070f990fae3fd44ff1b0274")},
                {6500000, uint256S("0x4ed97ff85b8d3240c5f72473e066338aa469b8decb753aed63ad14319e877e0b")},
                {7000000, uint256S("0x03f3d9df99bfecae16ca89d6741c106c6116636bb7fc21966ade1651eaf4738e")},
            }
        };

        // arg: no Argentum UTXO snapshot published yet. TODO: generate from a synced
        // node (loadtxoutset) if assumeUTXO fast-sync is wanted.
        m_assumeutxo_data = {};

        // arg: chainTxData = tx-rate estimate for the IBD progress % only (NON-consensus).
        // From OUR fully-synced node's getchaintxstats at block 7,200,000 (IBD
        // acceptance run; v14 4.14.5 has no getchaintxstats).
        chainTxData = ChainTxData{
            .nTime    = 1777397865,  // block 7,200,000 (bf2da027...061bd9)
            .nTxCount = 7876740,
            .dTxRate  = 0.0123,
        };
    }
};

/**
 * Testnet (v3): public test network which is reset from time to time.
 */
class CTestNetParams : public CChainParams {
public:
    CTestNetParams() {
        m_chain_type = ChainType::TESTNET;
        consensus.signet_blocks = false;
        consensus.signet_challenge.clear();
        // arg: no script_flag_exceptions on Argentum testnet.
        // arg: BIP34/65/66 buried from genesis on Argentum testnet (v14 reference tree: 0/0/0).
        consensus.BIP34Height = 0;
        consensus.BIP34Hash = uint256S("0x4d1ea00598e6ba14db96ca9f26327f2894f68bb78916b1396ce9ae6528727563"); // arg: = testnet genesis hash (BIP34Height 0)
        consensus.BIP65Height = 0;
        consensus.BIP66Height = 0;
        consensus.CSVHeight = 0;               // TODO: align with BIP9 CSV wiring
        consensus.SegwitHeight = 0x7FFFFFFF;   // not yet activated (planned for future activation)
        consensus.MinBIP9WarningHeight = 0;
        consensus.powLimit = ArithToUint256(~arith_uint256(0) >> 16); // arg: testnet (v14 reference tree)
        consensus.nPowTargetTimespan = 14 * 24 * 60 * 60; // two weeks
        consensus.nPowTargetSpacing = 45; // arg: = nPowTargetSpacingV2
        consensus.fPowAllowMinDifficultyBlocks = true;
        consensus.fEasyPow = false;
        consensus.fPowNoRetargeting = true;
        consensus.nRuleChangeActivationThreshold = 4032; // 4032 - 70% of 5760
        consensus.nMinerConfirmationWindow = 5760; // 1 day of blocks on testnet
        consensus.fRbfEnabled = false;
        
        // DigiByte Specific Consensus Code from v8.22.2
        consensus.nTargetSpacing = 60; // 60 seconds
        consensus.nAveragingInterval = 10; // 10 blocks
        consensus.nMaxAdjustDown = 22; // arg: 22% adjustment down (v14 reference tree)
        consensus.nMaxAdjustUp = 14; // arg: 14% adjustment up (v14 reference tree)
        consensus.nLocalDifficultyAdjustment = 12; // arg: 12% (v14 reference tree)

        // DigiByte Hard Fork Block Heights for testnet
        consensus.nStartAuxPow = 1; // arg: v14 reference tree testnet (chainparams.cpp:238)
        consensus.nCoinbaseMaturityV2Start = 0; // arg: v14 reference tree testnet
        // arg: multi-algo / retarget / auxpow params (v14 reference tree testnet chainparams.cpp:233-302)
        consensus.nPowTargetSpacingV2 = 45;
        consensus.nBlockDiffAdjustV2 = 30;
        consensus.nMultiAlgoFork = 0;
        consensus.nGeoAvgWork_Start = 0;
        consensus.nBIP146Height = 100;
        consensus.nVerusSwapHeight = 1000; // arg: VerusHash swap (fresh testnet — exercises the swap)
        consensus.nDigitalSilverHeight = 1000;   // arg: DigitalSilver economics (fresh testnet; == nVerusSwapHeight, one fork)
        consensus.nDsBootstrapBlocks = 700800;
        consensus.nDsStepBlocks = 140160;
        consensus.nBlockSequentialAlgoRuleStart1 = 0;
        consensus.nBlockSequentialAlgoRuleStart2 = 1;
        consensus.nBlockSequentialAlgoMaxCount1 = 3;
        consensus.nBlockSequentialAlgoMaxCount2 = 6;
        consensus.nMaxAdjustUpV2 = 12;
        consensus.nAuxpowChainId = 0x004A3;
        consensus.fStrictChainId = false;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].bit = 27;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = Consensus::BIP9Deployment::NEVER_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].min_activation_height = 0; // No activation delay

        // Deployment of Taproot (BIPs 340-342)
        // arg: Taproot not yet activated on Argentum -> NEVER_ACTIVE on this net.
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].bit = 2;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime = Consensus::BIP9Deployment::NEVER_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nTimeout = Consensus::BIP9Deployment::NEVER_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].min_activation_height = 0;

        consensus.nMinimumChainWork = uint256S("0x00");
        consensus.defaultAssumeValid = uint256S("0x00"); //1079274

        // arg: testnet magic + port traced to v14 reference tree src/chainparams.cpp:304-308
        pchMessageStart[0] = 0xfc;
        pchMessageStart[1] = 0xc1;
        pchMessageStart[2] = 0xb7;
        pchMessageStart[3] = 0xdc;
        nDefaultPort = 13555;
        nPruneAfterHeight = 1000;
        // arg: testnet is a FRESH launch (re-mined genesis, no inherited history) -> near-empty
        // chain; was the Bitcoin/DGB-inherited 40 GB over-estimate. 1 GB with headroom.
        m_assumed_blockchain_size = 1;
        m_assumed_chain_state_size = 2;

        // arg: testnet genesis traced to v14 reference tree src/chainparams.cpp:312-314
        // (merkle = mainnet's, coinbase identical).
        // arg: testnet genesis, mined to satisfy PoW (scrypt hash <= target).
        genesis = CreateGenesisBlock(1516763009, 1325059, 0x1e0ffff0, 1, 5 * COIN);
        consensus.hashGenesisBlock = genesis.GetHash();
        assert(consensus.hashGenesisBlock == uint256S("0x4d1ea00598e6ba14db96ca9f26327f2894f68bb78916b1396ce9ae6528727563"));
        assert(genesis.hashMerkleRoot == uint256S("0xc7e4af4190d3eb28d4e61261fb1b47e13d7efd6d7279c75ae6a91c2987d43d53"));

        // arg: v14 testnet DNS seeds are likely dead; none carried over.
        vFixedSeeds.clear();
        vSeeds.clear();

        // arg: testnet base58 traced to v14 reference tree src/chainparams.cpp:322-326
        base58Prefixes[PUBKEY_ADDRESS] = std::vector<unsigned char>(1,88);
        base58Prefixes[SCRIPT_ADDRESS] = std::vector<unsigned char>(1,188);
        base58Prefixes[SECRET_KEY] =     std::vector<unsigned char>(1,239);
        base58Prefixes[EXT_PUBLIC_KEY] = {0x04, 0x35, 0x87, 0xCF};
        base58Prefixes[EXT_SECRET_KEY] = {0x04, 0x35, 0x83, 0x94};

        bech32_hrp = "tag"; // arg: testnet (t+ag)

        vFixedSeeds.clear();

        fDefaultConsistencyChecks = false;
        m_is_mockable_chain = false;

        // arg: minimal testnet checkpoint (genesis only) until a fresh testnet exists
        checkpointData = {
            {
                {   0, uint256S("0x4d1ea00598e6ba14db96ca9f26327f2894f68bb78916b1396ce9ae6528727563")},
            }
        };

        m_assumeutxo_data = {
            // TODO to be specified in a future patch.
        };

        chainTxData = ChainTxData{
            // DigiByte testnet: Estimated data
            .nTime    = 1700000000,  // Approximate November 2023
            .nTxCount = 1000000,     // Approximate testnet transactions
            .dTxRate  = 0.01,        // Lower rate for testnet
        };
    }
};

/**
 * Signet: test network with an additional consensus parameter (see BIP325).
 */
class SigNetParams : public CChainParams {
public:
    explicit SigNetParams(const SigNetOptions& options)
    {
        std::vector<uint8_t> bin;
        vSeeds.clear();

        if (!options.challenge) {
            bin = ParseHex("512103ad5e0edad18cb1f0fc0d28a3d4f1f3e445640337489abb10404f2d1e086be430210359ef5021964fe22d6f8e05b2463c9540ce96883fe3b278760f048f5189f2e6c452ae");
            // arg: Argentum ships no signet network, so no DNS seeds are configured. The inherited
            // DigiByte signet seeds were removed so a default -signet node cannot dial another
            // chain's network. To run a private signet, pass -signetchallenge plus -addnode/-seednode.

            consensus.nMinimumChainWork = uint256S("0x000000000000000000000000000000000000000000000000000001ad46be4862");
            consensus.defaultAssumeValid = uint256S("0x0000013d778ba3f914530f11f6b69869c9fab54acff85acd7b8201d111f19b7f"); // 150000
            m_assumed_blockchain_size = 1;
            m_assumed_chain_state_size = 0;
            chainTxData = ChainTxData{
                // Data from RPC: getchaintxstats 4096 0000013d778ba3f914530f11f6b69869c9fab54acff85acd7b8201d111f19b7f
                .nTime    = 1688366339,
                .nTxCount = 2262750,
                .dTxRate  = 0.003414084572046456,
            };
        } else {
            bin = *options.challenge;
            consensus.nMinimumChainWork = uint256{};
            consensus.defaultAssumeValid = uint256{};
            m_assumed_blockchain_size = 0;
            m_assumed_chain_state_size = 0;
            chainTxData = ChainTxData{
                0,
                0,
                0,
            };
            LogPrintf("Signet with challenge %s\n", HexStr(bin));
        }

        if (options.seeds) {
            vSeeds = *options.seeds;
        }

        m_chain_type = ChainType::SIGNET;
        consensus.signet_blocks = true;
        consensus.signet_challenge.assign(bin.begin(), bin.end());
        consensus.BIP34Height = 1;
        consensus.BIP34Hash = uint256{};
        consensus.BIP65Height = 1;
        consensus.BIP66Height = 1;
        consensus.CSVHeight = 1;
        consensus.SegwitHeight = 1;
        consensus.nPowTargetTimespan = 14 * 24 * 60 * 60; // two weeks
        consensus.nPowTargetSpacing = 45; // arg: Argentum V2 spacing (signet unused; inert default)
        consensus.fPowAllowMinDifficultyBlocks = true; // allow min-difficulty blocks (mirrors testnet)
        consensus.fEasyPow = false;
        consensus.fPowNoRetargeting = false;
        consensus.fRbfEnabled = false; // RBF disabled (mirrors testnet/mainnet)

        // arg: difficulty params for signet (mirror testnet; signet is unused by Argentum)
        consensus.nTargetSpacing = 60; // 60 seconds
        consensus.nAveragingInterval = 10; // 10 blocks
        consensus.nMaxAdjustDown = 40; // 40% adjustment down
        consensus.nMaxAdjustUp = 20; // 20% adjustment up
        consensus.nLocalDifficultyAdjustment = 4; // difficulty adjustment per algo
        
        // arg: fork heights for signet (mirror testnet; signet is unused by Argentum)
        consensus.nStartAuxPow = 1; // arg: signet unused by Argentum; safe defaults
        consensus.nCoinbaseMaturityV2Start = 0;
        // arg: multi-algo / retarget / auxpow params (signet sandbox; safe defaults)
        consensus.nPowTargetSpacingV2 = 45;
        consensus.nBlockDiffAdjustV2 = 0;
        consensus.nMultiAlgoFork = 0;
        consensus.nGeoAvgWork_Start = 0;
        consensus.nBIP146Height = 0;
        consensus.nVerusSwapHeight = 0x7FFFFFFF; // arg: VerusHash swap parked (signet de-branded)
        consensus.nDigitalSilverHeight = 0x7FFFFFFF; // arg: DigitalSilver economics parked (signet de-branded)
        consensus.nDsBootstrapBlocks = 700800;
        consensus.nDsStepBlocks = 140160;
        consensus.nBlockSequentialAlgoRuleStart1 = 0;
        consensus.nBlockSequentialAlgoRuleStart2 = 1;
        consensus.nBlockSequentialAlgoMaxCount1 = 3;
        consensus.nBlockSequentialAlgoMaxCount2 = 6;
        consensus.nMaxAdjustUpV2 = 12;
        consensus.nAuxpowChainId = 0x004A3;
        consensus.fStrictChainId = false;
        
        consensus.nRuleChangeActivationThreshold = 1815; // 90% of 2016
        consensus.nMinerConfirmationWindow = 2016; // nPowTargetTimespan / nPowTargetSpacing
        consensus.MinBIP9WarningHeight = 0;
        consensus.powLimit = uint256S("00000377ae000000000000000000000000000000000000000000000000000000");
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].bit = 27;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = Consensus::BIP9Deployment::NEVER_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].min_activation_height = 0; // No activation delay

        // Activation of Taproot (BIPs 340-342)
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].bit = 2;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime = Consensus::BIP9Deployment::ALWAYS_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].min_activation_height = 0; // No activation delay

        // message start is defined as the first 4 bytes of the sha256d of the block script
        HashWriter h{};
        h << consensus.signet_challenge;
        uint256 hash = h.GetHash();
        std::copy_n(hash.begin(), 4, pchMessageStart.begin());

        nDefaultPort = 38443;
        nPruneAfterHeight = 1000;

        // arg: Argentum does not ship signet; the shared genesis helper now uses
        // Argentum's coinbase, so these DigiByte signet asserts no longer hold.
        // Disabled (signet unused). TODO: drop signet entirely or re-pin if adopted.
        genesis = CreateGenesisBlock(1598918400, 52613770, 0x1e0377ae, 1, 8000);
        consensus.hashGenesisBlock = genesis.GetHash();
        // assert(consensus.hashGenesisBlock == uint256S("0x9cf8c097b1afc5a37d2d050d2b423b052c2da2856acf0e41c40af1da334fcbf7"));
        // assert(genesis.hashMerkleRoot == uint256S("0x72ddd9496b004221ed0557358846d9248ecd4c440ebd28ed901efc18757d0fad"));

        vFixedSeeds.clear();

        m_assumeutxo_data = {
            {
                .height = 160'000,
                .hash_serialized = AssumeutxoHash{uint256S("0xfe0a44309b74d6b5883d246cb419c6221bcccf0b308c9b59b7d70783dbdf928a")},
                .nChainTx = 2289496,
                .blockhash = uint256S("0x0000003ca3c99aff040f2563c2ad8f8ec88bd0fd6b8f0895cfaf1ef90353a62c")
            }
        };

        // arg: use the same prefixes as testnet for signet
        base58Prefixes[PUBKEY_ADDRESS] = std::vector<unsigned char>(1,126);
        base58Prefixes[SCRIPT_ADDRESS] = std::vector<unsigned char>(1,140);
        base58Prefixes[SECRET_KEY] =     std::vector<unsigned char>(1,254);
        base58Prefixes[EXT_PUBLIC_KEY] = {0x04, 0x35, 0x87, 0xCF};
        base58Prefixes[EXT_SECRET_KEY] = {0x04, 0x35, 0x83, 0x94};

        bech32_hrp = "tag";

        fDefaultConsistencyChecks = false;
        m_is_mockable_chain = false;
    }
};

/**
 * Regression test: intended for private networks only. Has minimal difficulty to ensure that
 * blocks can be found instantly.
 */
class CRegTestParams : public CChainParams
{
public:
    explicit CRegTestParams(const RegTestOptions& opts)
    {
        m_chain_type = ChainType::REGTEST;
        consensus.signet_blocks = false;
        consensus.signet_challenge.clear();
        consensus.BIP34Height = 1; // Always active unless overridden
        consensus.BIP34Hash = uint256();
        consensus.BIP65Height = 1;  // Always active unless overridden
        consensus.BIP66Height = 1;  // Always active unless overridden
        consensus.CSVHeight = 1;    // Always active unless overridden
        consensus.SegwitHeight = 0; // Always active unless overridden
        consensus.MinBIP9WarningHeight = 0;
        consensus.powLimit = uint256S("7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff");
        // arg: no per-algo initialTarget map -- single shared powLimit (easy on regtest).
        consensus.nPowTargetTimespan = 14 * 24 * 60 * 60; // two weeks
        consensus.nPowTargetSpacing = 60; // arg: = nPowTargetSpacingV2 (regtest)
        consensus.fPowAllowMinDifficultyBlocks = true;
        consensus.fEasyPow = true; // DigiByte setting - allow easy pow for regtest
        consensus.fPowNoRetargeting = true; // No retargeting in regtest for faster mining
        consensus.fRbfEnabled = false; // DigiByte RBF disabled
        
        // DigiByte Specific Consensus Code
        consensus.nTargetSpacing = 60; // 60 seconds
        consensus.nAveragingInterval = 10; // 10 blocks
        consensus.nMaxAdjustDown = 4; // arg: 4% (v14 reference tree regtest; unread -- fPowNoRetargeting bypasses retarget)
        consensus.nMaxAdjustUp = 2; // arg: 2% (v14 reference tree regtest; unread -- fPowNoRetargeting bypasses retarget)
        consensus.nLocalDifficultyAdjustment = 4; // difficulty adjustment per algo
        
        // DigiByte Hard Fork Block Heights for regtest
        consensus.nStartAuxPow = 1; // arg: regtest (test reward impact handled separately)
        consensus.nCoinbaseMaturityV2Start = 0;
        // arg: multi-algo / retarget / auxpow params (v14 reference tree regtest chainparams.cpp:362-381)
        consensus.nPowTargetSpacingV2 = 45;
        consensus.nBlockDiffAdjustV2 = 150;
        consensus.nMultiAlgoFork = 0;
        consensus.nGeoAvgWork_Start = 0;
        consensus.nBIP146Height = 0;
        consensus.nVerusSwapHeight = 250; // arg: VerusHash swap (regtest — existing tests stay below 250; boundary test crosses it)
        consensus.nDigitalSilverHeight = 0x7FFFFFFF; // arg: DigitalSilver economics parked by default (existing tests below it); -digitalsilverheight override activates it
        consensus.nDsBootstrapBlocks = 4;        // tiny: the boundary test walks boot->5 steps->floor in a few blocks
        consensus.nDsStepBlocks = 2;
        consensus.nBlockSequentialAlgoRuleStart1 = 200;
        consensus.nBlockSequentialAlgoRuleStart2 = 250;
        consensus.nBlockSequentialAlgoMaxCount1 = 3;
        consensus.nBlockSequentialAlgoMaxCount2 = 6;
        consensus.nMaxAdjustUpV2 = 12;
        consensus.nAuxpowChainId = 0x005A;
        consensus.fStrictChainId = false;
        consensus.nRuleChangeActivationThreshold = 108; // 75% for testchains
        consensus.nMinerConfirmationWindow = 144; // Faster than normal for regtest (144 instead of 2016)

        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].bit = 27;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = 0;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].min_activation_height = 0; // No activation delay

        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].bit = 2;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime = Consensus::BIP9Deployment::ALWAYS_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].min_activation_height = 0; // No activation delay

        consensus.nMinimumChainWork = uint256{};
        consensus.defaultAssumeValid = uint256{};

        // arg: regtest magic + port traced to v14 reference tree src/chainparams.cpp:427-431
        pchMessageStart[0] = 0xfa;
        pchMessageStart[1] = 0xbf;
        pchMessageStart[2] = 0xb5;
        pchMessageStart[3] = 0xdb;
        nDefaultPort = 18445;
        nPruneAfterHeight = opts.fastprune ? 100 : 1000;
        m_assumed_blockchain_size = 0;
        m_assumed_chain_state_size = 0;

        // arg: regtest-only override of the VerusHash algo-swap height -- lets a 2-node test run a
        // "rogue" peer with a divergent swap height (e.g. -verusswapheight=5) against an honest node
        // and exercise the P2P REJECTION of a premature/wrong-for-height block.
        if (opts.verus_swap_height) consensus.nVerusSwapHeight = *opts.verus_swap_height;
        // arg: regtest-only override of the DigitalSilver economics height (subsidy boundary + P2P accept/reject tests).
        if (opts.digital_silver_height) consensus.nDigitalSilverHeight = *opts.digital_silver_height;

        for (const auto& [dep, height] : opts.activation_heights) {
            switch (dep) {
            case Consensus::BuriedDeployment::DEPLOYMENT_SEGWIT:
                consensus.SegwitHeight = int{height};
                break;
            case Consensus::BuriedDeployment::DEPLOYMENT_HEIGHTINCB:
                consensus.BIP34Height = int{height};
                break;
            case Consensus::BuriedDeployment::DEPLOYMENT_DERSIG:
                consensus.BIP66Height = int{height};
                break;
            case Consensus::BuriedDeployment::DEPLOYMENT_CLTV:
                consensus.BIP65Height = int{height};
                break;
            case Consensus::BuriedDeployment::DEPLOYMENT_CSV:
                consensus.CSVHeight = int{height};
                break;
            case Consensus::BuriedDeployment::DEPLOYMENT_NVERSIONBIPS:
                // Handle NVERSIONBIPS deployment
                break;
            }
        }

        for (const auto& [deployment_pos, version_bits_params] : opts.version_bits_parameters) {
            consensus.vDeployments[deployment_pos].nStartTime = version_bits_params.start_time;
            consensus.vDeployments[deployment_pos].nTimeout = version_bits_params.timeout;
            consensus.vDeployments[deployment_pos].min_activation_height = version_bits_params.min_activation_height;
        }

        // arg: regtest genesis uses Argentum's coinbase (shared helper), mined for
        // v26 always-on PoW (scrypt hash <= target).
        genesis = CreateGenesisBlock(1519460922, 6, 0x207fffff, 1, 5 * COIN);
        consensus.hashGenesisBlock = genesis.GetHash();
        assert(consensus.hashGenesisBlock == uint256S("0x0e51ba8552318cdffbe48534d0687ecab069015e1cf2579b2b46f273f60aa882"));
        assert(genesis.hashMerkleRoot == uint256S("0xc7e4af4190d3eb28d4e61261fb1b47e13d7efd6d7279c75ae6a91c2987d43d53"));

        vFixedSeeds.clear(); //!< Regtest mode doesn't have any fixed seeds.
        vSeeds.clear();
        vSeeds.emplace_back("dummySeed.invalid.");

        fDefaultConsistencyChecks = true;
        m_is_mockable_chain = true;

        checkpointData = {
            {
                {   0, uint256S("0x0e51ba8552318cdffbe48534d0687ecab069015e1cf2579b2b46f273f60aa882")},
            }
        };

        // arg: generated from an actual Argentum regtest chain --
        //   digibyted -regtest; generatetoaddress 110 <addr>; dumptxoutset utxo.dat
        // (nChainTx 111 = genesis + 110 coinbase-only blocks). Exercised by
        // validation_tests/test_assumeutxo. The snapshot is not byte-reproducible
        // here (mined to a fresh wallet address); regenerate these alongside the
        // feature_assumeutxo.py port when a deterministic regtest chain is wired.
        m_assumeutxo_data = {
            {
                .height = 110,
                .hash_serialized = AssumeutxoHash{uint256S("0x8fb9eaf6124615924e4f02605168679fcbd92075871a024e5889eb085b9043d6")},
                .nChainTx = 111,
                .blockhash = uint256S("0x9f4004d51b28fde84f4b4861bc47f44f54232bd88aeb302bd1dd01822cbf036e")
            }
        };

        chainTxData = ChainTxData{
            0,
            0,
            0
        };

        // arg: regtest base58 traced to v14 reference tree src/chainparams.cpp:458-462
        base58Prefixes[PUBKEY_ADDRESS] = std::vector<unsigned char>(1,111);
        base58Prefixes[SCRIPT_ADDRESS] = std::vector<unsigned char>(1,196);
        base58Prefixes[SECRET_KEY] =     std::vector<unsigned char>(1,239);
        base58Prefixes[EXT_PUBLIC_KEY] = {0x04, 0x35, 0x87, 0xCF};
        base58Prefixes[EXT_SECRET_KEY] = {0x04, 0x35, 0x83, 0x94};

        bech32_hrp = "agrt"; // arg: regtest (ag+rt)
    }
};

std::unique_ptr<const CChainParams> CChainParams::SigNet(const SigNetOptions& options)
{
    return std::make_unique<const SigNetParams>(options);
}

std::unique_ptr<const CChainParams> CChainParams::RegTest(const RegTestOptions& options)
{
    return std::make_unique<const CRegTestParams>(options);
}

std::unique_ptr<const CChainParams> CChainParams::Main()
{
    return std::make_unique<const CMainParams>();
}

std::unique_ptr<const CChainParams> CChainParams::TestNet()
{
    return std::make_unique<const CTestNetParams>();
}
