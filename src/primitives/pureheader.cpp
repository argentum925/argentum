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
#include <hash.h>
#include <streams.h>
#include <version.h>
#include <algorithm>

uint256 CPureBlockHeader::GetHash() const
{
    return (CHashWriter{PROTOCOL_VERSION} << *this).GetHash();
}

// arg: historical algo decode -- ported verbatim from v14 reference tree
// primitives/pureheader.cpp. The dead `case 1:` (the 7<<9 mask can never yield
// 1) and the SCRYPT default are preserved EXACTLY: any unrecognized version
// pattern decodes as SCRYPT, which is consensus-critical for historical blocks.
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
    }
    return GetHash();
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
    }
    return std::string("unknown");
}

// arg: name->algo parse for mining RPC (-miningalgo / getblocktemplate). v26
// helper (no equivalent in v14 reference tree); rewritten to Argentum's 6 algos.
int GetAlgoByName(std::string strAlgo, int fallback)
{
    std::transform(strAlgo.begin(), strAlgo.end(), strAlgo.begin(), ::tolower);
    if (strAlgo == "sha" || strAlgo == "sha256" || strAlgo == "sha256d")
        return ALGO_SHA256D;
    else if (strAlgo == "scrypt")
        return ALGO_SCRYPT;
    else if (strAlgo == "lyra2re2" || strAlgo == "lyra2rev2" || strAlgo == "lyra")
        return ALGO_LYRA2RE2;
    else if (strAlgo == "groestl" || strAlgo == "groestlsha2" || strAlgo == "myr-groestl" || strAlgo == "myriad-groestl")
        return ALGO_GROESTL;
    else if (strAlgo == "argon2d" || strAlgo == "argon2")
        return ALGO_ARGON2D;
    else if (strAlgo == "yescrypt")
        return ALGO_YESCRYPT;
    else
        return fallback;
}
