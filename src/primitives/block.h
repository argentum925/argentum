// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_PRIMITIVES_BLOCK_H
#define DIGIBYTE_PRIMITIVES_BLOCK_H

#include <primitives/transaction.h>
#include <serialize.h>
#include <uint256.h>
#include <util/time.h>

namespace Consensus { struct Params; }

// arg: Argentum's 6-algo set (v14 reference tree primitives/pureheader.h). ALGO_UNKNOWN
// (-1) is kept as a v26-compat sentinel; the historical decode never returns it
// (unrecognized version patterns decode as SCRYPT -- see GetAlgo in block.cpp).
enum {
    ALGO_UNKNOWN  = -1,
    ALGO_SHA256D  = 0,
    ALGO_SCRYPT   = 1,
    ALGO_LYRA2RE2 = 2,
    ALGO_GROESTL  = 3,
    ALGO_ARGON2D  = 4,
    ALGO_YESCRYPT = 5,
    NUM_ALGOS_IMPL };

// arg: NUM_ALGOS / NUM_ALGOS2 are difficulty/chainwork ERA POINTERS, not
// separate algo sets. NUM_ALGOS (2) -> StabilX era (>= nMultiAlgoFork);
// NUM_ALGOS2 (6) -> DigiShield era (>= nBIP146Height). Consumed by retarget
// (pow.cpp) and GetBlockProof (chain.cpp).
const int NUM_ALGOS = 2;
const int NUM_ALGOS2 = 6;

enum {
    // primary version
    BLOCK_VERSION_DEFAULT        = 4,

    // algo -- bits 9-11 (mask 7<<9). Bit 8 (1<<8) is the auxpow flag; chain ID
    // is bits 16+. SCRYPT has NO algo bits set (value 0).
    BLOCK_VERSION_ALGO           = (7 << 9),
    BLOCK_VERSION_SHA256D        = (1 << 9),
    BLOCK_VERSION_LYRA2RE2       = (2 << 9),
    BLOCK_VERSION_GROESTL        = (3 << 9),
    BLOCK_VERSION_ARGON2D        = (4 << 9),
    BLOCK_VERSION_YESCRYPT       = (5 << 9),
};

/** arg: extract algo from nVersion (free function; v14 reference tree pureheader.h) */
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
        default:
            return 0; // arg: matches v14 reference tree SetAlgo (unknown -> no bits)
    }
}

/** Nodes collect new transactions into a block, hash them into a hash tree,
 * and scan through nonce values to make the block's hash satisfy proof-of-work
 * requirements.  When they solve the proof-of-work, they broadcast the block
 * to everyone and the block is added to the block chain.  The first transaction
 * in the block is a special one that creates a new coin owned by the creator
 * of the block.
 */
class CBlockHeader
{
public:
    // header
    int32_t nVersion;
    uint256 hashPrevBlock;
    uint256 hashMerkleRoot;
    uint32_t nTime;
    uint32_t nBits;
    uint32_t nNonce;

    CBlockHeader()
    {
        SetNull();
    }

    SERIALIZE_METHODS(CBlockHeader, obj) { READWRITE(obj.nVersion, obj.hashPrevBlock, obj.hashMerkleRoot, obj.nTime, obj.nBits, obj.nNonce); }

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

    // Set Algo to use
    inline void SetAlgo(int algo)
    {
        nVersion |= GetVersionForAlgo(algo);
    }
    
    int GetAlgo() const;

    uint256 GetHash() const;

    uint256 GetPoWAlgoHash(const Consensus::Params& params) const;

    NodeSeconds Time() const
    {
        return NodeSeconds{std::chrono::seconds{nTime}};
    }

    int64_t GetBlockTime() const
    {
        return (int64_t)nTime;
    }
};


class CBlock : public CBlockHeader
{
public:
    // network and disk
    std::vector<CTransactionRef> vtx;

    // Memory-only flags for caching expensive checks
    mutable bool fChecked;                            // CheckBlock()
    mutable bool m_checked_witness_commitment{false}; // CheckWitnessCommitment()
    mutable bool m_checked_merkle_root{false};        // CheckMerkleRoot()

    CBlock()
    {
        SetNull();
    }

    CBlock(const CBlockHeader &header)
    {
        SetNull();
        *(static_cast<CBlockHeader*>(this)) = header;
    }

    SERIALIZE_METHODS(CBlock, obj)
    {
        READWRITE(AsBase<CBlockHeader>(obj), obj.vtx);
    }

    void SetNull()
    {
        CBlockHeader::SetNull();
        vtx.clear();
        fChecked = false;
        m_checked_witness_commitment = false;
        m_checked_merkle_root = false;
    }

    CBlockHeader GetBlockHeader() const
    {
        CBlockHeader block;
        block.nVersion       = nVersion;
        block.hashPrevBlock  = hashPrevBlock;
        block.hashMerkleRoot = hashMerkleRoot;
        block.nTime          = nTime;
        block.nBits          = nBits;
        block.nNonce         = nNonce;
        return block;
    }

    std::string ToString(const Consensus::Params& params) const;
};

/** Describes a place in the block chain to another node such that if the
 * other node doesn't have the same branch, it can find a recent common trunk.
 * The further back it is, the further before the fork it may be.
 */
struct CBlockLocator
{
    /** Historically CBlockLocator's version field has been written to network
     * streams as the negotiated protocol version and to disk streams as the
     * client version, but the value has never been used.
     *
     * Hard-code to the highest protocol version ever written to a network stream.
     * SerParams can be used if the field requires any meaning in the future,
     **/
    static constexpr int DUMMY_VERSION = 70016;

    std::vector<uint256> vHave;

    CBlockLocator() {}

    explicit CBlockLocator(std::vector<uint256>&& have) : vHave(std::move(have)) {}

    SERIALIZE_METHODS(CBlockLocator, obj)
    {
        int nVersion = DUMMY_VERSION;
        READWRITE(nVersion);
        READWRITE(obj.vHave);
    }

    void SetNull()
    {
        vHave.clear();
    }

    bool IsNull() const
    {
        return vHave.empty();
    }
};

#endif // DIGIBYTE_PRIMITIVES_BLOCK_H
