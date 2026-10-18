// Copyright (c) 2010 Satoshi Nakamoto
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <consensus/validation.h>
#include <index/txindex.h>
#include <net.h>
#include <net_processing.h>
#include <node/blockstorage.h>
#include <node/context.h>
#include <txmempool.h>
#include <validation.h>
#include <validationinterface.h>
#include <node/transaction.h>
#include <random.h>
#include <logging.h>
#include <common/args.h>

#include <future>

namespace node {
static TransactionError HandleATMPError(const TxValidationState& state, std::string& err_string_out)
{
    err_string_out = state.ToString();
    if (state.IsInvalid()) {
        if (state.GetResult() == TxValidationResult::TX_MISSING_INPUTS) {
            return TransactionError::MISSING_INPUTS;
        }
        return TransactionError::MEMPOOL_REJECTED;
    } else {
        return TransactionError::MEMPOOL_ERROR;
    }
}

// arg: SpendsHeldTransaction (net_processing.h), the test the stem receive path uses, on this node's pools.
static bool SpendsHeldTransaction(const NodeContext& node, const CTransaction& tx)
{
    if (!node.stempool || !node.connman) return false;
    return ::SpendsHeldTransaction(*node.connman, *node.stempool, *node.mempool, tx);
}

TransactionError BroadcastTransaction(NodeContext& node, const CTransactionRef tx, std::string& err_string, const CAmount& max_tx_fee, bool relay, bool wait_callback, bool from_wallet)
{
    // BroadcastTransaction can be called by either sendrawtransaction RPC or the wallet.
    // chainman, mempool and peerman are initialized before the RPC server and wallet are started
    // and reset after the RPC sever and wallet are stopped.
    assert(node.chainman);
    assert(node.mempool);
    assert(node.peerman);

    std::promise<void> promise;
    uint256 txid = tx->GetHash();
    uint256 wtxid = tx->GetWitnessHash();
    bool callback_set = false;
    bool already_in_mempool = false;  // Track if we already added to regular mempool
    bool held_with_parent = false;    // arg: a wallet send held with the transaction it spends

    {
        LOCK(cs_main);

        // If the transaction is already confirmed in the chain, don't do anything
        // and return early.
        CCoinsViewCache &view = node.chainman->ActiveChainstate().CoinsTip();
        for (size_t o = 0; o < tx->vout.size(); o++) {
            const Coin& existingCoin = view.AccessCoin(COutPoint(txid, o));
            // IsSpent doesn't mean the coin is spent, it means the output doesn't exist.
            // So if the output does exist, then this transaction exists in the chain.
            if (!existingCoin.IsSpent()) return TransactionError::ALREADY_IN_CHAIN;
        }

        if (auto mempool_tx = node.mempool->get(txid); mempool_tx) {
            // There's already a transaction in the mempool with this txid. Don't
            // try to submit this transaction to the mempool (since it'll be
            // rejected as a TX_CONFLICT), but do attempt to reannounce the mempool
            // transaction if relay=true.
            //
            // The mempool transaction may have the same or different witness (and
            // wtxid) as this transaction. Use the mempool's wtxid for reannouncement.
            wtxid = mempool_tx->GetWitnessHash();
            // arg: it is already public. Do not put it through the embargo/stem path
            // below -- reannounce it. Leaving this unset made the Dandelion fallback
            // re-submit it and report txn-already-in-mempool, so submitpackage (which
            // accepts to the mempool first) failed on a default-config node.
            already_in_mempool = true;
        } else if (gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION) && node.stempool && node.stempool->exists(GenTxid::Txid(txid))) {
            // Already in the stempool, so it is not added again.
            LogPrint(BCLog::DANDELION, "BroadcastTransaction: Transaction %s already in stempool\n", txid.ToString());
            // With relay its embargo is re-armed below, and it is offered to a stem destination only when it
            // has no embargo yet: one still in its stem phase is not handed off again, nor is one the embargo pass
            // is publishing or one in the mempool by the time its embargo is recorded. A send from outside the
            // wallet that spends a transaction held for the wallet's resend is refused. Without relay only the
            // hold below follows.
            if (!from_wallet && SpendsHeldTransaction(node, *tx)) {
                LogPrint(BCLog::DANDELION, "BroadcastTransaction: %s spends a transaction held until the wallet's resend; refused\n", txid.ToString());
                return TransactionError::PARENT_HELD;
            }
        } else {
            // Transaction is not already in the mempool.
            if (max_tx_fee > 0) {
                // First, test acceptance and check the fee against the pool the transaction will
                // actually be submitted to. With Dandelion enabled that is the stempool: its
                // acceptance resolves inputs from both pools, so a transaction spending the change
                // of a still-embargoed parent is judged on its merits. Tested against the mempool
                // alone such a transaction came back missing-inputs -- the parent is not there
                // yet -- so every chained spend during an embargo was refused, and the wallet was
                // left holding a transaction it believed it had sent.
                const bool use_stempool{gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION) && node.stempool};
                const MempoolAcceptResult result = use_stempool
                    ? AcceptToMemoryPoolForStempool(node.chainman->ActiveChainstate(), *node.stempool, *node.mempool, tx, /*bypass_limits=*/false, /*test_accept=*/true)
                    : AcceptToMemoryPool(node.chainman->ActiveChainstate(), *node.mempool, tx, /*bypass_limits=*/false, /*test_accept=*/true);
                if (result.m_result_type != MempoolAcceptResult::ResultType::VALID) {
                    return HandleATMPError(result.m_state, err_string);
                } else if (result.m_base_fees.value() > max_tx_fee) {
                    return TransactionError::MAX_FEE_EXCEEDED;
                }
            }
            // arg: a send the wallet does not hold must not wait in the stempool for the wallet's resend,
            // which would never send it. While its parent is held, refuse it before it enters the pool.
            if (!from_wallet && gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION) && SpendsHeldTransaction(node, *tx)) {
                LogPrint(BCLog::DANDELION, "BroadcastTransaction: %s spends a transaction held until the wallet's resend; refused\n", txid.ToString());
                return TransactionError::PARENT_HELD;
            }
            // Try to submit the transaction to the stempool only (if dandelion is enabled);
            if (gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION)) {
                // Only submit if not already in stempool
                if (!node.stempool->exists(GenTxid::Txid(txid))) {
                    // Submit to stempool for Dandelion routing
                    LogPrint(BCLog::DANDELION, "BroadcastTransaction: Dandelion enabled, submitting transaction %s to stempool\n", txid.ToString());
                    const MempoolAcceptResult result = AcceptToMemoryPoolForStempool(node.chainman->ActiveChainstate(), *node.stempool, *node.mempool, tx, /*bypass_limits=*/false);
                    if (result.m_result_type != MempoolAcceptResult::ResultType::VALID) {
                    LogPrint(BCLog::DANDELION, "BroadcastTransaction: Failed to accept transaction %s to stempool: %s\n", 
                             txid.ToString(), result.m_state.ToString());
                    
                    // If it failed due to missing inputs, it might be because the inputs are in mempool
                    // In this case, fall back to regular broadcast
                    if (result.m_state.GetResult() == TxValidationResult::TX_MISSING_INPUTS) {
                        LogPrint(BCLog::DANDELION, "BroadcastTransaction: Transaction %s has inputs in mempool, falling back to regular broadcast\n", 
                                 txid.ToString());
                        // Fall back to regular mempool submission
                        const MempoolAcceptResult mempool_result = node.chainman->ProcessTransaction(tx, /*test_accept=*/ false);
                        if (mempool_result.m_result_type != MempoolAcceptResult::ResultType::VALID) {
                            return HandleATMPError(mempool_result.m_state, err_string);
                        }
                        // Add to unbroadcast for immediate relay
                        if (relay) {
                            node.mempool->AddUnbroadcastTx(txid);
                        }
                        already_in_mempool = true;  // Mark that we've already added to mempool
                    } else {
                        return HandleATMPError(result.m_state, err_string);
                    }
                } else {
                    LogPrint(BCLog::DANDELION, "BroadcastTransaction: Successfully accepted transaction %s to stempool (poolsz %u txn, %u kB)\n",
                             txid.ToString(), node.stempool->size(), node.stempool->DynamicMemoryUsage() / 1000);
                    // Verify the transaction is actually in the stempool
                    if (node.stempool->exists(txid)) {
                        LogPrint(BCLog::DANDELION, "BroadcastTransaction: Verified transaction %s is in stempool\n", txid.ToString());
                    } else {
                        LogPrint(BCLog::DANDELION, "BroadcastTransaction: ERROR - Transaction %s not found in stempool after acceptance!\n", txid.ToString());
                    }
                    // Don't notify wallet here - stempool transactions should remain separate until fluffed
                    }
                }
            } else {
                const MempoolAcceptResult result = node.chainman->ProcessTransaction(tx, /*test_accept=*/ false);
                if (result.m_result_type != MempoolAcceptResult::ResultType::VALID) {
                    return HandleATMPError(result.m_state, err_string);
                }
            }

            // Transaction was accepted to the mempool.

            if (relay && !gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION)) {
                // the mempool tracks locally submitted transactions to make a
                // best-effort of initial broadcast
                // Only add to unbroadcast if not using Dandelion
                node.mempool->AddUnbroadcastTx(txid);
            }

            if (wait_callback) {
                // For transactions broadcast from outside the wallet, make sure
                // that the wallet has been notified of the transaction before
                // continuing.
                //
                // This prevents a race where a user might call sendrawtransaction
                // with a transaction to/from their wallet, immediately call some
                // wallet RPC, and get a stale result because callbacks have not
                // yet been processed.
                CallFunctionInValidationInterfaceQueue([&promise] {
                    promise.set_value();
                });
                callback_set = true;
            }
        }

        // arg: a wallet send that spends a transaction held for the wallet's resend is held with it. A stem
        // destination that has not seen the parent could not accept it, and the resend sends the parent first.
        // Both holds run in this cs_main section with the stempool step, so the refusals above never miss one.
        if (relay && gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION) && !already_in_mempool && SpendsHeldTransaction(node, *tx)) {
            node.connman->holdDandelionTx(txid);
            held_with_parent = true;
        }
        // arg: relay=false relays nothing. The wallet resubmits that way when it is loaded and after some imports,
        // and a stem push or an embargo then would single out this node's transactions. One in the stempool with
        // no embargo and not in the mempool is listed as held, and waits for the wallet's periodic resend.
        if (!relay && gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION) && node.connman && node.stempool &&
            node.stempool->exists(GenTxid::Txid(txid)) && !node.mempool->exists(GenTxid::Txid(txid))) {
            node.connman->holdDandelionTx(txid);
        }
    } // cs_main

    if (callback_set) {
        // Wait until Validation Interface clients have been notified of the
        // transaction entering the mempool.
        promise.get_future().wait();
    }

    if (relay) {
        // arg: skip the embargo/stem path for a transaction already in the mempool -- it
        // is public, so it is reannounced (RelayTransaction below) rather than re-embargoed.
        if (gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION) && !already_in_mempool) {
            // arg: held with its parent under cs_main above: no embargo, no push.
            if (held_with_parent) {
                LogPrint(BCLog::DANDELION, "BroadcastTransaction: %s spends a transaction held in the stempool; holding it with that parent\n", txid.ToString());
                return TransactionError::OK;
            }
            auto current_time = GetTime<std::chrono::milliseconds>();
            std::chrono::microseconds nEmbargo = DandelionEmbargoDeadline(current_time);
            const DandelionEmbargoInsert embargo_insert{node.connman->insertDandelionEmbargo(txid, nEmbargo, *node.mempool)};
            if (embargo_insert == DandelionEmbargoInsert::DECLINED) {
                // arg: the embargo pass is publishing this transaction, or it reached the mempool after the check
                // above. Either way it is public or about to be: nothing is handed to a destination, and no copy is
                // kept, since a copy is released only together with an embargo entry and none was recorded. Unlike a
                // send that finds it in the mempool above, it is not reannounced: whatever put it there announced it.
                return TransactionError::OK;
            }
            // Kept with the transaction so the embargo pass can still fluff it if the stempool
            // loses the entry. See CConnman::m_dandelion_retained.
            node.connman->retainDandelionTx(txid, tx);
            auto embargo_timeout = std::chrono::duration_cast<std::chrono::seconds>(nEmbargo - current_time).count();
            LogPrint(BCLog::DANDELION, "dandeliontx %s embargoed for %d seconds\n", txid.ToString(), embargo_timeout);
            if (embargo_insert == DandelionEmbargoInsert::REARMED) {
                // arg: BIP156 -- "two transactions from the same node take the same network path", so
                // that an adversary sees "one observed message rather than a rich profile of multiple
                // transaction paths". This transaction is still in its stem phase: it was handed to a
                // destination when its embargo began, or found none. Handing it to the current one now
                // would put it on a second stem edge whenever the destination has changed since, and only
                // its originator sends a transaction twice. Its embargo, which each send re-arms above,
                // still fluffs it. A transaction held for the wallet's resend has no embargo entry, so a
                // send by hand still starts its stem phase. DigiByte hands it off again on every send, and
                // the BIP 156 reference on every wallet relay (its raw sends never enter the stem path).
                LogPrint(BCLog::DANDELION, "BroadcastTransaction: %s is already in its stem phase; not handing it to a destination again\n", txid.ToString());
                return TransactionError::OK;
            }
            CInv embargoTx(MSG_DANDELION_TX, txid);
            
            bool pushed = node.connman->localDandelionDestinationPushInventory(embargoTx);
            if (!pushed) {
                // arg: having nowhere to stem to is not a reason to announce. When no destination
                // takes the push -- there is none, or none keeps transaction-relay state and takes
                // transactions -- the transaction stays embargoed in the stempool and
                // fluffs when its timer expires. That is the failsafe BIP156 defines for a stem that
                // dies, and the way its "decays to that of a Bitcoin node without Dandelion support
                // due to the Dandelion transaction embargoes" plays out here. A destination that has
                // not answered the discovery probe still takes the push if it takes transactions, and
                // is sent the transaction as an ordinary one, so a node does not come here just because
                // its destinations do not support Dandelion. The reference implementation has no branch
                // here at all: it returns the failed push and lets the timer fluff the transaction.
                //
                // Announcing immediately would be worst exactly where it happens. An observer
                // watching a poorly connected node sees a transaction with no plausible upstream
                // sender, so that node is unambiguously its source; and the difference in delay
                // tells the observer whether the node currently holds a stem destination.
                LogPrint(BCLog::DANDELION, "BroadcastTransaction: no stem destination for %s; leaving it embargoed to fluff on its timer\n", txid.ToString());
            } else {
                // Push the transaction immediately to the Dandelion destination
                // This ensures it actually propagates during the stem phase
                LogPrint(BCLog::DANDELION, "BroadcastTransaction: DANDELION SUCCESS - Transaction %s queued for stem routing\n", txid.ToString());
                node.peerman->PushDandelionTransaction(txid);
            }
            
            return TransactionError::OK;
        }
        node.peerman->RelayTransaction(txid, wtxid);
    }

    return TransactionError::OK;
}

CTransactionRef GetTransaction(const CBlockIndex* const block_index, const CTxMemPool* const mempool, const uint256& hash, uint256& hashBlock, const BlockManager& blockman)
{
    if (mempool && !block_index) {
        CTransactionRef ptx = mempool->get(hash);
        if (ptx) return ptx;
    }
    if (g_txindex) {
        CTransactionRef tx;
        uint256 block_hash;
        if (g_txindex->FindTx(hash, block_hash, tx)) {
            if (!block_index || block_index->GetBlockHash() == block_hash) {
                // Don't return the transaction if the provided block hash doesn't match.
                // The case where a transaction appears in multiple blocks (e.g. reorgs or
                // BIP30) is handled by the block lookup below.
                hashBlock = block_hash;
                return tx;
            }
        }
    }
    if (block_index) {
        CBlock block;
        if (blockman.ReadBlockFromDisk(block, *block_index)) {
            for (const auto& tx : block.vtx) {
                if (tx->GetHash() == hash) {
                    hashBlock = block_index->GetBlockHash();
                    return tx;
                }
            }
        }
    }
    return nullptr;
}
} // namespace node
