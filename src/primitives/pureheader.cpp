// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <primitives/pureheader.h>

#include <crypto/common.h>
#include <crypto/hashgroestl.h>
#include <crypto/hashargon2d.h>
#include <crypto/lyra2/lyra2RE.h>
#include <crypto/scrypt.h>
#include <crypto/yescrypt.h>
#include <crypto/verus_hash.h>
#include <crypto/verus_clhash.h>
#include <consensus/params.h>
#include <hash.h>
#include <streams.h>
#include <version.h>
#include <algorithm>
#include <mutex>

uint256 CPureBlockHeader::GetHash() const
{
    return (CHashWriter{PROTOCOL_VERSION} << *this).GetHash();
}

// arg: historical algo decode -- ported verbatim from v14 reference tree
// primitives/pureheader.cpp. The dead `case 1:` (the algo mask can never yield
// 1) and the SCRYPT default are preserved EXACTLY: any unrecognized version
// pattern decodes as SCRYPT, which is consensus-critical for historical blocks.
// From nStrictAlgoFieldHeight ContextualCheckBlockHeader refuses an unassigned value.
int GetAlgo(int nVersion)
{
    switch (nVersion & BLOCK_VERSION_ALGO)
    {
        case 1:
            return ALGO_SCRYPT;
        case BLOCK_VERSION_SHA256D:
            return ALGO_SHA256D;
        case BLOCK_VERSION_LYRA2RE2:
            return ALGO_LYRA2RE2;
        case BLOCK_VERSION_GROESTL:
            return ALGO_GROESTL;
        case BLOCK_VERSION_ARGON2D:
            return ALGO_ARGON2D;
        case BLOCK_VERSION_YESCRYPT:
            return ALGO_YESCRYPT;
    }
    return ALGO_SCRYPT;
}

uint256 CPureBlockHeader::GetPoWHash(int algo, const Consensus::Params& params) const
{
    // arg: dispatch ported from v14 reference tree pureheader.cpp GetPoWHash. v14 reference tree fed
    // BEGIN(nVersion)/END(nNonce); v26's DataStream emits the identical 80-byte
    // header (verified equivalent), so we feed ss.data()/ss.begin()..ss.end().
    // `*this` is a CPureBlockHeader, so the stream holds ONLY the 80-byte header
    // (no auxpow) -- the PoW pre-image. `params` is unused (Argentum has no
    // Odo-style time-keyed algo). `algo` is passed in by the caller (the block's
    // own algo, or the AUX block's algo when hashing an auxpow parent).
    switch (algo)
    {
        case ALGO_SHA256D:
            return GetHash();
        case ALGO_SCRYPT:
        {
            uint256 thash;
            DataStream ss{};
            ss << *this;
            scrypt_1024_1_1_256(reinterpret_cast<const char*>(ss.data()), reinterpret_cast<char*>(thash.data()));
            return thash;
        }
        case ALGO_LYRA2RE2:
        {
            uint256 thash;
            DataStream ss{};
            ss << *this;
            lyra2re2_hash(reinterpret_cast<const char*>(ss.data()), reinterpret_cast<char*>(thash.data()));
            return thash;
        }
        case ALGO_GROESTL:
        {
            DataStream ss{};
            ss << *this;
            return HashGroestl(ss.begin(), ss.end());
        }
        case ALGO_ARGON2D:
        {
            DataStream ss{};
            ss << *this;
            return HashArgon2d(ss.begin(), ss.end());
        }
        case ALGO_YESCRYPT:
        {
            uint256 thash;
            DataStream ss{};
            ss << *this;
            yescrypt_hash(reinterpret_cast<const char*>(ss.data()), reinterpret_cast<char*>(thash.data()));
            return thash;
        }
        case ALGO_VERUSHASH:
        {
            // arg: VerusHash 2.2 (haraka + CLHASH) over the 80-byte header, stateless
            // (no nSolution). One-time CVerusHashV2::init() points the static haraka
            // fn pointers at THIS CPU's path (AES-NI or portable -- proven bit-identical
            // in verushash_tests); std::call_once is robust across daemon / tests /
            // tools / concurrent validation threads. SOLUTION_VERUSHHASH_V2_2 (=4)
            // selects the 2.2 clhash. The header is exactly 80 bytes.
            static std::once_flag verus_init_flag;
            std::call_once(verus_init_flag, []{ CVerusHashV2::init(); });
            uint256 thash;
            DataStream ss{};
            ss << *this;
            CVerusHashV2 vh(SOLUTION_VERUSHHASH_V2_2);
            vh.Reset();
            vh.Write(reinterpret_cast<const unsigned char*>(ss.data()), 80);
            vh.Finalize2b(reinterpret_cast<unsigned char*>(thash.data()));
            return thash;
        }
        case ALGO_EQUIHASH:
            // arg: Equihash-BTG (144,5). The DIFFICULTY leaf = dbl-SHA256 over the full header
            // INCLUDING the algo-gated nHeight + nReserved[7] + nNonce256 + nSolution (binds the
            // solution to the block id and the PoW target). GetHash() auto-covers them because the
            // equihash branch of CPureBlockHeader::SERIALIZE_METHODS writes nHeight + nReserved +
            // nNonce256 + nSolution. The Wagner solution-VALIDITY check is separate
            // (CheckEquihashSolution, validation.cpp).
            return GetHash();
    }
    return GetHash();
}

uint256 CPureBlockHeader::GetBaseHash() const
{
    // arg: dbl-SHA256 over the base 80-byte header (SerializeBase == the else-branch of
    // SERIALIZE_METHODS), so byte-identical to the pre-equihash GetHash() for any base header.
    CHashWriter ss{PROTOCOL_VERSION};
    SerializeBase(ss);
    return ss.GetHash();
}

uint256 CPureBlockHeader::GetBasePoWHash(int algo, const Consensus::Params& params) const
{
    // arg: the auxpow PARENT is ALWAYS a base 80-byte foreign header; hash the base bytes with the
    // AUX block's algo. Only scrypt/sha256d are merge-mined (CheckAuxPowProofOfWork), so only those
    // two are reachable; the base id is a safe fallback. NEVER applies the equihash layout, whatever
    // the parent's version bits say. Reproduces the pre-equihash parent PoW exactly (replay-safe).
    switch (algo)
    {
        case ALGO_SHA256D:
            return GetBaseHash();
        case ALGO_SCRYPT:
        {
            uint256 thash;
            DataStream ss{};
            SerializeBase(ss);
            scrypt_1024_1_1_256(reinterpret_cast<const char*>(ss.data()), reinterpret_cast<char*>(thash.data()));
            return thash;
        }
        default:
            return GetBaseHash();
    }
}

// arg: lowercase algo display names, matching DGB's GetAlgoName convention
// (upstream-fidelity: keep DGB's RPC format, don't chase v14's CamelCase).
// RPC-display only (pow_algo + difficulties{}/networkhashesps{} keys); never
// serialized/consensus, and GetAlgoByName parses case-insensitively.
std::string GetAlgoName(int Algo)
{
    switch (Algo)
    {
        case ALGO_SHA256D:
            return std::string("sha256d");
        case ALGO_SCRYPT:
            return std::string("scrypt");
        case ALGO_LYRA2RE2:
            return std::string("lyra2re2");
        case ALGO_GROESTL:
            return std::string("groestl");
        case ALGO_ARGON2D:
            return std::string("argon2d");
        case ALGO_YESCRYPT:
            return std::string("yescrypt");
        case ALGO_VERUSHASH:
            return std::string("verushash");
        case ALGO_EQUIHASH:
            return std::string("equihash");
    }
    return std::string("unknown");
}

// arg: name->algo parse for -algo and the mining/auxpow RPCs. v26
// helper (no equivalent in v14 reference tree); rewritten to Argentum's 8 algo IDs (0-7).
int GetAlgoByName(std::string strAlgo, int fallback)
{
    std::transform(strAlgo.begin(), strAlgo.end(), strAlgo.begin(), ::tolower);
    if (strAlgo == "sha" || strAlgo == "sha256" || strAlgo == "sha256d")
        return ALGO_SHA256D;
    else if (strAlgo == "scrypt")
        return ALGO_SCRYPT;
    // arg: "lyra2" and "argon" are the 4.14.x client's short names for these two algos; a 4.14.x
    // -algo setting keeps selecting the same algo.
    else if (strAlgo == "lyra2re2" || strAlgo == "lyra2rev2" || strAlgo == "lyra" || strAlgo == "lyra2")
        return ALGO_LYRA2RE2;
    else if (strAlgo == "groestl" || strAlgo == "groestlsha2" || strAlgo == "myr-groestl" || strAlgo == "myriad-groestl")
        return ALGO_GROESTL;
    else if (strAlgo == "argon2d" || strAlgo == "argon2" || strAlgo == "argon")
        return ALGO_ARGON2D;
    else if (strAlgo == "yescrypt")
        return ALGO_YESCRYPT;
    else if (strAlgo == "verushash" || strAlgo == "verus" || strAlgo == "verushash2.2" || strAlgo == "verushash2b")
        return ALGO_VERUSHASH;
    else if (strAlgo == "equihash" || strAlgo == "equihash144" || strAlgo == "equihash1445" || strAlgo == "equihash144_5" || strAlgo == "144_5" || strAlgo == "2g" || strAlgo == "btg" || strAlgo == "equihashbtg")
        return ALGO_EQUIHASH;
    else
        return fallback;
}
