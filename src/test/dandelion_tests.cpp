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
//   * mining a stem parent removes only the parent, because removeForBlock removes exactly the
//     transactions in the block; a stem child still under its own embargo stays and is mined in
//     turn;
//   * a policy removal from the stempool (eviction, expiry, a reorg mirror) fires no
//     TransactionRemovedFromMempool signal, while the same removal from the mempool does.
//
// Removal on block connection uses the BLOCK reason, which fires no TransactionRemovedFromMempool
// signal -- correct here, because a wallet learns of the confirmation from BlockConnected, not from
// a stempool eviction.

#include <consensus/amount.h>
#include <key.h>
#include <net.h>
#include <net_processing.h>
#include <primitives/transaction.h>
#include <script/standard.h>
#include <sync.h>
#include <test/util/setup_common.h>
#include <test/util/txmempool.h>
#include <txmempool.h>
#include <uint256.h>
#include <validation.h>
#include <validationinterface.h>

#include <boost/test/unit_test.hpp>

#include <vector>

namespace {
/** Records TransactionRemovedFromMempool so a case can assert a stem transaction left silently
 *  (via the BLOCK reason, which fires no signal) rather than through a policy removal. */
struct RemovalTracker final : public CValidationInterface {
    void TransactionRemovedFromMempool(const CTransactionRef& tx, MemPoolRemovalReason reason, uint64_t /*mempool_sequence*/) override
        EXCLUSIVE_LOCKS_REQUIRED(!m_mutex)
    {
        LOCK(m_mutex);
        m_removals.emplace_back(tx->GetHash(), reason);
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

    Mutex m_mutex;
    std::vector<std::pair<uint256, MemPoolRemovalReason>> m_removals GUARDED_BY(m_mutex);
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
// the stempool and is mined in turn. removeForBlock removes exactly the block's transactions, so it
// can never strand an unconfirmed child.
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

// A stem transaction whose embargo expires but whose mempool acceptance FAILS is dropped from the
// stempool. Its embargo entry is consumed, so it can never fluff again; keeping it would only let
// it answer dandelion getdata and admit stem children that can never be accepted themselves. The
// drop is silent, like every stempool removal. The valid twin is the control: its fluff succeeds,
// it enters the mempool, and it STAYS in the stempool -- the superset is preserved.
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
    // The rejected transaction is dropped from the stempool, silently.
    BOOST_CHECK(!mempool.exists(bad_tx->GetHash()));
    BOOST_CHECK(!stempool.exists(bad_tx->GetHash()));
    BOOST_CHECK_EQUAL(tracker->Count(bad_tx->GetHash()), 0);
    // Both embargo entries were consumed.
    {
        LOCK(connman.m_dandelion_embargo_mutex);
        BOOST_CHECK(connman.mDandelionEmbargo.empty());
    }

    UnregisterSharedValidationInterface(tracker);
    SyncWithValidationInterfaceQueue();
}

BOOST_AUTO_TEST_SUITE_END()
