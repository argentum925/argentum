// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_VERSION_H
#define DIGIBYTE_VERSION_H

/**
 * network protocol versioning
 */

// arg: v5 advertises 1100000, one tier above v14's on-wire protocolversion
// (1090000 -- verified against v14's src/version.h and a live legacy node's
// getnetworkinfo). The bump lets a peer distinguish a v5 node (>=1100000) from a legacy
// v14 node (==1090000) so size-based "headers" can be enabled only between new nodes (see
// SIZE_HEADERS_LIMIT_VERSION) while still syncing count-limited 8000-header batches from legacy
// peers. NON-consensus (networking only).
static const int PROTOCOL_VERSION = 1100000;

//! initial proto version, to be increased after version/verack negotiation
static const int INIT_PROTO_VERSION = 209;

//! disconnect from peers older than this proto version.
// arg: floored at v14's protocolversion (1090000) so sub-v14 peers are rejected at
// handshake, exactly mirroring v14's own floor (verified: v14's src/version.h
// also has MIN_PEER_PROTO_VERSION == 1090000). v14 (==1090000) and v5 (==1100000) both pass.
static const int MIN_PEER_PROTO_VERSION = 1090000;

//! BIP 0031, pong message, is enabled for all versions AFTER this one
static const int BIP0031_VERSION = 60000;

//! Version at/above which a peer gets the v5 'headers' limits (both the version-gated byte-SIZE
//! bound and the raised 20,000 COUNT cap).
// arg: v5 only. Peers >= this (other v5 nodes) get MAX_HEADERS_RESULTS = 20,000 per batch
// AND the byte-size bound (THRESHOLD/MAX_HEADERS_SIZE); legacy v14 peers (==1090000) keep the
// MAX_HEADERS_RESULTS_LEGACY = 8,000 count cap (v14's own value) and, on the SERVE side only,
// their own byte bounds sized to v14's 32 MiB wire cap (LEGACY_THRESHOLD/MAX_HEADERS_SIZE) so an
// auxpow-heavy batch can never wedge a v14 peer; legacy RECEIVE handling stays count-only, since
// a real v14 sender has no size-stop. Wired in net_processing.cpp (HeadersCountCap, the size
// checks in IsHeadersListMax and the GETHEADERS handler, and the receive-side size reject in
// ProcessHeadersMessage).
static const int SIZE_HEADERS_LIMIT_VERSION = 1100000;

//! "sendheaders" command and announcing blocks with headers starts with this version
static const int SENDHEADERS_VERSION = 70012;

//! "feefilter" tells peers to filter invs to you by fee starts with this version
static const int FEEFILTER_VERSION = 70013;

//! short-id-based block download starts with this version
static const int SHORT_IDS_BLOCKS_VERSION = 70014;

//! not banning for invalid compact blocks starts with this version
static const int INVALID_CB_NO_BAN_VERSION = 70015;

//! "wtxidrelay" command for wtxid-based relay starts with this version
// arg: raised from DGB/BTC's 70018 to the v5 floor (1100000) so wtxidrelay (BIP339) and
// txreconciliation are only offered to other v5 nodes. Legacy v14 (4.14.5) peers advertise
// 1090000 but predate BIP339, so the stock low gate made us push them wtxidrelay at handshake -- an
// unknown message they don't support. Gating at 1100000 stops that. NON-consensus (networking only).
static const int WTXID_RELAY_VERSION = 1100000;

//! "sendaddrv2" command (BIP155 addrv2 relay) is offered starting with this version
// arg: same reasoning as WTXID_RELAY_VERSION -- BIP155 is a post-0.14 feature absent from v14
// 4.14.5 (1090000), so only offer sendaddrv2 to v5 peers (>=1100000). Replaces the bare 70018
// literal previously used at the version handshake. NON-consensus.
static const int SENDADDRV2_VERSION = 1100000;

// Make sure that none of the values above collide with
// `SERIALIZE_TRANSACTION_NO_WITNESS` or `ADDRV2_FORMAT`.

#endif // DIGIBYTE_VERSION_H
