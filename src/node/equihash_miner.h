// Copyright (c) 2026 The argentum* developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef ARGENTUM_NODE_EQUIHASH_MINER_H
#define ARGENTUM_NODE_EQUIHASH_MINER_H

#include <cstdint>

class CBlockHeader;
namespace Consensus { struct Params; }

/** arg: solve the Equihash 144,5 PoW for an equihash block header (regtest / CPU mining).
 *
 * Iterates the 256-bit nonce starting from block.nNonce256; for each nonce it runs
 * Equihash<144,5>::OptimisedSolve seeded with the CEquihashInput + nonce (personalization
 * "argentum") and, for every solution the solver yields, sets block.nSolution and checks
 * GetHash() <= target. On success returns true with block.nNonce256 + block.nSolution set to a
 * winning pair; returns false when max_tries is exhausted or shutdown is requested (each nonce
 * counts as one try). block.nHeight, block.nReserved and block.hashMerkleRoot MUST be set
 * beforehand -- they are part of the hashed pre-image (see SerializeEquihashInput).
 *
 * Defined in a -DENABLE_MINING translation unit (the solver is behind that flag); this header keeps
 * callers (rpc/mining.cpp) free of the flag. NB the 144,5 solve is memory-hard (~2.5 GB) by design. */
bool GenerateEquihashSolution(CBlockHeader& block, const Consensus::Params& params, uint64_t& max_tries);

#endif // ARGENTUM_NODE_EQUIHASH_MINER_H
