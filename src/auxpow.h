// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2011 Vince Durham
// Copyright (c) 2009-2014 The Bitcoin developers
// Copyright (c) 2014-2023 Daniel Kraft
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_AUXPOW_H
#define DIGIBYTE_AUXPOW_H

#include <primitives/pureheader.h>
#include <primitives/transaction.h>
#include <serialize.h>
#include <uint256.h>

#include <memory>
#include <vector>

namespace Consensus { struct Params; }

class CBlock;
class CBlockHeader;
class UniValue;

/* The auxpow unit tests live in the Boost suite namespace auxpow_tests; the
   builder there is befriended below (src/test/auxpow_tests.cpp). */
namespace auxpow_tests { class CAuxpowBuilder; }

/** Header for merge-mining data in the coinbase. */
static const unsigned char pchMergedMiningHeader[] = { 0xfa, 0xbe, 'm', 'm' };

/**
 * Data for the merge-mining auxpow. This uses a merkle tx (the parent block's
 * coinbase tx) and a second merkle branch to link the actual Argentum block
 * header to the parent block header, which is mined to satisfy the PoW.
 *
 * arg: ported from modern Namecoin (standalone, no CMerkleTx) and kept
 * multi-algo (getParentBlockPoWHash takes the AUX block's algo). It provides the
 * verification (check) and the creation helpers (createAuxPow/initAuxPow)
 * together with the auxpow test suite.
 */
class CAuxPow
{

private:

    /* The unit-test builder constructs auxpows with arbitrary (incl. invalid)
       merkle branches to exercise check(); give it access to the private fields.
       Defined in src/test/auxpow_tests.cpp; test-only, not built into the node. */
    friend class auxpow_tests::CAuxpowBuilder;

    /* arg/auxpow: the RPC serializer (rpc/blockchain.cpp) reads the private
       proof fields to emit the `auxpow` JSON object on getblock/getblockheader. */
    friend UniValue AuxpowToJSON(const CAuxPow&, bool);

    /** The parent block's coinbase transaction. */
    CTransactionRef coinbaseTx;

    /** The Merkle branch of the coinbase tx to the parent block's root. */
    std::vector<uint256> vMerkleBranch;

    /** The merkle branch connecting the aux block to our coinbase. */
    std::vector<uint256> vChainMerkleBranch;

    /** Merkle tree index of the aux block header in the coinbase. */
    int nChainIndex;

    /** Parent block header (on which the real PoW is done). */
    CPureBlockHeader parentBlock;

    /**
     * Check a merkle branch. This used to be in CBlock, but was removed
     * upstream. Thus include it here now.
     */
    static uint256 CheckMerkleBranch(uint256 hash,
                                     const std::vector<uint256>& vMerkleBranch,
                                     int nIndex);

    /** arg: remove any witness from the coinbase. Its txid, all the proof depends on, does not change. */
    void DropCoinbaseWitness()
    {
        if (!coinbaseTx->HasWitness()) return;
        // Not a copy of the whole: the witness can be most of a message, in far more memory than its bytes on the wire.
        CMutableTransaction stripped;
        stripped.nVersion = coinbaseTx->nVersion;
        stripped.nLockTime = coinbaseTx->nLockTime;
        stripped.vout = coinbaseTx->vout;
        for (const CTxIn& in : coinbaseTx->vin) stripped.vin.emplace_back(in.prevout, in.scriptSig, in.nSequence);
        coinbaseTx = MakeTransactionRef(std::move(stripped));
    }

public:

    /* Prevent accidental conversion. */
    inline explicit CAuxPow(CTransactionRef&& txIn)
        : coinbaseTx(std::move(txIn))
    {}

    CAuxPow() = default;

    CAuxPow(CAuxPow&&) = default;
    CAuxPow& operator=(CAuxPow&&) = default;

    CAuxPow(const CAuxPow&) = delete;
    void operator=(const CAuxPow&) = delete;

    SERIALIZE_METHODS(CAuxPow, obj)
    {
        /* The coinbase Merkle tx' hashBlock field is never actually verified or
           used for an auxpow (and never was); the parent block is known directly.
           The parent coinbase tx index is always zero. We keep both slots in the
           wire format (backwards compatible with Argentum's historical auxpow
           blocks) but write zeros -- this matches modern Namecoin and never
           affects the block hash (computed over the 80-byte header only). */
        uint256 hashBlock;
        int nIndex = 0;

        /* Data from the coinbase transaction as Merkle tx. This tree serialises
           transactions the old way (witness keyed on the stream flag, no
           TX_WITH_WITNESS), exactly as CBlock::vtx is serialised. */
        READWRITE(obj.coinbaseTx, hashBlock, obj.vMerkleBranch, nIndex);

        /* arg: a witness here is covered by nothing: the parent commits only to the coinbase's txid, and the block's hash
           not at all. So anyone could add one to a valid proof, at no cost. Drop it on reading: nothing is refused, and
           what is stored, served and weighed is the proof without it. */
        SER_READ(obj, obj.DropCoinbaseWitness());

        /* Additional data for the auxpow itself. arg: the parent header is a FOREIGN chain header
           (Bitcoin for sha256d, Litecoin for scrypt) whose version bits are outside our control --
           it is ALWAYS the base 80-byte header, never an ARG equihash block (equihash is native-only),
           so (de)serialize its base fields one by one in SerializeBase's order, NOT the algo-gated
           CPureBlockHeader::SERIALIZE_METHODS. Otherwise its equihash branch would fire on a parent
           whose (uncontrolled) version carries the reserved equihash algo value, if GetAlgo() ever
           decodes that value (today it has no case for it), reading the extended layout out of a plain
           80-byte header -> deserialize throw + wrong parent PoW. Byte-identical on the wire to the
           historical 80-byte parent, so replay-safe. */
        READWRITE(obj.vChainMerkleBranch, obj.nChainIndex);
        /* arg: the parent's base 80-byte fields, in the SAME order as CPureBlockHeader::SerializeBase.
           READWRITE is bidirectional (works for every stream type incl. size/hash writers), so the
           parent is always read/written as the plain historical header -- never the algo-gated
           equihash layout, whatever its (foreign, version-rolled) version bits. */
        READWRITE(obj.parentBlock.nVersion, obj.parentBlock.hashPrevBlock, obj.parentBlock.hashMerkleRoot,
                  obj.parentBlock.nTime, obj.parentBlock.nBits, obj.parentBlock.nNonce);
    }

    /**
     * Check the auxpow, given the merge-mined block's hash and our chain ID.
     * Note that this does NOT verify the actual PoW on the parent block; it just
     * confirms that all the merkle branches are valid.
     * @param hashAuxBlock Hash of the merge-mined block.
     * @param nChainId The auxpow chain ID of the block to check.
     * @param params Consensus parameters.
     * @return True if the auxpow is valid.
     */
    bool check(const uint256& hashAuxBlock, int nChainId,
               const Consensus::Params& params) const;

    /** Returns the parent block hash (SHA256d). arg: not the PoW hash: the proof of work is checked with
     *  getParentBlockPoWHash, for the block's algo. Over the BASE 80-byte header -- the parent is a foreign
     *  header, never an ARG equihash block (see the serializer). */
    inline uint256 getParentBlockHash() const
    {
        return parentBlock.GetBaseHash();
    }

    /** arg: the parent block's true PoW hash for the given (AUX block's) algo, over the BASE 80-byte
     *  header (the foreign parent is never the equihash layout, whatever its version bits). */
    inline uint256 getParentBlockPoWHash(int algo, const Consensus::Params& params) const
    {
        return parentBlock.GetBasePoWHash(algo, params);
    }

    /**
     * Return parent block. Used by CheckStrictChainId, and by the temporary
     * parent-block version check (FIXME: remove that check after a hardfork).
     */
    inline const CPureBlockHeader& getParentBlock() const
    {
        return parentBlock;
    }

    /**
     * Calculate the expected index in the merkle tree.
     * @param nNonce The coinbase's nonce value.
     * @param nChainId The chain ID.
     * @param h The merkle block height.
     * @return The expected index for the aux hash.
     */
    static int getExpectedIndex(uint32_t nNonce, int nChainId, unsigned h);

    /**
     * Construct a minimal CAuxPow object for the given (already auxpow-versioned)
     * header. It fakes a trivial parent block whose coinbase commits to the
     * header's hash, with empty merkle branches (chain index 0). The result is
     * NOT yet a valid PoW -- the parent block still has to be mined -- but its
     * merkle linkage already verifies via check(). This is the canonical
     * construction format that miners (and the functional test) must follow.
     * @param header The merge-mined block header (must have the auxpow flag set).
     * @return The constructed (unmined) auxpow.
     */
    static std::unique_ptr<CAuxPow> createAuxPow(const CPureBlockHeader& header);

    /**
     * Set the auxpow flag on the header, build a minimal auxpow for it via
     * createAuxPow and attach it. Returns a reference to the auxpow's parent
     * block so a caller can mine it.
     * @param header The header to initialise (flag is set here).
     * @return Reference to the parent block to be mined.
     */
    static CPureBlockHeader& initAuxPow(CBlockHeader& header);
};

#endif // DIGIBYTE_AUXPOW_H
