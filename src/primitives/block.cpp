// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <primitives/block.h>
#include <crypto/common.h>
#include <crypto/hashgroestl.h>
#include <crypto/hashargon2d.h>
#include <crypto/lyra2/lyra2RE.h>
#include <crypto/scrypt.h>
#include <crypto/yescrypt.h>
#include <consensus/consensus.h>
#include <chainparams.h>
#include <hash.h>
#include <streams.h>
#include <tinyformat.h>
#include <arith_uint256.h>
#include <algorithm>

uint256 CBlockHeader::GetHash() const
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

int CBlockHeader::GetAlgo() const
{
    return ::GetAlgo(nVersion);
}

uint256 CBlockHeader::GetPoWAlgoHash(const Consensus::Params& params) const
{
    // arg: dispatch ported from v14 reference tree pureheader.cpp GetPoWHash. v14 reference tree fed
    // BEGIN(nVersion)/END(nNonce); v26's DataStream emits the identical 80-byte
    // header (verified equivalent), so we feed ss.data()/ss.begin()..ss.end().
    // `params` is unused (Argentum has no Odo-style time-keyed algo).
    switch (GetAlgo())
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

std::string CBlock::ToString(const Consensus::Params& params) const
{
    std::stringstream s;
    s << strprintf("CBlock(hash=%s, ver=0x%08x, pow_algo=%d, pow_hash=%s, hashPrevBlock=%s, hashMerkleRoot=%s, nTime=%u, nBits=%08x, nNonce=%u, vtx=%u)\n",
        GetHash().ToString(),
        nVersion,
        GetAlgo(),
        GetPoWAlgoHash(params).ToString(),
        hashPrevBlock.ToString(),
        hashMerkleRoot.ToString(),
        nTime, nBits, nNonce,
        vtx.size());
    for (const auto& tx : vtx) {
        s << "  " << tx->ToString() << "\n";
    }
    return s.str();
}

// arg: display names ported from v14 reference tree chain.cpp GetAlgoName (CamelCase).
std::string GetAlgoName(int Algo)
{
    switch (Algo)
    {
        case ALGO_SHA256D:
            return std::string("Sha256d");
        case ALGO_SCRYPT:
            return std::string("Scrypt");
        case ALGO_LYRA2RE2:
            return std::string("Lyra2RE2");
        case ALGO_GROESTL:
            return std::string("Groestl");
        case ALGO_ARGON2D:
            return std::string("Argon2d");
        case ALGO_YESCRYPT:
            return std::string("Yescrypt");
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
