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

#include <array>
#include <cassert>
#include <stdexcept>
#include <string>
#include <vector>

namespace Consensus { struct Params; }

// arg: Argentum's algo set (v14 reference tree had 6; verushash + equihash added at the algo-swap fork). ALGO_UNKNOWN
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
    ALGO_EQUIHASH  = 7, // arg: Equihash 144,5 ("argentum" personalization); added at the algo-swap fork alongside verushash
    NUM_ALGOS_IMPL };

// arg: NUM_ALGOS / NUM_ALGOS2 / NUM_ALGOS3 are difficulty/chainwork ERA POINTERS, not
// separate algo sets. NUM_ALGOS (2) -> StabilX era (>= nMultiAlgoFork);
// NUM_ALGOS2 (6) -> DigiShield era (>= nBIP146Height); NUM_ALGOS3 (4) -> post-swap
// era (>= nVerusSwapHeight): lyra2re2/groestl/argon2d/yescrypt retired + verushash +
// equihash added -> 4 active {sha256d, scrypt, verushash, equihash}, so the per-algo
// spacing is 45s*4 = 180s and the chainwork geo-mean exponent is ^(1/4).
// Consumed by the retarget (pow.cpp DigiShield) and GetBlockProof (chain.cpp).
const int NUM_ALGOS = 2;
const int NUM_ALGOS2 = 6;
const int NUM_ALGOS3 = 4;

enum {
    // primary version
    BLOCK_VERSION_DEFAULT        = 4,

    // algo -- a value field at bits 9-13 (mask 31<<9). Bit 8 (1<<8) is the auxpow flag; chain ID
    // is bits 16+. The 6 HISTORICAL algos are values 0-5 in bits 9-11 (0=scrypt with NO bits set,
    // 1=sha256d, 2=lyra2re2, 3=groestl, 4=argon2d, 5=yescrypt). Bits 9-11 were historically reused
    // for version-signal bits, so legacy blocks carry arbitrary patterns there -- but a full-chain
    // census found 0 blocks with bit 12 or 13 set. The two upgrade algos take those DEDICATED
    // never-set bits (unambiguous decode at every height, no height-gate); the mask was WIDENED
    // 7<<9 -> 15<<9 -> 31<<9 (decode-neutral: bits 12-13 are 0 in every historical block).
    // EQUIHASH = value 8 = bit 12 (8<<9); VERUSHASH = value 16 = bit 13 (16<<9). EQUIHASH is
    // deliberately on bit 12 -- BELOW the BIP320 version-roll range (0x1fffe000 = bits 13-28) --
    // because equihash is the ONLY algo that changes the header BYTE-LAYOUT (adds nHeight/
    // nReserved/nNonce256/nSolution); keeping its bit out of the roll range is defense-in-depth.
    // VERUSHASH sits on the roll-exposed bit 13 harmlessly because it is LAYOUT-NEUTRAL (base
    // 80-byte header). NB the correctness guarantee does NOT rest on this bit choice: the auxpow
    // PARENT header (a FOREIGN chain header with arbitrary/version-rolled bits) is ALWAYS serialized
    // + hashed as the base 80-byte header via SerializeBase/GetBase* -- GetAlgo is NEVER applied to a
    // parent (see auxpow.h) -- so a foreign parent can never misdecode as the equihash layout,
    // whatever its version bits. Values 6-7 (bits 9-11, bits 12-13 clear) stay UNASSIGNED -> SCRYPT
    // default; a 10th algo widens into bit 14. Assigned values can NEVER be reclaimed -- history
    // carries 100,000s of blocks at values 1-5, so GetAlgo must keep decoding them. NB: this
    // nVersion algo VALUE differs from the ALGO_* enum above -- here SCRYPT=0/SHA256D=1, but in the
    // enum SHA256D=0/SCRYPT=1; GetAlgo() maps the nVersion value -> the enum. Full bit map +
    // mining/deployment rules: doc/argentum-version-bits.md.
    BLOCK_VERSION_ALGO           = (31 << 9),
    BLOCK_VERSION_SHA256D        = (1 << 9),
    BLOCK_VERSION_LYRA2RE2       = (2 << 9),
    BLOCK_VERSION_GROESTL        = (3 << 9),
    BLOCK_VERSION_ARGON2D        = (4 << 9),
    BLOCK_VERSION_YESCRYPT       = (5 << 9),
    BLOCK_VERSION_EQUIHASH       = (8 << 9),  // arg: dedicated bit 12 -- BELOW the BIP320 roll range; the only layout-changing algo
    BLOCK_VERSION_VERUSHASH      = (16 << 9), // arg: dedicated bit 13 -- roll-exposed but LAYOUT-NEUTRAL (base 80-byte) so harmless

    // arg: structural fields, never BIP9 signals: auxpow flag (8) | algo (9-13) | chain ID
    // in-range (16-28; the field is 16-31, 29-31 being the BIP9 top bits). The warning
    // scan excludes them by position -- the ID field holds arbitrary values
    // (fStrictChainId=false) -- leaving {0-7, 14, 15} for deployment signalling.
    BLOCK_VERSION_STRUCTURAL_MASK = 0x100 | BLOCK_VERSION_ALGO | 0x1FFF0000,
};

// arg: on-wire byte length of an Equihash 144,5 solution. Fixed by (N,K): a 144,5 solution is
// 2^K = 32 indices packed at (CollisionBitLength+1) = 25 bits each = 800 bits = 100 bytes
// (== crypto/equihash.h equihash_solution_size(144,5); validation.cpp static_asserts the match).
// Used to bound + exact-check nSolution at deserialization (anti-DoS) without pulling the heavy
// equihash crypto header into this primitive.
static const size_t EQUIHASH_SOLUTION_SIZE = 100;

/** arg: extract algo from nVersion (free function; v14 reference tree pureheader.h). Raw, height-INDEPENDENT
 *  decode: equihash = value 8 (bit 12) and verushash = value 16 (bit 13), both never set in history,
 *  so they are unambiguous at every height; values 6-7 and any other unassigned pattern -> SCRYPT. */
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
        case ALGO_EQUIHASH:
            return BLOCK_VERSION_EQUIHASH;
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
 * and GetPoWHash() serialise ONLY this header (never the auxpow, which is not
 * part of the block hash or the PoW pre-image). The header is 80 bytes for every
 * algo EXCEPT equihash, which follows the Equihash-BTG (144,5) structure (adds
 * nHeight + nReserved[7], swaps the 4-byte nNonce for a 256-bit nNonce256) and
 * appends the committed nSolution (see the algo-gated SERIALIZE_METHODS below).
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

    // arg: Equihash-only fields (algo == ALGO_EQUIHASH), following the AUTHORITATIVE Equihash-BTG (144,5)
    // header structure (BTCGPU Technical Spec) so stock zhash mining tooling works against argentum with
    // only a personalization change. BTG splits Zcash's 32-byte reserved slot (between hashMerkleRoot and
    // nTime) into nHeight (the block's OWN height, consensus-validated == the chain height) + nReserved
    // (7 x uint32, consensus-required all-zero). nNonce256 is the 256-bit nonce (replacing the 4-byte
    // nNonce); nSolution is the appended Wagner solution. All are committed into GetHash() (block id + PoW
    // difficulty leaf). NB nHeight here is the header's self-declared height (a hashed field) -- distinct
    // from CBlockIndex::nHeight (the computed chain height); the two are equal by consensus for accepted
    // equihash blocks. For every OTHER algo these stay default/empty and are NOT serialized, so all
    // historical + non-equihash blocks are byte-identical to the pre-equihash format (mainnet replay is
    // unaffected).
    uint32_t nHeight;
    std::array<uint32_t, 7> nReserved;
    uint256 nNonce256;
    std::vector<unsigned char> nSolution;

    CPureBlockHeader()
    {
        SetNull();
    }

    // arg: the header layout is algo-gated. The common prefix (nVersion, hashPrevBlock,
    // hashMerkleRoot) is read FIRST so ::GetAlgo(obj.nVersion) is known before the layout diverges
    // (:: qualifies the free GetAlgo(int); the unqualified name would bind to the 0-arg member
    // GetAlgo() by name hiding). Non-equihash then continues nTime, nBits, nNonce -- byte-identical
    // to the historical 80-byte header. Equihash instead follows the Equihash-BTG structure:
    // nHeight, nReserved[7], nTime, nBits, the 256-bit nNonce256, then the variable-length nSolution,
    // whose length is exact-checked to EQUIHASH_SOLUTION_SIZE on read (the CompactSize read is itself
    // MAX_SIZE-bounded; the P2P message cap bounds the aggregate) -> a wrong-length solution is
    // rejected here.
    SERIALIZE_METHODS(CPureBlockHeader, obj)
    {
        READWRITE(obj.nVersion, obj.hashPrevBlock, obj.hashMerkleRoot);
        if (::GetAlgo(obj.nVersion) == ALGO_EQUIHASH) {
            // BTG layout: nHeight + nReserved[7] fill the 32-byte reserved slot, then nTime/nBits,
            // the 256-bit nonce, and the committed solution. nReserved is 7 discrete uint32 (28 bytes,
            // no length prefix) to byte-match BTG exactly.
            READWRITE(obj.nHeight);
            for (auto& r : obj.nReserved) READWRITE(r);
            READWRITE(obj.nTime, obj.nBits, obj.nNonce256, obj.nSolution);
            SER_READ(obj, obj.CheckSolutionSizeOrThrow());
        } else {
            READWRITE(obj.nTime, obj.nBits, obj.nNonce);
        }
    }

    // arg: enforce the fixed 144,5 solution width at deserialization (called on the read path
    // only, via SER_READ). Throwing here rejects a malformed header before it is stored/relayed.
    void CheckSolutionSizeOrThrow() const
    {
        if (nSolution.size() != EQUIHASH_SOLUTION_SIZE)
            throw std::ios_base::failure("CPureBlockHeader: bad equihash solution size");
    }

    // arg: the BTG "CEquihashInput" -- the 108-byte pre-image the solver seeds the personalized BLAKE2b
    // state with. It EXCLUDES the 256-bit nonce (the solver appends nNonce256 per attempt, reusing the
    // base state) and the solution. Field order matches BTCGPU exactly (nVersion, prevhash, merkle,
    // nHeight, nReserved[7], nTime, nBits) so stock zhash kernels work with only a --pers change. Single
    // source of truth shared by the verifier (CheckEquihashSolution) and the miner, so field order can
    // never drift between them.
    template <typename Stream>
    void SerializeEquihashInput(Stream& s) const
    {
        s << nVersion << hashPrevBlock << hashMerkleRoot << nHeight;
        for (const uint32_t r : nReserved) s << r;
        s << nTime << nBits;
    }

    // arg: base 80-byte serialize + hash -- the historical header layout with NO equihash extension.
    // Used ONLY for the auxpow PARENT (CAuxPow::parentBlock), which is always a foreign Bitcoin/
    // Litecoin 80-byte header (an ARG equihash block is native-only, so an auxpow parent is never
    // equihash). SerializeBase (write-only) backs GetBaseHash/GetBasePoWHash; CAuxPow (de)serializes
    // the parent's base fields field-by-field in the SAME order (auxpow.h), so the parent bypasses the
    // algo-gated SERIALIZE_METHODS above -- whose equihash branch would otherwise fire on a foreign
    // parent whose (uncontrolled, BIP320 version-rolled) version happens to carry the equihash algo
    // bit. Field order is byte-identical to the else-branch of SERIALIZE_METHODS, so it reproduces the
    // pre-equihash parent serialization + PoW EXACTLY (replay-safe). ARG's OWN headers never use these.
    template <typename Stream>
    void SerializeBase(Stream& s) const
    {
        s << nVersion << hashPrevBlock << hashMerkleRoot << nTime << nBits << nNonce;
    }
    // arg: block id (dbl-SHA256) over the base 80-byte header -- the auxpow parent's hash.
    uint256 GetBaseHash() const;
    // arg: PoW hash over the base 80-byte header for the AUX block's algo (scrypt/sha256d only --
    // the merge-mined algos). Never applies the equihash layout to the (foreign) parent.
    uint256 GetBasePoWHash(int algo, const Consensus::Params& params) const;

    void SetNull()
    {
        nVersion = 0;
        hashPrevBlock.SetNull();
        hashMerkleRoot.SetNull();
        nTime = 0;
        nBits = 0;
        nNonce = 0;
        nHeight = 0;
        nReserved.fill(0);
        nNonce256.SetNull();
        nSolution.clear();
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
