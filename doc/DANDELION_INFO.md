# argentum Dandelion Implementation - Reference Guide

## Overview

argentum implements BIP 156 Dandelion. A transaction begins in a **stem** phase, forwarded
along a single path of peers, and ends in a **fluff** phase, broadcast by ordinary diffusion.
The stem phase is what separates a transaction from the node that created it: an observer sees
it emerge from a relay hop, not from its origin.

It is **relay-only and non-consensus** — nothing here affects block or transaction validity,
the UTXO set, or initial block download — and it is **on by default on every network except
regtest** (`DEFAULT_DANDELION = true` in `net.h`; `InitParameterInteraction` in `init.cpp`
soft-sets `-dandelion=0` when the chain is regtest).

**`-dandelion=0` disables it.** Operationally it is the kill switch: a node runs ordinary
diffusion relay, unchanged, with no effect on consensus or on the chain it follows.

**On regtest the polarity is reversed: Dandelion is opt-in.** With Dandelion on, a locally
submitted transaction goes to the stempool and does not reach the mempool until its embargo
expires — which contradicts the submit-then-observe premise almost every functional test and
harness is built on. So regtest defaults it off, and **every test that exercises the stem
phase must pass `-dandelion=1` explicitly** (plus, usually, a fixed `-dandelionembargo` and
`-dandelionfluff=0` for determinism). A dandelion test that forgets the flag does not fail —
it silently stops testing the stem phase at all, so treat the flag as part of the test's
correctness, not its configuration.

### The two authorities

**BIP 156 — *Dandelion - Privacy Enhancing Routing*** — is the specification, by Denby,
Miller, Fanti, Bakshi, Bojja Venkatakrishnan and Viswanath, the authors of the Dandelion and
Dandelion++ papers. Its status is **Closed**: it was never merged into Bitcoin Core, so there
is no upstream implementation to track and no upstream fixes arriving. Anything argentum gets
wrong here, argentum keeps. **The BIP text is normative.**

**The reference implementation** is the fork the BIP names, at
`github.com/dandelion-org/bitcoin`, on two branches — `dandelion-feature-commits` (the work
as fifteen commits) and `dandelion` (that work squashed into one commit, plus a probe for
Dandelion support and an ordinary-transaction path for peers without it). It is a **2018 fork of
Bitcoin Core**, and that date is the important part: it predates wtxid relay (BIP 339),
package relay, and most of the relay-layer machinery this tree inherited from a modern Core
base. Several of its choices are right for its era and wrong for ours — it names a stem
transaction by its txid alone, for instance, because in 2018 there was no wtxid to relay by.

**Where the two disagree, the specification wins.** The reference is an implementation of BIP
156, not a second definition of it, and it contains at least one place where it does not
implement the text it ships with (§14.1). Read both before changing anything here; a decision
made from this tree's source alone is a decision made without an oracle.

The inherited DigiByte guide that preceded this file is at
`historical/doc/DANDELION_INFO.md` — a third thing again: a description of the implementation
argentum was ported *from*, kept for provenance, not an authority.

## Table of Contents

1. [Protocol Summary](#protocol-summary)
2. [File Structure and Dependencies](#file-structure-and-dependencies)
3. [Core Implementation Details](#core-implementation-details)
4. [Data Structures and Classes](#data-structures-and-classes)
5. [Key Functions and Methods](#key-functions-and-methods)
6. [Message Flow and Processing](#message-flow-and-processing)
7. [Stempool Implementation](#stempool-implementation)
8. [Embargo System](#embargo-system)
9. [Route Management](#route-management)
10. [The Serve Rule](#the-serve-rule)
11. [Logging and Debugging](#logging-and-debugging)
12. [Configuration and Constants](#configuration-and-constants)
13. [Testing](#testing)
14. [Divergences from the Reference Implementation](#divergences-from-the-reference-implementation)
15. [Critical Implementation Notes](#critical-implementation-notes)
16. [Actions That Can Expose the Sender](#actions-that-can-expose-the-sender)

## Protocol Summary

### Phases

1. **Stem phase**: the transaction is forwarded to one destination, chosen per inbound edge.
2. **Fluff phase**: the transaction enters the mempool and spreads by ordinary diffusion.

A biased coin decides at each hop. Losing the flip converts the Dandelion transaction into a
typical one; winning it forwards the transaction to that edge's destination.

### Relationship to BIP 156

Implemented as specified: per-inbound-edge routing, two destinations per epoch, routes rebuilt
at random intervals, a randomised embargo with a fluff fail-safe, the stempool as a superset
of the mempool, and a single serve rule. Deliberate departures from the *reference
implementation* — not from the spec — are listed in §14.

## File Structure and Dependencies

### Core Implementation Files

#### 1. `/src/dandelion.cpp`
Routing and destination selection, route shuffling, the embargo map, and retained copies of
embargoed transactions.

#### 2. `/src/net.h`
`CConnman` Dandelion members, all constants, `DANDELION_DISCOVERYHASH`, and the lock-order
contract for `m_dandelion_embargo_mutex`.

#### 3. `/src/protocol.h` & `/src/protocol.cpp`
```cpp
MSG_DANDELION_TX = 6
MSG_DANDELION_WITNESS_TX = MSG_DANDELION_TX | MSG_WITNESS_FLAG
const char* DANDELIONTX = "dandeliontx";
```
BIP 156 assigns no number to the inventory type; `6` is the reference's choice, kept.

#### 4. `/src/net_processing.cpp`
The `DANDELIONTX` handler, relay and fluff, the embargo pass, both serve paths, and the
per-peer inventory sets.

#### 5. `/src/node/transaction.cpp`
Local submission: embargo, stem push, and the fallback taken when no destination exists.

#### 6. `/src/validation.cpp`
Stempool acceptance, the superset feed, reorg handling, and removal on block connect.

#### 7. `/src/txmempool.h` & `/src/txmempool.cpp`
The stempool as a second `CTxMemPool`, `protect_pool`, and the secondary-pool coins view.

#### 8. `/src/init.cpp`
Stempool construction and the `-dandelion*` options.

## Core Implementation Details

### Key Constants and Configuration

| Constant | Value | Where |
|---|---|---|
| `DEFAULT_DANDELION` | `true` | `net.h` |
| `DANDELION_MAX_DESTINATIONS` | `2` | `net.h` |
| `DANDELION_SHUFFLE_INTERVAL` | `10min` | `net.h` |
| `DANDELION_EMBARGO_MINIMUM` | `10s` | `net.h` |
| `DANDELION_EMBARGO_AVG_ADD` | `20s` | `net.h` |
| `DANDELION_FLUFF` | `10` (percent) | `net_processing.h` |
| `DANDELION_RETAINED_MAX_BYTES` | `10 * 1024 * 1024` | `net.h` |

The first six match the 2018 reference unit for unit. The last has no analogue there.

## Data Structures and Classes

### CConnman Dandelion Members (net.h)

```cpp
// Routing
std::vector<CNode*> vDandelionInbound;
std::vector<CNode*> vDandelionOutbound;
std::vector<CNode*> vDandelionDestination;
std::map<CNode*, CNode*> mDandelionRoutes;      // inbound -> destination
CNode* localDandelionDestination = nullptr;      // our own origination edge

// Embargo, all guarded by m_dandelion_embargo_mutex
std::map<uint256, std::chrono::microseconds> mDandelionEmbargo;
std::map<uint256, CTransactionRef> m_dandelion_retained;   // copies, for fluff at expiry
size_t m_dandelion_retained_bytes;                          // capped by DANDELION_RETAINED_MAX_BYTES
std::set<uint256> m_dandelion_publishing;                   // being published by the embargo pass
```

### Peer::TxRelay Dandelion Members (net_processing.cpp)

```cpp
// Both guarded by m_tx_inventory_mutex
std::set<uint256> setDandelionInventoryKnown;     // what WE advertised to this peer
CRollingBloomFilter setDandelionInventoryReceived;  // what this peer announced to US (bounded)
std::vector<uint256> vInventoryDandelionTxToSend;
```

**The two records are distinct on purpose.** Only the first authorises a serve — see §10.

### Stempool (node/context.h, txmempool.h)

A second `CTxMemPool` owned by `NodeContext`, handed to the active chainstate alongside the
mempool, including across snapshot activation: transferring one and not the other would leave
each pool on a different chainstate. Constructed with the mempool's size limit and
`protect_pool` pointing at the mempool, so it never evicts an entry the mempool holds.

## Key Functions and Methods

### Connection Management (dandelion.cpp)

#### isDandelionInbound
```cpp
bool CConnman::isDandelionInbound(const CNode* const pnode) const
```
Whether a peer is an inbound Dandelion connection. Every inbound connection is one while the
feature is enabled.

#### setLocalDandelionDestination
```cpp
bool CConnman::setLocalDandelionDestination()
```
Sets this node's own origination edge if unset.

#### getDandelionDestination
```cpp
CNode* CConnman::getDandelionDestination(CNode* pfrom)
```
Returns the destination assigned to an inbound peer, creating the route on first use. The
same inbound peer always gets the same answer — BIP 156's per-inbound-edge requirement.

#### localDandelionDestinationPushInventory
```cpp
bool CConnman::localDandelionDestinationPushInventory(const CInv& inv)
```
Queues inventory for our origination edge, picking that edge first if none is set
(`setLocalDandelionDestination`) and trying alternates if it cannot take it.
Returns false when no destination takes it: there is none, or each one is gone or keeps no
transaction-relay state. The caller then only logs; the transaction stays embargoed and fluffs
when its timer expires (§6.1).

#### SelectFromDandelionDestinations
```cpp
CNode* CConnman::SelectFromDandelionDestinations() const
```
Selects a destination carrying the fewest routes, uniformly among ties.

#### CloseDandelionConnections
```cpp
void CConnman::CloseDandelionConnections(const CNode* const pnode)
```
Removes a departing peer from the inbound, outbound and destination sets and replaces the
local destination if it was the one that left. Nothing queued for it is re-sent.

### Embargo Management (dandelion.cpp)

#### insertDandelionEmbargo
```cpp
DandelionEmbargoInsert CConnman::insertDandelionEmbargo(const uint256& hash,
                                                        std::chrono::microseconds& embargo,
                                                        const CTxMemPool& mempool)
```
Records an embargo deadline for a txid, or replaces the deadline of an existing entry, and returns
`NEW` or `REARMED` to say which. While the embargo pass is publishing the transaction, or once
`mempool` holds it, it records nothing and returns `DECLINED`. Only `NEW` lets a local send hand
the transaction to a stem destination.

#### isTxDandelionEmbargoed
```cpp
bool CConnman::isTxDandelionEmbargoed(const uint256& hash) const
```
Whether an embargo is recorded and unexpired. Keyed by **txid**, so callers holding a wtxid
must resolve the transaction first.

#### retainDandelionTx / releaseDandelionTx
```cpp
void CConnman::retainDandelionTx(const uint256& hash, const CTransactionRef& tx);
void CConnman::releaseDandelionTx(const uint256& hash);
```
Keep and drop a copy of an embargoed transaction, maintaining the byte total. Retention stops
at `DANDELION_RETAINED_MAX_BYTES`. Every insert and erase goes through this pair — open-coding
either at a call site is how the total drifts.

#### removeDandelionEmbargo
```cpp
bool CConnman::removeDandelionEmbargo(const uint256& hash)
```
Drops the embargo entry and its retained copy together.

### Route Shuffling (dandelion.cpp)

#### DandelionShuffle
```cpp
void CConnman::DandelionShuffle()
```
Clears every route and destination and rebuilds them.

#### ThreadDandelionShuffle
```cpp
void CConnman::ThreadDandelionShuffle()
```
Drives the above on a Poisson timer with mean `DANDELION_SHUFFLE_INTERVAL`.

### Transaction Processing (net_processing.cpp)

#### RelayDandelionTransaction
```cpp
void PeerManagerImpl::RelayDandelionTransaction(const CTransaction& tx, CNode* pfrom)
```
Flips the fluff coin. On fluff, accepts to the mempool and relays normally. Otherwise queues
the transaction for the inbound peer's destination. The queue drained by `SendMessages` is the
**only** send path; a direct push here would bypass the choice it makes per peer: a Dandelion
transaction to a peer that answered the discovery probe, an ordinary one to a peer that has not.

#### CheckDandelionEmbargoes
```cpp
void PeerManagerImpl::CheckDandelionEmbargoes()
```
Runs each second. Decides **under** the embargo mutex which transactions have expired, then
fluffs them **with the mutex released** — taking `cs_main` while holding it would invert the
order the `DANDELIONTX` handler uses. In between, a transaction it is about to fluff has no
embargo entry and is not yet in the mempool, so the pass marks it as being published
(`m_dandelion_publishing`) when it erases the entry, and ends the mark once the publish has an
outcome. Until then a local send of it records no embargo or hold and goes to no stem
destination. Never re-routes.

#### PushDandelionInventory
```cpp
bool PeerManagerImpl::PushDandelionInventory(CNode* pnode, const CInv& inv)
```
Queues a stem transaction for one peer, skipping one this node has already sent or queued to
that peer. Returns **true** for such a transaction. A false return reads as "this destination
is unusable": for this node's own transaction the caller would then try the other destinations
and keep the first that accepts it, putting the transaction on a second stem edge. It returns
false for a peer that has not answered the discovery probe and asked for no transactions; nothing
has gone to that peer, so the destination that accepts is the transaction's only stem edge. Such
a peer keeps transaction-relay state only under `-peerbloomfilters`, and the push takes it again
once a filterload or filterclear turns its relay on.

## Message Flow and Processing

### 1. Local Transaction Broadcast (node/transaction.cpp)

A transaction already in the mempool is public: with relay it is reannounced, not embargoed. A
wallet resubmit without relay (at wallet load and after some imports) stops after the pool step
below: no embargo, no push. One that has no embargo yet is held there for the wallet's resend; one
already embargoed keeps its embargo. A wallet send that spends a held transaction stops there too,
held with it; from any other sender such a transaction is refused before the pool step. Otherwise
it is embargoed and pushed to the stem destination. A transaction that already has an embargo
entry -- one still in its stem phase -- has the embargo re-armed but is not pushed again. One the
embargo pass is publishing at expiry, or one the mempool has taken by the time its embargo would
be recorded, gets no embargo, no hold and no push:

```cpp
// stempool only -- never the mempool, per BIP 156
AcceptToMemoryPoolForStempool(chainstate, *node.stempool, *node.mempool, tx, false);

std::chrono::microseconds nEmbargo = DandelionEmbargoDeadline(current_time);
const DandelionEmbargoInsert embargo_insert{
    node.connman->insertDandelionEmbargo(txid, nEmbargo, *node.mempool)}; // re-arms an existing one
// being published at expiry, or in the mempool by now: no copy, no push
if (embargo_insert == DandelionEmbargoInsert::DECLINED) return TransactionError::OK;
node.connman->retainDandelionTx(txid, tx);       // so expiry can still fluff it
// still in its stem phase: not handed off again
if (embargo_insert == DandelionEmbargoInsert::REARMED) return TransactionError::OK;

CInv embargoTx(MSG_DANDELION_TX, txid);
if (!node.connman->localDandelionDestinationPushInventory(embargoTx)) {
    // No destination: it stays embargoed and fluffs when its timer expires.
}
```

### 2. Receiving DANDELIONTX Messages (net_processing.cpp)

```cpp
if (m_connman.isDandelionInbound(&pfrom)) {          // stem txs come FROM inbound peers
    if (m_mempool.exists(inv.hash)) return;          // already fluffed; nothing to stem
    if (!m_stempool.exists(inv.hash)) {
        if (m_recent_rejects.contains(wtxid) ||
            m_recent_rejects_stem.contains(wtxid)) return;   // do not revalidate
        if (SpendsHeldTransaction(...)) return;      // refused as missing inputs
        result = AcceptToMemoryPoolForStempool(...);
        if (VALID) {
            if (insertDandelionEmbargo(txid, DandelionEmbargoDeadline(now), m_mempool) != DECLINED)
                retainDandelionTx(txid, ptx);        // not while the embargo pass publishes it
            RelayDandelionTransaction(tx, &pfrom);   // relay-once: first acceptance only
        } else {
            // TX_MISSING_INPUTS and TX_WITNESS_STRIPPED are never cached
            m_recent_rejects_stem.insert(wtxid);     // stem-private, not the shared filter
            // no misbehaviour score: see Attack Resistance
        }
    } else if (isDandelionHeld(txid)) {             // held for the wallet's resend
        if (exact copy && !SpendsHeldTransaction(...)) {
            if (insertDandelionEmbargo(txid, DandelionEmbargoDeadline(now), m_mempool) != DECLINED) // ends the hold
                retainDandelionTx(txid, held);
            RelayDandelionTransaction(tx, &pfrom);   // once
        }                                            // otherwise silence
    }
}
```

A repeat arrival is answered with silence. Re-relaying every arrival makes a routing cycle
self-sustaining: each lap re-rolls the fluff probability, so the transaction fluffs almost
immediately and the embargo governs nothing.

### 3. Connection Establishment and Discovery

A manual or full-relay outbound peer takes a free destination slot as it connects, as in the
reference; a feeler, block-relay-only or addr-fetch connection takes none when it connects.
Whether the peer supports Dandelion is a separate question. A peer is **not** Dandelion-capable
until it proves otherwise: this node announces `DANDELION_DISCOVERYHASH` (all bits set) in an
`inv`, and a peer that answers with a `getdata` for it is marked `fSupportsDandelion`. BIP 156
sanctions identifying support "through a probe message" without specifying its form.

A destination that has not answered is sent the transaction **itself**, as an ordinary `tx`, and
relays it as one: the worst case BIP 156 describes, in which "transactions make at least one hop
before diffusing". It is pushed, never announced, because a plain `getdata` is never answered
from the stempool (see The Serve Rule). The embargo stays as the failsafe. A peer whose `version`
asked for no transactions is sent none: the push refuses it, so this node's own transaction goes
to another destination that takes it, while a relayed one routed to it, or an own one with no
such destination, waits out its embargo. A peer that neither relays by wtxid nor offers
`NODE_WITNESS` is sent no transaction that has a witness; such a transaction waits out its
embargo. The push skips the peer's fee filter and bloom filter, which shape only announcements, so
a destination whose fee filter is above the transaction's feerate may refuse it; the embargo then
fluffs it. A capable peer is also sent an ordinary transaction until its answer arrives, so a
transaction sent in the first moments of a connection leaves on it as an ordinary one.

### 4. GETDATA Handling

```cpp
if (inv.IsDandelionMsg()) {
    // Embargo first, resolved to the TXID that mDandelionEmbargo is keyed by,
    // so a wtxid-relay peer gets the same answer.
    if (m_connman.isTxDandelionEmbargoed(embargo_key)) { vNotFound.push_back(inv); continue; }

    if (txinfo.tx && !m_connman.isDandelionInbound(&pfrom)
                  && tx_relay->setDandelionInventoryKnown.count(inv.hash) != 0) {
        PushMessage(&pfrom, msgMaker.Make(nSendFlags, NetMsgType::DANDELIONTX, *txinfo.tx));
    } else {
        vNotFound.push_back(inv);
    }
    continue;
}

// A plain transaction getdata is answered from the relay path alone -- never the stempool.
CTransactionRef tx = FindTxForGetData(*tx_relay, ToGenTxid(inv));
```

**The witness flag.** A Dandelion `getdata` without `MSG_WITNESS_FLAG` is answered without the
transaction's witness, as Bitcoin Core answers an ordinary one. So this node asks for an announced
Dandelion transaction with the flag when the peer serves witnesses, as it asks for an ordinary
transaction (`GetFetchFlags`), and a SegWit stem transaction fetched that way arrives whole; the
discovery probe keeps its plain type. The serve treats the flag as a choice of serialization: a
flagged request is found by wtxid or, failing that, by txid, and is answered with the witness. A
transaction without a witness, such as one paying from a legacy address, is unaffected: its wtxid
is its txid and it serializes the same either way. None of this lets a peer obtain a stem
transaction, with or without its witness: the serve still refuses while the embargo runs, refuses a
peer that connected to this node, and refuses a transaction this node did not push to that peer.
Only a destination that already holds the whole transaction can ask for a copy without the witness,
and only once this node has ended its embargo. argentum nodes push stem transactions whole and
announce only the probe, so between them none of this changes the wire.

## Stempool Implementation

### The stempool is a superset of the mempool

A Dandelion transaction enters only the stempool; an ordinary one enters the mempool **and**
the stempool. Four consequences:

- **Every path into the mempool feeds the stempool.** There are five: both
  `AcceptToMemoryPool` overloads, reorg resurrection and the `mempool.dat` reload (which reach
  the first of those), and package acceptance.
- **Eviction cannot break the superset.** Both pools carry the same size limit, so the
  stempool reaches it first; `protect_pool` confines eviction and expiry to entries the
  mempool does not hold.
- **Nor can the expiry pass.** A transaction that reaches the mempool while the pass is
  publishing it stays in the stempool, as one the pass finds in the mempool beforehand does.
  The stempool keeps the copy it holds, whose witness may differ from the mempool's.
- **The consistency check covers both.** `-checkmempool` governs the stempool too, so a change
  that lets the pools diverge fails loudly rather than degrading stem relay in silence.

Input resolution additionally consults the mempool. That covered the package case before
package acceptance fed the stempool; it is now redundancy rather than the primary mechanism.

### Removal

Confirmed transactions leave the stempool with the mempool on block connect. Left behind they
become phantom ancestors: descendants' ancestor counts climb until a new stem transaction
trips the limit and the stem path silently stops accepting. Reorg handling walks both pools,
with the filter bound to the pool being walked — the two share an iterator type, so handing
one pool's iterator to the other compiles cleanly and corrupts at run time.

## Embargo System

### Purpose

Along a stem path, a node that goes offline would strand the transaction. Every node that
forwards one starts a timer; if the transaction has not been seen as an ordinary transaction
by the time it expires, the node fluffs it.

### Lifecycle

1. **Set** when a transaction enters its stem phase — `DANDELION_EMBARGO_MINIMUM` plus a Poisson
   draw of mean `DANDELION_EMBARGO_AVG_ADD`. Randomised so the fluff moment cannot be predicted.
   A wallet resubmit without relay puts a transaction in the stempool and sets none, and neither
   does a wallet send that spends a transaction held that way.
2. **Cancelled** when the transaction appears in the mempool.
3. **Expired** → the transaction is accepted to the mempool and relayed normally; until that
   publish has an outcome, a send of it sets no new embargo. One refused for a missing input waits
   while any transaction it spends is still embargoed. Any other transaction that cannot enter the
   mempool is dropped from the stempool, with its descendants, only while the stempool holds it and
   the mempool does not: one the mempool took meanwhile is public and stays, and one a block took
   is gone already, so what spends it stays.

### The fail-safe

The stempool can lose a still-embargoed entry before expiry: eviction under its size limit,
expiry, a conflicting transaction, and both reorg removal paths all reach one. The expiry pass
would then have nothing to fluff and the transaction would be dropped in silence. A **retained
copy** closes this whichever removal took it — which is why the copy is held centrally rather
than each removal site being guarded. A block can also take a still-embargoed transaction, by
mining it. That one is public already: at expiry the mempool refuses its copy, and since the
stempool no longer holds it, nothing is dropped.

Copies are kept for relayed transactions as well as originated ones: keeping only our own
would put the origin distinction into node state, where a later change could expose it.
Because a peer can therefore drive this memory, retention is capped
(`DANDELION_RETAINED_MAX_BYTES`); past the cap nothing further is retained, so the
fluff-at-expiry guarantee holds up to that bound rather than absolutely.

## Route Management

### Selection

Destinations are chosen from **outbound peers only**, at most `DANDELION_MAX_DESTINATIONS`.
A manual or full-relay outbound peer takes a free slot as it connects, and the shuffle and the
replacement of a departing destination draw from the outbound pool without regard to Dandelion
support. An inbound peer is a source to route *from*, never a destination. Among candidates, the
one carrying the fewest routes is chosen, uniformly among ties.

### Shuffling

Routes and destinations are cleared and rebuilt on a Poisson timer with mean
`DANDELION_SHUFFLE_INTERVAL`, satisfying BIP 156's requirement that routes be reconstructed at
random intervals.

### One stem edge per relayed transaction

BIP 156: "all Dandelion transactions that arrive via a given inbound connection MUST be
transmitted to the same Dandelion destination." Therefore:

- **A transaction is stemmed once**, when it arrives, and is never re-routed. Moving it later
  would push it to `localDandelionDestination` — the origination edge rather than its own —
  putting one transaction on two stem edges.
- **A transaction this node originated is not re-routed either**, for a second reason: it is
  the only kind that could be, so moving only our own would tell whoever holds the surviving
  destination which transactions are ours. This is why a departing peer's queued stem
  inventory goes with it rather than being handed to another peer.

Delivery never depends on a second send: every hop that accepted the transaction holds its own
embargo and fluffs at expiry.

## The Serve Rule

BIP 156 states exactly one rule:

> Receive GETDATA for Dandelion TX: If the peer is not inbound and the Dandelion transaction
> has been advertised to this peer, then reply with the Dandelion transaction.

Both conditions are enforced, and the second is narrower than it looks:

- **Not inbound.** Stem transactions travel only to peers this node chose to connect to.
- **Advertised to this peer** means *this node advertised it*. `setDandelionInventoryKnown`
  records only what we sent; `setDandelionInventoryReceived` records what a peer announced and
  answers the INV rule's "has not been received from this peer". Recording both in one set
  lets a peer authorise its own fetch — announce a transaction, then ask for it back. A stem
  push is skipped only for a transaction the first records or the send queue holds, and only
  the first authorises a serve.
- **The embargo is checked first**, resolved to the txid.

**A plain transaction getdata is never answered from the stempool.** The specification defines
no such path, and none is needed: a destination that has not answered the discovery probe is
pushed the transaction itself, so there is no announcement for a plain request to answer, and
answering one from the stempool would hand out a transaction that is not public yet. Nothing
becomes unreachable: the stempool holds everything the mempool holds.

### What the stem path does and does not put in the reject filter

A stem transaction arrives unsolicited and is fully validated, so a rejection is cached to
stop a peer forcing the same work repeatedly. **Stempool rejections go to a stem-private
filter**, not the one gating ordinary relay: the stempool carries its own rolling minimum fee
and its own conflicts, so it refuses transactions the mempool would accept, and filing those
in the shared filter would refuse them from every peer until the next block. The stem path
reads both, so nothing is revalidated either way.

Two kinds are never cached at all:

- **`TX_MISSING_INPUTS`** — the parent may not have arrived yet.
- **`TX_WITNESS_STRIPPED`** — `ComputeWitnessHash()` returns the txid verbatim when a
  transaction carries no witness, so for a witness-**stripped** copy the witness hash **is the
  intact transaction's txid**. Filing it would blacklist the genuine transaction for every
  peer asking by txid until the next block. The two sibling reject sites on the ordinary path
  carry the same exclusion.

The filter is keyed by whichever hash the lookup supplies, so this only bites peers asking by
**txid**; a wtxid-relay peer announcing with `MSG_WTX` never consults the poisoned entry. A
default test peer negotiates wtxid relay and will not exercise the path at all.

## Logging and Debugging

Everything here logs under `-debug=dandelion` (`BCLog::DANDELION`). The embargo pass emits a
per-second line carrying both pool sizes while any embargo is live:

```
CheckDandelionEmbargoes: Checking N embargoed transactions (stempool=N, mempool=N)
```

This is the only external view of the stempool — it has no RPC — and several functional tests
read their oracle from it. Rewording it breaks them; they assert on it deliberately.

## Configuration and Constants

### Command Line Options

| Option | Default | Notes |
|---|---|---|
| `-dandelion=<0\|1>` | `1` (regtest: `0`) | Runtime switch. Relay-only; disabling it changes nothing about validity. Regtest defaults it off; tests exercising the stem phase enable it explicitly. |
| `-dandelionembargo=<n>` | — | **Debug only.** Fixed embargo in seconds instead of the randomised timer. A predictable embargo lets an observer infer transaction origin. Values ≤ 0 fall through to the randomised draw. |
| `-dandelionfluff=<n>` | — | **Debug only.** Fixed per-hop fluff probability in percent; `0` keeps the stem going, `100` fluffs immediately. Out-of-range values fall back to the default. |
| `-dandelionpublishdelay=<n>` | — | **Debug only, regtest only.** Holds each embargo pass that has transactions to publish for `<n>` milliseconds between ending their embargoes and publishing them, and logs the start and the end of each hold. The hold blocks the scheduler thread, so the validation-interface queue, `sendrawtransaction` with a new transaction, and shutdown all wait for it. Ignored on other networks; values ≤ 0 hold nothing. |

The debug options exist so functional tests can pin behaviour that is otherwise probabilistic
or, for the publish delay, too brief to reach. All three are registered `DEBUG_ONLY` and their
help text says so.

### Network Protocol

| | Value |
|---|---|
| Message | `dandeliontx` |
| Inventory type | `MSG_DANDELION_TX = 6` |
| Witness variant | `MSG_DANDELION_WITNESS_TX` |
| Discovery hash | `DANDELION_DISCOVERYHASH`, all bits set |

A stem transaction travels as its own message type, so a peer that does not implement
Dandelion ignores an unknown command — no disconnect, no misbehaviour score. The stem send
transmits the transaction itself rather than announcing it, and records **both** hash forms as
known to that peer: queue entries are txids, but a wtxid-relay peer refers to the transaction
by wtxid, and recording one form leaves the other unguarded.

## Testing

`test/functional/p2p_dandelion*.py` and `rpc_submitpackage_dandelion.py`, plus the
`dandelion_tests` unit suite. The properties they pin:

- a stem transaction is embargoed, stemmed onward, and fluffs at expiry
- it is served to no peer it was not advertised to, over either message type, and never from
  the stempool on the plain path
- an inbound peer is refused; the outbound destination is served
- a transaction is relayed once per hop and handed to one destination, also when it is sent again
  while the expiry pass publishes it
- a transaction marked as being published takes no new embargo or hold, and an accepted, refused
  or deferred publish removes the mark
- a destination that has not answered the probe is pushed the transaction once, as an ordinary
  `tx` it can parse, and a peer that asked for no transactions is pushed none
- the stempool stays a superset under memory pressure, across reorgs, after package acceptance,
  and when a transaction arrives by ordinary relay while the expiry pass publishes it
- an embargoed transaction still fluffs after the stempool has lost it, relayed or originated
- a stem or public child of a transaction mined before its embargo ends stays in the stempool when
  that embargo expires
- a stempool-only rejection does not blacklist a transaction for ordinary relay
- a node with no stem destination still reaches the mempool and mines normally

## Divergences from the Reference Implementation

Every departure below is deliberate. They are recorded because the reference is otherwise the
guide, and because a future reader comparing the two needs to know which differences are
decisions and which would be bugs. Each gives the reason, not just the difference.

**1. The advertised-set is split in two.**
*Reference:* one `setDandelionInventoryKnown`, written both when we advertise to a peer and
when a peer announces to us, and read by the serve gate as "advertised to this peer".
*Here:* two records — a set of what we sent, and a rolling filter of what they announced.
*Why:* the BIP authorises a serve when "the Dandelion transaction has been advertised to this
peer", meaning by us. Conflating the directions lets a peer satisfy that condition itself —
announce a transaction, then ask for it back — and read any stempool transaction it can name.
This is the one place the reference does not implement its own specification text.

**2. The embargo is checked on the Dandelion serve.**
*Reference:* no embargo check on that path.
*Why:* without it, a peer that has been advertised a stem transaction can fetch it *during*
the embargo — precisely the window the embargo exists to protect. The check resolves the
requested hash to a txid first, because the embargo map is keyed by txid and a wtxid-relay
peer would otherwise miss it entirely.

**3. The expiry pass tolerates a missing stempool entry.**
*Reference:* takes the result of its stempool lookup and dereferences it unconditionally.
*Why:* the stempool can lose a still-embargoed entry, so that pointer can be null — the
reference would crash. BIP 156 also requires the transaction to fluff when its timer expires,
which cannot happen if the only copy is gone; hence the retained copy.

**4. Relay-once, against relay-on-every-arrival.**
*Reference:* relays whenever a stem transaction arrives, including a repeat.
*Why:* in any cyclic topology the transaction returns to a node it already passed through, and
re-relaying makes the cycle self-sustaining — each lap re-rolls the fluff probability, so the
transaction fluffs almost immediately and the embargo governs nothing, while the peers in the
cycle relay one transaction thousands of times. Delivery is unaffected: every hop that
accepted it holds its own embargo and fluffs at expiry, which is the fail-safe the BIP defines.

**5. A rejection cache on the stem path.**
*Reference:* caches none, and explicitly keeps Dandelion transactions out of `AlreadyHave`.
*Why:* a stem transaction is unsolicited and fully validated, script checks included, so a
peer can force that work repeatedly by resending. The cache is **stem-private**: the stempool
carries its own rolling minimum fee and its own conflicts and so refuses transactions the
mempool would accept, and filing those verdicts in the shared filter would refuse them from
every peer until the next block — censoring an ordinary payment with no attacker involved.

**6. The stem send transmits the transaction.**
*Reference:* queues an inventory announcement and serves the transaction when the peer asks; to a
destination that has not answered the probe it announces an ordinary `MSG_TX` and serves that
`getdata` from the stempool.
*Why:* inherited from the base this tree was ported from, and kept because the round trip buys
nothing here — the destination always wants it. For a destination that has not answered the
probe it is also the only way: a plain `getdata` is never answered from the stempool (The Serve
Rule), so that destination is pushed an ordinary `tx`. It has a consequence worth knowing: nothing
must *also* announce it, because the receiving side treats a Dandelion inv as new whenever the
hash is absent from its own set and never consults its stempool, so it answers an announcement
with a `getdata` for a transaction it has already been given.

**7. A byte cap on retained copies.**
*Reference:* retains nothing, so it needs no bound.
*Why:* copies of embargoed transactions are kept for relayed transactions as well as our own,
which means a peer can drive that memory. The cap bounds it, at the cost of making the
fluff-at-expiry guarantee hold up to that bound rather than absolutely. This is the one
divergence with no basis in either authority — it is an engineering bound, and it is stated
here so it is not mistaken for something the specification asks for.

**8. The stempool does not announce.**
*Reference:* raises `TransactionAddedToMempool` for every transaction it accepts, its stempool
included. Removals are the other way around: its removal signal was per-pool and only the mempool's
was ever connected to the notification interface, so stempool removals were silent by construction.
*Here:* both signals are raised only from the mempool. On acceptance that is a divergence from the
reference; on removal it preserves the reference's behaviour, which the single process-wide removal
signal used today would otherwise have lost.
*Why:* every subscriber of it — the wallet layer, and ZMQ where it is compiled in — would otherwise
be told about a transaction while it is still embargoed and has been handed to one destination and
to nobody else. For a transaction this node originated, that notification *is* the origination
signal, delivered at the moment of origination, which is the one thing the stem phase exists to
hide. BIP 156 says nothing about notifications, so this rests on the purpose of the mechanism rather
than on its text; it does strengthen the specification's own statement that information does not
flow out of the stempool except when a transaction fluffs. Delivery is not lost: the transaction is
announced when its embargo expires and it enters the mempool, which is the point at which it
becomes public. The removal side matters for a second reason as well: each pool numbers its own
events, so stempool removals would interleave a foreign sequence into the stream ZMQ consumers use
to mirror the mempool, desynchronising them even where no privacy is at stake.
*The wallet's view:* the wallet counts a stempool transaction as pending, so silence on removal left
a transaction the node had dropped shown as pending and trusted — its change counted in the balance
and offered for spending, and the transaction impossible to abandon — until a resend or a restart.
The stempool therefore raises one notice of its own, `TransactionRemovedFromStempool`, for the
removals the mempool would announce. Only the wallet subscribes to it, and all the wallet does is
re-read the transaction's pool status: no `-walletnotify` call, GUI signal or default-level log line
follows, and the notice carries no sequence number and is queued without a log line naming the
transaction. ZMQ does not subscribe to it. The reference's wallet is never told of a stempool
removal; the ported base raises the ordinary removal signal for both pools, which reaches ZMQ.
*Side effect:* a transaction the node has dropped can now be abandoned, as a Bitcoin wallet allows
for a transaction evicted from its mempool. Only the wallet's user can do that, through
`abandontransaction` or the GUI; nothing does it automatically and no peer can cause it. For the
sender, abandoning it and spending the same coins again carries a privacy cost the stem phase
cannot hide: if the original is already public elsewhere — another node on its stem path fluffed
it — nodes holding the original refuse the replacement as a conflict, so this node may be the only
one announcing the replacement, at a moment the user chose. Leaving the retry to the wallet's own
resend, at a random time 12 to 36 hours later, keeps that moment random. A recipient who abandons
an incoming payment only hides it in their own wallet.

**9. The expiry pass fluffs chains in dependency order, and an early child waits.**
*Reference:* fluffs expired transactions in map order and leaves one that fails acceptance in the
stempool with its embargo entry erased — for a child expiring before its parent that is permanent:
it can never fluff again and never becomes public, so delivery is silently lost.
*Here:* the pass retries its missing-input failures while it is still landing transactions, so a
chain that expires together arrives regardless of iteration order; a child whose missing input is
itself still embargoed is deferred — its embargo re-armed to just after its parent's — and a
missing input with no embargo entry is a permanent rejection, removed rather than left to answer
Dandelion getdata forever. That removal, like that of any transaction whose publish is refused,
takes it and its descendants only while the stempool holds it and the mempool does not.
*Why:* BIP 156 requires the transaction to fluff when its timer expires and says nothing about
ordering; the reference's behaviour on this input is a delivery bug, not a design. The deferral is
also the only order that does not leak: a child cannot become public before its parent without
naming the parent's spender while the parent is still hidden. The removal spares a transaction the
mempool holds, which is public and belongs in the stempool too, and whatever spends one a block
took, which spends a confirmed coin.

**10. Dandelion defaults off on regtest.**
*Reference and the ported base:* one default, on, for every network.
*Here:* `InitParameterInteraction` soft-sets `-dandelion=0` when the chain is regtest; every other
network defaults on, unchanged.
*Why:* the embargo delays a submitted transaction's arrival in its own node's mempool by design,
and regtest exists for tooling and tests built on submitting and immediately observing. The ported
base never faced this conflict: its no-destination fallback broadcast in the clear, so on peerless
regtest nodes Dandelion was effectively disabled and its test suite ran against ordinary relay
while the flag claimed otherwise. Removing that fallback (it is the origination leak the stem
phase exists to prevent) forced the choice this entry records: keep the nominal default and
rewrite the inherited suite's premise everywhere, or keep the suite's semantics and make the
regtest default honest. Anything exercising the stem phase on regtest opts in with `-dandelion=1`.

**11. A transaction held for the wallet's resend, and spends of it.**
*Reference:* puts a loaded wallet's transactions back into the stempool without relaying them and
resends them within about half an hour, after a new block. It keeps no list of them: a wallet send
that spends one is pushed at once, a peer's stem transaction that spends one is accepted and
relayed, a peer's stem copy of one is relayed like any copy, and `sendrawtransaction`, which uses
the mempool alone, refuses one as missing inputs.
*Here:* such a transaction waits for the wallet's periodic resend, 12 to 36 hours later as in
Bitcoin Core, and is listed as held. A wallet send that spends it is held with it and goes out after
it. `sendrawtransaction` and the GUI's PSBT broadcast refuse such a spend,
and a peer's stem transaction that spends it is refused on arrival; a node without it
refuses it too. A peer's exact stem copy of a held transaction that spends no other held one gets an
embargo, which ends the hold, and is relayed once. Any other copy gets silence, and so do later
copies (relay-once, entry 4).
*Why:* a stem destination that has not seen the parent cannot accept the child, so a child pushed at
once would be lost there and then published by this node itself. A spend that is not the wallet's
would wait for a resend that never sends it. A peer's spend accepted and forwarded would show that
this node holds a transaction that is not public, which points to its wallet as the sender; so would
silence toward a peer's exact copy of it that a node without it relays.

## Critical Implementation Notes

### 1. Locking

`m_dandelion_embargo_mutex` is taken **after** `cs_main` and **before** the transaction-pool
locks. `cs_main` and `m_nodes_mutex` must never be acquired while holding it — hence the
embargo pass decides under the mutex and acts with it released, and values depending on
connection state are resolved before the inventory lock is taken. The pool order is mempool
then stempool, which the reorg and connect paths both assert.

### 2. Memory

The stempool carries the mempool's size limit and is trimmed on every accept. Retained copies
of embargoed transactions are bounded separately by `DANDELION_RETAINED_MAX_BYTES`.

### 3. Privacy

Nothing may branch on whether a transaction is ours at a point a peer can observe. Treating
our own differently — routing them somewhere a relayed one would not go, retaining only ours —
marks them as ours, which is the origin the stem phase exists to hide.

### 4. Compatibility

A node whose peers do not speak Dandelion still gives each transaction one hop when it can: a
destination is pushed it as an ordinary transaction and diffuses it, and nothing is announced. A
destination that asked for no transactions, or that cannot parse the transaction's witness, is sent
none (see Connection Establishment and Discovery). The embargo stays as the failsafe, so a
transaction whose hop fails or is never made still fluffs from this node when its timer expires.

### 5. Attack Resistance

Stem transactions are unsolicited and fully validated, so the handler carries DoS protections
the ordinary path has: a rejection cache and relay-once to prevent a routing cycle amplifying
one transaction indefinitely. Unlike the ordinary path, it gives no misbehaviour score for a
consensus-invalid transaction. Whether a refused stem transaction gets as far as the checks
that would score it can depend on what the stempool holds, so a score would tell the peer that
sent it what the stempool holds.

## Actions That Can Expose the Sender

The stem phase hides who sent a transaction. The actions below can undo that for the sender, so
a user should know them before taking them.

- **A resend while the stem destination has not changed.** If a transaction of yours was dropped
  (divergence 8) and the wallet resends it while the node still uses the same stem destination,
  that destination already holds it, so no new stem copy is sent and this node publishes the
  transaction itself when the new embargo expires.
- **Sending a transaction again while it is still in its stem phase.** It is not handed to a stem
  destination again, so it does not leave this node on a second stem edge while its embargo runs,
  or while this node publishes it as the embargo ends, even if the destination has changed since.
  If its first send found no destination at all, it is not handed to one that connects later
  either: it waits out its embargo and this node publishes it itself. Each send with relay made
  while its embargo runs restarts the timer, so sending it again faster than the timer runs out
  holds it back; a send made while this node publishes it changes nothing. One rare case remains: if
  a full mempool evicts the transaction right after this node publishes it, and the stempool still
  holds it, a send already under way can still hand it to the current stem destination.
- **Abandoning a dropped transaction and spending the same coins again.** This node may then be
  the only one announcing the replacement, at a moment you chose (divergence 8).
- **Submitting a package with `submitpackage`.** A package gets no stem phase: every transaction
  in it is announced to all peers by ordinary relay, as in Bitcoin Core. That includes a parent
  this node is still holding in the stem phase. If you sent it with `sendrawtransaction` or the
  wallet and then submit it again with a child that pays a higher fee, to get it confirmed
  sooner, it is published before its embargo ends, and a stem destination that already received
  it sees this node announce it.

Restarting the node while your own transactions are unconfirmed does not publish them. At startup
the wallet resubmits them without relaying them, as Bitcoin Core does: nothing is sent, and one that
is not in the mempool is put back into the stempool and held there. If no other node had received
such a transaction when the node stopped, it stays unpublished until the wallet's next periodic
resend, 12 to 36 hours after the start, which sends it through the stem phase as usual, unless it is
published another way first. That wait
starts again at every start, so a node restarted more often than that never sends it, and the wallet
will not abandon it while it is held. To send it sooner, send it again yourself: pass its hex, from
`gettransaction`, to `sendrawtransaction`; it then goes out through the stem phase like a new send.
A new wallet send that spends an output of a held transaction is held with it from the start, not
pushed, and goes out after it at a resend, or when it is sent again by hand after its parent. It
still waits if another node publishes that parent first, or if a peer's exact copy of that parent
ends its hold; send it by hand then too. A transaction
from anywhere else that spends a held one is not kept in the stempool: `sendrawtransaction` and the
GUI's PSBT broadcast refuse it while the held one waits, so send held transactions oldest first, and
a peer's stem transaction is refused on arrival (a node without the held one refuses it too). A node
with no stem destination holds each transaction it sends until its embargo expires, half a minute on
average, so a restart within that time of a send delays that transaction in this way. A destination
that does not support Dandelion is sent the transaction at once, as an ordinary one.
