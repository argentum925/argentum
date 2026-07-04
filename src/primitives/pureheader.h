// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2013 The Bitcoin developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_PRIMITIVES_PUREHEADER_H
#define DIGIBYTE_PRIMITIVES_PUREHEADER_H

#include <serialize.h>
#include <uint256.h>
#include <util/time.h>

#include <cassert>
#include <string>

namespace Consensus { struct Params; }

// arg: Argentum's 6-algo set (v14 reference tree primitives/pureheader.h). ALGO_UNKNOWN
// (-1) is kept as a v26-compat sentinel; the historical decode never returns it
// (unrecognized version patterns decode as SCRYPT -- see GetAlgo in pureheader.cpp).
enum {
    ALGO_UNKNOWN  = -1,
    ALGO_SHA256D  = 0,
    ALGO_SCRYPT   = 1,
    ALGO_LYRA2RE2 = 2,
    ALGO_GROESTL  = 3,
    ALGO_ARGON2D  = 4,
    ALGO_YESCRYPT = 5,
    ALGO_VERUSHASH = 6, // arg: added on the verushash branch (algo-swap fork)
    NUM_ALGOS_IMPL };

// arg: NUM_ALGOS / NUM_ALGOS2 / NUM_ALGOS3 are difficulty/chainwork ERA POINTERS, not
// separate algo sets. NUM_ALGOS (2) -> StabilX era (>= nMultiAlgoFork);
// NUM_ALGOS2 (6) -> DigiShield era (>= nBIP146Height); NUM_ALGOS3 (4) -> post-swap
// era (>= nVerusSwapHeight): 3 algos retired + verushash added -> 4 active, so the
// per-algo spacing is 45s*4 = 180s and the chainwork geo-mean exponent is ^(1/4).
// Consumed by the retarget (pow.cpp DigiShield) and GetBlockProof (chain.cpp).
const int NUM_ALGOS = 2;
const int NUM_ALGOS2 = 6;
const int NUM_ALGOS3 = 4;

enum {
    // primary version
    BLOCK_VERSION_DEFAULT        = 4,

    // algo -- a value field at bits 9-12 (mask 15<<9). Bit 8 (1<<8) is the auxpow flag; chain ID
    // is bits 16+. The 6 HISTORICAL algos are values 0-5 in bits 9-11 (0=scrypt with NO bits set,
    // 1=sha256d, 2=lyra2re2, 3=groestl, 4=argon2d, 5=yescrypt). Bits 9-11 were historically reused
    // for version-signal bits, so legacy blocks carry arbitrary patterns there -- but a full-chain
    // census found 0 blocks with bit 12 or 13 set. VERUSHASH therefore takes a DEDICATED never-set
    // bit: value 8 = bit 12 (8<<9), so no legacy block can read as verushash and the decode is
    // unambiguous at every height. Values 6-7 (bits 9-11, bit 12
    // clear) stay UNASSIGNED -> SCRYPT default; a 9th+ algo widens the mask again into bit 13
    // (31<<9), replay-safe for the same never-set reason. Assigned values can NEVER be reclaimed --
    // history carries 100,000s of blocks at values 1-5, so GetAlgo must keep decoding them. NB: this
    // nVersion algo VALUE differs from the ALGO_* enum above -- here SCRYPT=0/SHA256D=1, but in the
    // enum SHA256D=0/SCRYPT=1; GetAlgo() maps the nVersion value -> the enum. Full bit map +
    // mining/deployment rules: doc/argentum-version-bits.md.
    BLOCK_VERSION_ALGO           = (15 << 9),
    BLOCK_VERSION_SHA256D        = (1 << 9),
    BLOCK_VERSION_LYRA2RE2       = (2 << 9),
    BLOCK_VERSION_GROESTL        = (3 << 9),
    BLOCK_VERSION_ARGON2D        = (4 << 9),
    BLOCK_VERSION_YESCRYPT       = (5 << 9),
    BLOCK_VERSION_VERUSHASH      = (8 << 9), // arg: dedicated bit 12 (never set in history) -> unambiguous decode
};

/** arg: extract algo from nVersion (free function; v14 reference tree pureheader.h). Raw, height-INDEPENDENT
 *  decode: verushash = value 8 (bit 12, never set in history) so it is unambiguous at every height;
 *  values 6-7 and any other unassigned pattern -> SCRYPT. */
int GetAlgo(int nVersion);

std::string GetAlgoName(int Algo);

int GetAlgoByName(std::string strAlgo, int fallback);

inline int GetVersionForAlgo(int algo)
{
    switch(algo)
    {
        case ALGO_SHA256D:
            return BLOCK_VERSION_SHA256D;
        case ALGO_SCRYPT:
            return 0; // arg: scrypt = no algo bits set
        case ALGO_LYRA2RE2:
            return BLOCK_VERSION_LYRA2RE2;
        case ALGO_GROESTL:
            return BLOCK_VERSION_GROESTL;
        case ALGO_ARGON2D:
            return BLOCK_VERSION_ARGON2D;
        case ALGO_YESCRYPT:
            return BLOCK_VERSION_YESCRYPT;
        case ALGO_VERUSHASH:
            return BLOCK_VERSION_VERUSHASH;
        default:
            return 0; // arg: matches v14 reference tree SetAlgo (unknown -> no bits)
    }
}

/**
 * A block header without auxpow information. This "intermediate step" in
 * constructing the full header breaks the cyclic dependency between auxpow
 * (which references a parent block header) and the block header (which
 * references an auxpow). The parent block header has no auxpow of its own,
 * so it is a "pure" header.
 *
 * arg: this carries Argentum's full multi-algo nVersion encoding -- algo bits,
 * the auxpow flag, and the chain ID -- so BOTH the main header and an auxpow
 * parent header decode their algo / chain ID through the same code. GetHash()
 * and GetPoWHash() serialise ONLY these 80 bytes; auxpow is never part of the
 * block hash or the PoW pre-image.
 */
class CPureBlockHeader
{
private:

    /* Modifiers to the version.  */
    static const int32_t VERSION_AUXPOW = (1 << 8);

    /** Bits above are reserved for the auxpow chain ID.  */
    static const int32_t VERSION_CHAIN_START = (1 << 16);

public:
    // header
    int32_t nVersion;
    uint256 hashPrevBlock;
    uint256 hashMerkleRoot;
    uint32_t nTime;
    uint32_t nBits;
    uint32_t nNonce;

    CPureBlockHeader()
    {
        SetNull();
    }

    SERIALIZE_METHODS(CPureBlockHeader, obj) { READWRITE(obj.nVersion, obj.hashPrevBlock, obj.hashMerkleRoot, obj.nTime, obj.nBits, obj.nNonce); }

    void SetNull()
    {
        nVersion = 0;
        hashPrevBlock.SetNull();
        hashMerkleRoot.SetNull();
        nTime = 0;
        nBits = 0;
        nNonce = 0;
    }

    bool IsNull() const
    {
        return (nBits == 0);
    }

    uint256 GetHash() const;

    // arg: PoW hash for the given algo over the 80-byte pure header. `algo` is
    // passed in (not GetAlgo()) so an auxpow parent can be hashed with the AUX
    // block's algo. `params` is currently unused (Argentum has no time-keyed algo).
    uint256 GetPoWHash(int algo, const Consensus::Params& params) const;

    NodeSeconds Time() const
    {
        return NodeSeconds{std::chrono::seconds{nTime}};
    }

    int64_t GetBlockTime() const
    {
        return (int64_t)nTime;
    }

    // Set Algo to use
    inline void SetAlgo(int algo)
    {
        nVersion |= GetVersionForAlgo(algo);
    }

    /** Extract algo from nVersion. */
    inline int GetAlgo() const
    {
        return ::GetAlgo(nVersion);
    }

    /* Below: interpret nVersion with respect to auxpow data and chain ID. */

    /** Extract the chain ID (bits 16+). */
    inline int32_t GetChainId() const
    {
        return nVersion / VERSION_CHAIN_START;
    }

    /** Set the chain ID. (Creation/test helper.) */
    inline void SetChainId(int32_t chainId)
    {
        nVersion %= VERSION_CHAIN_START;
        nVersion |= chainId * VERSION_CHAIN_START;
    }

    /** Extract the base version (the bits below the chain ID) -- inverse of
     *  SetBaseVersion. Lets the regtest -blockversion override change only the base
     *  while preserving the auxpow chain ID + algo bits. */
    inline int32_t GetBaseVersion() const
    {
        return nVersion % VERSION_CHAIN_START;
    }

    /**
     * Set the base version, OR-ing the chain ID into bits 16+ while keeping the
     * base version's other bits (the BIP9 top / signaling bits). Mirrors
     * v14's SetBaseVersion and is how a block is stamped with the registered
     * auxpow chain ID at mining time. Must be called before the auxpow flag is
     * set (a block is built native, then optionally turned into an auxpow block).
     */
    inline void SetBaseVersion(int32_t nBaseVersion, int32_t nChainId)
    {
        assert(!IsAuxpow());
        nVersion = nBaseVersion | (nChainId * VERSION_CHAIN_START);
    }

    /** Check whether the auxpow flag (bit 8) is set in the version. */
    inline bool IsAuxpow() const
    {
        return nVersion & VERSION_AUXPOW;
    }

    /** Set or clear the auxpow flag. (Creation/test helper.) */
    inline void SetAuxpowVersion (bool auxpow)
    {
        if (auxpow)
            nVersion |= VERSION_AUXPOW;
        else
            nVersion &= ~VERSION_AUXPOW;
    }

    /** Whether this is a "legacy" block (full version 1, no chain ID). */
    inline bool IsLegacy() const
    {
        return nVersion == 1;
    }
};

#endif // DIGIBYTE_PRIMITIVES_PUREHEADER_H
