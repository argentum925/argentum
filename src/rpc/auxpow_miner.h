// Copyright (c) 2018-2024 Daniel Kraft
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_RPC_AUXPOW_MINER_H
#define DIGIBYTE_RPC_AUXPOW_MINER_H

#include <primitives/block.h>
#include <script/script.h>
#include <sync.h>
#include <uint256.h>
#include <univalue.h>

#include <cstdint>
#include <map>
#include <memory>
#include <utility>
#include <vector>

class ChainstateManager;
class CBlockIndex;
class CScript;
class CTxMemPool;
namespace node { struct NodeContext; }

/* The miner unit tests live in the Boost suite namespace auxpow_tests; the
   subclass there is befriended below (src/test/auxpow_tests.cpp). */
namespace auxpow_tests { class AuxpowMinerForTest; }

/**
 * arg: This class holds the global state used to construct blocks for the
 * auxpow mining RPCs (createauxblock/submitauxblock and the wallet getauxblock).
 * It stores the constructed-but-not-yet-submitted blocks so they can be looked
 * up by hash when a solved auxpow is submitted.
 *
 * Ported in structure from modern Namecoin's AuxpowMiner, but retargeted to this
 * DigiByte v26.2 tree: block creation goes directly through node::BlockAssembler
 * (this tree predates Core's interfaces::Mining / BlockCreateOptions), and the
 * per-template cache key carries the mining algo (Argentum is multi-algo; auxpow
 * is permitted on SHA256D/SCRYPT).
 */
class AuxpowMiner
{
private:
    /** Lock protecting all the member state below. Mutable so the const
        submit/lookup paths can take it. */
    mutable RecursiveMutex cs;

    /** All currently "active" block templates, owning the memory. */
    std::vector<std::unique_ptr<CBlock>> blocks GUARDED_BY(cs);
    /** Map from block hash to the constructed block, for submit lookup. */
    std::map<uint256, const CBlock*> mapBlocks GUARDED_BY(cs);
    /** The current block per (coinbase script, algo), to avoid rebuilding on
        every poll for the same miner/algo. */
    std::map<std::pair<CScriptID, int>, const CBlock*> curBlocks GUARDED_BY(cs);

    /** Used to keep track of the change of the current block. */
    unsigned extraNonce GUARDED_BY(cs) = 0;
    const CBlockIndex* pindexPrev GUARDED_BY(cs) = nullptr;
    unsigned int txUpdatedLast GUARDED_BY(cs) = 0;
    uint64_t startTime GUARDED_BY(cs) = 0;

    /**
     * Returns the current block for the given coinbase script and algo,
     * constructing a fresh one if necessary (tip changed, mempool changed and
     * more than 60s elapsed, or none cached yet). Also sets the PoW target.
     */
    const CBlock* getCurrentBlock(ChainstateManager& chainman,
                                  const CTxMemPool& mempool,
                                  const CScript& scriptPubKey, int algo,
                                  uint256& target) EXCLUSIVE_LOCKS_REQUIRED(cs);

    /** Looks up a previously constructed block by its hex hash. */
    const CBlock* lookupSavedBlock(const std::string& hashHex) const
        EXCLUSIVE_LOCKS_REQUIRED(cs);

    /* The unit tests drive getCurrentBlock directly: the 60s mempool-refresh
       rebuild and the cache overwrite that follows it are both unreachable
       through the RPC layer, which cannot hold the clock still. Defined in
       src/test/auxpow_tests.cpp; test-only, not built into the node. */
    friend class auxpow_tests::AuxpowMinerForTest;

public:
    AuxpowMiner() = default;

    /**
     * Performs the createauxblock RPC call (and the no-arg getauxblock).
     * The node services (chainman / mempool / connman) are taken from the
     * passed NodeContext rather than from a JSONRPCRequest, so the wallet
     * getauxblock can reach them via interfaces::Chain::context().
     */
    UniValue createAuxBlock(const node::NodeContext& node,
                            const CScript& scriptPubKey, int algo);

    /** Performs the submitauxblock RPC call (and the two-arg getauxblock). */
    bool submitAuxBlock(const node::NodeContext& node,
                        const std::string& hashHex,
                        const std::string& auxpowHex) const;

    /** Returns the singleton instance. */
    static AuxpowMiner& get();
};

#endif // DIGIBYTE_RPC_AUXPOW_MINER_H
