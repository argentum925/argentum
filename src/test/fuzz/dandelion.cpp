// Copyright (c) 2026 The argentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
//
// arg: fuzz coverage for the dandelion routing and embargo state. These reach code the functional
// suite drives only through well-formed sequences: arbitrary interleavings of embargo insert,
// query, release and retention, and shuffles run against peer sets that appear and vanish. The
// invariants checked are the ones the stem phase depends on -- an embargo that answers
// consistently, a retained-byte accounting that never underflows (the assert in
// CConnman::releaseDandelionTx, which every embargo removal runs), and a destination that is never
// handed out when dandelion is not routing.

#include <chainparams.h>
#include <net.h>
#include <primitives/transaction.h>
#include <test/fuzz/FuzzedDataProvider.h>
#include <test/fuzz/fuzz.h>
#include <test/fuzz/util.h>
#include <test/fuzz/util/net.h>
#include <test/util/net.h>
#include <test/util/setup_common.h>
#include <txmempool.h>
#include <uint256.h>

#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <vector>

namespace {
const TestingSetup* g_dandelion_setup;

uint256 ConsumeHash(FuzzedDataProvider& fdp)
{
    uint256 hash;
    const auto hash_bytes = fdp.ConsumeBytes<uint8_t>(32);
    if (hash_bytes.size() == 32) {
        std::memcpy(hash.begin(), hash_bytes.data(), 32);
    }
    return hash;
}
} // namespace

void initialize_dandelion()
{
    static const auto testing_setup = MakeNoLogFileContext<const TestingSetup>();
    g_dandelion_setup = testing_setup.get();
}

// Embargo bookkeeping under arbitrary operation orders.
FUZZ_TARGET(dandelion_embargo, .init = initialize_dandelion)
{
    FuzzedDataProvider fdp(buffer.data(), buffer.size());

    ConnmanTestMsg connman{fdp.ConsumeIntegral<uint64_t>(),
                           fdp.ConsumeIntegral<uint64_t>(),
                           *g_dandelion_setup->m_node.addrman,
                           *g_dandelion_setup->m_node.netgroupman,
                           Params()};

    std::vector<uint256> inserted;

    LIMITED_WHILE(fdp.remaining_bytes() > 0, 1000) {
        CallOneOf(
            fdp,
            [&] {
                const uint256 hash = ConsumeHash(fdp);
                auto embargo = std::chrono::microseconds{fdp.ConsumeIntegral<int64_t>()};
                (void)connman.insertDandelionEmbargo(hash, embargo, *g_dandelion_setup->m_node.mempool);
                inserted.push_back(hash);
                // An embargo just inserted with a future expiry must read as embargoed; the
                // stem phase's whole refusal to serve rests on this answer.
                if (embargo > GetTime<std::chrono::microseconds>()) {
                    assert(connman.isTxDandelionEmbargoed(hash));
                }
            },
            [&] {
                if (inserted.empty()) return;
                const auto& hash = inserted[fdp.ConsumeIntegralInRange<size_t>(0, inserted.size() - 1)];
                (void)connman.isTxDandelionEmbargoed(hash);
            },
            [&] {
                (void)connman.isTxDandelionEmbargoed(ConsumeHash(fdp));
            },
            [&] {
                if (inserted.empty()) return;
                const size_t idx = fdp.ConsumeIntegralInRange<size_t>(0, inserted.size() - 1);
                (void)connman.removeDandelionEmbargo(inserted[idx]);
                // Removal is final: a released transaction is no longer embargoed, so it can be
                // served and can fluff.
                assert(!connman.isTxDandelionEmbargoed(inserted[idx]));
            },
            [&] {
                (void)connman.removeDandelionEmbargo(ConsumeHash(fdp));
            },
            [&] {
                // Retention: embargoed transactions are kept so an evicted stem entry can still
                // fluff. The byte accounting is capped and must stay consistent with the map.
                if (inserted.empty()) return;
                const auto& hash = inserted[fdp.ConsumeIntegralInRange<size_t>(0, inserted.size() - 1)];
                CMutableTransaction mtx;
                mtx.vin.resize(1);
                mtx.vin[0].prevout = COutPoint(ConsumeHash(fdp), fdp.ConsumeIntegral<uint32_t>());
                mtx.vout.resize(1);
                mtx.vout[0].nValue = fdp.ConsumeIntegral<int64_t>();
                connman.retainDandelionTx(hash, MakeTransactionRef(mtx));
            });
    }

    // Draining every embargo must leave no embargo behind; each removal also releases that
    // transaction's retained copy, if one exists.
    for (const auto& hash : inserted) {
        (void)connman.removeDandelionEmbargo(hash);
        assert(!connman.isTxDandelionEmbargoed(hash));
    }
}

// Routing: shuffles against peer sets, with destination selection checked against whether the node
// is routing at all.
FUZZ_TARGET(dandelion_routing, .init = initialize_dandelion)
{
    FuzzedDataProvider fdp(buffer.data(), buffer.size());

    ConnmanTestMsg connman{fdp.ConsumeIntegral<uint64_t>(),
                           fdp.ConsumeIntegral<uint64_t>(),
                           *g_dandelion_setup->m_node.addrman,
                           *g_dandelion_setup->m_node.netgroupman,
                           Params()};

    // arg: a peer is inbound XOR outbound -- the connection manager cannot produce one that is
    // both, and the routing invariant below is only sound under that constraint: a stem
    // transaction arrives from an inbound peer and is routed to an outbound one. Keep the peer
    // count small so the interaction loop below still gets input to work with; node construction
    // is expensive in bytes and would otherwise consume the whole buffer.
    std::vector<CNode*> inbound_nodes;
    const size_t num_nodes = fdp.ConsumeIntegralInRange<size_t>(0, 6);
    for (size_t i = 0; i < num_nodes && fdp.remaining_bytes() > 0; ++i) {
        CNode* pnode = ConsumeNodeAsUniquePtr(fdp).release();
        connman.AddTestNode(*pnode);
        if (fdp.ConsumeBool()) {
            connman.AddDandelionOutboundTest(pnode);
        } else {
            connman.AddDandelionInboundTest(pnode);
            inbound_nodes.push_back(pnode);
        }
    }

    LIMITED_WHILE(fdp.remaining_bytes() > 0, 128) {
        if (fdp.ConsumeBool()) connman.DandelionShuffleTest();

        // Route from each inbound peer in turn, so the invariants below are actually reached
        // rather than depending on a lucky draw.
        CNode* pfrom = nullptr;
        if (!inbound_nodes.empty()) {
            pfrom = inbound_nodes[fdp.ConsumeIntegralInRange<size_t>(0, inbound_nodes.size() - 1)];
        }

        CNode* const destination = connman.getDandelionDestination(pfrom);
        // A node that is not routing must hand out no destination: a stem transaction with
        // nowhere to go must wait for its embargo, never travel on an unrouted edge.
        if (!connman.usingDandelion()) {
            assert(destination == nullptr);
        }
        // A transaction is never routed back to the peer it came from -- that hands its source
        // the one observation the stem phase hides.
        if (destination != nullptr && pfrom != nullptr) {
            assert(destination != pfrom);
        }

        (void)connman.setLocalDandelionDestination();
        (void)connman.isLocalDandelionDestinationSet();
        (void)connman.getAllDandelionDestinations();

        if (fdp.ConsumeBool()) {
            (void)connman.localDandelionDestinationPushInventory(
                CInv(fdp.ConsumeBool() ? MSG_TX : MSG_WTX, ConsumeHash(fdp)));
        }
    }

    connman.ClearTestNodes();
}

// Stem relay: embargo lifecycle interleaved with pushes to the local destination, across shuffles
// that replace that destination underneath.
FUZZ_TARGET(dandelion_stem, .init = initialize_dandelion)
{
    FuzzedDataProvider fdp(buffer.data(), buffer.size());

    ConnmanTestMsg connman{fdp.ConsumeIntegral<uint64_t>(),
                           fdp.ConsumeIntegral<uint64_t>(),
                           *g_dandelion_setup->m_node.addrman,
                           *g_dandelion_setup->m_node.netgroupman,
                           Params()};

    const size_t num_nodes = fdp.ConsumeIntegralInRange<size_t>(0, 6);
    for (size_t i = 0; i < num_nodes && fdp.remaining_bytes() > 0; ++i) {
        CNode* pnode = ConsumeNodeAsUniquePtr(fdp).release();
        connman.AddTestNode(*pnode);
        // Inbound XOR outbound, as the connection manager produces them.
        if (fdp.ConsumeBool()) {
            connman.AddDandelionOutboundTest(pnode);
        } else {
            connman.AddDandelionInboundTest(pnode);
        }
    }

    std::vector<uint256> hashes;

    LIMITED_WHILE(fdp.remaining_bytes() > 0, 256) {
        const uint256 hash = ConsumeHash(fdp);
        hashes.push_back(hash);

        auto embargo = std::chrono::microseconds{fdp.ConsumeIntegral<int64_t>()};
        (void)connman.insertDandelionEmbargo(hash, embargo, *g_dandelion_setup->m_node.mempool);
        (void)connman.isTxDandelionEmbargoed(hash);

        (void)connman.localDandelionDestinationPushInventory(
            CInv(fdp.ConsumeBool() ? MSG_TX : MSG_WTX, hash));

        if (fdp.ConsumeBool()) connman.DandelionShuffleTest();
        if (fdp.ConsumeBool()) (void)connman.removeDandelionEmbargo(hash);
    }

    for (const auto& hash : hashes) {
        (void)connman.removeDandelionEmbargo(hash);
        assert(!connman.isTxDandelionEmbargoed(hash));
    }

    connman.ClearTestNodes();
}
