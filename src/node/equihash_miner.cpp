// Copyright (c) 2026 The argentum* developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <node/equihash_miner.h>

#include <arith_uint256.h>
#include <crypto/equihash.h>
#include <pow.h>
#include <primitives/block.h>
#include <primitives/pureheader.h> // ALGO_EQUIHASH
#include <shutdown.h>
#include <streams.h>
#include <uint256.h>

#include <functional>
#include <utility>
#include <vector>

// arg: this TU is compiled in the equihash crypto convenience lib, which supplies BOTH -DENABLE_MINING
// (exposes OptimisedSolve) and -fno-strict-aliasing (the step-row byte/word punning in the solver is UB
// without it -- same class as the lyra2re2 miscompile). The verifier (CheckEquihashSolution) and this
// solver seed the BLAKE2b state through the SAME SerializeEquihashInput, so a mined block always passes
// the verifier by construction.
bool GenerateEquihashSolution(CBlockHeader& block, const Consensus::Params& params, uint64_t& max_tries)
{
    Equihash<144, 5> eh;
    arith_uint256 nonce = UintToArith256(block.nNonce256);

    while (max_tries > 0 && !ShutdownRequested()) {
        block.nNonce256 = ArithToUint256(nonce);

        // Seed the personalized ("argentum") base state with the 108-byte CEquihashInput (which
        // includes nHeight + nReserved) followed by the 256-bit nonce -- byte-identical to the verifier.
        eh_HashState state;
        eh.InitialiseState(state);
        DataStream ss{};
        block.SerializeEquihashInput(ss);
        ss << block.nNonce256;
        crypto_generichash_blake2b_update(&state, reinterpret_cast<const unsigned char*>(ss.data()), ss.size());

        bool solved = false;
        const std::function<bool(std::vector<unsigned char>)> validBlock =
            [&](std::vector<unsigned char> soln) {
                block.nSolution = std::move(soln);
                // GetPoWHash(ALGO_EQUIHASH) == GetHash() over the full header incl. the solution.
                if (CheckProofOfWork(block.GetPoWHash(ALGO_EQUIHASH, params), block.nBits, params)) {
                    solved = true;
                    return true;  // stop the solver -- we have a block
                }
                return false;     // keep enumerating this nonce's remaining solutions
            };
        const std::function<bool(EhSolverCancelCheck)> cancelled =
            [](EhSolverCancelCheck) { return ShutdownRequested(); };

        try {
            eh.OptimisedSolve(state, validBlock, cancelled);
        } catch (const EhSolverCancelledException&) {
            return false; // shutdown mid-solve
        }

        --max_tries;
        if (solved) return true;
        nonce += 1;
    }
    return false;
}
