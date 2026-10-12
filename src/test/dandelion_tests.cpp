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
//     entry, and a mempool removal never raises it.
//
// Removal on block connection uses the BLOCK reason, which fires no TransactionRemovedFromMempool
// signal -- correct here, because a wallet learns of the confirmation from BlockConnected, not from
// a stempool eviction.

#include <common/args.h>
#include <consensus/amount.h>
#include <key.h>
#include <net.h>
#include <net_processing.h>
#include <node/transaction.h>
#include <primitives/transaction.h>
#include <script/standard.h>
#include <sync.h>
#include <test/util/logging.h>
#include <test/util/net.h>
#include <test/util/setup_common.h>
#include <test/util/txmempool.h>
#include <txmempool.h>
#include <uint256.h>
#include <util/error.h>
#include <util/time.h>
#include <validation.h>
#include <validationinterface.h>

#include <boost/test/unit_test.hpp>

#include <algorithm>
#include <chrono>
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
// stempool. Its embargo entry is consumed, so it can never fluff again; keeping it would only let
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
    // Both embargo entries were consumed.
    {
        LOCK(connman.m_dandelion_embargo_mutex);
        BOOST_CHECK(connman.mDandelionEmbargo.empty());
    }

    UnregisterSharedValidationInterface(tracker);
    SyncWithValidationInterfaceQueue();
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

BOOST_AUTO_TEST_SUITE_END()
