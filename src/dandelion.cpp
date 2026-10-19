// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#if defined(HAVE_CONFIG_H)
#include <config/argentum-config.h>
#endif

#include <net.h>
#include <shutdown.h>
#include <logging.h>
#include <random.h>
#include <validation.h>
#include <common/args.h>

bool CConnman::isDandelionInbound(const CNode* const pnode) const
{
    LOCK(m_nodes_mutex);
    return (std::find(vDandelionInbound.begin(), vDandelionInbound.end(), pnode) != vDandelionInbound.end());
}

bool CConnman::isLocalDandelionDestinationSet() const
{
    LOCK(m_nodes_mutex);
    return (localDandelionDestination != nullptr);
}

bool CConnman::setLocalDandelionDestination()
{
    LOCK(m_nodes_mutex);
    if (!isLocalDandelionDestinationSet()) {
        localDandelionDestination = SelectFromDandelionDestinations();
        LogPrint(BCLog::DANDELION, "Set local Dandelion destination:\n%s", GetDandelionRoutingDataDebugString());
    }
    return isLocalDandelionDestinationSet();
}

CNode* CConnman::getDandelionDestination(CNode* pfrom)
{
    LOCK(m_nodes_mutex);
    for (auto const& e : mDandelionRoutes) {
        if (pfrom == e.first) {
            return e.second;
        }
    }
    CNode* newPto = SelectFromDandelionDestinations();
    if (newPto != nullptr) {
        mDandelionRoutes.insert(std::make_pair(pfrom, newPto));
        LogPrint(BCLog::DANDELION, "Added Dandelion route:\n%s", GetDandelionRoutingDataDebugString());
    }
    return newPto;
}

bool CConnman::localDandelionDestinationPushInventory(const CInv& inv)
{
    LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory called for %s\n", inv.ToString());
    
    // Check if Dandelion is enabled
    if (!gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION)) {
        LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Dandelion disabled\n");
        return false;
    }
    
    // Try all available destinations if the primary one fails
    std::vector<CNode*> triedDestinations;
    bool hasDandelionPeers = false;
    
    {
        LOCK(m_nodes_mutex);
        // Log current Dandelion state
        LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Current Dandelion state - Inbound=%d, Outbound=%d, Destinations=%d\n",
                 vDandelionInbound.size(), vDandelionOutbound.size(), vDandelionDestination.size());
        
        hasDandelionPeers = !vDandelionDestination.empty();
        
        // arg: while no origination destination is set -- from start-up until the first shuffle, or after it left with no
        // replacement -- the push picks one as the BIP 156 reference does, through setLocalDandelionDestination:
        // uniformly at random among the destinations carrying the fewest routes (d043e36bb net.cpp:1504-1514). Taking the
        // first slot that accepts, in connection order, gave a peer that connected first every transaction this node made
        // until the first shuffle. m_nodes_mutex is recursive.
        if (!localDandelionDestination) setLocalDandelionDestination();

        // Try the current local destination first
        // arg: every line in this function fires once per stem push, so at default level
        // its timing alone tells a log reader the moment this node handed a transaction
        // into the stem -- the fact the stem phase exists to hide. Dandelion category
        // throughout.
        if (localDandelionDestination) {
            if (m_msgproc) {
                LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Trying existing destination peer=%d\n", localDandelionDestination->GetId());
                if (m_msgproc->PushDandelionInventory(localDandelionDestination, inv)) {
                    LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Successfully pushed to peer=%d\n", localDandelionDestination->GetId());
                    return true;
                }
                LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Failed to push to peer=%d (no tx_relay, or it takes no transactions)\n", localDandelionDestination->GetId());
                triedDestinations.push_back(localDandelionDestination);
            }
        }
        
        // If primary destination failed or doesn't exist, try other destinations
        for (CNode* candidate : vDandelionDestination) {
            // Skip if we already tried this destination
            if (std::find(triedDestinations.begin(), triedDestinations.end(), candidate) != triedDestinations.end()) {
                continue;
            }
            
            if (m_msgproc) {
                LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Trying alternate destination peer=%d\n", candidate->GetId());
                if (m_msgproc->PushDandelionInventory(candidate, inv)) {
                    // Update local destination to this working peer
                    localDandelionDestination = candidate;
                    LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Successfully pushed to alternate peer=%d, updated as new local destination\n", candidate->GetId());
                    return true;
                }
                LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Failed to push to alternate peer=%d\n", candidate->GetId());
                triedDestinations.push_back(candidate);
            }
        }
        
        // If all existing destinations failed, try to select a new one
        localDandelionDestination = SelectFromDandelionDestinations();
        if (localDandelionDestination && m_msgproc) {
            // Skip if we already tried this destination
            if (std::find(triedDestinations.begin(), triedDestinations.end(), localDandelionDestination) == triedDestinations.end()) {
                LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Trying newly selected destination peer=%d\n", localDandelionDestination->GetId());
                if (m_msgproc->PushDandelionInventory(localDandelionDestination, inv)) {
                    LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Successfully pushed to new destination peer=%d\n", localDandelionDestination->GetId());
                    return true;
                }
                LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: Failed to push to new destination peer=%d\n", localDandelionDestination->GetId());
            }
        }
    }
    
    // If we have no stem destination, return false; the caller leaves the transaction embargoed
    if (!hasDandelionPeers) {
        LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: No stem destination available; the transaction stays embargoed and fluffs when its timer expires\n");
    } else {
        LogPrint(BCLog::DANDELION, "localDandelionDestinationPushInventory: All %d Dandelion destinations failed (no tx_relay, or none takes transactions); the transaction stays embargoed and fluffs when its timer expires\n",
                 triedDestinations.size());
    }
    return false;
}

DandelionEmbargoInsert CConnman::insertDandelionEmbargo(const uint256& hash, std::chrono::microseconds& embargo, const CTxMemPool& mempool) {
    LOCK(m_dandelion_embargo_mutex);
    // arg: the embargo pass is publishing this transaction. It erased the entry under this mutex and publishes after
    // releasing it, so there is no entry to find, yet the stem phase has not ended. A new entry here would let the
    // caller hand the transaction to the current stem destination, which may have changed since the first send: a
    // second stem edge, which only the originator makes. Decline, as for a transaction with an entry.
    if (m_dandelion_publishing.count(hash)) {
        LogPrint(BCLog::DANDELION, "insertDandelionEmbargo: %s is being published; no new embargo\n", hash.ToString());
        return DandelionEmbargoInsert::DECLINED;
    }
    // arg: public already. The callers check the mempool before this, and the embargo pass can publish the transaction
    // and end its mark above in between. When the publish succeeds, the pass ends the mark only once the transaction
    // is in the mempool, so one of the two is seen here. The pool lock is taken under this mutex, as in the embargo
    // pass; cs_main is not taken.
    if (mempool.exists(hash)) {
        LogPrint(BCLog::DANDELION, "insertDandelionEmbargo: %s is in the mempool; no new embargo\n", hash.ToString());
        return DandelionEmbargoInsert::DECLINED;
    }
    // arg: an embargo starts the stem phase, so the transaction no longer waits for the wallet's resend.
    m_dandelion_held.erase(hash);
    // Use insert_or_assign to allow updating existing embargo times
    auto [iter, inserted] = mDandelionEmbargo.insert_or_assign(hash, embargo);
    return inserted ? DandelionEmbargoInsert::NEW : DandelionEmbargoInsert::REARMED;
}

void CConnman::holdDandelionTx(const uint256& hash)
{
    LOCK(m_dandelion_embargo_mutex);
    // arg: one the embargo pass is publishing is about to be public, so it is not held either. Unlike
    // insertDandelionEmbargo this needs no mempool check: both callers check the mempool in the same cs_main section
    // as this call, and a transaction enters the mempool only under cs_main.
    if (mDandelionEmbargo.count(hash) || m_dandelion_publishing.count(hash)) return;
    m_dandelion_held.insert(hash);
}

bool CConnman::isDandelionHeld(const uint256& hash) const
{
    LOCK(m_dandelion_embargo_mutex);
    return m_dandelion_held.count(hash) > 0;
}

bool CConnman::isTxDandelionEmbargoed(const uint256& hash) const
{
    LOCK(m_dandelion_embargo_mutex);
    auto it = mDandelionEmbargo.find(hash);
    if (it == mDandelionEmbargo.end()) {
        return false;
    }
    // Compare current time with stored embargo time
    auto now = GetTime<std::chrono::microseconds>();
    if (now < it->second) {
        // Embargo not yet expired
        return true;
    }
    // Otherwise, embargo expired — best practice is to remove it here or in CheckDandelionEmbargoes()
    // We'll just return false, so that net_processing can proceed and eventually remove it.
    return false;
}


void CConnman::retainDandelionTx(const uint256& hash, const CTransactionRef& tx)
{
    if (!tx) return;
    LOCK(m_dandelion_embargo_mutex);
    if (m_dandelion_retained.count(hash)) return;
    // arg: the byte count and the map are only consistent if every insert and erase goes through
    // this pair of helpers -- open-coding them at the call sites is how the total drifts.
    const size_t bytes = tx->GetTotalSize();
    if (m_dandelion_retained_bytes + bytes > DANDELION_RETAINED_MAX_BYTES) {
        LogPrint(BCLog::DANDELION, "Dandelion retention full (%u bytes); not retaining %s\n",
                 m_dandelion_retained_bytes, hash.ToString());
        return;
    }
    m_dandelion_retained.emplace(hash, tx);
    m_dandelion_retained_bytes += bytes;
}

void CConnman::releaseDandelionTx(const uint256& hash)
{
    AssertLockHeld(m_dandelion_embargo_mutex);
    auto it = m_dandelion_retained.find(hash);
    if (it == m_dandelion_retained.end()) return;
    const size_t bytes = it->second->GetTotalSize();
    assert(m_dandelion_retained_bytes >= bytes);
    m_dandelion_retained_bytes -= bytes;
    m_dandelion_retained.erase(it);
}

bool CConnman::removeDandelionEmbargo(const uint256& hash)
{
    LOCK(m_dandelion_embargo_mutex);
    // A retained copy lives only as long as its embargo entry.
    releaseDandelionTx(hash);
    bool removed = false;
    for (auto iter = mDandelionEmbargo.begin(); iter != mDandelionEmbargo.end(); )
    {
        if (iter->first == hash) {
            iter = mDandelionEmbargo.erase(iter);
            removed = true;
        } else {
            ++iter;
        }
    }
    return removed;
}


CNode* CConnman::SelectFromDandelionDestinations() const
{
    std::map<CNode*, uint64_t> mDandelionDestinationCounts;
    for (size_t i = 0; i < vDandelionDestination.size(); i++) {
        mDandelionDestinationCounts.insert(std::make_pair(vDandelionDestination.at(i), 0));
    }
    for (auto& e : mDandelionDestinationCounts) {
        for (auto const& f : mDandelionRoutes) {
            if (e.first == f.second) {
                e.second += 1;
            }
        }
    }
    unsigned int minNumConnections = vDandelionInbound.size();
    for (auto const& e : mDandelionDestinationCounts) {
        if (e.second < minNumConnections) {
            minNumConnections = e.second;
        }
    }
    std::vector<CNode*> candidateDestinations;
    for (auto const& e : mDandelionDestinationCounts) {
        if (e.second == minNumConnections) {
            candidateDestinations.push_back(e.first);
        }
    }
    FastRandomContext rng;
    CNode* dandelionDestination = nullptr;
    if (candidateDestinations.size() > 0) {
        dandelionDestination = candidateDestinations.at(rng.randrange(candidateDestinations.size()));
    }
    return dandelionDestination;
}

// arg: true while any Dandelion table still names pnode -- the inbound, outbound and destination lists, either side
// of a route, or the origination destination. CloseDandelionConnections removes it from all of them.
bool CConnman::DandelionTablesHold(const CNode* pnode) const
{
    AssertLockHeld(m_nodes_mutex);
    if (localDandelionDestination == pnode) return true;
    for (const auto& [inbound, destination] : mDandelionRoutes) {
        if (inbound == pnode || destination == pnode) return true;
    }
    for (const std::vector<CNode*>* table : {&vDandelionInbound, &vDandelionOutbound, &vDandelionDestination}) {
        if (std::find(table->begin(), table->end(), pnode) != table->end()) return true;
    }
    return false;
}

void CConnman::CloseDandelionConnections(const CNode* const pnode)
{
    AssertLockHeld(m_nodes_mutex);
    // Remove pnode from vDandelionInbound, if present
    for (auto iter = vDandelionInbound.begin(); iter != vDandelionInbound.end();) {
        if (*iter == pnode) {
            iter = vDandelionInbound.erase(iter);
        } else {
            iter++;
        }
    }
    // Remove pnode from vDandelionOutbound, if present
    for (auto iter = vDandelionOutbound.begin(); iter != vDandelionOutbound.end();) {
        if (*iter == pnode) {
            iter = vDandelionOutbound.erase(iter);
        } else {
            iter++;
        }
    }
    // Remove pnode from vDandelionDestination, if present
    bool isDandelionDestination = false;
    for (auto iter = vDandelionDestination.begin(); iter != vDandelionDestination.end();) {
        if (*iter == pnode) {
            isDandelionDestination = true;
            iter = vDandelionDestination.erase(iter);
        } else {
            iter++;
        }
    }
    // Generate a replacement Dandelion destination, if necessary
    if (isDandelionDestination) {
        // Gather a vector of candidate replacements (outbound peers that are not already destinations)
        std::vector<CNode*> candidateReplacements;
        for (auto iteri = vDandelionOutbound.begin(); iteri != vDandelionOutbound.end();) {
            bool eligibleCandidate = true;
            for (auto iterj = vDandelionDestination.begin(); iterj != vDandelionDestination.end();) {
                if (*iteri == *iterj) {
                    eligibleCandidate = false;
                    iterj = vDandelionDestination.end();
                } else {
                    iterj++;
                }
            }
            if (eligibleCandidate) {
                candidateReplacements.push_back(*iteri);
            }
            iteri++;
        }
        // Select a candidate to be the replacement destination
        FastRandomContext rng;
        CNode* replacementDestination = nullptr;
        if (candidateReplacements.size() > 0) {
            replacementDestination = candidateReplacements.at(rng.randrange(candidateReplacements.size()));
        }
        if (replacementDestination != nullptr) {
            vDandelionDestination.push_back(replacementDestination);
        }
    }
    // Generate a replacement pnode, to be used if necessary
    CNode* newPto = SelectFromDandelionDestinations();
    // Remove from mDandelionRoutes, if present; if destination, try to replace
    for (auto iter = mDandelionRoutes.begin(); iter != mDandelionRoutes.end();) {
        if (iter->first == pnode) {
            iter = mDandelionRoutes.erase(iter);
        } else if (iter->second == pnode) {
            if (newPto == nullptr) {
                iter = mDandelionRoutes.erase(iter);
            } else {
                iter->second = newPto;
                iter++;
            }
        } else {
            iter++;
        }
    }
    // Replace localDandelionDestination if equal to pnode
    if (localDandelionDestination == pnode) {
        CNode* oldDestination = localDandelionDestination;
        localDandelionDestination = newPto;

        // Stem transactions queued for the departing peer are not re-sent -- they wait out
        // their embargoes and fluff. Do not add a re-route here: a relayed transaction belongs
        // to its inbound connection's edge, so only our own could move, which would mark it
        // as ours.

        // Log the change
        if (oldDestination && !newPto) {
            LogPrint(BCLog::DANDELION, "CloseDandelionConnections: Lost local Dandelion destination (peer=%d), no replacement available\n", 
                     oldDestination->GetId());
        } else if (oldDestination && newPto) {
            LogPrint(BCLog::DANDELION, "CloseDandelionConnections: Replaced local Dandelion destination from peer=%d to peer=%d\n", 
                     oldDestination->GetId(), newPto->GetId());
        }
    }
}

std::string CConnman::GetDandelionRoutingDataDebugString() const
{
    std::string dandelionRoutingDataDebugString = "";
    dandelionRoutingDataDebugString.append("  vDandelionInbound: ");
    for (auto const& e : vDandelionInbound) {
        dandelionRoutingDataDebugString.append(std::to_string(e->GetId()) + " ");
    }
    dandelionRoutingDataDebugString.append("\n  vDandelionOutbound: ");
    for (auto const& e : vDandelionOutbound) {
        dandelionRoutingDataDebugString.append(std::to_string(e->GetId()) + " ");
    }
    dandelionRoutingDataDebugString.append("\n  vDandelionDestination: ");
    for (auto const& e : vDandelionDestination) {
        dandelionRoutingDataDebugString.append(std::to_string(e->GetId()) + " ");
    }
    dandelionRoutingDataDebugString.append("\n  mDandelionRoutes: ");
    for (auto const& e : mDandelionRoutes) {
        dandelionRoutingDataDebugString.append("(" + std::to_string(e.first->GetId()) + "," + std::to_string(e.second->GetId()) + ") ");
    }
    dandelionRoutingDataDebugString.append("\n  localDandelionDestination: ");
    if (!localDandelionDestination) {
        dandelionRoutingDataDebugString.append("nullptr");
    } else {
        dandelionRoutingDataDebugString.append(std::to_string(localDandelionDestination->GetId()));
    }
    dandelionRoutingDataDebugString.append("\n");
    return dandelionRoutingDataDebugString;
}

void CConnman::DandelionShuffle()
{
    {
        // Lock node pointers
        LOCK(m_nodes_mutex);
        // Dandelion debug message
        LogPrint(BCLog::DANDELION, "Before Dandelion shuffle:\n%s", GetDandelionRoutingDataDebugString());
        // Iterate through mDandelionRoutes to facilitate bookkeeping
        for (auto iter = mDandelionRoutes.begin(); iter != mDandelionRoutes.end();) {
            iter = mDandelionRoutes.erase(iter);
        }
        // Set localDandelionDestination to nulltpr and perform bookkeeping
        if (localDandelionDestination != nullptr) {
            localDandelionDestination = nullptr;
        }
        // Clear vDandelionDestination
        //  (bookkeeping already done while iterating through mDandelionRoutes)
        vDandelionDestination.clear();
        // Repopulate vDandelionDestination
        while (vDandelionDestination.size() < DANDELION_MAX_DESTINATIONS && vDandelionDestination.size() < vDandelionOutbound.size()) {
            std::vector<CNode*> candidateDestinations;
            for (auto iteri = vDandelionOutbound.begin(); iteri != vDandelionOutbound.end();) {
                bool eligibleCandidate = true;
                for (auto iterj = vDandelionDestination.begin(); iterj != vDandelionDestination.end();) {
                    if (*iteri == *iterj) {
                        eligibleCandidate = false;
                        iterj = vDandelionDestination.end();
                    } else {
                        iterj++;
                    }
                }
                if (eligibleCandidate) {
                    candidateDestinations.push_back(*iteri);
                }
                iteri++;
            }
            FastRandomContext rng;
            if (candidateDestinations.size() > 0) {
                vDandelionDestination.push_back(candidateDestinations.at(rng.randrange(candidateDestinations.size())));
            } else {
                break;
            }
        }
        // Generate new routes
        for (auto pnode : vDandelionInbound) {
            CNode* pto = SelectFromDandelionDestinations();
            if (pto) {
                mDandelionRoutes.insert(std::make_pair(pnode, pto));
            }
        }
        localDandelionDestination = SelectFromDandelionDestinations();
        // Dandelion debug message
        LogPrint(BCLog::DANDELION, "After Dandelion shuffle:\n%s", GetDandelionRoutingDataDebugString());
    }
}

bool CConnman::usingDandelion() const
{
    LOCK(m_nodes_mutex);
    return vDandelionDestination.size() > 0;
}

std::vector<CNode*> CConnman::getAllDandelionDestinations() const
{
    LOCK(m_nodes_mutex);
    return vDandelionDestination;
}

std::chrono::microseconds DandelionEmbargoDeadline(std::chrono::microseconds now)
{
    // arg: a fixed embargo is test-only. Guarded so a stray value on a real network cannot shorten
    // the embargo: anything <= 0 falls through to the randomised BIP156 timer.
    const int64_t fixed_seconds = gArgs.GetIntArg("-dandelionembargo", 0);
    if (fixed_seconds > 0) {
        return now + std::chrono::seconds{fixed_seconds};
    }
    return DANDELION_EMBARGO_MINIMUM + PoissonNextSend(now, DANDELION_EMBARGO_AVG_ADD);
}

void CConnman::AddDandelionDestination(CNode* pnode)
{
    // Only process if Dandelion is enabled
    if (!gArgs.GetBoolArg("-dandelion", DEFAULT_DANDELION)) {
        LogPrint(BCLog::DANDELION, "AddDandelionDestination: Dandelion disabled, not adding peer %d\n", pnode->GetId());
        return;
    }
    
    LOCK(m_nodes_mutex);
    
    // Check if already in vDandelionDestination
    if (std::find(vDandelionDestination.begin(), vDandelionDestination.end(), pnode) != vDandelionDestination.end()) {
        LogPrint(BCLog::DANDELION, "AddDandelionDestination: Peer %d already in destinations\n", pnode->GetId());
        return; // Already added
    }
    
    // Check if peer is in inbound or outbound list
    bool isInbound = std::find(vDandelionInbound.begin(), vDandelionInbound.end(), pnode) != vDandelionInbound.end();
    bool isOutbound = std::find(vDandelionOutbound.begin(), vDandelionOutbound.end(), pnode) != vDandelionOutbound.end();
    
    // If not in either list, add to the appropriate list based on connection type
    if (!isInbound && !isOutbound) {
        if (pnode->IsInboundConn()) {
            vDandelionInbound.push_back(pnode);
            isInbound = true;
            LogPrint(BCLog::DANDELION, "Added peer %d to vDandelionInbound during discovery\n", pnode->GetId());
        } else if (pnode->IsManualOrFullOutboundConn()) {
            vDandelionOutbound.push_back(pnode);
            isOutbound = true;
            LogPrint(BCLog::DANDELION, "Added peer %d to vDandelionOutbound during discovery\n", pnode->GetId());
        }
        // arg: an ephemeral outbound (addr-fetch, feeler) is NOT added to vDandelionOutbound. The
        // shuffle draws destinations from that pool without re-checking the connection type, so a
        // peer parked here by a probe answer could be granted a slot the eligibility check below
        // would refuse -- the slot the comment there says the shuffle "would never grant". It is
        // left out of both lists; the inbound and full-relay checks below then return.
    }
    
    LogPrint(BCLog::DANDELION, "AddDandelionDestination: Peer %d confirmed to support Dandelion - inbound=%d, outbound=%d, current destinations=%d\n",
             pnode->GetId(), isInbound, isOutbound, vDandelionDestination.size());

    // arg: BIP156 -- "Dandelion destinations are a subset of outbound peers." A stem
    // successor must be a peer we chose to connect to. An inbound peer is supplied by
    // whoever dialled us, and any peer can reach this point simply by asking for the
    // discovery hash, so accepting one would let an attacker take the destination slot
    // and receive every transaction we originate before anyone else -- the precise
    // deanonymization Dandelion exists to prevent. DandelionShuffle() already rebuilds
    // destinations from outbound peers only; this keeps the discovery path consistent
    // with it. Inbound peers stay in vDandelionInbound, where they are routed FROM.
    if (isInbound) {
        LogPrint(BCLog::DANDELION, "AddDandelionDestination: peer %d is inbound, not eligible as a stem destination\n",
                 pnode->GetId());
        return;
    }

    // arg: an outbound edge is not enough -- BIP156 destinations are the peers we chose to
    // relay through, and an addr-fetch or feeler connection is ephemeral: it exists to ask
    // one question and drop, so parking an originated transaction on it strands the stem on
    // an edge about to vanish. The shuffle draws vDandelionOutbound through this same
    // predicate (net.cpp, CConnman::OpenNetworkConnection path); the discovery path has to
    // match it, or a probe over an ephemeral connection takes a slot the shuffle would never
    // grant.
    if (!pnode->IsManualOrFullOutboundConn()) {
        LogPrint(BCLog::DANDELION, "AddDandelionDestination: peer %d is not a full-relay outbound connection, not eligible as a stem destination\n",
                 pnode->GetId());
        return;
    }

    // Only add if we haven't reached the maximum destinations
    if (vDandelionDestination.size() < DANDELION_MAX_DESTINATIONS) {
        vDandelionDestination.push_back(pnode);
        LogPrint(BCLog::DANDELION, "Added peer %d to Dandelion destinations (total: %d)\n", 
                 pnode->GetId(), vDandelionDestination.size());
        
        // If this is the first destination and we don't have a local destination set, set it
        if (!localDandelionDestination) {
            localDandelionDestination = pnode;
            LogPrint(BCLog::DANDELION, "Set peer %d as local Dandelion destination\n", pnode->GetId());
        }
    } else {
        LogPrint(BCLog::DANDELION, "AddDandelionDestination: Max destinations reached (%d), not adding peer %d\n", 
                 DANDELION_MAX_DESTINATIONS, pnode->GetId());
    }
}

void CConnman::ThreadDandelionShuffle()
{
    LogPrint(BCLog::DANDELION, "ThreadDandelionShuffle: Started\n");
    
    // Start Dandelion shuffling immediately - no need to wait for IBD
    // Give the node a few seconds to establish some connections first
    if (!interruptNet.sleep_for(std::chrono::seconds(5))) {
        return;
    }

    auto now = GetTime<std::chrono::microseconds>();
    auto nNextDandelionShuffle = PoissonNextSend(now, DANDELION_SHUFFLE_INTERVAL);
    auto nextShuffleSeconds = std::chrono::duration_cast<std::chrono::seconds>(nNextDandelionShuffle - now).count();
    LogPrint(BCLog::DANDELION, "ThreadDandelionShuffle: First shuffle scheduled in %d seconds\n", nextShuffleSeconds);

    while (!ShutdownRequested()) {
        now = GetTime<std::chrono::microseconds>();
        if (now > nNextDandelionShuffle) {
            LogPrint(BCLog::DANDELION, "ThreadDandelionShuffle: Performing shuffle\n");
            DandelionShuffle();
            nNextDandelionShuffle = PoissonNextSend(now, DANDELION_SHUFFLE_INTERVAL);
            nextShuffleSeconds = std::chrono::duration_cast<std::chrono::seconds>(nNextDandelionShuffle - now).count();
            LogPrint(BCLog::DANDELION, "ThreadDandelionShuffle: Next shuffle scheduled in %d seconds\n", nextShuffleSeconds);
        }
        if (ShutdownRequested()) {
            return;
        }
        if (!interruptNet.sleep_for(std::chrono::milliseconds(100))) {
            return;
        }
    }
}
