// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_VERSION_H
#define DIGIBYTE_VERSION_H

/**
 * network protocol versioning
 */

// arg: match v14 4.14.5's on-wire protocolversion (1090000, confirmed via a live legacy
// node's getnetworkinfo) so the legacy P2P network accepts us and version-gated handshake
// behaviour lines up. MIN_PEER_PROTO_VERSION stays 70017 (v14 advertises 1090000 >=
// 70017, so it is accepted). NON-consensus (networking only).
static const int PROTOCOL_VERSION = 1090000;

//! initial proto version, to be increased after version/verack negotiation
static const int INIT_PROTO_VERSION = 209;

//! disconnect from peers older than this proto version
static const int MIN_PEER_PROTO_VERSION = 70017;

//! BIP 0031, pong message, is enabled for all versions AFTER this one
static const int BIP0031_VERSION = 60000;

//! "sendheaders" command and announcing blocks with headers starts with this version
static const int SENDHEADERS_VERSION = 70012;

//! "feefilter" tells peers to filter invs to you by fee starts with this version
static const int FEEFILTER_VERSION = 70013;

//! short-id-based block download starts with this version
static const int SHORT_IDS_BLOCKS_VERSION = 70014;

//! not banning for invalid compact blocks starts with this version
static const int INVALID_CB_NO_BAN_VERSION = 70015;

//! "wtxidrelay" command for wtxid-based relay starts with this version
static const int WTXID_RELAY_VERSION = 70018;

//! Support for larger headers messages (20000 vs 10000) starts with this version
static const int LARGE_HEADERS_VERSION = 70019;

// Make sure that none of the values above collide with
// `SERIALIZE_TRANSACTION_NO_WITNESS` or `ADDRV2_FORMAT`.

#endif // DIGIBYTE_VERSION_H
