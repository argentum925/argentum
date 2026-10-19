// Copyright (c) 2026 The argentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// arg: a Dandelion stem transaction is held in the stempool until it is confirmed in a block, and
// then leaves the stempool the same way a transaction leaves the mempool -- through removeForBlock
// on block connection. These cases pin that contract:
//
//   * a stem transaction that gets mined is removed from the stempool;
//   * a stem transaction that has not been mined stays in the stempool, even after other blocks
//     connect -- it is not evicted early;
//   * mining a stem parent removes only the parent, because removeForBlock removes the block's
//     transactions and the pool transactions that conflict with them, but not the descendants of a
//     mined transaction; a stem child still under its own embargo stays and is mined in turn;
//   * a policy removal from the stempool (eviction, expiry, a reorg mirror) fires no
//     TransactionRemovedFromMempool signal, while the same removal from the mempool does;
//   * the same removal raises the wallet-only TransactionRemovedFromStempool, once per removed
//     entry, and a mempool removal never raises it;
//   * a refused expiry publish drops a transaction only while the stempool still holds it, so a
//     stem or public child of a parent mined before its embargo ends survives the parent's expiry.
//
// Removal on block connection uses the BLOCK reason, which fires no TransactionRemovedFromMempool
// signal -- correct here, because a wallet learns of the confirmation from BlockConnected, not from
// a stempool eviction.

#include <common/args.h>
#include <common/bloom.h>
#include <consensus/amount.h>
#include <key.h>
#include <net.h>
#include <net_processing.h>
#include <netmessagemaker.h>
#include <node/transaction.h>
#include <policy/feerate.h>
#include <primitives/transaction.h>
#include <protocol.h>
#include <script/standard.h>
#include <span.h>
#include <streams.h>
#include <sync.h>
#include <test/util/logging.h>
#include <test/util/net.h>
#include <test/util/setup_common.h>
#include <test/util/txmempool.h>
#include <timedata.h>
#include <txmempool.h>
#include <uint256.h>
#include <util/error.h>
#include <util/time.h>
#include <validation.h>
#include <validationinterface.h>

#include <boost/test/unit_test.hpp>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <functional>
#include <future>
#include <string>
#include <thread>
#include <vector>

namespace {
/** Records TransactionRemovedFromMempool so a case can assert whether a removal was announced.
 *  The stempool announces none of its removals through it, whatever the reason; the mempool
 *  announces every removal except one for the BLOCK reason. The wallet-only
 *  TransactionRemovedFromStempool is recorded separately. */
struct RemovalTracker final : public CValidationInterface {
    void TransactionRemovedFromMempool(const CTransactionRef& tx, MemPoolRemovalReason reason, uint64_t /*mempool_sequence*/) override
        EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        m_removals.emplace_back(tx->GetHash(), reason);
    }

    void TransactionRemovedFromStempool(const CTransactionRef& tx) override EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        m_stempool_removals.push_back(tx->GetHash());
    }

    int Count(const uint256& txid) EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        int count{0};
        for (const auto& [hash, reason] : m_removals) {
            if (hash == txid) ++count;
        }
        return count;
    }

    int StempoolCount(const uint256& txid) EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        return std::count(m_stempool_removals.begin(), m_stempool_removals.end(), txid);
    }

    Mutex m_mutex;
    std::vector<std::pair<uint256, MemPoolRemovalReason>> m_removals GUARDED_BY(m_mutex);
    std::vector<uint256> m_stempool_removals GUARDED_BY(m_mutex);
};

CMutableTransaction StemSpend(TestChain100Setup& t, const CTransactionRef& input, int input_vout,
                              int input_height, const CKey& signing_key, const CKey& dest_key,
                              CAmount out_amount)
{
    return t.CreateValidMempoolTransaction(
        /*input_transaction=*/input, /*input_vout=*/input_vout, /*input_height=*/input_height,
        /*input_signing_key=*/signing_key,
        /*output_destination=*/GetScriptForDestination(PKHash(dest_key.GetPubKey())),
        /*output_amount=*/out_amount, /*submit=*/false);
}

void AddToStempool(CTxMemPool& stempool, const CTransactionRef& tx)
{
    TestMemPoolEntryHelper entry;
    LOCK2(cs_main, stempool.cs);
    stempool.addUnchecked(entry.FromTx(tx));
}

/** Runs BroadcastTransaction for a wallet transaction on its own thread and parks the call between
 *  its cs_main section and its return. With wait_callback=true the call waits there for the
 *  validation interface queue, and the queue stays blocked until Finish(). The wallet's own calls
 *  pass wait_callback=false; a case passes true only to reach that point. */
class ParkedWalletBroadcast
{
public:
    ParkedWalletBroadcast(node::NodeContext& node, const CTransactionRef& tx, bool relay)
    {
        CallFunctionInValidationInterfaceQueue([gate = m_gate.get_future().share()] { gate.wait(); });
        m_thread = std::thread([this, &node, tx, relay] {
            std::string err_string;
            m_result = node::BroadcastTransaction(node, tx, err_string, /*max_tx_fee=*/0, relay,
                                                  /*wait_callback=*/true, /*from_wallet=*/true);
        });
    }
    ~ParkedWalletBroadcast() { Finish(); }

    /** Unblock the queue, let the call return, and give its result. */
    TransactionError Finish()
    {
        if (m_thread.joinable()) {
            m_gate.set_value();
            m_thread.join();
        }
        return m_result;
    }

private:
    std::promise<void> m_gate;
    std::thread m_thread;
    TransactionError m_result{TransactionError::MEMPOOL_ERROR};
};

bool WaitForStempool(const CTxMemPool& stempool, const uint256& txid)
{
    for (int i = 0; i < 6000; ++i) {
        if (stempool.exists(GenTxid::Txid(txid))) return true;
        UninterruptibleSleep(std::chrono::milliseconds{10});
    }
    return false;
}
} // namespace

BOOST_FIXTURE_TEST_SUITE(dandelion_tests, TestChain100Setup)

// A stem transaction confirmed in a block is removed from the stempool, silently (BLOCK reason).
BOOST_AUTO_TEST_CASE(mined_stem_tx_leaves_the_stempool)
{
    CTxMemPool& stempool = *m_node.stempool;

    CKey key;
    key.MakeNewKey(true);
    // m_coinbase_txns[0] is the regtest block-1 premine (200000 COIN); leave a 1 COIN fee.
    const CMutableTransaction mtx = StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN));
    const CTransactionRef tx = MakeTransactionRef(mtx);
    const uint256 txid = tx->GetHash();

    AddToStempool(stempool, tx);
    BOOST_REQUIRE(stempool.exists(txid));

    auto tracker = std::make_shared<RemovalTracker>();
    RegisterSharedValidationInterface(tracker);

    CreateAndProcessBlock({mtx}, GetScriptForDestination(PKHash(key.GetPubKey())));
    SyncWithValidationInterfaceQueue();

    BOOST_CHECK(!stempool.exists(txid));
    // BLOCK removals fire no signal; the wallet learns of the confirmation from BlockConnected.
    BOOST_CHECK_EQUAL(tracker->Count(txid), 0);

    UnregisterSharedValidationInterface(tracker);
    SyncWithValidationInterfaceQueue();
}

// A stem transaction that is NOT in the connected block stays in the stempool -- it is not evicted
// early, matching how the mempool keeps an unconfirmed transaction.
BOOST_AUTO_TEST_CASE(unmined_stem_tx_stays_in_the_stempool)
{
    CTxMemPool& stempool = *m_node.stempool;

    CKey key;
    key.MakeNewKey(true);
    const CTransactionRef tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN)));
    const uint256 txid = tx->GetHash();

    AddToStempool(stempool, tx);
    BOOST_REQUIRE(stempool.exists(txid));

    // Connect a block that does NOT contain the stem transaction.
    CreateAndProcessBlock({}, GetScriptForDestination(PKHash(key.GetPubKey())));

    BOOST_CHECK(stempool.exists(txid));
}

// Mining a stem parent removes only the parent; a stem child still under its own embargo stays in
// the stempool and is mined in turn. removeForBlock removes the block's transactions and the pool
// transactions that conflict with them, but not the descendants of a mined transaction, so it can
// never strand an unconfirmed child.
BOOST_AUTO_TEST_CASE(mining_a_stem_parent_keeps_the_unmined_child)
{
    CTxMemPool& stempool = *m_node.stempool;

    CKey parent_key;
    parent_key.MakeNewKey(true);
    CKey child_key;
    child_key.MakeNewKey(true);

    const CMutableTransaction parent_mtx = StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, parent_key, CAmount(199999 * COIN));
    const CTransactionRef parent = MakeTransactionRef(parent_mtx);
    const CMutableTransaction child_mtx = StemSpend(*this, parent, 0, 101, parent_key, child_key, CAmount(199998 * COIN));
    const CTransactionRef child = MakeTransactionRef(child_mtx);
    const uint256 parent_txid = parent->GetHash();
    const uint256 child_txid = child->GetHash();

    // Both are valid stem transactions; the stempool-aware coins view resolves the child's input
    // from the stempool copy of the parent.
    AddToStempool(stempool, parent);
    AddToStempool(stempool, child);
    BOOST_REQUIRE(stempool.exists(parent_txid));
    BOOST_REQUIRE(stempool.exists(child_txid));

    // Mine a block with the parent only.
    CreateAndProcessBlock({parent_mtx}, GetScriptForDestination(PKHash(parent_key.GetPubKey())));

    BOOST_CHECK(!stempool.exists(parent_txid));
    // The child is still an unconfirmed stem transaction.
    BOOST_CHECK(stempool.exists(child_txid));

    // Mine the child in the next block; now it too leaves the stempool.
    CreateAndProcessBlock({child_mtx}, GetScriptForDestination(PKHash(child_key.GetPubKey())));
    BOOST_CHECK(!stempool.exists(child_txid));
}

// A policy removal from the stempool must not announce. Unlike a BLOCK removal, reasons such as
// REORG, EXPIRY and SIZELIMIT fire TransactionRemovedFromMempool, and an embargoed transaction's
// removal would name it to the wallet and ZMQ subscribers while the stem phase is still hiding its
// origin. The mempool arm of the same removal is the control: it proves the tracker observes the
// signal when it does fire.
BOOST_AUTO_TEST_CASE(stempool_policy_removal_is_silent)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;

    CKey stem_key;
    stem_key.MakeNewKey(true);
    CKey public_key;
    public_key.MakeNewKey(true);
    const CTransactionRef stem_tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, stem_key, CAmount(199999 * COIN)));
    // The control spends a different coinbase; addUnchecked does not validate, so its immaturity
    // does not matter here.
    const CTransactionRef public_tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[1], 0, 1, coinbaseKey, public_key, CAmount(199999 * COIN)));
    const uint256 stem_txid = stem_tx->GetHash();
    const uint256 public_txid = public_tx->GetHash();

    AddToStempool(stempool, stem_tx);
    {
        TestMemPoolEntryHelper entry;
        LOCK2(cs_main, mempool.cs);
        mempool.addUnchecked(entry.FromTx(public_tx));
    }
    BOOST_REQUIRE(stempool.exists(stem_txid));
    BOOST_REQUIRE(mempool.exists(public_txid));

    auto tracker = std::make_shared<RemovalTracker>();
    RegisterSharedValidationInterface(tracker);

    // The same removal the reorg mirror performs, on each pool.
    {
        LOCK2(cs_main, stempool.cs);
        stempool.removeRecursive(*stem_tx, MemPoolRemovalReason::REORG);
    }
    {
        LOCK2(cs_main, mempool.cs);
        mempool.removeRecursive(*public_tx, MemPoolRemovalReason::REORG);
    }
    SyncWithValidationInterfaceQueue();

    BOOST_CHECK(!stempool.exists(stem_txid));
    BOOST_CHECK(!mempool.exists(public_txid));
    // Control: the mempool announces its policy removal.
    BOOST_CHECK_EQUAL(tracker->Count(public_txid), 1);
    // The stempool does not.
    BOOST_CHECK_EQUAL(tracker->Count(stem_txid), 0);

    UnregisterSharedValidationInterface(tracker);
    SyncWithValidationInterfaceQueue();
}

// The wallet-only notice. Every policy removal from the stempool raises
// TransactionRemovedFromStempool, once per removed entry -- so a stem child taken out with its
// parent is covered too -- and never TransactionRemovedFromMempool. The mempool twin is the
// control in both directions: it raises TransactionRemovedFromMempool and never the stempool
// notice. A BLOCK removal raises neither, as for the mempool: the wallet learns of a confirmation
// from the block.
BOOST_AUTO_TEST_CASE(stempool_removal_notifies_the_wallet_only)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;

    CKey key;
    key.MakeNewKey(true);
    CKey child_key;
    child_key.MakeNewKey(true);

    auto tracker = std::make_shared<RemovalTracker>();
    RegisterSharedValidationInterface(tracker);

    // addUnchecked does not validate, so the amounts and the coinbases' maturity do not matter.
    int coin{0};
    for (const MemPoolRemovalReason reason : {MemPoolRemovalReason::EXPIRY, MemPoolRemovalReason::SIZELIMIT,
                                              MemPoolRemovalReason::REORG, MemPoolRemovalReason::CONFLICT,
                                              MemPoolRemovalReason::BLOCK}) {
        const CTransactionRef stem_tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[coin], 0, coin, coinbaseKey, key, CAmount(1 * COIN)));
        const CTransactionRef stem_child = MakeTransactionRef(StemSpend(*this, stem_tx, 0, coin, key, child_key, CAmount(COIN / 2)));
        ++coin;
        const CTransactionRef public_tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[coin], 0, coin, coinbaseKey, key, CAmount(1 * COIN)));
        ++coin;

        AddToStempool(stempool, stem_tx);
        AddToStempool(stempool, stem_child);
        {
            TestMemPoolEntryHelper entry;
            LOCK2(cs_main, mempool.cs);
            mempool.addUnchecked(entry.FromTx(public_tx));
        }
        {
            LOCK2(cs_main, stempool.cs);
            stempool.removeRecursive(*stem_tx, reason);
        }
        {
            LOCK2(cs_main, mempool.cs);
            mempool.removeRecursive(*public_tx, reason);
        }
        SyncWithValidationInterfaceQueue();

        BOOST_CHECK(!stempool.exists(stem_tx->GetHash()));
        BOOST_CHECK(!stempool.exists(stem_child->GetHash()));
        BOOST_CHECK(!mempool.exists(public_tx->GetHash()));
        const int announced{reason == MemPoolRemovalReason::BLOCK ? 0 : 1};
        BOOST_CHECK_EQUAL(tracker->StempoolCount(stem_tx->GetHash()), announced);
        BOOST_CHECK_EQUAL(tracker->StempoolCount(stem_child->GetHash()), announced);
        BOOST_CHECK_EQUAL(tracker->Count(stem_tx->GetHash()), 0);
        BOOST_CHECK_EQUAL(tracker->Count(stem_child->GetHash()), 0);
        BOOST_CHECK_EQUAL(tracker->Count(public_tx->GetHash()), announced);
        BOOST_CHECK_EQUAL(tracker->StempoolCount(public_tx->GetHash()), 0);
    }

    UnregisterSharedValidationInterface(tracker);
    SyncWithValidationInterfaceQueue();
}

// A stem transaction whose embargo expires but whose mempool acceptance FAILS is dropped from the
// stempool, while the stempool still holds it. Its embargo entry is consumed, so it can never fluff again; keeping it would only let
// it answer dandelion getdata and admit stem children that can never be accepted themselves. Like
// every stempool removal the drop raises no public notification, only the wallet's own notice. The
// valid twin is the control: its fluff succeeds, it enters the mempool, and it STAYS in the
// stempool -- the superset is preserved.
BOOST_AUTO_TEST_CASE(rejected_fluff_is_dropped_from_the_stempool)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    // The control: a valid stem transaction.
    CKey key;
    key.MakeNewKey(true);
    const CTransactionRef good_tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN)));

    // The subject: spends an output that does not exist, so mempool acceptance must fail.
    CMutableTransaction bad_mtx;
    bad_mtx.vin.resize(1);
    bad_mtx.vin[0].prevout = COutPoint(uint256S("0x01"), 0);
    bad_mtx.vin[0].scriptSig = CScript() << OP_TRUE;
    bad_mtx.vout.resize(1);
    bad_mtx.vout[0].nValue = 1 * COIN;
    bad_mtx.vout[0].scriptPubKey = CScript() << OP_TRUE;
    const CTransactionRef bad_tx = MakeTransactionRef(bad_mtx);

    AddToStempool(stempool, good_tx);
    AddToStempool(stempool, bad_tx);
    {
        LOCK(connman.m_dandelion_embargo_mutex);
        connman.mDandelionEmbargo[good_tx->GetHash()] = std::chrono::microseconds{1};
        connman.mDandelionEmbargo[bad_tx->GetHash()] = std::chrono::microseconds{1};
    }

    auto tracker = std::make_shared<RemovalTracker>();
    RegisterSharedValidationInterface(tracker);

    m_node.peerman->CheckDandelionEmbargoes();
    SyncWithValidationInterfaceQueue();

    // Control: the valid transaction fluffed into the mempool and remains a stempool member.
    BOOST_CHECK(mempool.exists(good_tx->GetHash()));
    BOOST_CHECK(stempool.exists(good_tx->GetHash()));
    // The rejected transaction is dropped from the stempool: no public notification, and the
    // wallet's own notice once. The twin that fluffed stays in the stempool, so it raises neither.
    BOOST_CHECK(!mempool.exists(bad_tx->GetHash()));
    BOOST_CHECK(!stempool.exists(bad_tx->GetHash()));
    BOOST_CHECK_EQUAL(tracker->Count(bad_tx->GetHash()), 0);
    BOOST_CHECK_EQUAL(tracker->StempoolCount(bad_tx->GetHash()), 1);
    BOOST_CHECK_EQUAL(tracker->StempoolCount(good_tx->GetHash()), 0);
    // Both embargo entries were consumed, and neither transaction is still marked as being published: the accepted
    // one and the one refused as nonstandard each took the mark off.
    {
        LOCK(connman.m_dandelion_embargo_mutex);
        BOOST_CHECK(connman.mDandelionEmbargo.empty());
        BOOST_CHECK(connman.m_dandelion_publishing.empty());
    }
    // A send that lands after the publish finds the transaction in the mempool and records nothing.
    std::chrono::microseconds later{GetTime<std::chrono::microseconds>() + std::chrono::hours{1}};
    BOOST_CHECK(connman.insertDandelionEmbargo(good_tx->GetHash(), later, mempool) == DandelionEmbargoInsert::DECLINED);
    BOOST_CHECK(!connman.isTxDandelionEmbargoed(good_tx->GetHash()));

    UnregisterSharedValidationInterface(tracker);
    SyncWithValidationInterfaceQueue();
}

BOOST_AUTO_TEST_CASE(a_tx_being_published_takes_no_new_embargo_or_hold)
{
    CTxMemPool& mempool = *m_node.mempool;
    CConnman& connman = *m_node.connman;
    const uint256 hash{uint256S("0x02")};
    std::chrono::microseconds deadline{GetTime<std::chrono::microseconds>() + std::chrono::hours{1}};

    // The embargo pass has ended this transaction's embargo and is publishing it.
    WITH_LOCK(connman.m_dandelion_embargo_mutex, connman.m_dandelion_publishing.insert(hash));
    // A send with relay records no embargo, and a resubmit without relay does not hold it.
    BOOST_CHECK(connman.insertDandelionEmbargo(hash, deadline, mempool) == DandelionEmbargoInsert::DECLINED);
    BOOST_CHECK(!connman.isTxDandelionEmbargoed(hash));
    connman.holdDandelionTx(hash);
    BOOST_CHECK(!connman.isDandelionHeld(hash));

    // Control: once its publish is finished, the same calls record as before.
    WITH_LOCK(connman.m_dandelion_embargo_mutex, connman.m_dandelion_publishing.erase(hash));
    BOOST_CHECK(connman.insertDandelionEmbargo(hash, deadline, mempool) == DandelionEmbargoInsert::NEW);
    BOOST_CHECK(connman.insertDandelionEmbargo(hash, deadline, mempool) == DandelionEmbargoInsert::REARMED);
    BOOST_CHECK(connman.isTxDandelionEmbargoed(hash));
}

BOOST_AUTO_TEST_CASE(a_conflicting_fluff_is_dropped_and_unmarked)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key_a, key_b;
    key_a.MakeNewKey(true);
    key_b.MakeNewKey(true);
    // Two spends of the same coin: the public one is in the mempool, the stem one's embargo has ended.
    const CTransactionRef public_tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key_a, CAmount(199999 * COIN)));
    const CTransactionRef stem_tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key_b, CAmount(199998 * COIN)));
    {
        LOCK(cs_main);
        BOOST_REQUIRE(AcceptToMemoryPool(m_node.chainman->ActiveChainstate(), mempool, public_tx, /*bypass_limits=*/false).m_result_type == MempoolAcceptResult::ResultType::VALID);
    }
    AddToStempool(stempool, stem_tx);
    WITH_LOCK(connman.m_dandelion_embargo_mutex, connman.mDandelionEmbargo[stem_tx->GetHash()] = std::chrono::microseconds{1});

    m_node.peerman->CheckDandelionEmbargoes();
    SyncWithValidationInterfaceQueue();

    // The conflict is not the same transaction, so its publish fails and it is dropped; the mark comes off with it.
    BOOST_CHECK(mempool.exists(public_tx->GetHash()));
    BOOST_CHECK(!mempool.exists(stem_tx->GetHash()));
    BOOST_CHECK(!stempool.exists(stem_tx->GetHash()));
    LOCK(connman.m_dandelion_embargo_mutex);
    BOOST_CHECK(connman.mDandelionEmbargo.empty());
    BOOST_CHECK(connman.m_dandelion_publishing.empty());
}

BOOST_AUTO_TEST_CASE(a_deferred_child_keeps_an_embargo_and_loses_its_mark)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key;
    key.MakeNewKey(true);
    // The parent's embargo still runs; the child's has ended, so its publish waits for the parent.
    const CTransactionRef parent = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN)));
    const CTransactionRef child = MakeTransactionRef(StemSpend(*this, parent, 0, 0, key, key, CAmount(199998 * COIN)));
    AddToStempool(stempool, parent);
    AddToStempool(stempool, child);
    {
        LOCK(connman.m_dandelion_embargo_mutex);
        connman.mDandelionEmbargo[parent->GetHash()] = GetTime<std::chrono::microseconds>() + std::chrono::hours{1};
        connman.mDandelionEmbargo[child->GetHash()] = std::chrono::microseconds{1};
    }

    m_node.peerman->CheckDandelionEmbargoes();
    SyncWithValidationInterfaceQueue();

    // The child is deferred: still in the stempool, under a new embargo, and no longer marked.
    BOOST_CHECK(!mempool.exists(child->GetHash()));
    BOOST_CHECK(stempool.exists(child->GetHash()));
    BOOST_CHECK(connman.isTxDandelionEmbargoed(child->GetHash()));
    LOCK(connman.m_dandelion_embargo_mutex);
    BOOST_CHECK(connman.m_dandelion_publishing.empty());
}

BOOST_AUTO_TEST_CASE(an_orphan_fluff_is_dropped_and_unmarked)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key;
    key.MakeNewKey(true);
    // The parent is in no pool and no block and has no embargo, so the child's missing input cannot arrive: its
    // publish ends in the pass's final drop, not in the deferral.
    const CTransactionRef parent = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN)));
    const CTransactionRef orphan = MakeTransactionRef(StemSpend(*this, parent, 0, 0, key, key, CAmount(199998 * COIN)));
    AddToStempool(stempool, orphan);
    WITH_LOCK(connman.m_dandelion_embargo_mutex, connman.mDandelionEmbargo[orphan->GetHash()] = std::chrono::microseconds{1});

    m_node.peerman->CheckDandelionEmbargoes();
    SyncWithValidationInterfaceQueue();

    BOOST_CHECK(!mempool.exists(orphan->GetHash()));
    BOOST_CHECK(!stempool.exists(orphan->GetHash()));
    LOCK(connman.m_dandelion_embargo_mutex);
    BOOST_CHECK(connman.mDandelionEmbargo.empty());
    BOOST_CHECK(connman.m_dandelion_publishing.empty());
}

// arg: RelayDandelionTransaction's fluff branch must obey the same COPY-SOURCE rule as the
// expiry fluff in CheckDandelionEmbargoes -- which bytes may be fluffed, given the state the
// stempool is in when the roll says fluff:
//   * entry present -> fluff it into the mempool (the everyday path);
//   * entry lost but a copy retained -> fluff the retained copy, never dereference the miss;
//   * entry lost and nothing retained -> deliver nothing, and survive.
// The REJECTION axis (what happens when the fluff's mempool acceptance fails) is deliberately
// not pinned here: the two paths diverge there today and that disposition is an open item of
// its own; asserting today's behavior would enshrine it.
// -dandelionfluff=100 pins the probabilistic roll so the branch under test is the one taken.
BOOST_AUTO_TEST_CASE(fluff_survives_a_stempool_miss_and_uses_the_retained_copy)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    gArgs.ForceSetArg("-dandelionfluff", "100");

    // Blocks 2+ pay the flat 3-coin regtest subsidy, and regtest coinbase maturity is 100
    // from genesis, so coinbases past block 1 need extra depth before they can be spent.
    mineBlocks(5);

    CKey dest;
    dest.MakeNewKey(true);
    const CTransactionRef in_stempool = MakeTransactionRef(
        StemSpend(*this, m_coinbase_txns[1], 0, 2, coinbaseKey, dest, CAmount(2 * COIN)));
    const CTransactionRef retained_only = MakeTransactionRef(
        StemSpend(*this, m_coinbase_txns[2], 0, 3, coinbaseKey, dest, CAmount(2 * COIN)));
    const CTransactionRef lost_entirely = MakeTransactionRef(
        StemSpend(*this, m_coinbase_txns[3], 0, 4, coinbaseKey, dest, CAmount(2 * COIN)));

    AddToStempool(stempool, in_stempool);
    connman.retainDandelionTx(retained_only->GetHash(), retained_only);

    // Present in the stempool: the everyday fluff. The stempool keeps its entry -- fluffing
    // must not break the stempool-superset rule.
    WITH_LOCK(::cs_main, m_node.peerman->RelayDandelionTransaction(*in_stempool, /*pfrom=*/nullptr));
    BOOST_CHECK(mempool.exists(in_stempool->GetHash()));
    BOOST_CHECK(stempool.exists(in_stempool->GetHash()));

    // Lost from the stempool, copy retained: the retained copy fluffs. Mempool acceptance
    // re-adds it to the stempool (superset rule), and the retained entry survives -- releasing
    // it belongs to the embargo sweep, not the fluff branch.
    WITH_LOCK(::cs_main, m_node.peerman->RelayDandelionTransaction(*retained_only, /*pfrom=*/nullptr));
    BOOST_CHECK(mempool.exists(retained_only->GetHash()));
    BOOST_CHECK(stempool.exists(retained_only->GetHash()));
    {
        LOCK(connman.m_dandelion_embargo_mutex);
        BOOST_CHECK(connman.m_dandelion_retained.count(retained_only->GetHash()) == 1);
    }

    // Lost and never retained: nothing delivered, and the node survives.
    WITH_LOCK(::cs_main, m_node.peerman->RelayDandelionTransaction(*lost_entirely, /*pfrom=*/nullptr));
    BOOST_CHECK(!mempool.exists(lost_entirely->GetHash()));

    gArgs.ForceSetArg("-dandelionfluff", strprintf("%d", DANDELION_FLUFF));
}

// arg: a relay-path fluff whose mempool acceptance FAILS is not the transaction's end of
// life -- its embargo timer is still pending and the expiry pass owns the permanent
// disposition. The failed fluff must say so in the log, deliver nothing, and leave the
// stempool entry alone (contrast the expiry fluff, which drops a rejected transaction
// because its embargo is consumed).
BOOST_AUTO_TEST_CASE(rejected_relay_fluff_leaves_the_embargoed_tx_alone)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;

    gArgs.ForceSetArg("-dandelionfluff", "100");

    // Spends an output that does not exist, so mempool acceptance must fail.
    CMutableTransaction bad_mtx;
    bad_mtx.vin.resize(1);
    bad_mtx.vin[0].prevout = COutPoint(uint256S("0x02"), 0);
    bad_mtx.vin[0].scriptSig = CScript() << OP_TRUE;
    bad_mtx.vout.resize(1);
    bad_mtx.vout[0].nValue = 1 * COIN;
    bad_mtx.vout[0].scriptPubKey = CScript() << OP_TRUE;
    const CTransactionRef bad_tx = MakeTransactionRef(bad_mtx);
    AddToStempool(stempool, bad_tx);

    {
        ASSERT_DEBUG_LOG("leaving it embargoed");
        WITH_LOCK(::cs_main, m_node.peerman->RelayDandelionTransaction(*bad_tx, /*pfrom=*/nullptr));
    }
    BOOST_CHECK(!mempool.exists(bad_tx->GetHash()));
    // Mid-embargo, a failed fluff must NOT drop the stempool entry.
    BOOST_CHECK(stempool.exists(bad_tx->GetHash()));

    gArgs.ForceSetArg("-dandelionfluff", strprintf("%d", DANDELION_FLUFF));
}

// arg: BroadcastTransaction refuses, under cs_main, a spend of a transaction held for the wallet's
// resend when the wallet did not send that spend. So it must list a transaction as held in the
// same cs_main section that puts it in the stempool: listed later, a spend that arrives in
// between is accepted and then waits for a resend that never sends it. Each case parks the
// listing call just after its cs_main section and sends such a spend meanwhile.
BOOST_AUTO_TEST_CASE(resubmit_without_relay_is_listed_as_held_under_cs_main)
{
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key;
    key.MakeNewKey(true);
    // "parent" is the wallet's, resubmitted without relay as at wallet load. "raw" spends it and
    // comes from another sender, as sendrawtransaction does.
    const CTransactionRef parent = MakeTransactionRef(
        StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN)));
    const CTransactionRef raw = MakeTransactionRef(
        StemSpend(*this, parent, 0, 0, key, key, CAmount(199998 * COIN)));

    ParkedWalletBroadcast resubmit{m_node, parent, /*relay=*/false};
    BOOST_REQUIRE(WaitForStempool(stempool, parent->GetHash()));

    std::string err_string;
    const TransactionError raw_result = node::BroadcastTransaction(
        m_node, raw, err_string, /*max_tx_fee=*/0, /*relay=*/true, /*wait_callback=*/false);
    BOOST_CHECK_MESSAGE(raw_result == TransactionError::PARENT_HELD, TransactionErrorString(raw_result).original);
    BOOST_CHECK(!stempool.exists(GenTxid::Txid(raw->GetHash())));

    BOOST_CHECK(resubmit.Finish() == TransactionError::OK);
    BOOST_CHECK(connman.isDandelionHeld(parent->GetHash()));
    BOOST_CHECK(!connman.isTxDandelionEmbargoed(parent->GetHash()));
    SyncWithValidationInterfaceQueue();
}

BOOST_AUTO_TEST_CASE(wallet_spend_of_a_held_tx_is_listed_as_held_under_cs_main)
{
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key;
    key.MakeNewKey(true);
    // "parent" is held for the wallet's resend. "child" is a wallet send that spends it, so it is
    // held with it. "raw" spends "child" and comes from another sender.
    const CTransactionRef parent = MakeTransactionRef(
        StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN)));
    const CTransactionRef child = MakeTransactionRef(
        StemSpend(*this, parent, 0, 0, key, key, CAmount(199998 * COIN)));
    const CTransactionRef raw = MakeTransactionRef(
        StemSpend(*this, child, 0, 0, key, key, CAmount(199997 * COIN)));

    std::string err_string;
    BOOST_REQUIRE(node::BroadcastTransaction(m_node, parent, err_string, /*max_tx_fee=*/0, /*relay=*/false,
                                             /*wait_callback=*/false, /*from_wallet=*/true) == TransactionError::OK);
    BOOST_REQUIRE(connman.isDandelionHeld(parent->GetHash()));

    ParkedWalletBroadcast send{m_node, child, /*relay=*/true};
    BOOST_REQUIRE(WaitForStempool(stempool, child->GetHash()));

    const TransactionError raw_result = node::BroadcastTransaction(
        m_node, raw, err_string, /*max_tx_fee=*/0, /*relay=*/true, /*wait_callback=*/false);
    BOOST_CHECK_MESSAGE(raw_result == TransactionError::PARENT_HELD, TransactionErrorString(raw_result).original);
    BOOST_CHECK(!stempool.exists(GenTxid::Txid(raw->GetHash())));

    BOOST_CHECK(send.Finish() == TransactionError::OK);
    BOOST_CHECK(connman.isDandelionHeld(child->GetHash()));
    BOOST_CHECK(!connman.isTxDandelionEmbargoed(child->GetHash()));
    SyncWithValidationInterfaceQueue();
}

// A fully-connected peer registered with the fixture's peer manager, so the Dandelion routing
// code sees a CNode* and its Peer. The connman owns it after AddTestNode and deletes it in
// StopNodes().
static CNode* MakeConnectedNode(PeerManager& peerman, ConnmanTestMsg& connman, NodeId id,
                                ConnectionType conn_type)
{
    in_addr raw;
    raw.s_addr = 0xa0b0c001 + static_cast<uint32_t>(id);
    CNode* node = new CNode{id, /*sock=*/nullptr, CAddress{CService{raw, 7777}, NODE_NETWORK},
                            /*nKeyedNetGroupIn=*/0, /*nLocalHostNonceIn=*/0, CAddress(),
                            /*addrNameIn=*/"", conn_type, /*inbound_onion=*/false};
    node->SetCommonVersion(PROTOCOL_VERSION);
    peerman.InitializeNode(*node, ServiceFlags(NODE_NETWORK | NODE_WITNESS));
    node->fSuccessfullyConnected = true;
    connman.AddTestNode(*node);
    return node;
}

// StopNodes deletes every peer at shutdown, including peers parked in m_nodes_disconnected. The
// Dandelion routing tables hold raw CNode*, so StopNodes must empty them as well; if it did not, a
// later origination push (the wallet's resend still runs on the scheduler) would read a deleted
// peer. Every check reads a size or a pointer value, never a peer, and the checks come before the
// push, so a run against a StopNodes that leaves the tables reads no freed memory.
BOOST_AUTO_TEST_CASE(stopnodes_clears_the_dandelion_routing_tables)
{
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* inbound = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::INBOUND);
    CNode* active = MakeConnectedNode(peerman, connman, /*id=*/1, ConnectionType::OUTBOUND_FULL_RELAY);
    CNode* parked = MakeConnectedNode(peerman, connman, /*id=*/2, ConnectionType::OUTBOUND_FULL_RELAY);
    connman.AddDandelionInboundTest(inbound);
    connman.AddDandelionOutboundTest(active);
    connman.AddDandelionOutboundTest(parked);
    connman.DandelionShuffleTest();

    // Park one destination the way a peer still in use elsewhere is parked: DisconnectNodes moves it
    // to m_nodes_disconnected and keeps its routing entries until it is deleted. Two references,
    // because DisconnectNodes drops one.
    parked->AddRef();
    parked->AddRef();
    parked->fDisconnect = true;
    connman.DisconnectNodesTest();
    const std::vector<CNode*> destinations{connman.getAllDandelionDestinations()};
    BOOST_REQUIRE_EQUAL(destinations.size(), 2U);
    BOOST_REQUIRE(std::count(destinations.begin(), destinations.end(), parked) == 1);
    BOOST_REQUIRE_EQUAL(connman.DandelionOutboundCountTest(), 2U);
    BOOST_REQUIRE_EQUAL(connman.DandelionInboundCountTest(), 1U);
    BOOST_REQUIRE_EQUAL(connman.DandelionRouteCountTest(), 1U);
    BOOST_REQUIRE(connman.isLocalDandelionDestinationSet());

    connman.StopNodes();

    BOOST_CHECK_EQUAL(connman.DandelionOutboundCountTest(), 0U);
    BOOST_CHECK_EQUAL(connman.DandelionInboundCountTest(), 0U);
    BOOST_CHECK_EQUAL(connman.DandelionRouteCountTest(), 0U);
    BOOST_REQUIRE(connman.getAllDandelionDestinations().empty());
    BOOST_REQUIRE(!connman.isLocalDandelionDestinationSet());

    // With every table empty, the origination push finds no destination.
    BOOST_CHECK(!connman.localDandelionDestinationPushInventory(CInv(MSG_DANDELION_TX, uint256S("0x5b"))));
}

// DeleteNode refuses to free a peer that any Dandelion table still names. The check behind it counts a peer as named
// in each table, and on both sides of a route, and does not count a peer that no table names.
BOOST_AUTO_TEST_CASE(dandelion_tables_hold_a_peer_named_in_any_table)
{
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* unnamed = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::INBOUND);
    CNode* inbound = MakeConnectedNode(peerman, connman, /*id=*/1, ConnectionType::INBOUND);
    CNode* outbound = MakeConnectedNode(peerman, connman, /*id=*/2, ConnectionType::OUTBOUND_FULL_RELAY);
    CNode* destination = MakeConnectedNode(peerman, connman, /*id=*/3, ConnectionType::OUTBOUND_FULL_RELAY);
    CNode* route_from = MakeConnectedNode(peerman, connman, /*id=*/4, ConnectionType::INBOUND);
    CNode* route_to = MakeConnectedNode(peerman, connman, /*id=*/5, ConnectionType::OUTBOUND_FULL_RELAY);
    CNode* origination = MakeConnectedNode(peerman, connman, /*id=*/6, ConnectionType::OUTBOUND_FULL_RELAY);
    BOOST_CHECK(!connman.DandelionTablesHoldTest(inbound));

    connman.AddDandelionInboundTest(inbound);
    connman.AddDandelionOutboundTest(outbound);
    connman.AddDandelionDestinationTest(destination);
    connman.AddDandelionRouteTest(route_from, route_to);
    connman.SetLocalDandelionDestinationTest(origination);
    for (CNode* named : {inbound, outbound, destination, route_from, route_to, origination}) {
        BOOST_CHECK_MESSAGE(connman.DandelionTablesHoldTest(named), "peer " << named->GetId() << " is named but not held");
    }
    BOOST_CHECK(!connman.DandelionTablesHoldTest(unnamed));
}

// ClearTestNodes frees the test peers, so it empties the Dandelion tables first, as StopNodes does; otherwise the
// tables would name freed peers until the fixture's StopNodes clears them.
BOOST_AUTO_TEST_CASE(clear_test_nodes_empties_the_dandelion_tables)
{
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* inbound = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::INBOUND);
    CNode* outbound = MakeConnectedNode(peerman, connman, /*id=*/1, ConnectionType::OUTBOUND_FULL_RELAY);
    connman.AddDandelionInboundTest(inbound);
    connman.AddDandelionOutboundTest(outbound);
    connman.AddDandelionDestinationTest(outbound);
    connman.AddDandelionRouteTest(inbound, outbound);
    connman.SetLocalDandelionDestinationTest(outbound);

    peerman.FinalizeNode(*inbound);
    peerman.FinalizeNode(*outbound);
    connman.ClearTestNodes();

    BOOST_CHECK_EQUAL(connman.DandelionInboundCountTest(), 0U);
    BOOST_CHECK_EQUAL(connman.DandelionOutboundCountTest(), 0U);
    BOOST_CHECK(connman.getAllDandelionDestinations().empty());
    BOOST_CHECK_EQUAL(connman.DandelionRouteCountTest(), 0U);
    BOOST_CHECK(!connman.isLocalDandelionDestinationSet());
}

// A probe answer over an ephemeral outbound connection (addr-fetch, feeler) must not put the peer in the pool the
// shuffle draws stem destinations from. Only manual and full-relay outbound peers belong there, as at connect time;
// otherwise a transaction could be routed to a connection that exists to ask one question and then drop.
BOOST_AUTO_TEST_CASE(discovery_over_an_ephemeral_outbound_stays_out_of_the_pool)
{
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* ephemeral = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::ADDR_FETCH);
    CNode* full = MakeConnectedNode(peerman, connman, /*id=*/1, ConnectionType::OUTBOUND_FULL_RELAY);

    // The ephemeral peer answers the discovery probe: it joins no Dandelion table.
    connman.AddDandelionDestination(ephemeral);
    BOOST_CHECK_EQUAL(connman.DandelionOutboundCountTest(), 0U);
    BOOST_CHECK(!connman.DandelionTablesHoldTest(ephemeral));

    // Control: a full-relay outbound peer answering the same probe does join the pool and takes a slot.
    connman.AddDandelionDestination(full);
    BOOST_CHECK_EQUAL(connman.DandelionOutboundCountTest(), 1U);
    BOOST_CHECK(connman.DandelionTablesHoldTest(full));
}

// arg: a stem destination that does not support Dandelion -- it has not answered the discovery
// probe -- cannot take a Dandelion transaction, so SendMessages sends it each stem transaction
// itself, as an ordinary "tx": BIP 156's worst case, in which "transactions make at least one hop
// before diffusing". It sends nothing when the destination asked for no transactions or cannot
// parse the transaction's witness -- the transaction then waits out its embargo -- or when the
// stempool no longer holds the transaction. In each case below, the only stem destination is an
// outbound full-relay peer that has finished its handshake and has not answered the probe, unless
// the case makes it answer first, and a stem transaction is queued for it as a relayed one is.
// What SendMessages sends that peer is read through the -capturemessages hook, as net_tests.cpp
// reads it.
namespace {
/** Records the messages that PushMessage sends while it lives. The hook is a global, so the
 *  destructor puts the previous one back, and no later case can reach this object through it. */
class SentMessages
{
public:
    SentMessages() : m_saved{CaptureMessage}
    {
        CaptureMessage = [this](const CAddress& addr, const std::string& msg_type, Span<const unsigned char> data, bool is_incoming) {
            if (is_incoming) return;
            LOCK(m_mutex);
            m_sent.push_back({addr, msg_type, std::vector<unsigned char>(data.begin(), data.end())});
        };
        gArgs.ForceSetArg("-capturemessages", "1");
    }
    ~SentMessages()
    {
        gArgs.ForceSetArg("-capturemessages", "0");
        CaptureMessage = m_saved;
    }
    SentMessages(const SentMessages&) = delete;
    SentMessages& operator=(const SentMessages&) = delete;

    /** The payloads of the messages of this type sent to this peer, in the order they were sent. */
    std::vector<std::vector<unsigned char>> Payloads(const CNode& peer, const std::string& msg_type) const
        EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        std::vector<std::vector<unsigned char>> payloads;
        for (const Sent& sent : m_sent) {
            if (sent.to == peer.addr && sent.msg_type == msg_type) payloads.push_back(sent.payload);
        }
        return payloads;
    }

private:
    struct Sent {
        CService to;
        std::string msg_type;
        std::vector<unsigned char> payload;
    };
    const decltype(CaptureMessage) m_saved;
    mutable Mutex m_mutex;
    std::vector<Sent> m_sent GUARDED_BY(m_mutex);
};

/** Counts the debug-log lines that contain a message while it lives. Unlike ASSERT_DEBUG_LOG it
 *  never throws, so a case can also check that a line is absent, and a missing line fails one
 *  check instead of throwing from a destructor. */
class LogLineCounter
{
public:
    explicit LogLineCounter(std::string message)
        : m_helper{std::move(message), [this](const std::string* line) {
              if (line) ++m_count;
              return false;
          }}
    {
    }
    LogLineCounter(const LogLineCounter&) = delete;
    LogLineCounter& operator=(const LogLineCounter&) = delete;

    int Count() const { return m_count.load(); }

private:
    std::atomic<int> m_count{0};
    DebugLogHelper m_helper;
};

/** A stem transaction that the stempool holds without validating it. A witness makes its wtxid
 *  differ from its txid. */
CTransactionRef StemTx(const char* prevout_hash, bool with_witness)
{
    CMutableTransaction mtx;
    mtx.vin.resize(1);
    mtx.vin[0].prevout = COutPoint(uint256S(prevout_hash), 0);
    if (with_witness) mtx.vin[0].scriptWitness.stack.emplace_back(33, uint8_t{0x02});
    mtx.vout.resize(1);
    mtx.vout[0].nValue = 1 * COIN;
    mtx.vout[0].scriptPubKey = CScript() << OP_TRUE;
    return MakeTransactionRef(mtx);
}

/** Reads a captured "tx" payload as the peer reads it: with the witness when the peer takes
 *  witness data, and in the basic format alone when it is a legacy peer. The payload must hold one
 *  whole transaction. */
CTransactionRef ParseTx(const std::vector<unsigned char>& payload, bool reads_witness)
{
    CDataStream stream{payload, SER_NETWORK, PROTOCOL_VERSION | (reads_witness ? 0 : SERIALIZE_TRANSACTION_NO_WITNESS)};
    CMutableTransaction mtx;
    stream >> mtx;
    BOOST_CHECK(stream.empty());
    return MakeTransactionRef(std::move(mtx));
}

/** Checks that the peer was sent one "tx" and no "dandeliontx" or "inv", and returns the "tx"
 *  payload. */
std::vector<unsigned char> OnlyTxPayload(const SentMessages& sent, const CNode& peer)
{
    const auto txs{sent.Payloads(peer, NetMsgType::TX)};
    BOOST_CHECK(sent.Payloads(peer, NetMsgType::DANDELIONTX).empty());
    BOOST_CHECK(sent.Payloads(peer, NetMsgType::INV).empty());
    BOOST_REQUIRE_EQUAL(txs.size(), 1U);
    return txs[0];
}

/** Checks that the peer was sent no "tx", "dandeliontx" or "inv". */
void CheckSentNoTx(const SentMessages& sent, const CNode& peer)
{
    BOOST_CHECK(sent.Payloads(peer, NetMsgType::TX).empty());
    BOOST_CHECK(sent.Payloads(peer, NetMsgType::DANDELIONTX).empty());
    BOOST_CHECK(sent.Payloads(peer, NetMsgType::INV).empty());
}

/** Control for a window that expects no transaction: a message pushed straight to the peer must
 *  be recorded, or every check that a message is absent would pass with the hook broken. */
void CheckCaptureIsLive(const SentMessages& sent, CConnman& connman, CNode& peer)
{
    const size_t pings{sent.Payloads(peer, NetMsgType::PING).size()};
    connman.PushMessage(&peer, CNetMsgMaker{peer.GetCommonVersion()}.Make(NetMsgType::PING, uint64_t{0}));
    BOOST_CHECK_EQUAL(sent.Payloads(peer, NetMsgType::PING).size(), pings + 1);
}

std::string SentLine(const CNode& dest, const CTransaction& tx)
{
    return strprintf("SendMessages: peer %d does not support Dandelion; sent %s as an ordinary transaction",
                     dest.GetId(), tx.GetHash().ToString());
}

std::string NoTxsLine(const CNode& dest, const CTransaction& tx)
{
    return strprintf("SendMessages: peer %d does not support Dandelion and takes no transactions; leaving %s embargoed",
                     dest.GetId(), tx.GetHash().ToString());
}

std::string RefusedNoTxsLine(const CNode& dest)
{
    return strprintf("PushDandelionInventory: peer %d does not support Dandelion and takes no transactions", dest.GetId());
}

std::string NoWitnessLine(const CNode& dest, const CTransaction& tx)
{
    return strprintf("SendMessages: peer %d does not support Dandelion and cannot parse the witness of %s; leaving it embargoed",
                     dest.GetId(), tx.GetHash().ToString());
}

std::string NotInStempoolLine(const CNode& dest, const CTransaction& tx)
{
    return strprintf("SendMessages: Dandelion transaction %s not found in stempool for peer=%d",
                     tx.GetHash().ToString(), dest.GetId());
}

std::string AlreadyHasLine(const CNode& dest, const uint256& hash)
{
    return strprintf("PushDandelionInventory: peer %d already has %s", dest.GetId(), hash.ToString());
}

struct StemEdge {
    CNode* source;
    CNode* dest;
};

/** MakeStemEdge clears the process-wide SegWit cache. Each case that calls it holds one of these,
 *  which puts the cache back to what the chain tip says when the case ends. */
struct SegwitCacheRestore {
    ChainstateManager& chainman;
    ~SegwitCacheRestore()
    {
        LOCK(::cs_main);
        SetSegwitActiveCache(DeploymentActiveAt(*chainman.ActiveChain().Tip(), chainman, Consensus::DEPLOYMENT_SEGWIT));
    }
};

/** An inbound source and an outbound full-relay destination that has finished its handshake and
 *  never answered the discovery probe. The destination is the only outbound peer, so the shuffle
 *  makes it the only stem destination and routes the source to it. RelayDandelionTransaction is
 *  given the source, as on the wire: with no source, getDandelionDestination would add a route
 *  from a null peer, and the routing-table dump it logs would read that peer's id. The connman
 *  owns both nodes and deletes them in StopNodes(). */
StemEdge MakeStemEdge(PeerManager& peerman, ConnmanTestMsg& connman, ServiceFlags remote_services,
                      ServiceFlags local_services, int32_t version, bool relay_txs, bool wtxid_relay)
    EXCLUSIVE_LOCKS_REQUIRED(NetEventsInterface::g_msgproc_mutex)
{
    CNode* source = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::INBOUND);

    const NodeId dest_id{1};
    in_addr raw;
    raw.s_addr = 0xa0b0c001 + static_cast<uint32_t>(dest_id);
    CNode* dest = new CNode{dest_id, /*sock=*/nullptr, CAddress{CService{raw, 7777}, NODE_NETWORK},
                            /*nKeyedNetGroupIn=*/0, /*nLocalHostNonceIn=*/0, CAddress(),
                            /*addrNameIn=*/"", ConnectionType::OUTBOUND_FULL_RELAY, /*inbound_onion=*/false};
    connman.AddTestNode(*dest);
    // Only the VERSION handler drops a full-relay peer that lacks NODE_WITNESS, and only while the
    // SegWit cache is set, so a peer that connected before SegWit activated keeps its connection
    // after it. The cache is clear here, as it was when such a peer connected.
    SetSegwitActiveCache(false);
    connman.Handshake(*dest, /*successfully_connected=*/!wtxid_relay, remote_services, local_services, version, relay_txs);
    TestOnlyResetTimeData();
    BOOST_REQUIRE(dest->fDisconnect == false);
    if (wtxid_relay) {
        // BIP 339: WTXIDRELAY comes between VERSION and VERACK.
        const CNetMsgMaker mm{0};
        connman.FlushSendBuffer(*dest);
        (void)connman.ReceiveMsgFrom(*dest, mm.Make(NetMsgType::WTXIDRELAY));
        dest->fPauseSend = false;
        connman.ProcessMessagesOnce(*dest);
        connman.FlushSendBuffer(*dest);
        (void)connman.ReceiveMsgFrom(*dest, mm.Make(NetMsgType::VERACK));
        dest->fPauseSend = false;
        connman.ProcessMessagesOnce(*dest);
        peerman.SendMessages(dest);
    }
    BOOST_REQUIRE(dest->fSuccessfullyConnected == true);
    BOOST_REQUIRE(dest->fDisconnect == false);

    connman.AddDandelionInboundTest(source);
    connman.AddDandelionOutboundTest(dest);
    connman.DandelionShuffleTest();
    BOOST_REQUIRE(connman.getAllDandelionDestinations() == std::vector<CNode*>{dest});
    BOOST_REQUIRE_EQUAL(connman.DandelionRouteCountTest(), 1U);
    return {source, dest};
}

/** Queues tx for the edge's destination as a relayed stem transaction is queued. -dandelionfluff=0
 *  makes the roll take the stem branch. */
void QueueStemTx(PeerManager& peerman, const StemEdge& edge, const CTransaction& tx)
{
    LogLineCounter queued{strprintf("Queued dandelion stem transaction %s for peer=%d", tx.GetHash().ToString(), edge.dest->GetId())};
    gArgs.ForceSetArg("-dandelionfluff", "0");
    WITH_LOCK(::cs_main, peerman.RelayDandelionTransaction(tx, edge.source));
    gArgs.ForceSetArg("-dandelionfluff", strprintf("%d", DANDELION_FLUFF));
    BOOST_REQUIRE_EQUAL(queued.Count(), 1);
}

/** An outbound full-relay peer that has finished its handshake, by default one that takes transactions, so a stem
 *  push to it is queued. With relay_txs false its version asks for no transactions; it keeps transaction-relay state
 *  only if local_services offers NODE_BLOOM. The connman owns it and deletes it in StopNodes(). */
CNode* MakeRelayingDestination(ConnmanTestMsg& connman, NodeId id, bool relay_txs = true,
                               ServiceFlags local_services = ServiceFlags(NODE_NETWORK | NODE_WITNESS))
    EXCLUSIVE_LOCKS_REQUIRED(NetEventsInterface::g_msgproc_mutex)
{
    in_addr raw;
    raw.s_addr = 0xa0b0c001 + static_cast<uint32_t>(id);
    CNode* dest = new CNode{id, /*sock=*/nullptr, CAddress{CService{raw, 7777}, NODE_NETWORK},
                            /*nKeyedNetGroupIn=*/0, /*nLocalHostNonceIn=*/0, CAddress(),
                            /*addrNameIn=*/"", ConnectionType::OUTBOUND_FULL_RELAY, /*inbound_onion=*/false};
    connman.AddTestNode(*dest);
    connman.Handshake(*dest, /*successfully_connected=*/true, /*remote_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                      local_services, PROTOCOL_VERSION, relay_txs);
    TestOnlyResetTimeData();
    BOOST_REQUIRE(dest->fSuccessfullyConnected == true);
    BOOST_REQUIRE(dest->fDisconnect == false);
    return dest;
}
} // namespace

// While no origination destination is set (from start-up until the first shuffle), the origination push picks one as
// the BIP 156 reference does (setLocalDandelionDestination): uniformly at random among the destinations carrying the
// fewest routes. Here the first slot already carries an inbound route and the second carries none, so the pick must be
// the second. Taking the first slot in connection order gave a peer that connected first every transaction this node
// made until the first shuffle.
BOOST_AUTO_TEST_CASE(first_origination_push_picks_the_least_loaded_destination)
{
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* source = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::INBOUND);
    CNode* first = MakeRelayingDestination(connman, /*id=*/1);
    CNode* second = MakeRelayingDestination(connman, /*id=*/2);
    connman.AddDandelionInboundTest(source);
    connman.AddDandelionDestinationTest(first);
    connman.AddDandelionDestinationTest(second);
    connman.AddDandelionRouteTest(source, first);
    BOOST_REQUIRE(!connman.isLocalDandelionDestinationSet());

    const CInv inv{MSG_DANDELION_TX, uint256S("0x5c01")};
    BOOST_CHECK(connman.localDandelionDestinationPushInventory(inv));
    BOOST_CHECK(connman.LocalDandelionDestinationTest() == second);

    // Queued for the second destination, and not for the first.
    LogLineCounter already_second{strprintf("PushDandelionInventory: %s already queued for peer %d", inv.hash.ToString(), second->GetId())};
    LogLineCounter fresh_first{strprintf("Queued Dandelion transaction %s for peer %d", inv.hash.ToString(), first->GetId())};
    BOOST_CHECK(peerman.PushDandelionInventory(second, inv));
    BOOST_CHECK(peerman.PushDandelionInventory(first, inv));
    BOOST_CHECK_EQUAL(already_second.Count(), 1);
    BOOST_CHECK_EQUAL(fresh_first.Count(), 1);
}

// With no inbound routes, as on a node that takes no inbound peers, both destinations carry the fewest routes, so each
// is the pick half the time. Forty fresh picks land on both; a rule that broke the tie by slot, first or last, would
// pick the same one forty times. A wrong failure has odds of 2^-39.
BOOST_AUTO_TEST_CASE(origination_push_picks_among_tied_destinations_at_random)
{
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    CNode* first = MakeRelayingDestination(connman, /*id=*/1);
    CNode* second = MakeRelayingDestination(connman, /*id=*/2);
    connman.AddDandelionDestinationTest(first);
    connman.AddDandelionDestinationTest(second);

    int first_picks{0};
    for (int i = 0; i < 40; ++i) {
        connman.ResetLocalDandelionDestinationTest();
        BOOST_REQUIRE(connman.localDandelionDestinationPushInventory(CInv(MSG_DANDELION_TX, uint256S(strprintf("0x5d%02x", i)))));
        CNode* pick{connman.LocalDandelionDestinationTest()};
        BOOST_REQUIRE(pick == first || pick == second);
        if (pick == first) ++first_picks;
    }
    BOOST_CHECK(first_picks > 0);
    BOOST_CHECK(first_picks < 40);
}

// The pick can be a destination that takes no transactions yet, one whose version message is still to come. The push
// then falls back to the other destination and makes it the origination destination. Here the destination without
// routes has no transaction-relay state and the other carries the only route, so the pick is the first and the push
// must end on the second.
BOOST_AUTO_TEST_CASE(origination_push_falls_back_when_the_pick_takes_no_transactions)
{
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* source = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::INBOUND);
    CNode* silent = MakeConnectedNode(peerman, connman, /*id=*/1, ConnectionType::OUTBOUND_FULL_RELAY);
    CNode* relaying = MakeRelayingDestination(connman, /*id=*/2);
    connman.AddDandelionInboundTest(source);
    connman.AddDandelionDestinationTest(relaying);
    connman.AddDandelionDestinationTest(silent);
    connman.AddDandelionRouteTest(source, relaying);

    const CInv inv{MSG_DANDELION_TX, uint256S("0x5e01")};
    LogLineCounter refused{strprintf("PushDandelionInventory: peer %d has no tx_relay", silent->GetId())};
    BOOST_CHECK(connman.localDandelionDestinationPushInventory(inv));
    BOOST_CHECK_EQUAL(refused.Count(), 1);
    BOOST_CHECK(connman.LocalDandelionDestinationTest() == relaying);
}

// With NODE_BLOOM offered (-peerbloomfilters), a destination whose version asked for no transactions keeps
// transaction-relay state but takes none, and it has not answered the discovery probe. The push must call it
// unusable, so this node's own transaction goes to the other destination. A push that reported success left the
// transaction with that peer, which takes none: it waited out its embargo and fluffed from this node, the first hop
// it made, which marks this node as its origin.
BOOST_AUTO_TEST_CASE(origination_push_skips_a_destination_that_takes_no_txs)
{
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* source = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::INBOUND);
    CNode* no_txs = MakeRelayingDestination(connman, /*id=*/1, /*relay_txs=*/false,
                                            ServiceFlags(NODE_NETWORK | NODE_WITNESS | NODE_BLOOM));
    CNode* relaying = MakeRelayingDestination(connman, /*id=*/2);
    connman.AddDandelionInboundTest(source);
    connman.AddDandelionDestinationTest(relaying);
    connman.AddDandelionDestinationTest(no_txs);
    connman.AddDandelionRouteTest(source, relaying);

    const CInv inv{MSG_DANDELION_TX, uint256S("0x5e02")};
    LogLineCounter refused{RefusedNoTxsLine(*no_txs)};
    BOOST_CHECK(connman.localDandelionDestinationPushInventory(inv));
    BOOST_CHECK_EQUAL(refused.Count(), 1);
    BOOST_CHECK(connman.LocalDandelionDestinationTest() == relaying);
}

// The same peer may turn transaction relay on later: with NODE_BLOOM offered, a filterclear (or a filterload) sets it.
// From then on the push takes it again.
BOOST_AUTO_TEST_CASE(destination_that_turns_relay_on_takes_the_push_again)
{
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* no_txs = MakeRelayingDestination(connman, /*id=*/1, /*relay_txs=*/false,
                                            ServiceFlags(NODE_NETWORK | NODE_WITNESS | NODE_BLOOM));
    const CInv inv{MSG_DANDELION_TX, uint256S("0x5e03")};
    BOOST_CHECK(!peerman.PushDandelionInventory(no_txs, inv));

    connman.FlushSendBuffer(*no_txs);
    (void)connman.ReceiveMsgFrom(*no_txs, CNetMsgMaker{no_txs->GetCommonVersion()}.Make(NetMsgType::FILTERCLEAR));
    no_txs->fPauseSend = false;
    connman.ProcessMessagesOnce(*no_txs);
    BOOST_REQUIRE(no_txs->fDisconnect == false);
    BOOST_CHECK(peerman.PushDandelionInventory(no_txs, inv));
}

// A transaction relayed from an inbound peer goes only along that peer's route: BIP 156 sends every Dandelion
// transaction from one inbound connection to the same destination. When the route leads to a destination that takes
// no transactions, the push refuses it and nothing moves it to the other destination, which is sent nothing.
BOOST_AUTO_TEST_CASE(relayed_tx_stays_on_its_route_when_the_destination_takes_no_txs)
{
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CNode* source = MakeConnectedNode(peerman, connman, /*id=*/0, ConnectionType::INBOUND);
    CNode* no_txs = MakeRelayingDestination(connman, /*id=*/1, /*relay_txs=*/false,
                                            ServiceFlags(NODE_NETWORK | NODE_WITNESS | NODE_BLOOM));
    CNode* relaying = MakeRelayingDestination(connman, /*id=*/2);
    connman.AddDandelionInboundTest(source);
    connman.AddDandelionDestinationTest(no_txs);
    connman.AddDandelionDestinationTest(relaying);
    connman.AddDandelionRouteTest(source, no_txs);

    const CTransactionRef tx{StemTx("0x5e04", /*with_witness=*/false)};
    AddToStempool(*m_node.stempool, tx);
    {
        LogLineCounter refused{RefusedNoTxsLine(*no_txs)};
        LogLineCounter queued{strprintf("Queued dandelion stem transaction %s", tx->GetHash().ToString())};
        gArgs.ForceSetArg("-dandelionfluff", "0");
        WITH_LOCK(::cs_main, peerman.RelayDandelionTransaction(*tx, source));
        gArgs.ForceSetArg("-dandelionfluff", strprintf("%d", DANDELION_FLUFF));
        BOOST_CHECK_EQUAL(refused.Count(), 1);
        BOOST_CHECK_EQUAL(queued.Count(), 0);
    }

    SentMessages sent;
    LogLineCounter sent_line{SentLine(*relaying, *tx)};
    peerman.SendMessages(relaying);
    CheckSentNoTx(sent, *relaying);
    CheckCaptureIsLive(sent, connman, *relaying);
    BOOST_CHECK_EQUAL(sent_line.Count(), 0);
}

// A destination that offers NODE_WITNESS is sent the transaction once, as one "tx" with its
// witness, and is announced nothing. The send records both hash forms as known to the peer, so a
// second push of either form reports that the peer already has the transaction, and no second
// copy goes out.
BOOST_AUTO_TEST_CASE(non_dandelion_destination_is_sent_one_ordinary_tx)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS), PROTOCOL_VERSION,
                                     /*relay_txs=*/true, /*wtxid_relay=*/false)};
    const CTransactionRef tx{StemTx("0x5a01", /*with_witness=*/true)};
    BOOST_REQUIRE(tx->GetWitnessHash() != tx->GetHash());
    AddToStempool(*m_node.stempool, tx);
    QueueStemTx(peerman, edge, *tx);

    {
        SentMessages sent;
        LogLineCounter sent_line{SentLine(*edge.dest, *tx)};
        peerman.SendMessages(edge.dest);
        const CTransactionRef got{ParseTx(OnlyTxPayload(sent, *edge.dest), /*reads_witness=*/true)};
        BOOST_CHECK_EQUAL(got->GetHash(), tx->GetHash());
        BOOST_CHECK_EQUAL(got->GetWitnessHash(), tx->GetWitnessHash());
        BOOST_CHECK_EQUAL(sent_line.Count(), 1);
    }
    {
        LogLineCounter has_txid{AlreadyHasLine(*edge.dest, tx->GetHash())};
        LogLineCounter has_wtxid{AlreadyHasLine(*edge.dest, tx->GetWitnessHash())};
        BOOST_CHECK(peerman.PushDandelionInventory(edge.dest, CInv(MSG_DANDELION_TX, tx->GetHash())));
        BOOST_CHECK(peerman.PushDandelionInventory(edge.dest, CInv(MSG_DANDELION_TX, tx->GetWitnessHash())));
        BOOST_CHECK_EQUAL(has_txid.Count(), 1);
        BOOST_CHECK_EQUAL(has_wtxid.Count(), 1);
    }
    {
        SentMessages sent;
        peerman.SendMessages(edge.dest);
        // Still connected, so SendMessages reached its queue drain.
        BOOST_CHECK(edge.dest->fDisconnect == false);
        CheckSentNoTx(sent, *edge.dest);
        CheckCaptureIsLive(sent, connman, *edge.dest);
    }
}

// A destination that relays by wtxid is sent the witness, although it does not offer NODE_WITNESS.
BOOST_AUTO_TEST_CASE(non_dandelion_wtxid_relay_destination_is_sent_the_witness)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS), PROTOCOL_VERSION,
                                     /*relay_txs=*/true, /*wtxid_relay=*/true)};
    const CTransactionRef tx{StemTx("0x5a02", /*with_witness=*/true)};
    BOOST_REQUIRE(tx->GetWitnessHash() != tx->GetHash());
    AddToStempool(*m_node.stempool, tx);
    QueueStemTx(peerman, edge, *tx);

    SentMessages sent;
    LogLineCounter sent_line{SentLine(*edge.dest, *tx)};
    LogLineCounter no_witness_line{NoWitnessLine(*edge.dest, *tx)};
    peerman.SendMessages(edge.dest);
    const CTransactionRef got{ParseTx(OnlyTxPayload(sent, *edge.dest), /*reads_witness=*/true)};
    BOOST_CHECK_EQUAL(got->GetHash(), tx->GetHash());
    BOOST_CHECK_EQUAL(got->GetWitnessHash(), tx->GetWitnessHash());
    BOOST_CHECK_EQUAL(sent_line.Count(), 1);
    BOOST_CHECK_EQUAL(no_witness_line.Count(), 0);
}

// A legacy destination -- protocol version 1090000, as the v14 client sends, which is too low to
// relay by wtxid, and no NODE_WITNESS -- reads only the basic transaction format. A transaction
// with a witness is not sent to it, because it cannot parse the witness. A transaction without a
// witness is sent, and it parses in the basic format.
BOOST_AUTO_TEST_CASE(non_dandelion_legacy_destination_is_sent_only_txs_without_witness)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    const int32_t legacy_version{1090000};
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS), legacy_version,
                                     /*relay_txs=*/true, /*wtxid_relay=*/false)};
    const CTransactionRef witness_tx{StemTx("0x5a03", /*with_witness=*/true)};
    const CTransactionRef plain_tx{StemTx("0x5a04", /*with_witness=*/false)};
    BOOST_REQUIRE(witness_tx->HasWitness());
    BOOST_REQUIRE(!plain_tx->HasWitness());
    AddToStempool(*m_node.stempool, witness_tx);
    AddToStempool(*m_node.stempool, plain_tx);

    QueueStemTx(peerman, edge, *witness_tx);
    {
        SentMessages sent;
        LogLineCounter no_witness_line{NoWitnessLine(*edge.dest, *witness_tx)};
        LogLineCounter sent_line{SentLine(*edge.dest, *witness_tx)};
        peerman.SendMessages(edge.dest);
        CheckSentNoTx(sent, *edge.dest);
        CheckCaptureIsLive(sent, connman, *edge.dest);
        BOOST_CHECK_EQUAL(no_witness_line.Count(), 1);
        BOOST_CHECK_EQUAL(sent_line.Count(), 0);
    }

    QueueStemTx(peerman, edge, *plain_tx);
    {
        SentMessages sent;
        LogLineCounter sent_line{SentLine(*edge.dest, *plain_tx)};
        peerman.SendMessages(edge.dest);
        const CTransactionRef got{ParseTx(OnlyTxPayload(sent, *edge.dest), /*reads_witness=*/false)};
        BOOST_CHECK_EQUAL(got->GetHash(), plain_tx->GetHash());
        BOOST_CHECK_EQUAL(sent_line.Count(), 1);
    }
}

// A destination whose VERSION asked for no transactions is sent nothing. NODE_BLOOM, offered to it
// here, still gives it transaction-relay state, so the push itself refuses the stem transaction:
// nothing is queued for it, and SendMessages has nothing to hold back.
BOOST_AUTO_TEST_CASE(non_dandelion_destination_that_takes_no_txs_is_sent_nothing)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS | NODE_BLOOM),
                                     PROTOCOL_VERSION, /*relay_txs=*/false, /*wtxid_relay=*/false)};
    const CTransactionRef tx{StemTx("0x5a05", /*with_witness=*/true)};
    AddToStempool(*m_node.stempool, tx);
    {
        LogLineCounter refused{RefusedNoTxsLine(*edge.dest)};
        LogLineCounter queued{strprintf("Queued dandelion stem transaction %s for peer=%d", tx->GetHash().ToString(), edge.dest->GetId())};
        gArgs.ForceSetArg("-dandelionfluff", "0");
        WITH_LOCK(::cs_main, peerman.RelayDandelionTransaction(*tx, edge.source));
        gArgs.ForceSetArg("-dandelionfluff", strprintf("%d", DANDELION_FLUFF));
        BOOST_CHECK_EQUAL(refused.Count(), 1);
        BOOST_CHECK_EQUAL(queued.Count(), 0);
    }

    SentMessages sent;
    LogLineCounter no_txs_line{NoTxsLine(*edge.dest, *tx)};
    LogLineCounter sent_line{SentLine(*edge.dest, *tx)};
    peerman.SendMessages(edge.dest);
    CheckSentNoTx(sent, *edge.dest);
    CheckCaptureIsLive(sent, connman, *edge.dest);
    BOOST_CHECK_EQUAL(no_txs_line.Count(), 0);
    BOOST_CHECK_EQUAL(sent_line.Count(), 0);
}

// The stempool loses a queued transaction before SendMessages drains the queue; here it is removed
// with the size-limit reason. SendMessages sends nothing and does not dereference the failed lookup.
BOOST_AUTO_TEST_CASE(stem_tx_lost_from_the_stempool_is_not_sent)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CTxMemPool& stempool = *m_node.stempool;
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS), PROTOCOL_VERSION,
                                     /*relay_txs=*/true, /*wtxid_relay=*/false)};
    const CTransactionRef tx{StemTx("0x5a06", /*with_witness=*/true)};
    AddToStempool(stempool, tx);
    QueueStemTx(peerman, edge, *tx);
    {
        LOCK2(cs_main, stempool.cs);
        stempool.removeRecursive(*tx, MemPoolRemovalReason::SIZELIMIT);
    }
    BOOST_REQUIRE(!stempool.exists(GenTxid::Txid(tx->GetHash())));

    SentMessages sent;
    LogLineCounter missing_line{NotInStempoolLine(*edge.dest, *tx)};
    LogLineCounter sent_line{SentLine(*edge.dest, *tx)};
    peerman.SendMessages(edge.dest);
    CheckSentNoTx(sent, *edge.dest);
    CheckCaptureIsLive(sent, connman, *edge.dest);
    BOOST_CHECK_EQUAL(missing_line.Count(), 1);
    BOOST_CHECK_EQUAL(sent_line.Count(), 0);
}

// A destination's fee filter (BIP 133) shapes what this node announces to it. It does not stop the
// push: a destination whose filter is above the stem transaction's feerate is still sent the
// transaction once, as one "tx". The filter arrives before the transaction is queued, so the case
// also fails if the filter is checked at queue time.
BOOST_AUTO_TEST_CASE(non_dandelion_destination_is_sent_the_tx_below_its_fee_filter)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CTxMemPool& stempool = *m_node.stempool;
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS), PROTOCOL_VERSION,
                                     /*relay_txs=*/true, /*wtxid_relay=*/false)};
    const CTransactionRef tx{StemTx("0x5a07", /*with_witness=*/true)};
    {
        TestMemPoolEntryHelper entry;
        LOCK2(cs_main, stempool.cs);
        stempool.addUnchecked(entry.Fee(10000).FromTx(tx));
    }

    const CAmount fee_filter{1000000};
    {
        const CNetMsgMaker mm{0};
        connman.FlushSendBuffer(*edge.dest);
        (void)connman.ReceiveMsgFrom(*edge.dest, mm.Make(NetMsgType::FEEFILTER, fee_filter));
        edge.dest->fPauseSend = false;
        connman.ProcessMessagesOnce(*edge.dest);
    }
    // The filter is in force: the field that the announcement trickle reads holds it.
    CNodeStateStats stats;
    BOOST_REQUIRE(peerman.GetNodeStateStats(edge.dest->GetId(), stats));
    BOOST_REQUIRE_EQUAL(stats.m_fee_filter_received, fee_filter);
    // The trickle's own test would withhold the transaction: its fee in the stempool is below the
    // filter's fee for its size.
    const TxMempoolInfo info{stempool.info(GenTxid::Txid(tx->GetHash()))};
    BOOST_REQUIRE(info.tx != nullptr);
    BOOST_REQUIRE(info.fee < CFeeRate{fee_filter}.GetFee(info.vsize));
    QueueStemTx(peerman, edge, *tx);

    SentMessages sent;
    LogLineCounter sent_line{SentLine(*edge.dest, *tx)};
    peerman.SendMessages(edge.dest);
    const CTransactionRef got{ParseTx(OnlyTxPayload(sent, *edge.dest), /*reads_witness=*/true)};
    BOOST_CHECK_EQUAL(got->GetHash(), tx->GetHash());
    BOOST_CHECK_EQUAL(got->GetWitnessHash(), tx->GetWitnessHash());
    BOOST_CHECK_EQUAL(sent_line.Count(), 1);
}

// The same for a bloom filter (BIP 37). NODE_BLOOM is offered, or the filterload would disconnect the
// destination. A destination whose filter matches nothing in the stem transaction is still sent the
// transaction once, as one "tx".
BOOST_AUTO_TEST_CASE(non_dandelion_destination_is_sent_the_tx_outside_its_bloom_filter)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS | NODE_BLOOM),
                                     PROTOCOL_VERSION, /*relay_txs=*/true, /*wtxid_relay=*/false)};
    const CTransactionRef tx{StemTx("0x5a08", /*with_witness=*/true)};
    AddToStempool(*m_node.stempool, tx);

    // One unrelated element. The trickle's own test would withhold the transaction: the filter holds
    // neither its txid nor the outpoint it spends, and its scripts push no data.
    CBloomFilter filter{/*nElements=*/10, /*nFPRate=*/0.000001, /*nTweak=*/0, /*nFlagsIn=*/BLOOM_UPDATE_NONE};
    filter.insert(uint256S("0x5b08"));
    BOOST_REQUIRE(!filter.IsRelevantAndUpdate(*tx));
    {
        const CNetMsgMaker mm{0};
        connman.FlushSendBuffer(*edge.dest);
        (void)connman.ReceiveMsgFrom(*edge.dest, mm.Make(NetMsgType::FILTERLOAD, filter));
        edge.dest->fPauseSend = false;
        connman.ProcessMessagesOnce(*edge.dest);
    }
    // Loaded: the filterload handler sets this flag where it installs the filter. The destination is
    // still connected.
    BOOST_REQUIRE(edge.dest->m_bloom_filter_loaded.load());
    BOOST_REQUIRE(edge.dest->fDisconnect == false);
    QueueStemTx(peerman, edge, *tx);

    SentMessages sent;
    LogLineCounter sent_line{SentLine(*edge.dest, *tx)};
    peerman.SendMessages(edge.dest);
    const CTransactionRef got{ParseTx(OnlyTxPayload(sent, *edge.dest), /*reads_witness=*/true)};
    BOOST_CHECK_EQUAL(got->GetHash(), tx->GetHash());
    BOOST_CHECK_EQUAL(got->GetWitnessHash(), tx->GetWitnessHash());
    BOOST_CHECK_EQUAL(sent_line.Count(), 1);
}

// A destination that has answered the discovery probe is sent a stem transaction as a "dandeliontx",
// and its fee filter does not stop that push either: a destination whose filter is above the stem
// transaction's feerate is still sent the transaction once, as one "dandeliontx". It answers the
// probe as a Dandelion node does, with a getdata for the discovery hash. The filter arrives after
// the answer and before the transaction is queued.
BOOST_AUTO_TEST_CASE(dandelion_destination_is_sent_the_dandeliontx_below_its_fee_filter)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    CTxMemPool& stempool = *m_node.stempool;
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS), PROTOCOL_VERSION,
                                     /*relay_txs=*/true, /*wtxid_relay=*/false)};
    const CTransactionRef tx{StemTx("0x5a09", /*with_witness=*/true)};
    {
        TestMemPoolEntryHelper entry;
        LOCK2(cs_main, stempool.cs);
        stempool.addUnchecked(entry.Fee(10000).FromTx(tx));
    }

    {
        const std::vector<CInv> answer{CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH)};
        LogLineCounter answered_line{strprintf("ProcessGetData: Peer %d requested Dandelion discovery hash, marking as Dandelion-capable",
                                               edge.dest->GetId())};
        const CNetMsgMaker mm{0};
        connman.FlushSendBuffer(*edge.dest);
        (void)connman.ReceiveMsgFrom(*edge.dest, mm.Make(NetMsgType::GETDATA, answer));
        edge.dest->fPauseSend = false;
        connman.ProcessMessagesOnce(*edge.dest);
        // Answered: the getdata handler logs this line where it marks the destination as
        // Dandelion-capable.
        BOOST_REQUIRE_EQUAL(answered_line.Count(), 1);
    }
    const CAmount fee_filter{1000000};
    {
        const CNetMsgMaker mm{0};
        connman.FlushSendBuffer(*edge.dest);
        (void)connman.ReceiveMsgFrom(*edge.dest, mm.Make(NetMsgType::FEEFILTER, fee_filter));
        edge.dest->fPauseSend = false;
        connman.ProcessMessagesOnce(*edge.dest);
    }
    // The filter is in force: the field that the announcement trickle reads holds it.
    CNodeStateStats stats;
    BOOST_REQUIRE(peerman.GetNodeStateStats(edge.dest->GetId(), stats));
    BOOST_REQUIRE_EQUAL(stats.m_fee_filter_received, fee_filter);
    // The trickle's own test would withhold the transaction: its fee in the stempool is below the
    // filter's fee for its size.
    const TxMempoolInfo info{stempool.info(GenTxid::Txid(tx->GetHash()))};
    BOOST_REQUIRE(info.tx != nullptr);
    BOOST_REQUIRE(info.fee < CFeeRate{fee_filter}.GetFee(info.vsize));
    QueueStemTx(peerman, edge, *tx);

    SentMessages sent;
    LogLineCounter dandelion_line{strprintf("SendMessages: Sending MSG_DANDELION_TX %s to peer=%d", tx->GetHash().ToString(),
                                            edge.dest->GetId())};
    peerman.SendMessages(edge.dest);
    // The queue drain took the Dandelion branch. The branch logs this line before it looks the
    // transaction up, so the line shows which branch ran even when nothing is sent.
    BOOST_CHECK_EQUAL(dandelion_line.Count(), 1);
    const auto dandelion_txs{sent.Payloads(*edge.dest, NetMsgType::DANDELIONTX)};
    BOOST_CHECK(sent.Payloads(*edge.dest, NetMsgType::TX).empty());
    BOOST_CHECK(sent.Payloads(*edge.dest, NetMsgType::INV).empty());
    BOOST_REQUIRE_EQUAL(dandelion_txs.size(), 1U);
    const CTransactionRef got{ParseTx(dandelion_txs[0], /*reads_witness=*/true)};
    BOOST_CHECK_EQUAL(got->GetHash(), tx->GetHash());
    BOOST_CHECK_EQUAL(got->GetWitnessHash(), tx->GetWitnessHash());
}

// The same for a bloom filter, with NODE_BLOOM offered as above: a destination that has answered the
// probe, and whose filter matches nothing in the stem transaction, is still sent the transaction
// once, as one "dandeliontx".
BOOST_AUTO_TEST_CASE(dandelion_destination_is_sent_the_dandeliontx_outside_its_bloom_filter)
{
    const SegwitCacheRestore segwit_cache{*m_node.chainman};
    LOCK(NetEventsInterface::g_msgproc_mutex);
    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    PeerManager& peerman = *m_node.peerman;
    const StemEdge edge{MakeStemEdge(peerman, connman, /*remote_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                                     /*local_services=*/ServiceFlags(NODE_NETWORK | NODE_WITNESS | NODE_BLOOM),
                                     PROTOCOL_VERSION, /*relay_txs=*/true, /*wtxid_relay=*/false)};
    const CTransactionRef tx{StemTx("0x5a0a", /*with_witness=*/true)};
    AddToStempool(*m_node.stempool, tx);

    {
        const std::vector<CInv> answer{CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH)};
        LogLineCounter answered_line{strprintf("ProcessGetData: Peer %d requested Dandelion discovery hash, marking as Dandelion-capable",
                                               edge.dest->GetId())};
        const CNetMsgMaker mm{0};
        connman.FlushSendBuffer(*edge.dest);
        (void)connman.ReceiveMsgFrom(*edge.dest, mm.Make(NetMsgType::GETDATA, answer));
        edge.dest->fPauseSend = false;
        connman.ProcessMessagesOnce(*edge.dest);
        // Answered, as above.
        BOOST_REQUIRE_EQUAL(answered_line.Count(), 1);
    }
    // One unrelated element. The trickle's own test would withhold the transaction: the filter holds
    // neither its txid nor the outpoint it spends, and its scripts push no data.
    CBloomFilter filter{/*nElements=*/10, /*nFPRate=*/0.000001, /*nTweak=*/0, /*nFlagsIn=*/BLOOM_UPDATE_NONE};
    filter.insert(uint256S("0x5b0a"));
    BOOST_REQUIRE(!filter.IsRelevantAndUpdate(*tx));
    {
        const CNetMsgMaker mm{0};
        connman.FlushSendBuffer(*edge.dest);
        (void)connman.ReceiveMsgFrom(*edge.dest, mm.Make(NetMsgType::FILTERLOAD, filter));
        edge.dest->fPauseSend = false;
        connman.ProcessMessagesOnce(*edge.dest);
    }
    // Loaded: the filterload handler sets this flag where it installs the filter. The destination is
    // still connected.
    BOOST_REQUIRE(edge.dest->m_bloom_filter_loaded.load());
    BOOST_REQUIRE(edge.dest->fDisconnect == false);
    QueueStemTx(peerman, edge, *tx);

    SentMessages sent;
    LogLineCounter dandelion_line{strprintf("SendMessages: Sending MSG_DANDELION_TX %s to peer=%d", tx->GetHash().ToString(),
                                            edge.dest->GetId())};
    peerman.SendMessages(edge.dest);
    // The queue drain took the Dandelion branch, as above.
    BOOST_CHECK_EQUAL(dandelion_line.Count(), 1);
    const auto dandelion_txs{sent.Payloads(*edge.dest, NetMsgType::DANDELIONTX)};
    BOOST_CHECK(sent.Payloads(*edge.dest, NetMsgType::TX).empty());
    BOOST_CHECK(sent.Payloads(*edge.dest, NetMsgType::INV).empty());
    BOOST_REQUIRE_EQUAL(dandelion_txs.size(), 1U);
    const CTransactionRef got{ParseTx(dandelion_txs[0], /*reads_witness=*/true)};
    BOOST_CHECK_EQUAL(got->GetHash(), tx->GetHash());
    BOOST_CHECK_EQUAL(got->GetWitnessHash(), tx->GetWitnessHash());
}

// A stem transaction mined before its embargo ends leaves the stempool on block connect alone: its stem child stays,
// spending a confirmed coin (mining_a_stem_parent_keeps_the_unmined_child). At expiry the embargo pass finds the mined
// one in neither pool and publishes its retained copy, which the mempool refuses: txn-already-known here, since the
// mined output is still in the coins cache. That refusal must not reach the child. removeRecursive, given a
// transaction its pool does not hold, removes the spenders of its outputs instead, so the drop took the child. The
// control goes through the same branch in the same pass: a transaction the stempool still holds, refused for good
// (non-final), is dropped with its child.
BOOST_AUTO_TEST_CASE(a_mined_fluff_leaves_its_stem_child_in_the_stempool)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key;
    key.MakeNewKey(true);
    const CMutableTransaction mined_mtx = StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN));
    const CTransactionRef mined = MakeTransactionRef(mined_mtx);
    const CTransactionRef child = MakeTransactionRef(StemSpend(*this, mined, 0, 101, key, key, CAmount(199998 * COIN)));
    AddToStempool(stempool, mined);
    AddToStempool(stempool, child);
    connman.retainDandelionTx(mined->GetHash(), mined);
    CreateAndProcessBlock({mined_mtx}, GetScriptForDestination(PKHash(key.GetPubKey())));
    SyncWithValidationInterfaceQueue();
    BOOST_REQUIRE(!stempool.exists(mined->GetHash()));
    BOOST_REQUIRE(!mempool.exists(mined->GetHash()));
    BOOST_REQUIRE(stempool.exists(child->GetHash()));
    // The mined output is in the coins cache, so the accept below refuses the copy as txn-already-known.
    const COutPoint mined_out{mined->GetHash(), 0};
    BOOST_REQUIRE(WITH_LOCK(::cs_main, return m_node.chainman->ActiveChainstate().CoinsTip().HaveCoinInCache(mined_out)));

    // The control spends a coin that no pool and no block holds, so it goes in after the block: the pool check that
    // follows a block asserts that every input is there. Its lock time is past the next block and its input is not
    // final, so the mempool refuses it as non-final before it looks at the input.
    CMutableTransaction refused_mtx;
    refused_mtx.vin.resize(1);
    refused_mtx.vin[0].prevout = COutPoint(uint256S("0x03"), 0);
    refused_mtx.vin[0].nSequence = 0;
    refused_mtx.nLockTime = 1000;
    refused_mtx.vout.resize(1);
    refused_mtx.vout[0].nValue = 1 * COIN;
    refused_mtx.vout[0].scriptPubKey = GetScriptForDestination(PKHash(key.GetPubKey()));
    const CTransactionRef refused = MakeTransactionRef(refused_mtx);
    const CTransactionRef refused_child = MakeTransactionRef(StemSpend(*this, refused, 0, 0, key, key, CAmount(COIN / 2)));
    AddToStempool(stempool, refused);
    AddToStempool(stempool, refused_child);

    // Both parents' embargoes have ended; both children's still run.
    {
        LOCK(connman.m_dandelion_embargo_mutex);
        const std::chrono::microseconds later{GetTime<std::chrono::microseconds>() + std::chrono::hours{1}};
        connman.mDandelionEmbargo[mined->GetHash()] = std::chrono::microseconds{1};
        connman.mDandelionEmbargo[child->GetHash()] = later;
        connman.mDandelionEmbargo[refused->GetHash()] = std::chrono::microseconds{1};
        connman.mDandelionEmbargo[refused_child->GetHash()] = later;
    }

    LogLineCounter mined_line{strprintf("Failed to move tx %s to mempool: txn-already-known; it is no longer in the stempool, so nothing is dropped", mined->GetHash().ToString())};
    LogLineCounter refused_line{strprintf("Failed to move tx %s to mempool: non-final; dropping it from the stempool",
                                          refused->GetHash().ToString())};
    m_node.peerman->CheckDandelionEmbargoes();
    SyncWithValidationInterfaceQueue();

    // Both publishes were refused in the failure branch, and the mined copy did not enter the mempool.
    BOOST_CHECK_EQUAL(mined_line.Count(), 1);
    BOOST_CHECK_EQUAL(refused_line.Count(), 1);
    BOOST_CHECK(!mempool.exists(mined->GetHash()));
    // THE ASSERTION: the mined transaction's child is still in the stempool, and its own embargo still runs.
    BOOST_CHECK(stempool.exists(child->GetHash()));
    BOOST_CHECK(connman.isTxDandelionEmbargoed(child->GetHash()));
    // Control: the refused transaction the stempool held is dropped, and its child with it.
    BOOST_CHECK(!stempool.exists(refused->GetHash()));
    BOOST_CHECK(!stempool.exists(refused_child->GetHash()));
    // Both marks ended, and the mined transaction's copy went with its embargo entry.
    LOCK(connman.m_dandelion_embargo_mutex);
    BOOST_CHECK(connman.m_dandelion_publishing.empty());
    BOOST_CHECK(connman.m_dandelion_retained.count(mined->GetHash()) == 0);
}

// The same mined transaction, once its outputs have left the coins cache. When an input is missing, PreChecks looks
// for the transaction's own outputs in the coins cache alone, not on disk (txn-already-known), so after a flush to
// disk it refuses the mined copy as missing inputs. With no embargoed parent, the copy reaches the drop at the end of
// the pass, which made the same removeRecursive call. The control is a transaction the stempool holds that spends a
// coin no pool and no block holds: it is refused for its missing input as well, and dropped there with its child.
BOOST_AUTO_TEST_CASE(a_mined_fluff_missing_its_inputs_leaves_its_stem_child_in_the_stempool)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key;
    key.MakeNewKey(true);
    const CMutableTransaction mined_mtx = StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN));
    const CTransactionRef mined = MakeTransactionRef(mined_mtx);
    const CTransactionRef child = MakeTransactionRef(StemSpend(*this, mined, 0, 101, key, key, CAmount(199998 * COIN)));
    AddToStempool(stempool, mined);
    AddToStempool(stempool, child);
    connman.retainDandelionTx(mined->GetHash(), mined);
    CreateAndProcessBlock({mined_mtx}, GetScriptForDestination(PKHash(key.GetPubKey())));
    SyncWithValidationInterfaceQueue();
    BOOST_REQUIRE(!stempool.exists(mined->GetHash()));
    BOOST_REQUIRE(!mempool.exists(mined->GetHash()));
    BOOST_REQUIRE(stempool.exists(child->GetHash()));

    // The control goes in after the block, as in the case above. It is final, so the mempool reaches its input.
    CMutableTransaction orphan_mtx;
    orphan_mtx.vin.resize(1);
    orphan_mtx.vin[0].prevout = COutPoint(uint256S("0x04"), 0);
    orphan_mtx.vout.resize(1);
    orphan_mtx.vout[0].nValue = 1 * COIN;
    orphan_mtx.vout[0].scriptPubKey = GetScriptForDestination(PKHash(key.GetPubKey()));
    const CTransactionRef orphan = MakeTransactionRef(orphan_mtx);
    const CTransactionRef orphan_child = MakeTransactionRef(StemSpend(*this, orphan, 0, 0, key, key, CAmount(COIN / 2)));
    AddToStempool(stempool, orphan);
    AddToStempool(stempool, orphan_child);

    // Both parents' embargoes have ended; both children's still run.
    {
        LOCK(connman.m_dandelion_embargo_mutex);
        const std::chrono::microseconds later{GetTime<std::chrono::microseconds>() + std::chrono::hours{1}};
        connman.mDandelionEmbargo[mined->GetHash()] = std::chrono::microseconds{1};
        connman.mDandelionEmbargo[child->GetHash()] = later;
        connman.mDandelionEmbargo[orphan->GetHash()] = std::chrono::microseconds{1};
        connman.mDandelionEmbargo[orphan_child->GetHash()] = later;
    }

    // A flush to disk empties the coins cache, so the accept below finds the mined output in no place it looks.
    WITH_LOCK(::cs_main, m_node.chainman->ActiveChainstate().ForceFlushStateToDisk());
    SyncWithValidationInterfaceQueue();
    const COutPoint mined_out{mined->GetHash(), 0};
    BOOST_REQUIRE(!WITH_LOCK(::cs_main, return m_node.chainman->ActiveChainstate().CoinsTip().HaveCoinInCache(mined_out)));

    const std::string missing{"missing inputs and no embargoed parent"};
    LogLineCounter mined_line{strprintf("Failed to move tx %s to mempool: %s; it is no longer in the stempool, so nothing is dropped", mined->GetHash().ToString(), missing)};
    LogLineCounter orphan_line{strprintf("Failed to move tx %s to mempool: %s; dropping it from the stempool",
                                         orphan->GetHash().ToString(), missing)};
    m_node.peerman->CheckDandelionEmbargoes();
    SyncWithValidationInterfaceQueue();

    // Both publishes ended in the drop at the end of the pass, and the mined copy did not enter the mempool.
    BOOST_CHECK_EQUAL(mined_line.Count(), 1);
    BOOST_CHECK_EQUAL(orphan_line.Count(), 1);
    BOOST_CHECK(!mempool.exists(mined->GetHash()));
    // THE ASSERTION: the mined transaction's child is still in the stempool, and its own embargo still runs.
    BOOST_CHECK(stempool.exists(child->GetHash()));
    BOOST_CHECK(connman.isTxDandelionEmbargoed(child->GetHash()));
    // Control: the refused transaction the stempool held is dropped, and its child with it.
    BOOST_CHECK(!stempool.exists(orphan->GetHash()));
    BOOST_CHECK(!stempool.exists(orphan_child->GetHash()));
    // Both marks ended, and the mined transaction's copy went with its embargo entry.
    LOCK(connman.m_dandelion_embargo_mutex);
    BOOST_CHECK(connman.m_dandelion_publishing.empty());
    BOOST_CHECK(connman.m_dandelion_retained.count(mined->GetHash()) == 0);
}

// The public child of a stem transaction mined before its embargo ends: it is in the mempool and, as every mempool
// transaction is, in the stempool. The refused publish of the mined one must not take it out of the stempool, nor tell
// the wallet it left.
BOOST_AUTO_TEST_CASE(a_mined_fluff_leaves_its_public_child_in_both_pools)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key;
    key.MakeNewKey(true);
    const CMutableTransaction mined_mtx = StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN));
    const CTransactionRef mined = MakeTransactionRef(mined_mtx);
    const CTransactionRef child = MakeTransactionRef(StemSpend(*this, mined, 0, 101, key, key, CAmount(199998 * COIN)));
    AddToStempool(stempool, mined);
    AddToStempool(stempool, child);
    connman.retainDandelionTx(mined->GetHash(), mined);
    CreateAndProcessBlock({mined_mtx}, GetScriptForDestination(PKHash(key.GetPubKey())));
    SyncWithValidationInterfaceQueue();
    BOOST_REQUIRE(!stempool.exists(mined->GetHash()));
    BOOST_REQUIRE(stempool.exists(child->GetHash()));
    // The child goes public: it spends a confirmed coin now.
    {
        LOCK(cs_main);
        BOOST_REQUIRE(AcceptToMemoryPool(m_node.chainman->ActiveChainstate(), mempool, child, /*bypass_limits=*/false).m_result_type == MempoolAcceptResult::ResultType::VALID);
    }
    WITH_LOCK(connman.m_dandelion_embargo_mutex, connman.mDandelionEmbargo[mined->GetHash()] = std::chrono::microseconds{1});

    auto tracker = std::make_shared<RemovalTracker>();
    RegisterSharedValidationInterface(tracker);
    LogLineCounter mined_line{strprintf("Failed to move tx %s to mempool: txn-already-known; it is no longer in the stempool, so nothing is dropped", mined->GetHash().ToString())};
    m_node.peerman->CheckDandelionEmbargoes();
    SyncWithValidationInterfaceQueue();

    BOOST_CHECK_EQUAL(mined_line.Count(), 1);
    // THE ASSERTION: the public child is still in both pools, and the wallet heard of no removal.
    BOOST_CHECK(mempool.exists(child->GetHash()));
    BOOST_CHECK(stempool.exists(child->GetHash()));
    BOOST_CHECK_EQUAL(tracker->StempoolCount(child->GetHash()), 0);

    UnregisterSharedValidationInterface(tracker);
    SyncWithValidationInterfaceQueue();
}

// A transaction that reaches the mempool by ordinary relay while the embargo pass holds it between the end of its
// embargo and its publish. The pass's own accept then meets it in the mempool (txn-already-in-mempool) and treats it
// as published: it stays in the stempool, as BIP 156 requires of a typical arrival, and its publishing mark ends. A
// second thread makes the arrival inside the test-only hold (-dandelionpublishdelay, read on regtest only).
BOOST_AUTO_TEST_CASE(a_relay_during_publish_is_kept_and_unmarked)
{
    CTxMemPool& mempool = *m_node.mempool;
    CTxMemPool& stempool = *m_node.stempool;
    CConnman& connman = *m_node.connman;

    CKey key;
    key.MakeNewKey(true);
    const CTransactionRef tx = MakeTransactionRef(StemSpend(*this, m_coinbase_txns[0], 0, 0, coinbaseKey, key, CAmount(199999 * COIN)));
    AddToStempool(stempool, tx);
    WITH_LOCK(connman.m_dandelion_embargo_mutex, connman.mDandelionEmbargo[tx->GetHash()] = std::chrono::microseconds{1});

    gArgs.ForceSetArg("-dandelionpublishdelay", "2000");
    LogLineCounter hold_line{"-dandelionpublishdelay hold start"};
    LogLineCounter keep_line{strprintf("%s is in the mempool already (txn-already-in-mempool); keeping it in the stempool",
                                       tx->GetHash().ToString())};
    bool relayed{false};
    std::thread relay{[&] {
        // Half a second into the 2 s hold: the pass has erased the entry and marked the transaction, and sleeps.
        UninterruptibleSleep(std::chrono::milliseconds{500});
        LOCK(cs_main);
        relayed = AcceptToMemoryPool(m_node.chainman->ActiveChainstate(), mempool, tx, /*bypass_limits=*/false).m_result_type ==
                  MempoolAcceptResult::ResultType::VALID;
    }};
    m_node.peerman->CheckDandelionEmbargoes();
    relay.join();
    gArgs.ForceSetArg("-dandelionpublishdelay", "0");
    SyncWithValidationInterfaceQueue();

    // Controls: the pass was held, and the arrival came inside the hold, so the pass's own accept met it.
    BOOST_CHECK_EQUAL(hold_line.Count(), 1);
    BOOST_CHECK(relayed);
    BOOST_CHECK_EQUAL(keep_line.Count(), 1);
    // THE ASSERTION: kept in the stempool as well as the mempool, and no longer marked as being published.
    BOOST_CHECK(mempool.exists(tx->GetHash()));
    BOOST_CHECK(stempool.exists(tx->GetHash()));
    LOCK(connman.m_dandelion_embargo_mutex);
    BOOST_CHECK(connman.m_dandelion_publishing.empty());
}

BOOST_AUTO_TEST_SUITE_END()
