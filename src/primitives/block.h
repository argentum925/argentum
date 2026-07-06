// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_PRIMITIVES_BLOCK_H
#define DIGIBYTE_PRIMITIVES_BLOCK_H

#include <auxpow.h>
#include <primitives/pureheader.h>
#include <primitives/transaction.h>
#include <serialize.h>
#include <uint256.h>

#include <cassert>
#include <memory>

namespace Consensus { struct Params; }

/** Nodes collect new transactions into a block, hash them into a hash tree,
 * and scan through nonce values to make the block's hash satisfy proof-of-work
 * requirements.  When they solve the proof-of-work, they broadcast the block
 * to everyone and the block is added to the block chain.  The first transaction
 * in the block is a special one that creates a new coin owned by the creator
 * of the block.
 *
 * arg: the 80-byte header fields, the multi-algo nVersion encoding and the PoW
 * hashing all live in CPureBlockHeader. CBlockHeader only adds the optional
 * auxpow (merge-mining) payload.
 */
class CBlockHeader : public CPureBlockHeader
{
public:
    // auxpow (if this is a merge-mined block); null otherwise
    std::shared_ptr<CAuxPow> auxpow;

    CBlockHeader()
    {
        SetNull();
    }

    SERIALIZE_METHODS(CBlockHeader, obj)
    {
        READWRITE(AsBase<CPureBlockHeader>(obj));

        // arg: the auxpow payload presence is keyed on the version FLAG -- it
        // MUST be, since on read we have to decide whether to consume the bytes
        // before we have the object. (The PoW wrapper, by contrast, branches on
        // the pointer.) See CheckAuxPowProofOfWork.
        if (obj.IsAuxpow()) {
            SER_READ(obj, obj.auxpow = std::make_shared<CAuxPow>());
            assert(obj.auxpow != nullptr);
            READWRITE(*obj.auxpow);
        } else {
            SER_READ(obj, obj.auxpow.reset());
        }
    }

    void SetNull()
    {
        CPureBlockHeader::SetNull();
        auxpow.reset();
    }

    // arg: PoW hash for THIS header's own algo (over the 80-byte pure header).
    // Thin alias kept so the existing v26 call sites compile unchanged.
    uint256 GetPoWAlgoHash(const Consensus::Params& params) const
    {
        return GetPoWHash(GetAlgo(), params);
    }

    // arg: attach (or clear) the merge-mining auxpow payload and keep the
    // version auxpow FLAG in sync. Used by the getauxblock/submitauxblock RPC
    // submit path; takes ownership of the passed object. (shared_ptr
    // move-assigns from a unique_ptr, transferring ownership.)
    void SetAuxpow(std::unique_ptr<CAuxPow> apow)
    {
        if (apow) {
            auxpow = std::move(apow);
            SetAuxpowVersion(true);
        } else {
            auxpow.reset();
            SetAuxpowVersion(false);
        }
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
        // arg: carry the equihash nHeight/nReserved/nonce/solution so the extracted header hashes
        // identically (all committed into GetHash). Empty/zero for every non-equihash algo.
        block.nHeight        = nHeight;
        block.nReserved      = nReserved;
        block.nNonce256      = nNonce256;
        block.nSolution      = nSolution;
        block.auxpow         = auxpow;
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
