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
        consensus.BIP65Height = 2387838; // arg: = the 2,387,838 multi-event fork height (see nCoinbaseMaturityV2Start note below)
        // arg: CSV (BIP68/112/113) activated at height 3,064,320 via BIP9 bit 0; confirmed
        // from the synced original-ARG node (getblockchaininfo csv since:3064320). Modeled
        // as a buried deployment. (Prior 2,977,000 placeholder was too early -> forks IBD.)
        consensus.CSVHeight = 3064320;
        // arg: no SegwitHeight -- SegWit activates by BIP9 miner signaling only
        // (a height deadline can't be made safe when pool/miner upgrades can't be
        // forced). See vDeployments[DEPLOYMENT_SEGWIT] below.
        // arg: unknown-rules warning armed from 7,000,000. Structural bits are masked
        // (BLOCK_VERSION_STRUCTURAL_MASK -- any chain-ID value passes, 0x23DF included),
        // so only bits {0-7, 12-15} can fire. Of these, only bit 2 is set on blocks in
        // [3,064,320 .. 7,242,581] (census + gap scan), and the check skips bit 2 because
        // ComputeBlockVersion sets it too (BLOCK_VERSION_DEFAULT), so arming is silent
        // on the existing chain. Warning-only / non-consensus.
        consensus.MinBIP9WarningHeight = 7000000;
        // arg: warning-walk time bound, just under block 7,000,000's MTP (1,756,691,313);
        // unbounded, the first post-start tip update walks the whole index (42.8s).
        consensus.MinBIP9WarningTime = 1756000000;
        consensus.powLimit = ArithToUint256(~arith_uint256(0) >> 20);
        consensus.nPowTargetTimespan = 14 * 24 * 60 * 60; // two weeks
        consensus.nPowTargetSpacing = 45; // arg: = nPowTargetSpacingV2 (v14 reference tree)
        consensus.fPowAllowMinDifficultyBlocks = false;
        consensus.fEasyPow = false;
        consensus.fPowNoRetargeting = false;

        // arg: consensus parameters
        consensus.nRuleChangeActivationThreshold = 20160; // arg: 75% of 26880
        consensus.nMinerConfirmationWindow = 26880; // arg: nPowTargetTimespan / nPowTargetSpacing = 1,209,600 / 45 (2 weeks @ 45s)

        // arg: hard fork block heights
        // arg: subsidy boundary + maturity gate (v14 reference tree chainparams.cpp:83,111)
        consensus.nStartAuxPow = 1825000;
        // arg: 2,387,838 is a MULTI-EVENT fork height -- four consensus switches coincide here:
        // BIP65/CLTV (BIP65Height, above), coinbase-maturity V2 10->100 (nCoinbaseMaturityV2Start),
        // the geometric-mean chainwork start (nGeoAvgWork_Start, below), and a checkpoint. It is
        // NOT the PoW-window boundary: the hash<=target recovery region is the narrower
        // window [nPowWindowStart..nPowWindowEnd] = [1,796,711..2,387,742], ending 96
        // blocks EARLIER (see pow.cpp / doc/argentum-pow-verification.md). Reference the specific param
        // you mean; do NOT reuse nCoinbaseMaturityV2Start as a generic "fork height."
        consensus.nCoinbaseMaturityV2Start = 2387838;
        consensus.nPowWindowStart = 1796711; // arg: IBD-measured PoW window (inclusive)
        consensus.nPowWindowEnd   = 2387742; // -- validated in-window by CheckArgentumHeaderPoW; enforced normally elsewhere
        // arg: the work-less residual of the window -- 59 blocks in [1,801,975..1,802,065] that carry no
        // reconstructable PoW under any algo (the bounded pre-v14 botched-rebase defect). Accepted iff
        // (height,hash) matches exactly; every other window block validates by real work (declared algo
        // or sha256d). Verified against the v14 reference tree.
        consensus.mapPowPinnedBlocks = {
        {1801975, uint256S("0x6fc6e991f5cc4fcc907074d19cb542fc0917c7072120d2250c95ada3398fc1d5")},
        {1801976, uint256S("0x8efa58338140defa313c76323d25fc64865b4ff1be07fd40457af0aa02606f63")},
        {1801977, uint256S("0x046acfde854d18d9a02858296230a999058d9c5b82db565ef99421f8510541da")},
        {1801978, uint256S("0x617c2cb25f19147b225807e5edb3f0945cc6b5edad6befb28847f56293f9c9f4")},
        {1801983, uint256S("0x25e58a107f93b15262aec2972cc0c348bae61546323f5d94f123dc74acb47f69")},
        {1801985, uint256S("0x57822d6a3584b8d1a5571eeda585f4a9482fafa605f5f26576dca626d394acf3")},
        {1801986, uint256S("0xf73b85fa0b738ad3b0ed112c4e10423768576e342233008766004ec4b1cf8acf")},
        {1801987, uint256S("0x003f72b7dab39b26a0d57d9bf3f92ae11be8295f8f0085b01589d41833bd9c4a")},
        {1801988, uint256S("0x3a6b138f1186608cdd95183405ea52d3ee89e9432c9b9c19831923daafbcdf1e")},
        {1801989, uint256S("0x52a4c31f2b3723dffdc3a4170ae63ed33515e5c1628b0dea0bd5b562da86da25")},
        {1801990, uint256S("0x91dca403ec50f733ab2a5f98f082bee5ac4812674c549cda042b3533d86e96e4")},
        {1801991, uint256S("0x524b19962b85c76cf476cf19b38ca6ac25b8134a0e78f10905dc456dcba96f2a")},
        {1801992, uint256S("0x299c66a81c830946c00e9a64a82cae522e11f8f7c890a3248ba1583951ffc06c")},
        {1801993, uint256S("0x43147cdf28771b23fd12d3328e133029a1376a59e7cf6094d2e91337347ac6ce")},
        {1801996, uint256S("0x3ebded723d6869da73576def4a4095e2da3bf1fd5d82ff8e9f96a1e1c6963873")},
        {1801997, uint256S("0x7eab64c219417051692e15ba32949e4cc6b51dd1bb2643a10f83f76f90133100")},
        {1801998, uint256S("0xe4f58019a347871a417b7b6737b29e2901f5372bc37953595d05b4dfcdff4c53")},
        {1802004, uint256S("0x7bc53b657fe19be7fef03aec9a7fc0091b618e46ec92d7b913a1aef7823e13f3")},
        {1802006, uint256S("0xcf9202525879a9cf00f9c86414970f30d7148793cdcbfc9b35b36007287a0691")},
        {1802009, uint256S("0xfcabb9285cb11c6c68605e3bf6bb19d2c5c49a5e02415809fed68ffb9a6dd6d8")},
        {1802010, uint256S("0x61059b50d30c607b43f9a6bc963935f8dfa3dbdffeef0717cfca18e1135302f6")},
        {1802012, uint256S("0xf5dcd987af50281f6a0c6ee8a85f3983bff17ccba6b084f7fcc477bb40e7bea4")},
        {1802015, uint256S("0xfd684a5ae85b325127e0ebb6d27641685618098cecac426bb25ca4bf86c5b9e9")},
        {1802016, uint256S("0xb28c512dc1fe91ceca3ebd56becf70eb4aa694b96b3866cc26da468c961f8690")},
        {1802019, uint256S("0xc2d367cdde9c20dbf443434af3e88349235e6c2a059633a26159612443e90b30")},
        {1802020, uint256S("0xc1d5f6b809e9c97486b44cca8a769c17f3480a126eca843a4499968c438911f7")},
        {1802026, uint256S("0xd5b988540dffe66bcaf21c4f0e2d9d168a1c5b2ce509981a70d7bdec5b4b6de2")},
        {1802027, uint256S("0x348a3f57527f64d7d5661c698294b8a03c28501f166b3d32d52058fd74d0c10d")},
        {1802028, uint256S("0x5b9f4679799e585b155e3fc22a1bc5bc222e4b8462a496a978f096a34ab4b317")},
        {1802029, uint256S("0x1d87edfc447f56ca225ee6fbb506a1d0439791edf94e3d2180a90fdf8de3f6a6")},
        {1802032, uint256S("0x5f372ba669c52c4907a41f131bea6dfaf1ce0a0f3b066a4456fc2dc5d281c53f")},
        {1802033, uint256S("0x619749a56b859e9023ba5217ff9ec0dc2b7d25c7c07dfa86ac23bf09503f3421")},
        {1802034, uint256S("0x3eaefd689a93ce56a31c7c89863b911582d135c2c7803989f170247d5194a518")},
        {1802035, uint256S("0xbf6460fa10af0c913573196ccdef7d1a9b686f1c07ea4fe5b883760074477c03")},
        {1802036, uint256S("0x31e44f7ac7c5690378bb0014493b6f6d459a6d54e42b974c6ebde0a939565072")},
        {1802037, uint256S("0x51c3f1d317b664e56849b05d34441acfdd01a55870386dac8898b0918a282644")},
        {1802038, uint256S("0xfa198c7baf473ccc0d693a62e1e70758a49be7c12428ac03ad4c3e381ad7dd81")},
        {1802040, uint256S("0x549b7da0c5c0344e21ca6d7a42c8362da73e727407258b393c13defcbf825c88")},
        {1802041, uint256S("0x870fc19d6ddb910a2f66159b4e108ab5ff41a6804903849598a468fbac30224b")},
        {1802043, uint256S("0xb9c508077639ffb5862c88821613cf9da290acdcfb63e7b127bf0d494e3c69b7")},
        {1802044, uint256S("0x7bc22b1851fdfeca4be211e1747ec3d5e78dd3d625591d93f034da81d600ce98")},
        {1802045, uint256S("0xbb2de322a3a713cb5064feabf64c57e508079548aae136680d1ce05fd2f5d584")},
        {1802046, uint256S("0x159dcaee9d700924a54e1cf74d3ddfa177c07c821004cce88fa2c24025514500")},
        {1802047, uint256S("0x68dc1c003fe08dfebb8ddfcdb683ab6baebdd08d135a5b01b500318d87f90a14")},
        {1802048, uint256S("0x8b5009270e3c78b91dbb48d9eab2825bf85707ee46a7f6562dbace4ad00215e1")},
        {1802049, uint256S("0xf1253fbf57aae74f5bce8d1fc011fa38a528451c2bc5a760d813ec64d63a8bc0")},
        {1802050, uint256S("0x0066849eea6d04c6e1b31053f37d1925795dd09d398f8e18ce06757fb8703a51")},
        {1802051, uint256S("0xc3dda8a55f0b6e9031dd9911b9c1703e7f565c62a796c96a5ac643eebce02ffa")},
        {1802052, uint256S("0xbf803ca6455e49c968db1b92eafa0cc07aee25e385ba9945385d6f9bc6708af4")},
        {1802053, uint256S("0xd0f108462b67b06b3752c2147bf6cf59f9170f706487806ca6bfeb4287787f53")},
        {1802054, uint256S("0x4cb7823f258e928b5f9bfcbe2d702df30d79029a9d7bbad1f39f605714014d9e")},
        {1802056, uint256S("0x2b34245e7a02d99745b90a1c25ac80948b9f663ff629acaca1be761929129eaf")},
        {1802057, uint256S("0xccce334923a8ff45ed509dfdeb45a54a64765ac1ed6cdf31b031e94929cd3f30")},
        {1802058, uint256S("0xd9e4c6c91c79c122d1b1261e0a235cf34ec4496e3ffe6d768dfdd2826a3a8947")},
        {1802060, uint256S("0xbed26fb472c06d271d50b0af12f8418fd0efb76bb24fa7c37cc5747d52f539ec")},
        {1802062, uint256S("0xfe76be365066dae3224e7fe057b8f5be6294dfe70759e8e94c230dba12c3a7f4")},
        {1802063, uint256S("0x29124c363e296d0171f8e8bc41a2b925fe3fa734b187420276e1e28099274038")},
        {1802064, uint256S("0x80293ccd470ea8ea855feebd053ab2022d604acbff7e511fff030ddefc247984")},
        {1802065, uint256S("0xc668faa98f203cbf5d86a1544fc31b3ddf3698813cd89ac6b21a428a8bc7ea34")},
        };
        // arg: multi-algo / retarget / auxpow params (v14 reference tree chainparams.cpp:78-148)
        consensus.nPowTargetSpacingV2 = 45;
        consensus.nBlockDiffAdjustV2 = 1635000;
        consensus.nMultiAlgoFork = 1930000;
        consensus.nGeoAvgWork_Start = 2387838; // arg: = the 2,387,838 multi-event fork height (see nCoinbaseMaturityV2Start note above)
        consensus.nBIP146Height = 2977000;
        // arg: VerusHash/Equihash algo swap NOT scheduled. Set a real height only when ALL of:
        //   (1) the reserved algo values are wired into GetAlgo + GetVersionForAlgo
        //       (pureheader.{h,cpp}) -- they are reserved-but-undecoded today;
        //   (2) a fresh full-chain algo-field census shows the values being assigned are
        //       unset on every block (doc/argentum-version-bits.md);
        //   (3) the chainwork shift (chain.cpp GetGeometricMeanPrevWork3) and the V3/V2
        //       retarget clamps are recalibrated for the post-swap active-algo count;
        //   (4) sustained hashrate exists for each newly admitted algo at the shared
        //       powLimit -- a new algo seeds AT the floor (pow.cpp InitialDifficulty);
        //   (5) the upgrade is complete across the network and the height leaves
        //       adequate notice (> current tip).
        // A full mainnet replay must pass after any change to (1)-(3).
        consensus.nVerusSwapHeight = 0x7FFFFFFF; // arg: algo swap PARKED, NOT scheduled (placeholder)
        // arg: DigitalSilver economics activate here, INDEPENDENTLY of the algo swap. The three fork
        // heights above and below are deliberately separate: the subsidy path reads only
        // nDigitalSilverHeight, so this schedule is live while the algo swap stays parked.
        // v14 nodes stay in consensus for the whole bootstrap regime -- it pays the same flat 3.0 ARG
        // they already pay -- and first diverge at the step-1 boundary, nDsBootstrapBlocks later.
        consensus.nDigitalSilverHeight = 7300000;
        consensus.nConsensusCleanupHeight = 0x7FFFFFFF; // arg: BIP54 consensus cleanup (64-byte ban + per-tx sigop cap) NOT scheduled (placeholder; decoupled from the algo swap)
        consensus.nDsBootstrapBlocks = 350000;   // half a year @ 45s — flat 3.0 ARG; first step-down at 7,650,000
        consensus.nDsStepBlocks = 700000;     // about 1 yr @ 45s per step: 2.0, 1.5, 1.0, then 0.5 ARG
        // arg: the perpetual 0.25 ARG floor starts at block 10,450,000: about 2031-03-08 (+/- 60 days) if
        // blocks keep the 45s target from 2026-11; at the 71s average of 2022-2026, about 2033-09.
        consensus.nStrictAlgoFieldHeight = 7650000; // arg: with the first step-down; the algo swap stays parked
        consensus.nStrictChainIdHeight = 7650000; // arg: strict chain ID, with the first step-down
        consensus.nBlockSequentialAlgoRuleStart1 = 1930000;
        consensus.nBlockSequentialAlgoRuleStart2 = 2032000;
        consensus.nBlockSequentialAlgoMaxCount1 = 3;
        consensus.nBlockSequentialAlgoMaxCount2 = 6;
        consensus.nMaxAdjustUpV2 = 12;
        consensus.nMaxAdjustUpV3 = 20; // arg: >= nVerusSwapHeight DigiShield up-clamp (rental/coin-hop hashrate swings)
        consensus.nMaxAdjustDownV2 = 35; // arg: >= nVerusSwapHeight DigiShield down-clamp; pre-swap keeps nMaxAdjustDown
        consensus.nAuxpowChainId = 0x004A3;
        // arg: fStrictChainId is the INHERITED Namecoin auxpow boolean -- NOT the argentum
        // strict-chain-ID switch, and it MUST stay false on every net. It compares GetChainId()
        // against the BARE seed nAuxpowChainId (0x004A3), but every modern argentum block folds
        // the BIP9 top bit into that field and reads 0x24A3, so setting it true would reject
        // EVERY honest block -- from genesis, with no height gate (own-ID check in
        // CheckAuxPowProofOfWork + parent check in CAuxPow::check). Do NOT flip it true to "enable
        // strict chain ID": that rule is nStrictChainIdHeight (CheckStrictChainId), which compares the
        // folded 0x24A3 and is height-gated -- a distinct mechanism, never this inherited boolean.
        consensus.fStrictChainId = false;

        // arg: difficulty adjustment parameters
        consensus.nTargetSpacing = 45; // arg: 45s V2 spacing (matches nPowTargetSpacingV2)

        consensus.nAveragingInterval = 10; // 10 blocks

        consensus.nMaxAdjustDown = 22; // arg: 22% adjustment down (v14 reference tree mainnet)
        consensus.nMaxAdjustUp = 14; // arg: 14% adjustment up (v14 reference tree mainnet)

        consensus.nLocalDifficultyAdjustment = 12; // arg: 12% (v14 reference tree mainnet)

        // arg: nVersion bit map -- where versionbits/BIP9 deployment bits may live and what
        // each bit already carries. BIP9 signaling bits are 0-28; bits 29-31 are the top
        // bits (fixed to 001). Prevalence from the full-chain census
        // (7,231,274 blocks, genesis -> tip 7,231,273; artifacts + REPORT in the
        // project's census record; re-run a census before assigning any new bit):
        //   bit 0      : 33.7% -- early v1/v3 blocks + CSV signaling window -- avoid reuse
        //   bit 1      :  8.2% -- early v2/v3 blocks -- avoid reuse
        //   bit 2      : set on EVERY block we mine (BLOCK_VERSION_DEFAULT=4 via
        //                ComputeBlockVersion) + historically by LEGBIT -- NEVER reuse
        //   bit 3      : 0.00% before assignment -- SEGWIT deployment bit (armed below)
        //   bit 4      : 0.00% before assignment -- TAPROOT deployment bit (armed below)
        //   bits 5-7   : 0.00% -- FREE for BIP9 deployments (PREFERRED -- see below)
        //   bit 8      : AUXPOW flag (CPureBlockHeader::VERSION_AUXPOW = 1<<8)
        //   bits 9-11  : ALGO selector (BLOCK_VERSION_ALGO = 7<<9) = the 6 algos (values 0-5;
        //                scrypt=0/sha256d=1/lyra2re2=2/groestl=3/argon2d=4/yescrypt=5); values 6-7
        //                are RESERVED for the upgrade algos and are not decoded. NB the nVersion
        //                algo VALUE differs from the ALGO_* enum (nVersion: scrypt=0/sha256d=1;
        //                enum: sha256d=0/scrypt=1); GetAlgo() bridges.
        //                See doc/argentum-version-bits.md.
        //   bits 12-13 : 0.00% across history -- free; bit 12 is BELOW the BIP320 roll range, bit 13 is
        //                inside it
        //   bits 14-15 : 0.00% -- free but version-roll-EXPOSED (inside 0x1fffe000)
        //   bits 16-28 : CHAIN ID field -- reserved; touching it corrupts it. FOUR non-zero
        //                populations occupy it on-chain (the legacy v1 era leaves it 0): the
        //                0x0062 pre-auxpow era, the BARE seed 0x04A3 (1,137,110 blocks), the
        //                standard on-wire 0x24A3, and a fourth appearing from 7,219,232. Bare
        //                seed and folded form OVERLAP across 100,403 heights
        //                [2,876,579..2,976,981], bare still the majority -- the fold is NOT a
        //                clean switch, so any future strict chain-ID check must gate above
        //                2,976,981, NOT the fold start 2,876,579 (which would reject 66,987
        //                real blocks). Not checked below nStrictChainIdHeight; from it every
        //                block must carry the folded value (CheckStrictChainId), so the field
        //                can never host anything else.
        //   bits 29-31 : BIP9 top bits (001)
        // => FREE for future deployments: bits 5-7 (PREFERRED -- below the BIP320 roll mask
        // 0x1fffe000) and 14-15 (roll-exposed). NOT 0/1/2 (legacy/legbit).
        // SegWit signals on bit 3; Taproot, co-armed with it, uses bit 4.
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].bit = 27;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = Consensus::BIP9Deployment::NEVER_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].min_activation_height = 0; // No activation delay

        // arg: SEGWIT (BIP141/143/147) -- BIP9 miner-signaling deployment
        // (height-H activation scratched as unsafe: pool/miner upgrades can't be forced).
        //   - bit 3: the lowest bit never set anywhere on-chain (full-chain
        //     census, 7,231,274 blocks; bits 4-7 equally free). NOT bit 2 (legbit, set on
        //     ~all live blocks), NOT 8 (auxpow flag), NOT 9-11 (algo selector), NOT 16+
        //     (chain ID).
        //   - armed from release (nStartTime 2026-08-18), NO_TIMEOUT: activates if and only
        //     if 95% of a full 26,880-block window signals -- never forced, never expires.
        //   - threshold 25536 = 95% of 26,880 (SegWit-specific; the chain-wide default
        //     nRuleChangeActivationThreshold stays 75% for other deployments).
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].bit = 3;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].nStartTime = 1787011200; // 2026-08-18 00:00:00 UTC
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].min_activation_height = 0;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].threshold = 25536; // arg: 95% of 26880

        // arg: Taproot (BIPs 340-342) -- ARMED as its own BIP9 signal (bit 4, 95%, no timeout),
        // co-armed with SegWit (bit 3): same start, same 95% threshold, so the default block
        // template signals both bits and they activate at the same height. Taproot can never take
        // effect before SegWit because the script interpreter only reaches taproot rules inside
        // witness-program evaluation, which requires SegWit's SCRIPT_VERIFY_WITNESS -- a witness-v1
        // output is anyone-can-spend until SegWit is active. Historical replay is unaffected: like
        // SegWit, Taproot never activated in the pre-v14 history (no signaling), so it stays off
        // for every past block.
        //   - bit 4: census-clean like bit 3.
        //   - threshold 95% (not the 75% versionbits default).
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].bit = 4;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime = 1787011200; // 2026-08-18 00:00:00 UTC (== SegWit)
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].min_activation_height = 0;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].threshold = 25536; // arg: 95% of 26880

        // The best chain should have at least this much work. Left at 0 because
        // Argentum is multi-algo: a header's work is chain-context-dependent (its
        // height plus each algo's recent blocks), which the headers presync anti-DoS
        // pass cannot score for un-linked headers. Per-header PoW is the flood defense.
        consensus.nMinimumChainWork = uint256S("0x00");

        // arg: defaultAssumeValid = block 7,450,000, the same block as the last checkpoint.
        // Script-check skip only -- PoW and every non-script rule still run, so it
        // cannot weaken validity.
        consensus.defaultAssumeValid = uint256S("0x39eb6751a1eabc9c9a125e1653d108a7f622eb45d7506dbd842d139e00985ef0");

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
        // arg: actual mainnet chain ~6.1 GB at tip 7,209,038 (a fully-synced v14 node reports 6.6 GB); was the
        // Bitcoin/DGB-inherited 32 GB over-estimate. 10 GB = real size + headroom.
        m_assumed_blockchain_size = 10;
        m_assumed_chain_state_size = 1;

        // arg: genesis traced to v14 reference tree src/chainparams.cpp:162-166
        genesis = CreateGenesisBlock(1369199888, 12786092, 0x1e0ffff0, 1, 5 * COIN);
        consensus.hashGenesisBlock = genesis.GetHash();
        assert(consensus.hashGenesisBlock == uint256S("0x88c667bc63167685e4e4da058fffdfe8e007e5abffd6855de52ad59df7bb0bb2"));
        assert(genesis.hashMerkleRoot == uint256S("0xc7e4af4190d3eb28d4e61261fb1b47e13d7efd6d7279c75ae6a91c2987d43d53"));

        // DNS Seeds

        vSeeds.emplace_back("dnsseed.argentum.cc"); // @dbkeys

        // arg: base58 prefixes traced to v14 reference tree src/chainparams.cpp:173-178.
        // Argentum had no old/new address migration, so *_OLD == the live value.
        base58Prefixes[PUBKEY_ADDRESS] = std::vector<unsigned char>(1,23);
        base58Prefixes[SCRIPT_ADDRESS_OLD] = std::vector<unsigned char>(1,5);
        base58Prefixes[SCRIPT_ADDRESS] = std::vector<unsigned char>(1,5);
        base58Prefixes[SECRET_KEY] =     std::vector<unsigned char>(1,151);
        base58Prefixes[SECRET_KEY_OLD] = std::vector<unsigned char>(1,151);
        base58Prefixes[EXT_PUBLIC_KEY] = {0x04, 0x88, 0xB2, 0x1E};
        base58Prefixes[EXT_SECRET_KEY] = {0x04, 0x88, 0xAD, 0xE4};

        // arg: SegWit/Taproot dormant in history, activate only by BIP9 miner signaling; HRP
        // "ag" is new (Argentum had no bech32) -- silver's chemical symbol;
        // bech32 HRP is lowercase-canonical (addresses ag1...).
        bech32_hrp = "ag";

        vFixedSeeds = std::vector<uint8_t>(std::begin(chainparams_seed_main), std::end(chainparams_seed_main));

        fDefaultConsistencyChecks = false;
        m_is_mockable_chain = false;

        // arg: Argentum checkpoints traced to v14 reference tree src/chainparams.cpp:187-210,
        // then extended toward the tip from a fully-synced node: 500k cadence to
        // 7,000,000, then 7,200,000 and 7,450,000 (the defaultAssumeValid block). Checkpoints make future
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
                // arg: extended toward the tip at 500k cadence.
                {3500000, uint256S("0x20c0780bb4ec852aa4f966f12d3ac817d69abe087652a1307f19596e582b027e")},
                {4000000, uint256S("0x16540477f62cf29e5ea02edf6d90a9e3931e6f25064da2259afeebfea54d33b2")},
                {4500000, uint256S("0x17260f10b53942b6a31871ed3999a6e1ffa32a89a45a55f1954d0ee171b384ea")},
                {5000000, uint256S("0x55282d1805fc054b57b1072e0e5a332b55177a0de573e36b6e17f67913f4a853")},
                {5500000, uint256S("0x3afc0c4da7acde9fa3676f113cbb6cad83cda11db34785068c26172f1216cf1c")},
                {6000000, uint256S("0x067380d61048cf1f951a9772509c8def31598be46070f990fae3fd44ff1b0274")},
                {6500000, uint256S("0x4ed97ff85b8d3240c5f72473e066338aa469b8decb753aed63ad14319e877e0b")},
                {7000000, uint256S("0x03f3d9df99bfecae16ca89d6741c106c6116636bb7fc21966ade1651eaf4738e")},
                {7200000, uint256S("0xbf2da02731f24cf7010e74fcfa003d3fa81acfdfecba9bb1d3a08db416061bd9")},
                {7450000, uint256S("0x39eb6751a1eabc9c9a125e1653d108a7f622eb45d7506dbd842d139e00985ef0")},
            }
        };

        // arg: no snapshot values are shipped, so loadtxoutset refuses every snapshot file on
        // this network: loading a UTXO snapshot is not offered in this release. The values for
        // a chosen block are made with dumptxoutset on a synced node.
        m_assumeutxo_data = {};

        // arg: chainTxData = tx-rate estimate for the IBD progress % only (NON-consensus).
        chainTxData = ChainTxData{
            .nTime    = 1795940309,  // block 7,450,000 (39eb6751...985ef0)
            .nTxCount = 8149700,
            .dTxRate  = 0.0248,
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
        consensus.CSVHeight = 0;               // arg: buried from genesis, like BIP34/65/66 above
        // arg: no SegwitHeight -- BIP9 miner-signaling deployment, like mainnet (see below).
        consensus.MinBIP9WarningHeight = 0;
        consensus.powLimit = ArithToUint256(~arith_uint256(0) >> 16); // arg: testnet (v14 reference tree)
        consensus.nPowTargetTimespan = 14 * 24 * 60 * 60; // two weeks
        consensus.nPowTargetSpacing = 45; // arg: = nPowTargetSpacingV2
        consensus.fPowAllowMinDifficultyBlocks = true;
        consensus.fEasyPow = false;
        // arg: NO mine-on-demand on testnet. This flag is read only by MineBlocksOnDemand()
        // here -- no retarget consults it -- and that bypasses the sequential-algo consensus
        // rule (ContextualCheckBlockHeader) and relaxes the createauxblock peer and sync
        // guards. The DigiByte base sets testnet true, so a testnet started on those values
        // would not have enforced a rule the chain has enforced since block 1,930,000 -- none has
        // been started, and this client is unreleased. The v14 client and Bitcoin Core
        // both leave testnet false. Revisit if a retarget is ever written to honour the flag.
        consensus.fPowNoRetargeting = false;
        consensus.nRuleChangeActivationThreshold = 1440; // arg: 75% of 1920
        consensus.nMinerConfirmationWindow = 1920; // arg: 1 day of blocks on testnet (86,400 / 45)
        
        // arg: consensus parameters (testnet)
        consensus.nTargetSpacing = 45; // arg: 45s V2 spacing (matches nPowTargetSpacingV2)
        consensus.nAveragingInterval = 10; // 10 blocks
        consensus.nMaxAdjustDown = 22; // arg: 22% adjustment down (v14 reference tree)
        consensus.nMaxAdjustUp = 14; // arg: 14% adjustment up (v14 reference tree)
        consensus.nLocalDifficultyAdjustment = 12; // arg: 12% (v14 reference tree)
        consensus.fCapEasierStepsAtPowLimit = true; // arg: a long gap on a min-difficulty testnet cannot overflow the target

        // arg: hard fork block heights (testnet)
        consensus.nStartAuxPow = 1; // arg: v14 reference tree testnet (chainparams.cpp:238)
        consensus.nCoinbaseMaturityV2Start = 0; // arg: v14 reference tree testnet
        consensus.nPowWindowStart = 1; // arg: fresh net (always-on PoW) -> empty PoW window
        consensus.nPowWindowEnd   = 0;
        // arg: multi-algo / retarget / auxpow params (v14 reference tree testnet chainparams.cpp:233-302)
        consensus.nPowTargetSpacingV2 = 45;
        consensus.nBlockDiffAdjustV2 = 30;
        consensus.nMultiAlgoFork = 0;
        consensus.nGeoAvgWork_Start = 0;
        consensus.nBIP146Height = 0; // arg: today's rules from block 1 (DigiShield, six algorithms, BIP146), as on regtest
        consensus.nVerusSwapHeight = 0x7FFFFFFF; // arg: VerusHash swap NOT scheduled
        consensus.nDigitalSilverHeight = 1000;   // arg: DigitalSilver economics (fresh testnet; independent of the parked nVerusSwapHeight)
        consensus.nConsensusCleanupHeight = 1000; // arg: BIP54 consensus cleanup (fresh testnet -- exercises the 64-byte ban + per-tx sigop cap)
        // arg: one testnet day per regime (86,400 / 45 = 1,920), the unit nMinerConfirmationWindow uses
        // here, where a mainnet step takes about a year. Testnet exists to exercise the whole curve before
        // mainnet reaches it; at mainnet's lengths the first step boundary sits half a year of wall-clock
        // out and the floor about four and a half years, so no step-down and no floor block could ever be
        // mined on testnet. Bootstrap plus the four steps now complete at block 10,600 -- under six days.
        consensus.nDsBootstrapBlocks = 1920;
        consensus.nDsStepBlocks = 1920;
        consensus.nStrictAlgoFieldHeight = 0; // arg: from the start, like nStrictChainIdHeight below
        consensus.nStrictChainIdHeight = 0; // arg: strict chain ID from the start (fresh net; the genesis block never reaches the check)
        consensus.nBlockSequentialAlgoRuleStart1 = 0;
        consensus.nBlockSequentialAlgoRuleStart2 = 1;
        consensus.nBlockSequentialAlgoMaxCount1 = 3;
        consensus.nBlockSequentialAlgoMaxCount2 = 6;
        consensus.nMaxAdjustUpV2 = 12;
        consensus.nMaxAdjustUpV3 = 20; // arg: >= nVerusSwapHeight DigiShield up-clamp (rental/coin-hop hashrate swings)
        consensus.nMaxAdjustDownV2 = 35; // arg: >= nVerusSwapHeight DigiShield down-clamp; pre-swap keeps nMaxAdjustDown
        consensus.nAuxpowChainId = 0x004A3;
        // arg: keep false forever -- true rejects every honest block (compares the bare seed
        // 0x004A3 while modern blocks fold to 0x24A3). The strict rule is nStrictChainIdHeight.
        consensus.fStrictChainId = false;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].bit = 27;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = Consensus::BIP9Deployment::NEVER_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].min_activation_height = 0; // No activation delay

        // arg: SEGWIT -- BIP9 miner signaling, armed like mainnet (bit 3, no timeout);
        // threshold 1824 = 95% of the 1,920-block testnet window (chain-wide default stays 75%).
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].bit = 3;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].nStartTime = 1787011200; // 2026-08-18 00:00:00 UTC
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].min_activation_height = 0;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].threshold = 1824; // arg: 95% of 1920

        // Deployment of Taproot (BIPs 340-342)
        // arg: ARMED as its own BIP9 signal (bit 4, 95%, no timeout), co-armed with SegWit so
        // both activate together; Taproot can't take effect before SegWit (the interpreter gates
        // taproot rules behind SegWit's witness evaluation).
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].bit = 4; // arg: bit 4 like mainnet (SegWit signals on 3); NOT 2 = LEGBIT/BLOCK_VERSION_DEFAULT (set on every block)
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime = 1787011200; // 2026-08-18 00:00:00 UTC (== SegWit)
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].min_activation_height = 0;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].threshold = 1824; // arg: 95% of 1920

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

        // arg: testnet genesis: the v14 reference tree's time, target, version and reward
        // (src/chainparams.cpp:312) with a new nonce, mined so its scrypt hash meets the target;
        // its hash is therefore not v14's. Merkle root = mainnet's (same coinbase).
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

        // arg: no testnet chain yet, so no sync-progress data, as Core's regtest.
        chainTxData = ChainTxData{
            0,
            0,
            0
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
        // arg: no SegwitHeight -- SegWit is a versionbits deployment (ALWAYS_ACTIVE on
        // signet: fresh signer-run net, active from genesis; see below).
        consensus.nPowTargetTimespan = 14 * 24 * 60 * 60; // two weeks
        consensus.nPowTargetSpacing = 45; // arg: Argentum V2 spacing (signet unused; inert default)
        consensus.fPowAllowMinDifficultyBlocks = true; // allow min-difficulty blocks (mirrors testnet)
        consensus.fEasyPow = false;
        consensus.fPowNoRetargeting = false;

        // arg: difficulty params for signet (spacing and interval match testnet; the adjustment limits do not; signet is unused by Argentum)
        consensus.nTargetSpacing = 45; // arg: 45s V2 spacing (matches nPowTargetSpacingV2)
        consensus.nAveragingInterval = 10; // 10 blocks
        consensus.nMaxAdjustDown = 40; // 40% adjustment down
        consensus.nMaxAdjustUp = 20; // 20% adjustment up
        consensus.nLocalDifficultyAdjustment = 4; // difficulty adjustment per algo
        
        // arg: fork heights for signet (mirror testnet; signet is unused by Argentum)
        consensus.nStartAuxPow = 1; // arg: signet unused by Argentum; safe defaults
        consensus.nCoinbaseMaturityV2Start = 0;
        consensus.nPowWindowStart = 1; // arg: fresh net (always-on PoW) -> empty PoW window
        consensus.nPowWindowEnd   = 0;
        // arg: multi-algo / retarget / auxpow params (signet sandbox; safe defaults)
        consensus.nPowTargetSpacingV2 = 45;
        consensus.nBlockDiffAdjustV2 = 0;
        consensus.nMultiAlgoFork = 0;
        consensus.nGeoAvgWork_Start = 0;
        consensus.nBIP146Height = 0;
        consensus.nVerusSwapHeight = 0x7FFFFFFF; // arg: VerusHash swap parked (signet de-branded)
        consensus.nDigitalSilverHeight = 0x7FFFFFFF; // arg: DigitalSilver economics parked (signet de-branded)
        consensus.nConsensusCleanupHeight = 0x7FFFFFFF; // arg: BIP54 consensus cleanup parked (signet de-branded)
        consensus.nDsBootstrapBlocks = 350000;
        consensus.nDsStepBlocks = 700000;
        consensus.nStrictAlgoFieldHeight = 0x7FFFFFFF; // arg: parked with DigitalSilver (signet de-branded)
        consensus.nStrictChainIdHeight = 0; // arg: strict chain ID from the start (fresh net; the genesis block never reaches the check)
        consensus.nBlockSequentialAlgoRuleStart1 = 0;
        consensus.nBlockSequentialAlgoRuleStart2 = 1;
        consensus.nBlockSequentialAlgoMaxCount1 = 3;
        consensus.nBlockSequentialAlgoMaxCount2 = 6;
        consensus.nMaxAdjustUpV2 = 12;
        consensus.nMaxAdjustUpV3 = 20; // arg: >= nVerusSwapHeight DigiShield up-clamp (rental/coin-hop hashrate swings)
        consensus.nMaxAdjustDownV2 = 35; // arg: >= nVerusSwapHeight DigiShield down-clamp; pre-swap keeps nMaxAdjustDown
        consensus.nAuxpowChainId = 0x004A3;
        // arg: keep false forever -- true rejects every honest block (compares the bare seed
        // 0x004A3 while modern blocks fold to 0x24A3). The strict rule is nStrictChainIdHeight.
        consensus.fStrictChainId = false;
        
        consensus.nRuleChangeActivationThreshold = 1815; // 90% of 2016
        consensus.nMinerConfirmationWindow = 2016; // nPowTargetTimespan / nPowTargetSpacing
        consensus.MinBIP9WarningHeight = 0;
        consensus.powLimit = uint256S("00000377ae000000000000000000000000000000000000000000000000000000");
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].bit = 27;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = Consensus::BIP9Deployment::NEVER_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].min_activation_height = 0; // No activation delay

        // arg: SEGWIT -- ALWAYS_ACTIVE on signet (fresh signer-run net, no legacy miners).
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].bit = 3;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].nStartTime = Consensus::BIP9Deployment::ALWAYS_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].min_activation_height = 0; // No activation delay

        // Activation of Taproot (BIPs 340-342)
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].bit = 4; // arg: bit 4 like mainnet (SegWit signals on 3); NOT 2 = LEGBIT/BLOCK_VERSION_DEFAULT (set on every block)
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

        // arg: no snapshot values here either, for the reason given in CMainParams. The entry
        // this network carried came from the base tree and described that chain, not this one.
        m_assumeutxo_data = {};

        // arg: signet shares testnet's extended-key prefixes and bech32 hrp; its address and WIF prefixes differ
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
        // arg: no SegwitHeight -- SegWit is a versionbits deployment (ALWAYS_ACTIVE on
        // regtest by default; stage activation in tests with -vbparams=segwit:...).
        consensus.MinBIP9WarningHeight = 0;
        consensus.powLimit = uint256S("7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff");
        // arg: no per-algo initialTarget map -- single shared powLimit (easy on regtest).
        consensus.nPowTargetTimespan = 14 * 24 * 60 * 60; // two weeks
        consensus.nPowTargetSpacing = 45; // arg: = nPowTargetSpacingV2 (regtest matches the real chain)
        consensus.fPowAllowMinDifficultyBlocks = true;
        consensus.fEasyPow = true; // arg: allow easy pow for regtest
        consensus.fPowNoRetargeting = true; // arg: drives MineBlocksOnDemand(), not the retarget -- fEasyPow returns powLimit before any retarget
        
        // arg: consensus parameters
        consensus.nTargetSpacing = 45; // arg: 45s V2 spacing (matches nPowTargetSpacingV2)
        consensus.nAveragingInterval = 10; // 10 blocks
        consensus.nMaxAdjustDown = 4; // arg: 4% (v14 reference tree regtest; unread -- fEasyPow returns powLimit before any retarget)
        consensus.nMaxAdjustUp = 2; // arg: 2% (v14 reference tree regtest; unread -- fEasyPow returns powLimit before any retarget)
        consensus.nLocalDifficultyAdjustment = 4; // difficulty adjustment per algo
        
        // arg: hard fork block heights (regtest)
        consensus.nStartAuxPow = 1; // arg: regtest (test reward impact handled separately)
        consensus.nCoinbaseMaturityV2Start = 0;
        consensus.nPowWindowStart = 1; // arg: fresh net (always-on PoW) -> empty PoW window
        consensus.nPowWindowEnd   = 0;
        // arg: multi-algo / retarget / auxpow params (v14 reference tree regtest chainparams.cpp:362-381)
        consensus.nPowTargetSpacingV2 = 45;
        consensus.nBlockDiffAdjustV2 = 150;
        consensus.nMultiAlgoFork = 0;
        consensus.nGeoAvgWork_Start = 0;
        consensus.nBIP146Height = 0;
        consensus.nVerusSwapHeight = 0x7FFFFFFF; // arg: VerusHash swap NOT scheduled
        consensus.nDigitalSilverHeight = 0x7FFFFFFF; // arg: DigitalSilver economics parked by default (existing tests below it); -digitalsilverheight override activates it
        consensus.nConsensusCleanupHeight = 0x7FFFFFFF; // arg: BIP54 consensus cleanup parked by default (existing tests unaffected); -consensuscleanupheight override activates it
        consensus.nDsBootstrapBlocks = 4;        // tiny: the boundary test walks boot->4 steps->floor in a few blocks
        consensus.nDsStepBlocks = 2;
        consensus.nStrictAlgoFieldHeight = 0x7FFFFFFF; // arg: parked by default; -strictalgofieldheight override activates it
        consensus.nStrictChainIdHeight = 0x7FFFFFFF; // arg: parked by default; -strictchainidheight override activates it
        consensus.nBlockSequentialAlgoRuleStart1 = 200;
        consensus.nBlockSequentialAlgoRuleStart2 = 250;
        consensus.nBlockSequentialAlgoMaxCount1 = 3;
        consensus.nBlockSequentialAlgoMaxCount2 = 6;
        consensus.nMaxAdjustUpV2 = 12;
        consensus.nMaxAdjustUpV3 = 20; // arg: >= nVerusSwapHeight DigiShield up-clamp (rental/coin-hop hashrate swings)
        consensus.nMaxAdjustDownV2 = 35; // arg: >= nVerusSwapHeight DigiShield down-clamp; pre-swap keeps nMaxAdjustDown
        consensus.nAuxpowChainId = 0x005A;
        // arg: keep false forever -- true rejects every honest block (compares the bare seed
        // 0x005A while modern blocks fold to 0x205A on regtest). The strict rule is nStrictChainIdHeight.
        consensus.fStrictChainId = false;
        consensus.nRuleChangeActivationThreshold = 108; // 75% for testchains
        consensus.nMinerConfirmationWindow = 144; // Faster than normal for regtest (144 instead of 2016)

        // arg: testdummy is ARMED on regtest (nStartTime 0 -> signals from genesis), so its bit MUST
        // NOT sit inside the chain-ID field (nVersion bits 16-28): a signalling testdummy on bit 27
        // would make regtest's own blocks read a perturbed GetChainId() (0x285A vs the expected
        // 0x205A) -- confusing and fragile. Bit 6 is a free sub-16 signalling bit (census-clean,
        // below the BIP320 roll mask, off the chain-ID field). (Mainnet/testnet/signet keep bit 27
        // -- NEVER_ACTIVE there, so nothing signals it and there is no collision.)
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].bit = 6;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nStartTime = 0;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TESTDUMMY].min_activation_height = 0; // No activation delay

        // arg: SEGWIT -- ALWAYS_ACTIVE on regtest by default so the witness test surface
        // (wallet/p2p_segwit/feature_segwit) runs; staged-activation tests override with
        // -vbparams=segwit:<start>:<end>. The 95% per-deployment threshold (137/144, same
        // ratio as mainnet/testnet) is inert under ALWAYS_ACTIVE and engages exactly when a
        // test walks the deployment via -vbparams -- 136 signalling blocks must NOT lock in
        // (even though the chain-wide 108 would pass), 137 must.
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].bit = 3;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].nStartTime = Consensus::BIP9Deployment::ALWAYS_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].min_activation_height = 0; // No activation delay
        consensus.vDeployments[Consensus::DEPLOYMENT_SEGWIT].threshold = 137; // arg: 95% of 144

        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].bit = 4; // arg: bit 4 like mainnet (SegWit signals on 3); NOT 2 = LEGBIT/BLOCK_VERSION_DEFAULT (set on every block)
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nStartTime = Consensus::BIP9Deployment::ALWAYS_ACTIVE;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].nTimeout = Consensus::BIP9Deployment::NO_TIMEOUT;
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].min_activation_height = 0; // No activation delay
        consensus.vDeployments[Consensus::DEPLOYMENT_TAPROOT].threshold = 137; // arg: 95% of 144, pre-set like mainnet/testnet

        consensus.nMinimumChainWork = uint256{};
        consensus.defaultAssumeValid = uint256{};

        // arg: regtest magic + port traced to v14 reference tree src/chainparams.cpp:427-431
        pchMessageStart[0] = 0xfa;
        pchMessageStart[1] = 0xbf;
        pchMessageStart[2] = 0xb5;
        pchMessageStart[3] = 0xdb;
        nDefaultPort = 18445;
        nPruneAfterHeight = opts.fastprune ? 100 : 1000;
        m_enforce_sequential_algo = opts.enforce_sequential_algo;
        m_assumed_blockchain_size = 0;
        m_assumed_chain_state_size = 0;

        // arg: regtest-only override of the VerusHash algo-swap height -- lets a 2-node test run a
        // "rogue" peer with a divergent swap height (e.g. -verusswapheight=5) against an honest node
        // and exercise the P2P REJECTION of a premature/wrong-for-height block.
        if (opts.verus_swap_height) consensus.nVerusSwapHeight = *opts.verus_swap_height;
        if (opts.consensus_cleanup_height) consensus.nConsensusCleanupHeight = *opts.consensus_cleanup_height;
        // arg: regtest-only override of the BIP146 (LOW_S/NULLFAIL) boundary.
        if (opts.bip146_height) consensus.nBIP146Height = *opts.bip146_height;
        // arg: regtest-only override of the DigitalSilver economics height (subsidy boundary + P2P accept/reject tests).
        if (opts.digital_silver_height) consensus.nDigitalSilverHeight = *opts.digital_silver_height;
        if (opts.strict_algo_field_height) consensus.nStrictAlgoFieldHeight = *opts.strict_algo_field_height;
        if (opts.strict_chain_id_height) consensus.nStrictChainIdHeight = *opts.strict_chain_id_height;
        // arg: regtest-only override of nStartAuxPow. It moves the subsidy boundary too (GetBlockSubsidy).
        if (opts.start_aux_pow) consensus.nStartAuxPow = *opts.start_aux_pow;
        // arg: regtest-only override of the PoW window (for in-window P2P accept/reject tests).
        if (opts.pow_window_start) consensus.nPowWindowStart = *opts.pow_window_start;
        if (opts.pow_window_end)   consensus.nPowWindowEnd   = *opts.pow_window_end;
        // arg: regtest-only extra checkpoint. Applied after checkpointData is assigned below --
        // see the assignment site.

        for (const auto& [dep, height] : opts.activation_heights) {
            switch (dep) {
            // arg: no SEGWIT case -- SegWit is versionbits (stage with -vbparams=segwit:...),
            // so -testactivationheight=segwit@N is no longer a valid knob.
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

        // arg: regtest-only extra checkpoint (-checkpoint=height:hash). Genesis alone cannot make
        // the "fork prior to last checkpoint" rule fire, since no height precedes 0; a test needs a
        // checkpoint above it to reach that branch at all. Off unless the arg is given, so the
        // shipped regtest chain is unchanged.
        if (opts.extra_checkpoint) {
            checkpointData.mapCheckpoints[opts.extra_checkpoint->first] = opts.extra_checkpoint->second;
        }

        // arg: values for the DETERMINISTIC unit-test regtest chain -- TestChain100Setup
        // + 10 blocks (height 110; fixed coinbase key + mocktime => byte-reproducible).
        // Consumed by CreateAndActivateUTXOSnapshot in validation_chainstate_tests +
        // validation_chainstatemanager_tests (snapshot activation), and asserted by
        // validation_tests/test_assumeutxo. nChainTx 111 = genesis + 110 coinbase-only blocks.
        m_assumeutxo_data = {
            {
                .height = 110,
                .hash_serialized = AssumeutxoHash{uint256S("0x7cafffa54305c78b22328db23f937cda24b19347a20d8fd3aafde91c7edd66c7")},
                .nChainTx = 111,
                .blockhash = uint256S("0x80d2286a194895cd80b8165693518861d9fc8bb911d5aafec5a00614490670eb")
            },
            {
                // arg: values for the deterministic FUNCTIONAL-test chain at height 299
                // (the framework's 199-block cache + 100 mocktime-mined blocks), consumed
                // by test/functional/feature_assumeutxo.py via loadtxoutset. nChainTx 300
                // = genesis + 299 coinbase-only blocks.
                .height = 299,
                .hash_serialized = AssumeutxoHash{uint256S("0x518d81afa9b5b75c5301dfb71e008addb08c3dec67e68d99e24d206d4ce2cb25")},
                .nChainTx = 300,
                .blockhash = uint256S("0x990ec6435aac14688278f2cb85868a439c5b1859c749ae712e9e2d5d1e464315")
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
