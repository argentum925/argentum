// Copyright (c) 2018-2024 Daniel Kraft
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#if defined(HAVE_CONFIG_H)
#include <config/argentum-config.h>
#endif

#include <rpc/auxpow_miner.h>

#include <arith_uint256.h>
#include <auxpow.h>
#include <chainparams.h>
#include <core_io.h>
#include <net.h>
#include <node/context.h>
#include <node/miner.h>
#include <primitives/transaction.h>
#include <rpc/protocol.h>
#include <rpc/request.h>
#include <rpc/server_util.h>
#include <script/script.h>
#include <streams.h>
#include <txmempool.h>
#include <uint256.h>
#include <util/strencodings.h>
#include <util/time.h>
#include <validation.h>

#include <cassert>

using node::BlockAssembler;
using node::CBlockTemplate;
using node::NodeContext;

namespace {

void auxMiningCheck(const NodeContext& node)
{
    const auto& connman = EnsureConnman(node);
    auto& chainman = EnsureChainman(node);

    if (connman.GetNodeCount(ConnectionDirection::Both) == 0
            && !Params().MineBlocksOnDemand())
        throw JSONRPCError(RPC_CLIENT_NOT_CONNECTED,
                           PACKAGE_NAME " is not connected!");

    if (chainman.IsInitialBlockDownload() && !Params().MineBlocksOnDemand())
        throw JSONRPCError(RPC_CLIENT_IN_INITIAL_DOWNLOAD,
                           PACKAGE_NAME " is downloading blocks...");

    /* This should never fail, since the chain is already past the point of
       merge-mining start.  Check nevertheless. */
    LOCK(cs_main);
    if (chainman.ActiveHeight() + 1 < Params().GetConsensus().nStartAuxPow)
        throw std::runtime_error("mining auxblock method is not yet available");
}

} // anonymous namespace

const CBlock*
AuxpowMiner::getCurrentBlock(ChainstateManager& chainman,
                             const CTxMemPool& mempool,
                             const CScript& scriptPubKey, int algo,
                             uint256& target)
{
    AssertLockHeld(cs);
    const CBlock* pblockCur = nullptr;

    {
        LOCK(cs_main);
        const CScriptID scriptID(scriptPubKey);
        const auto key = std::make_pair(scriptID, algo);
        auto iter = curBlocks.find(key);
        if (iter != curBlocks.end())
            pblockCur = iter->second;

        if (pblockCur == nullptr
            || pindexPrev != chainman.ActiveChain().Tip()
            || (mempool.GetTransactionsUpdated() != txUpdatedLast
                && GetTime() - startTime > 60)) {
            if (pindexPrev != chainman.ActiveChain().Tip()) {
                /* Clear old blocks since they're obsolete now. */
                blocks.clear();
                mapBlocks.clear();
                curBlocks.clear();
                pblockCur = nullptr;
            }

            /* Create new block with nonce = 0 and extraNonce = 1, for the
               requested mining algo. */
            std::unique_ptr<CBlockTemplate> newTemplate(
                BlockAssembler{chainman.ActiveChainstate(), &mempool}
                    .CreateNewBlock(scriptPubKey, algo));
            if (newTemplate == nullptr)
                throw JSONRPCError(RPC_OUT_OF_MEMORY, "out of memory");

            /* Update state only when CreateNewBlock succeeded. */
            CBlockIndex* const pindexPrevNew = chainman.ActiveChain().Tip();
            txUpdatedLast = mempool.GetTransactionsUpdated();
            startTime = GetTime();

            /* Finalise it by setting the extra nonce / merkle root and the
               auxpow version flag. */
            blocks.push_back(std::make_unique<CBlock>(newTemplate->block));
            CBlock& newBlock = *blocks.back();
            node::IncrementExtraNonce(&newBlock, pindexPrevNew, extraNonce);
            /* The registered auxpow chain ID is already stamped into the version
               by CreateNewBlock (SetBaseVersion), so the template carries the
               correct chainid here; we only need to flip on the auxpow flag. */
            newBlock.SetAuxpowVersion(true);

            /* Save in our map of constructed blocks. */
            pblockCur = &newBlock;
            // arg: insert_or_assign, not emplace -- on the 60s mempool refresh the key already
            // exists and emplace is a no-op there, so the cache would keep handing back the stale
            // pre-refresh template until the next tip change. Overwrite it.
            curBlocks.insert_or_assign(key, pblockCur);
            mapBlocks[pblockCur->GetHash()] = pblockCur;

            /* pindexPrev is updated last: it is only ever set together with a
               pblockCur, which the assert below relies on. */
            pindexPrev = pindexPrevNew;
        }
    }

    /* At this point pblockCur is always initialised: if we got here without
       building a new block, then pindexPrev == ActiveChain().Tip(), which can
       only be true if a previous call already created pblockCur (pindexPrev is
       set only when pblockCur is). */
    assert(pblockCur);

    arith_uint256 arithTarget;
    bool fNegative, fOverflow;
    arithTarget.SetCompact(pblockCur->nBits, &fNegative, &fOverflow);
    if (fNegative || fOverflow || arithTarget == 0)
        throw std::runtime_error("invalid difficulty bits in block");
    target = ArithToUint256(arithTarget);

    return pblockCur;
}

const CBlock*
AuxpowMiner::lookupSavedBlock(const std::string& hashHex) const
{
    AssertLockHeld(cs);

    // arg: validate the hash hex with ParseHashStr (checks IsHex + exact
    // 64-char length) instead of the permissive uint256::SetHex -- a non-canonical
    // or short string must be a clean RPC error, never a parse that later trips
    // submitAuxBlock's fParsed && GetHash() == hashExpected assert (node abort). Namecoin uses
    // uint256::FromHex; this v26 base predates it, and ParseHashStr gives the same
    // hex+length guarantee (core_read.cpp).
    uint256 hash;
    if (!ParseHashStr(hashHex, hash))
        throw JSONRPCError(RPC_INVALID_PARAMETER, "invalid block hash hex");

    const auto iter = mapBlocks.find(hash);
    if (iter == mapBlocks.end())
        throw JSONRPCError(RPC_INVALID_PARAMETER, "block hash unknown");

    return iter->second;
}

UniValue
AuxpowMiner::createAuxBlock(const NodeContext& node,
                            const CScript& scriptPubKey, int algo)
{
    // arg: merge mining is allowed only on sha256d and scrypt (the CheckAuxPowProofOfWork rule). Checked here so
    // createauxblock and the wallet's getauxblock refuse every other algo, including one set by -algo.
    if (!AlgoAllowsMergeMining(algo))
        throw JSONRPCError(RPC_INVALID_PARAMETER,
                           "auxpow is only allowed on the sha256d and scrypt algorithms");

    LOCK(cs);

    auxMiningCheck(node);
    const auto& mempool = EnsureMemPool(node);
    auto& chainman = EnsureChainman(node);

    uint256 target;
    const CBlock* pblock = getCurrentBlock(chainman, mempool, scriptPubKey,
                                           algo, target);

    UniValue result(UniValue::VOBJ);
    result.pushKV("hash", pblock->GetHash().GetHex());
    result.pushKV("chainid", pblock->GetChainId());
    result.pushKV("previousblockhash", pblock->hashPrevBlock.GetHex());
    result.pushKV("coinbasevalue",
                  static_cast<int64_t>(pblock->vtx[0]->vout[0].nValue));
    result.pushKV("bits", strprintf("%08x", pblock->nBits));
    result.pushKV("height", static_cast<int64_t>(pindexPrev->nHeight + 1));
    /* arg: key "target" (not Namecoin's "_target") for drop-in pool
       compatibility with historical Argentum. The bytes are the internal
       (little-endian) layout, matching v14's HexStr(BEGIN..END) form. */
    result.pushKV("target", HexStr(target));

    return result;
}

bool
AuxpowMiner::submitAuxBlock(const NodeContext& node,
                            const std::string& hashHex,
                            const std::string& auxpowHex) const
{
    auxMiningCheck(node);
    auto& chainman = EnsureChainman(node);

    std::shared_ptr<CBlock> shared_block;
    {
        LOCK(cs);
        const CBlock* pblock = lookupSavedBlock(hashHex);
        shared_block = std::make_shared<CBlock>(*pblock);
    }

    const std::vector<unsigned char> vchAuxPow = ParseHex(auxpowHex);
    DataStream ss(vchAuxPow);
    std::unique_ptr<CAuxPow> pow(new CAuxPow());
    ss >> *pow;
    shared_block->SetAuxpow(std::move(pow));
    // arg: assert on the parsed uint256, not the hex string. lookupSavedBlock matched hashHex
    // case-INsensitively (ParseHashStr/IsHex), so a mixed-case-but-valid hash would fail a raw
    // GetHex()==hashHex string compare and abort the node (SIGABRT) on otherwise-valid RPC input.
    // The block was looked up by this same hash, so the identity always holds.
    uint256 hashExpected;
    const bool fParsed = ParseHashStr(hashHex, hashExpected);
    assert(fParsed && shared_block->GetHash() == hashExpected);

    return chainman.ProcessNewBlock(shared_block, /*force_processing=*/true,
                                    /*min_pow_checked=*/true, nullptr);
}

AuxpowMiner&
AuxpowMiner::get()
{
    static AuxpowMiner* instance = nullptr;
    static RecursiveMutex lock;

    LOCK(lock);
    if (instance == nullptr)
        instance = new AuxpowMiner();

    return *instance;
}
