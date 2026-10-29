// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_NET_PROCESSING_H
#define DIGIBYTE_NET_PROCESSING_H

#include <net.h>
#include <validationinterface.h>

class AddrMan;
class CChainParams;
class CTxMemPool;
class ChainstateManager;

/** Whether transaction reconciliation protocol should be enabled by default. */
static constexpr bool DEFAULT_TXRECONCILIATION_ENABLE{false};
/** Default for -maxorphantx, maximum number of orphan transactions kept in memory */
static const uint32_t DEFAULT_MAX_ORPHAN_TRANSACTIONS{100};
/** Default number of non-mempool transactions to keep around for block reconstruction. Includes
    orphan, replaced, and rejected transactions. */
static const uint32_t DEFAULT_BLOCK_RECONSTRUCTION_EXTRA_TXN{100};
/** Probability (percentage) that a Dandelion transaction enters fluff phase */
static const unsigned int DANDELION_FLUFF = 10;
static const bool DEFAULT_PEERBLOOMFILTERS = false;
static const bool DEFAULT_PEERBLOCKFILTERS = false;
/** Threshold for marking a node to be discouraged, e.g. disconnected and added to the discouragement filter. */
static const int DISCOURAGEMENT_THRESHOLD{100};
/** Maximum number of outstanding CMPCTBLOCK requests for the same block. */
static const unsigned int MAX_CMPCTBLOCKS_INFLIGHT_PER_BLOCK = 3;
/** Maximum byte size of a 'headers' message. Enforced (send + receive) only against peers at
 *  nVersion >= SIZE_HEADERS_LIMIT_VERSION. It must exceed THRESHOLD_HEADERS_SIZE by more than the largest
 *  header there can be, since the send loop stops only after the header that reaches the threshold. A
 *  merge-mined header carries its CAuxPow, which weighs four times against MAX_BLOCK_WEIGHT, so at most about
 *  10 MB. The getheaders send sum and the receive sums add up the serialized headers only, not the tx count after
 *  each header or the list's count prefix, so the wire payload exceeds the sum by at least one byte per header plus that
 *  prefix. */
static const unsigned int MAX_HEADERS_SIZE = (16 << 20); // 16 MiB
/** Soft byte-size "has-more" target: a NEW peer whose served batch reaches this is assumed to have
 *  more headers even with < MAX_HEADERS_RESULTS of them, and the send loop stops here. Must be
 *  < MAX_HEADERS_SIZE so a batch that stops at the soft target never trips the hard receive reject. */
static const unsigned int THRESHOLD_HEADERS_SIZE = (4 << 20); // 4 MiB soft, as Namecoin
/** Number of headers sent in one getheaders result. We rely on the assumption that if a peer sends
 *  fewer than its cap, we reached its tip (nCount == cap => "has more, keep asking"). Version-gated:
 *   - NEW peers (nVersion >= SIZE_HEADERS_LIMIT_VERSION): MAX_HEADERS_RESULTS = 20,000, cutting
 *     headers-sync round-trips ~2.5x between new nodes where headers carry no proof. Where they do,
 *     THRESHOLD_HEADERS_SIZE stops the batch first.
 *   - LEGACY v14 peers (nVersion == 1090000): MAX_HEADERS_RESULTS_LEGACY = 8,000, v14's own
 *     value -- it MUST stay 8,000 or the count-only "has-more" heuristic misfires and legacy sync stalls.
 *  History: the DGB base shipped a FLAT 20,000 for every peer; against legacy 8,000-batches that read as
 *  "peer done" and stalled sync after one batch, so it was reverted to a flat 8,000 + the version-gated
 *  byte-SIZE bound (THRESHOLD/MAX_HEADERS_SIZE). This re-introduces 20,000 but ONLY for new peers, behind
 *  the same version gate, so the legacy stall cannot recur. Changing a peer-class's value is a protocol
 *  upgrade. (Full context: doc/argentum-v2-transport.md.) */
static const unsigned int MAX_HEADERS_RESULTS = 20000;
static const unsigned int MAX_HEADERS_RESULTS_LEGACY = 8000;
/** arg: byte bounds for a 'headers' batch SERVED to a LEGACY v14 peer. v14's wire cap is
 *  32 MiB and it DISCONNECTS on any larger message, so an over-cap batch (an 8,000-run of
 *  auxpow headers averaging > 4 KiB) would wedge that peer in a disconnect-retry loop with
 *  zero progress. v14 asks for more only after a full 8,000-count batch, so a size-stopped
 *  short batch merely pauses its sync until the next tip announcement re-triggers getheaders
 *  from its locator -- a crawl, not a wedge, and only in a region that would overflow anyway.
 *  The hard cap leaves room under v14's receive cap for the rest of the message, a byte per
 *  header and the count of headers, which the byte sums leave out. The send loop stops before
 *  a header that would pass it. Receive-side legacy handling stays
 *  count-only: a real v14 SENDER has no size-stop, so a short batch from one still means
 *  "done" (the asymmetry is derived, not accidental). */
static const unsigned int LEGACY_MAX_HEADERS_SIZE = (32 << 20) - MAX_HEADERS_RESULTS_LEGACY - 3; // v14 MAX_PROTOCOL_MESSAGE_LENGTH, less the rest of the message
static const unsigned int LEGACY_THRESHOLD_HEADERS_SIZE = (30 << 20); // 30 MiB soft send-stop

struct CNodeStateStats {
    int nSyncHeight = -1;
    int nCommonHeight = -1;
    int m_starting_height = -1;
    std::chrono::microseconds m_ping_wait;
    std::vector<int> vHeightInFlight;
    bool m_relay_txs;
    CAmount m_fee_filter_received;
    uint64_t m_addr_processed = 0;
    uint64_t m_addr_rate_limited = 0;
    bool m_addr_relay_enabled{false};
    ServiceFlags their_services;
    int64_t presync_height{-1};
};

class PeerManager : public CValidationInterface, public NetEventsInterface
{
public:
    struct Options {
        //! Whether this node is running in -blocksonly mode
        bool ignore_incoming_txs{DEFAULT_BLOCKSONLY};
        //! Whether transaction reconciliation protocol is enabled
        bool reconcile_txs{DEFAULT_TXRECONCILIATION_ENABLE};
        //! Maximum number of orphan transactions kept in memory
        uint32_t max_orphan_txs{DEFAULT_MAX_ORPHAN_TRANSACTIONS};
        //! Number of non-mempool transactions to keep around for block reconstruction. Includes
        //! orphan, replaced, and rejected transactions.
        uint32_t max_extra_txs{DEFAULT_BLOCK_RECONSTRUCTION_EXTRA_TXN};
        //! Whether all P2P messages are captured to disk
        bool capture_messages{false};
        //! Whether or not the internal RNG behaves deterministically (this is
        //! a test-only option).
        bool deterministic_rng{false};
        //! Maximum byte size of a 'headers' message enforced against size-limit
        //! peers, i.e. the hard receive cap (this is a test-only option).
        uint32_t max_headers_size{MAX_HEADERS_SIZE};
        //! Byte-size threshold at which a size-limit peer's served 'headers' batch
        //! is assumed to have more, i.e. the soft send-stop (this is a test-only option).
        uint32_t threshold_headers_size{THRESHOLD_HEADERS_SIZE};
        //! Per-'headers'-message COUNT cap for NEW peers (nVersion >= SIZE_HEADERS_LIMIT_VERSION):
        //! serve/continuation/receive-reject bound (this is a test-only override; default 20,000).
        uint32_t max_headers_results{MAX_HEADERS_RESULTS};
        //! Per-'headers'-message COUNT cap for LEGACY (v14, nVersion == 1090000) peers, which
        //! must stay at v14's 8,000 for the count-only "has-more" heuristic (test-only override).
        uint32_t legacy_max_headers_results{MAX_HEADERS_RESULTS_LEGACY};
        //! Hard byte cap on a 'headers' batch SERVED to a legacy v14 peer -- just under v14's 32 MiB
        //! wire cap, above which it disconnects (this is a test-only override).
        uint32_t legacy_max_headers_size{LEGACY_MAX_HEADERS_SIZE};
        //! Soft byte send-stop for a legacy v14 peer's served batch (test-only override).
        uint32_t legacy_threshold_headers_size{LEGACY_THRESHOLD_HEADERS_SIZE};
    };

    static std::unique_ptr<PeerManager> make(CConnman& connman, AddrMan& addrman,
                                             BanMan* banman, ChainstateManager& chainman,
                                             CTxMemPool& pool, CTxMemPool& stempool, Options opts);
    virtual ~PeerManager() { }

    /**
     * Attempt to manually fetch block from a given peer. We must already have the header.
     *
     * @param[in]  peer_id      The peer id
     * @param[in]  block_index  The blockindex
     * @returns std::nullopt if a request was successfully made, otherwise an error message
     */
    virtual std::optional<std::string> FetchBlock(NodeId peer_id, const CBlockIndex& block_index) = 0;

    /** Begin running background tasks, should only be called once */
    virtual void StartScheduledTasks(CScheduler& scheduler) = 0;

    /** Get statistics from node state */
    virtual bool GetNodeStateStats(NodeId nodeid, CNodeStateStats& stats) const = 0;

    /** Whether this node ignores txs received over p2p. */
    virtual bool IgnoresIncomingTxs() = 0;

    /** Relay transaction to all peers. */
    virtual void RelayTransaction(const uint256& txid, const uint256& wtxid) = 0;

    /** Send ping message to all peers */
    virtual void SendPings() = 0;

    /** Set the best height */
    virtual void SetBestHeight(int height) = 0;

    /**
     * Increment peer's misbehavior score. If the new value >= DISCOURAGEMENT_THRESHOLD, mark the node
     * to be discouraged, meaning the peer might be disconnected and added to the discouragement filter.
     * Public for unit testing.
     */
    virtual void Misbehaving(const NodeId pnode, const int howmuch, const std::string& message) = 0;
    /* Public for unit testing. */
    virtual void UnitTestMisbehaving(NodeId peer_id, int howmuch) = 0;

    /**
     * Evict extra outbound peers. If we think our tip may be stale, connect to an extra outbound.
     * Public for unit testing.
     */
    virtual void CheckForStaleTipAndEvictPeers() = 0;

    /** Process a single message from a peer. Public for fuzz testing */
    virtual void ProcessMessage(CNode& pfrom, const std::string& msg_type, CDataStream& vRecv,
                                const std::chrono::microseconds time_received, const std::atomic<bool>& interruptMsgProc) EXCLUSIVE_LOCKS_REQUIRED(g_msgproc_mutex) = 0;

    /** This function is used for testing the stale tip eviction logic, see denialofservice_tests.cpp */
    virtual void UpdateLastBlockAnnounceTime(NodeId node, int64_t time_in_seconds) = 0;

    // DigiByte-specific Dandelion++ methods
    virtual void RelayDandelionTransaction(const CTransaction& tx, CNode* pfrom) EXCLUSIVE_LOCKS_REQUIRED(::cs_main) = 0;
    virtual void CheckDandelionEmbargoes() = 0;
    virtual bool PushDandelionInventory(CNode* pnode, const CInv& inv) = 0;
    virtual void PushDandelionTransaction(const uint256& txid) = 0;
};

/** arg: Dandelion. True when tx spends a transaction held in the stempool until the wallet's resend
 *  (CConnman::m_dandelion_held) that is not public yet. BroadcastTransaction refuses or holds such a spend, and
 *  the stem receive path refuses one from a peer. */
bool SpendsHeldTransaction(const CConnman& connman, const CTxMemPool& stempool, const CTxMemPool& mempool, const CTransaction& tx);

#endif // DIGIBYTE_NET_PROCESSING_H
