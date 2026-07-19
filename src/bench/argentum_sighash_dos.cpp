// Copyright (c) 2026 The argentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

// arg: measure the worst-case legacy (pre-SegWit) signature-hashing cost of a single
// transaction as a function of its sigop count and size, to inform the per-transaction
// sigop cap (BIP54-class). Legacy SIGHASH_ALL re-serializes and re-hashes ~the whole
// transaction on EVERY signature check, with no caching, so validating a tx with N
// legacy CHECKSIG operations costs N sighash passes over the transaction. This isolates
// exactly that quadratic term (no ECDSA verify, no script interpreter overhead) so the
// numbers reflect the DoS the sigop cap bounds.

#include <bench/bench.h>
#include <primitives/transaction.h>
#include <script/interpreter.h>
#include <script/script.h>
#include <uint256.h>

#include <vector>

// Build a transaction with `n_inputs` inputs (each will contribute one legacy CHECKSIG)
// and, optionally, one output carrying `pad_bytes` of data so the serialized transaction
// (which every legacy sighash must re-hash) reaches a chosen size.
static CMutableTransaction BuildWorstCaseTx(size_t n_inputs, size_t pad_bytes)
{
    CMutableTransaction tx;
    tx.nVersion = 1;
    tx.nLockTime = 0;
    tx.vin.resize(n_inputs);
    for (size_t i = 0; i < n_inputs; ++i) {
        tx.vin[i].prevout = COutPoint(uint256{}, static_cast<uint32_t>(i));
        tx.vin[i].nSequence = 0xffffffff;
        // scriptSig is blanked in the legacy sighash of every OTHER input, so its size
        // does not affect the per-check hash length -- leave it empty.
    }
    // One tiny payout plus, optionally, one big data-carrying output to set the tx size.
    tx.vout.emplace_back(CAmount{1}, CScript() << OP_TRUE);
    if (pad_bytes > 0) {
        std::vector<unsigned char> data(pad_bytes, 0x00);
        tx.vout.emplace_back(CAmount{0}, CScript() << OP_RETURN << data);
    }
    return tx;
}

// The subscript the CHECKSIG signs over -- a standard P2PKH scriptPubKey shape.
static CScript P2PKHScriptCode()
{
    std::vector<unsigned char> hash160(20, 0x00);
    return CScript() << OP_DUP << OP_HASH160 << hash160 << OP_EQUALVERIFY << OP_CHECKSIG;
}

// Run one full transaction's worth of legacy sighashing: one SignatureHash per input,
// each over the whole transaction (SigVersion::BASE => no midstate caching).
static void RunSighashPass(benchmark::Bench& bench, size_t n_inputs, size_t pad_bytes)
{
    const CMutableTransaction tx = BuildWorstCaseTx(n_inputs, pad_bytes);
    const CScript scriptCode = P2PKHScriptCode();
    const CAmount amount{0};

    bench.epochs(3).minEpochIterations(1).unit("tx").run([&] {
        for (size_t i = 0; i < n_inputs; ++i) {
            const uint256 h = SignatureHash(scriptCode, tx, static_cast<unsigned int>(i),
                                            SIGHASH_ALL, amount, SigVersion::BASE);
            // Keep each hash observable so nothing is optimized away.
            ankerl::nanobench::doNotOptimizeAway(h);
        }
    });
}

// 2,500 and 5,000 sigops, "inputs-only" (tx size grows with the sigop count) -- the
// quadratic regime: doubling the sigops ~quadruples the work.
static void SighashDoS_2500_inputs_only(benchmark::Bench& bench) { RunSighashPass(bench, 2500, 0); }
static void SighashDoS_5000_inputs_only(benchmark::Bench& bench) { RunSighashPass(bench, 5000, 0); }

// 2,500 and 5,000 sigops in a transaction padded to ~1 MB -- the size-pinned regime:
// each sighash hashes ~1 MB, so doubling the sigops ~doubles the work. Extrapolate to
// the 10 MB block-size ceiling by x10.
static void SighashDoS_2500_pad_1MB(benchmark::Bench& bench) { RunSighashPass(bench, 2500, 1000000); }
static void SighashDoS_5000_pad_1MB(benchmark::Bench& bench) { RunSighashPass(bench, 5000, 1000000); }

BENCHMARK(SighashDoS_2500_inputs_only, benchmark::PriorityLevel::HIGH);
BENCHMARK(SighashDoS_5000_inputs_only, benchmark::PriorityLevel::HIGH);
BENCHMARK(SighashDoS_2500_pad_1MB, benchmark::PriorityLevel::HIGH);
BENCHMARK(SighashDoS_5000_pad_1MB, benchmark::PriorityLevel::HIGH);
