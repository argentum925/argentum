// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_CONSENSUS_CONSENSUS_H
#define DIGIBYTE_CONSENSUS_CONSENSUS_H

#include <cstdlib>
#include <stdint.h>

/** The maximum allowed size for a serialized block, in bytes (buffer/template size limits; kept == MAX_BLOCK_WEIGHT) */
static const unsigned int MAX_BLOCK_SERIALIZED_SIZE = 40000000; // arg: == MAX_BLOCK_WEIGHT (BTC/DGB style); 40M = v14 10 MB base * WITNESS_SCALE_FACTOR
/** The maximum allowed weight for a block, see BIP 141 (network rule) */
// arg: 40,000,000 == v14's MAX_BLOCK_BASE_SIZE (10,000,000) * WITNESS_SCALE_FACTOR -- i.e. a 10 MB
// base block, the segwit-weight generalisation of v14's flat 10 MB block cap (base <= 10 MB, witness
// discounted 4:1, exactly as BTC's 1 MB base -> 4 MB weight). We keep serialized == weight (BTC/DGB
// structure), so since serialized <= weight the separate serialized-size consensus rule stays dead code.
// The block cap is DECOUPLED from the P2P message envelope: MAX_SIZE / MAX_PROTOCOL_MESSAGE_LENGTH are
// 64 MiB (sized to carry ~57 MiB 20,000-header auxpow batches), well above the 40 MB max serialized
// block, so a valid block always fits one P2P message. Replay-safe: the largest block in all of Argentum
// history is 2.5 MB (full block-file scan) << the 10 MB base cap, so 0 historical blocks are rejected.
// Sigops stay MAX_BLOCK_SIGOPS_COST = 4,000,000 == v14's 1,000,000 (=10MB/10) * WITNESS_SCALE_FACTOR
// (exact for a 10 MB base).
static const unsigned int MAX_BLOCK_WEIGHT = 40000000;

/** The maximum allowed number of signature check operations in a block (network rule) */
static const int64_t MAX_BLOCK_SIGOPS_COST = 4000000; // arg: v14 reference tree raw MAX_BLOCK_SIGOPS 1,000,000 (=10MB/10) * WITNESS_SCALE_FACTOR
/**
 * arg (BIP54): the maximum number of potentially-executed legacy signature operations in a single
 * transaction, enforced as consensus from the consensus-cleanup height (nConsensusCleanupHeight, a
 * dedicated fork height decoupled from the algo swap). Legacy signature hashing is quadratic in
 * transaction size, so the per-block sigop cap alone does not bound the worst-case cost of any ONE
 * transaction -- without this a single tx may carry the whole block's budget (measured ~20-40 min to
 * validate). Bounding it to 2500 caps that worst case to seconds. Inert below the cleanup height, so
 * historical replay is unaffected.
 */
static const unsigned int MAX_TX_LEGACY_SIGOPS = 2500;
/**
 * arg (BIP53): a transaction whose serialized size without witness data is exactly this many bytes is
 * indistinguishable from an inner node of the block merkle tree (two concatenated 32-byte child
 * hashes), which enables forged SPV inclusion proofs. Such transactions are consensus-invalid from the
 * consensus-cleanup height (nConsensusCleanupHeight). Inert below it, so historical replay is unaffected.
 */
static const unsigned int INVALID_TX_NONWITNESS_SIZE = 64;
/** Coinbase transaction outputs can only be spent after this number of new blocks (network rule) */
static const int COINBASE_MATURITY = 10;   // arg: was 10 in v14 reference tree (DGB used 8)
static const int COINBASE_MATURITY_2 = 100; // arg: from height nCoinbaseMaturityV2Start (2,387,838)
/** The maximum allowed number of signature check operations in a block (network rule) */


static const int WITNESS_SCALE_FACTOR = 4;

static const size_t MIN_TRANSACTION_WEIGHT = WITNESS_SCALE_FACTOR * 60; // 60 is the lower bound for the size of a valid serialized CTransaction
static const size_t MIN_SERIALIZABLE_TRANSACTION_WEIGHT = WITNESS_SCALE_FACTOR * 10; // 10 is the lower bound for the size of a serialized CTransaction

/** Flags for nSequence and nLockTime locks */
/** Interpret sequence numbers as relative lock-time constraints. */
static constexpr unsigned int LOCKTIME_VERIFY_SEQUENCE = (1 << 0);

#endif // DIGIBYTE_CONSENSUS_CONSENSUS_H
