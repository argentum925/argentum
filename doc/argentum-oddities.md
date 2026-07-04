# argentum oddities — the non-obvious, easy-to-break things

argentum is a 2013 multi-algo PoW coin re-ported onto DigiByte Core v8.26.2. Its long history
(three distinct codebases: **ARG v2.4** (`argentumproject/argentum-old`) → **v14**
(`argentumproject/argentum`) → this **port**) left a number of consensus quirks that are NOT
obvious from the code and that a faithful replay must reproduce byte-for-byte. This file collects
them in one place.

> **Authority for exact numbers is `src/kernel/chainparams.cpp`, never this file.** Heights/values
> here are orientation; verify against the source before coding.

Reference sources (external projects): ARG v2.4 (`argentumproject/argentum-old`,
Bitcoin-0.8 era), v14 (`argentumproject/argentum`, the legacy consensus source of truth),
DigiByte Core v8.26.2 (the base), and Namecoin (auxpow authority).

---

## <a name="algo-field-reuse"></a>1. The algo field (nVersion bits 9-11) was REUSED across codebases

> **Two distinct defects — do not conflate.**
>
> **A. `IsAlgoAllowedAtHeight` over-restriction (value 2 — populated).** A draft gated algos scrypt-only
> ≤ `nMultiAlgoFork`; v14 (`IsEarlyAlgoViolation`) restricts only the `(nMultiAlgoFork, nBIP146Height)`
> window. 1,796,711 (value 2 → lyra2re2, sub-fork) is accepted by v14, rejected by the draft →
> reindex stalls at 1,796,710. A consensus *rule* error, not a decode error. Fix: window-only
> `IsAlgoAllowedAtHeight`.
>
> **B. value-6 decode divergence — RESOLVED (verushash moved off value 6).** Historically S2 assigned
> verushash to value 6, which diverged from v14's `6 → SCRYPT` default and needed a height-gated
> decode (`GetAlgo(nVersion, nHeight, params)` → `6 → SCRYPT` below `nVerusSwapHeight`). That gate was
> DELETED: verushash now uses the DEDICATED never-set **bit 12** (value 8), so value 6
> decodes as SCRYPT unconditionally — byte-identical to v14, no gate. See doc/argentum-version-bits.md.
>
> Discriminator: **A is a consensus rule on a populated value** (load-bearing; broke replay); **B is a
> decode on an empty value** (inert; defensive). "Reuse" applies only to value 2 — a 2016 version-signal
> bit later assigned to lyra2re2; value 6 was never set.

`GetAlgo(nVersion)` reads bits 9-11 (`BLOCK_VERSION_ALGO = 7<<9`) as the PoW algorithm. **That same
3-bit field meant different things in different eras**, because the algo set grew over time:

| value (bits 9-11) | ARG v2.4 (2013-~2017) | v14 (argentumproject/argentum, ~2018+) | this port |
|---|---|---|---|
| 0 | scrypt | scrypt | scrypt |
| 1 (`1<<9`) | sha256d | sha256d | sha256d |
| 2 | **scrypt** (default) | lyra2re2 | lyra2re2 |
| 3 | **scrypt** (default) | groestl | groestl |
| 4 | **scrypt** (default) | argon2d | argon2d |
| 5 | **scrypt** (default) | yescrypt | yescrypt |
| 6 | **scrypt** (default) | **scrypt** (default) | **verushash** (algo-swap branch) |
| 7 | scrypt (default) | scrypt (default) | scrypt (default) |

**argentum is a SCRYPT-ONLY coin at origin.** scrypt is the *only* original algorithm. EVERY other
algo — including sha256d — was added later and assigned a value in the `7<<9` field over successive
codebases.

**A decoded algo does not mean that algorithm was mined.** Because the field was reused, a *historical*
block that today decodes as algo X may be an older block carrying a reinterpreted legacy version-signal
bit rather than a block produced by algorithm X. Treat a historical algo decode as an encoding artifact,
not as proof of which algorithm produced the block — the early chain is pure scrypt (value 0), and some
non-zero algo bits predate the algorithms the modern `GetAlgo` now reads them as.

### Which nVersion BITS are actually free (full-chain census)

OR of all 7,209,039 mainnet `nVersion`s = **`0x24e30f07`**. A bit set to 0 here is never set on any
historical block. This is the authoritative "available bits" record (cited by `doc/argentum-version-bits.md`):

| bit(s) | role | on-chain? |
|---|---|---|
| 0,1,2 | legacy version / CSV signal / LEGBIT+`BLOCK_VERSION_DEFAULT` | **set** — never reuse |
| **3–7** | free (preferred BIP9 deployment bits) | **0 blocks — free** ✓ |
| 8 | auxpow flag | set |
| 9,10,11 | algo field (`7<<9`) | set (all three) |
| **12,13** | reserved for algo-field widening | **0 blocks — free** ✓ |
| **14,15** | free (but version-roll-exposed) | **0 blocks — free** ✓ |
| 16,17,21,23,26 | auxpow chain ID `0x004A3` | set (these are the `0x4A3` bits) |
| 22 | — | set on 13,371 blocks (anomalous chain-ID/signal bit; noted, not reused) |
| 18,19,20,24,25,27,28 | (inside chain-ID field) | 0 blocks, but not deployment-usable |
| 29 | BIP9 top bit (folds into on-wire chain ID) | set |
| **30,31** | BIP9 top region | 0 blocks (top bits, not for deployments) |

Takeaway: the documented free deployment bits (**3–7**, **14–15**) and the reserved algo-expansion bits
(**12–13**) are all **empirically confirmed** never-set. In the algo *value* field, only **value 7**
remains (values 0–6 assigned; 6 = verushash). Re-run this census before relying on any "free" bit at a
future upgrade.

**Why it still validates:** the algo is unrestricted below `nMultiAlgoFork`, so a faithful
replay accepts these legacy version-signal patterns exactly as v14 did.

**The two traps this creates (both handled):**

- **Don't restrict algos below `nMultiAlgoFork`.** `IsAlgoAllowedAtHeight` (validation.cpp) replicates
  v14's `IsEarlyAlgoViolation` exactly: ONLY the window `(nMultiAlgoFork, nBIP146Height)` is
  restricted (to sha256d+scrypt); outside it, any historical algo is valid. An earlier draft that
  made it "scrypt-only ≤ nMultiAlgoFork" rejected the value-2 block at 1,796,711 — caught only by a
  full mainnet reindex (unit + regtest tests passed because regtest has `nMultiAlgoFork=0`).
- **Height-gate the value-6 → verushash decode.** v14/ARG v2.4 map value 6 → scrypt; this port
  maps it → verushash. A legacy block whose reused bits happen to read as value 6 would therefore be
  mis-decoded as a *premature verushash* block and wrongly rejected. So `GetAlgo(nVersion, nHeight,
  params)` (the height-aware overload) returns verushash for value 6 **only at/above
  `nVerusSwapHeight`**, and scrypt below it — byte-identical to v14 for all history. Used on every
  consensus path that knows the height: `ContextualCheckBlockHeader`, `CBlockIndex::GetAlgo()`,
  and `GetAlgoForBlockIndex` — the consensus paths that carry the block height. value 6 never appears
  in history (0 blocks), so this is defensive-only insurance, byte-identical to v14 for all history.

Other `GetAlgo` quirks:
- The `case 1: return ALGO_SCRYPT;` is **dead code** — `nVersion & (7<<9)` is always a multiple of
  `1<<9`, so it can never equal `1`. Preserved verbatim from v14 for fidelity.
- The nVersion algo VALUE differs from the `ALGO_*` enum: in nVersion scrypt=0/sha256d=1, but in the
  enum `ALGO_SHA256D=0`/`ALGO_SCRYPT=1`. `GetAlgo()` bridges. Don't conflate them.

---

## <a name="historical-pow"></a>2. Historical PoW validation

PoW (`hash <= target`) is validated by the consensus code — `CheckProofOfWork` (`pow.cpp`) and the
height-aware checks in `ContextualCheckBlockHeader` (`validation.cpp`). On fresh networks
(testnet/signet/regtest) it is enforced from height 1. The historical-chain specifics are defined in
the source (`consensus/params.h`, `kernel/chainparams.cpp`); refer to the code, which is authoritative.

**Headers-sync presync applies the same rule.** `HeadersSyncState` (`headerssync.cpp`) runs the exact
per-header PoW rule that block acceptance does (`CheckArgentumHeaderPoW`): every header must meet target
under its declared algorithm, or — inside the historical PoW window only — under sha256d or by an exact
`(height, hash)` pin. So a forged in-window header with no valid work is rejected in presync just as it is
at acceptance, and a peer cannot bank chain work from headers whose PoW was never verified. Because the
window is validated, presync needs no separate anchor there. Full rationale is in
the `headerssync.cpp` comments and `doc/argentum-pow-verification.md`.

---

## 3. `nMultiAlgoFork` is a DIFFICULTY fork, not an "algos introduced" height

`nMultiAlgoFork = 1,930,000` (mainnet) is where **multi-algo difficulty adjustment + 45s block time**
start (v14 comment), the StabilX difficulty era (`NUM_ALGOS=2`), and the early-algo window opens.
It is NOT when algos first appeared. Enforced active set by height:

| heights | algos consensus-valid | mechanism |
|---|---|---|
| `≤ nMultiAlgoFork` (1,930,000) | any historical algo (outside the window) | no restriction |
| `(nMultiAlgoFork, nBIP146Height)` = (1,930,000, 2,977,000) | **sha256d + scrypt only** | early-algo window |
| `≥ nBIP146Height` (2,977,000) | all 6 (lyra2re2/groestl/argon2d/yescrypt admitted) | DigiShield, `NUM_ALGOS2=6` |

`NUM_ALGOS`(2) / `NUM_ALGOS2`(6) / `NUM_ALGOS3`(4, algo-swap) are difficulty/chainwork **era
pointers**, not algo counts. Difficulty regimes by height: Legacy (250-block) → DarkGravityWave3
(≥1,635,000) → StabilX (≥1,930,000) → DigiShield (≥2,977,000).

---

## 4. The algo swap (verushash branch) — retire 3, add 1, at `nVerusSwapHeight`

At `nVerusSwapHeight` (H): retire lyra2re2/argon2d/yescrypt, admit verushash → active set
`{sha256d, scrypt, groestl, verushash}` = 4 (`NUM_ALGOS3`). Per-net H: mainnet/signet `0x7FFFFFFF`
(placeholder, set to a real height > tip at the upgrade), testnet 1000, regtest 250. Below H the rule is
byte-faithful to v14 (#1, #3). The retarget count and the chainwork exponent drop from 6 to 4
above H. `nChainWork` is local fork-choice only (never serialized) → non-consensus.

---

## 5. AuxPoW (merge-mining) quirks

- Allowed **only on sha256d or scrypt** (`CheckAuxPowProofOfWork`); the other algos are native-only.
  "native" is a MODE (no-auxpow), not an algo class.
- Branches on the `block.auxpow` DATA POINTER, not the version flag (the flag is a consistency guard).
- `fStrictChainId = false` on all nets (true would reject the chain's own history). The on-wire chain
  ID folds the BIP9 top bit, so it reads `0x24A3` ≠ the registered seed `0x004A3`. Cosmetic while
  strict is off.
- `nStartAuxPow` (mainnet 1,825,000): auxpow blocks rejected below it.
- Namecoin is the auxpow authority (DGB has no auxpow; disregard unitus refs).

---

## 6. Other replay-critical quirks (port byte-exact)

- **Subsidy RNG**: heights 1500..1,825,000 pay a random 1–5 COIN seeded from the prev-hash via
  `boost::mt19937` / `uniform_int` (NOT `std::`). Overrides: h==1 → 200,000 premine, h<500 → 0,
  h<1000 → 1, h<1500 → 2; above 1,825,000 → flat 3 COIN. `MAX_MONEY = 47,000,000 × COIN` (DigitalSilver economics).
- **Coinbase maturity** 10 → 100 at `nCoinbaseMaturityV2Start` (2,387,838) — same height as the PoW
  gate, BIP65, and the geo-mean chainwork start.
- **Sequential-algo rule**: max 3 same-algo blocks in a row from 1,930,000, max 6 from 2,032,000.
- **`-fno-strict-aliasing` is REQUIRED** on the consensus crypto libs or lyra2re2 PoW is
  non-deterministic at -O2 (sphlib BMW strict-aliasing UB). `make` doesn't track flag changes — delete
  objects to re-apply. New crypto ports (incl. verushash) inherit it.
- **opt==port determinism**: verushash has an AES-NI/CLMUL path and a pure-C path; both MUST produce
  identical hashes (consensus). Proven by an in-build KAT.
- **CRLF files**: ~18 src files (incl. `kernel/chainparams.cpp`) are CRLF in the DGB base; kept
  per upstream-fidelity. `git am --keep-cr`; edit byte-precisely.

---

## <a name="adding-an-algo"></a>7. Adding a future algorithm (the clean-split rule)

**Capacity.** The algo field (bits 9-11) is 3 bits = 8 values. Values 0-6 are assigned (scrypt,
sha256d, lyra2re2, groestl, argon2d, yescrypt, verushash) — **value 7 is the only free slot.** Beyond
that, **widen the field into the reserved bits 12-13** (mask `7<<9` → `31<<9`, i.e. bits 9-13): +24
values (8-31), replay-safe because bits 12-13 are never set on-chain (census-verified). So real
headroom is **1 immediate value + 24 via widening = 25 more algos** — you never need to reuse a value.

**Clean split vs dirty split — never reuse a populated value.** Adding a new algo at a *free* value is a
"clean split": old clients folded that value into scrypt, but **zero historical blocks** carry it, so the
gate's "below activation → scrypt" branch is a phantom (no block takes it) and the value has effectively
one live meaning. That is exactly the verushash-at-value-6 situation. **Reusing a retired algo's value**
(2 lyra2re2 / 4 argon2d / 5 yescrypt) is a "dirty split": those values carry 600k-740k *real* blocks
each, so a gate there would be load-bearing and the value would mean two live algos (two PoW functions)
split by height — genuinely ambiguous. Don't. Retired-from-mining ≠ free; assigned values are permanent.

**The height-gate is mandatory for any new value.** Old/legacy clients decode every unknown value as
scrypt. So a new algo's decode MUST be gated by its activation height: pre-activation blocks at that
value decode as scrypt (the inherited default), and the value flips to the new algo at/above activation.
`GetAlgo(nVersion, nHeight, params)` (pureheader.cpp) is the template — add another gated `if (algo ==
ALGO_NEW && nHeight < params.nNewAlgoHeight) return ALGO_SCRYPT;`. (For a *brand-new* chain with no
history the gate is optional, but keep it: it costs one compare and makes the value unambiguous by
construction, not by census.)

**Touch-list (what to edit — mirror the verushash branch):**
1. `src/primitives/pureheader.h` — add `ALGO_NEW` to the enum (bumps `NUM_ALGOS_IMPL`), `BLOCK_VERSION_NEW
   = (N<<9)`, and a `GetVersionForAlgo` case. If widening past value 7, also change `BLOCK_VERSION_ALGO`.
2. `src/primitives/pureheader.cpp` — `GetAlgo` raw case (value N → `ALGO_NEW`); `GetPoWHash` dispatch to
   the new hash; `GetAlgoName` / `GetAlgoByName` (+ aliases). Put the new algo on a dedicated never-set
   nVersion bit so the single-arg `GetAlgo(nVersion)` decodes it unambiguously at every height — there is
   no height-gated decode (activation is enforced separately, item 5).
3. `src/crypto/` + `src/Makefile.am` — the hash implementation (convenience lib; **`-fno-strict-aliasing`**;
   if it has an opt+port path, prove opt==port determinism with a KAT).
4. `src/consensus/params.h` + `src/kernel/chainparams.cpp` — `nNewAlgoHeight` per net (mainnet = far-future
   placeholder until scheduled, like `nVerusSwapHeight`).
5. `src/validation.cpp` — `IsAlgoAllowedAtHeight` (add the activation tier); this is what gates the algo
   below its activation height (`bad-algo-for-height`). The decode in `ContextualCheckBlockHeader` is the
   raw single-arg `GetAlgo(block.nVersion)` — unambiguous at every height, NOT height-gated.
6. **Active-count / difficulty** (only if the *number of active algos changes*): add a height-gated era
   pointer like `NUM_ALGOS3`, wire `pow.cpp DigiShield` (per-algo spacing/window/adjust) and
   `chain.cpp GetGeometricMeanPrevWork*` (the geo-mean exponent + the count-scaled trailing shift,
   `2n−4`). `nChainWork` is local/non-consensus, but the DigiShield count is consensus.
7. `src/node/miner.cpp` — `IsAlgoMineable` policy (is the new algo mineable on live nets?).
8. AuxPoW: only if the new algo is merge-mineable — extend the `CheckAuxPowProofOfWork` allow-list
   (currently sha256d/scrypt only). Otherwise it's native-only, no change.
9. Tests — `src/test/multialgo_tests.cpp` (timeline + height-gated decode), a `*_tests.cpp` for the hash,
   `src/test/auxpow_tests.cpp` if mergeable, and a `test/functional/feature_argentum_*_swap.py` boundary test.
10. **Prove it**: full mainnet `-reindex -assumevalid=0` must replay 0-fail (the new tier/decode is inert
    below the placeholder height), and a census must confirm 0 historical blocks at the new value.

---

## Where these live in code

- Algo decode + height gate: `src/primitives/pureheader.{h,cpp}` (`GetAlgo`), `src/chain.cpp`
  (`CBlockIndex::GetAlgo`, `GetAlgoForBlockIndex`).
- Algo validity / PoW gate / diffbits: `src/validation.cpp` (`IsAlgoAllowedAtHeight`,
  `ContextualCheckBlockHeader`, `CheckAuxPowProofOfWork`).
- Difficulty / chainwork: `src/pow.cpp` (`DigiShield`, era dispatch), `src/chain.cpp`
  (`GetBlockProof`, `GetGeometricMeanPrevWork*`).
- nVersion bit map + deployment bits: `doc/argentum-version-bits.md`.
- Tests: `src/test/multialgo_tests.cpp` (algo timeline, height-gated decode, NUM_ALGOS3),
  `src/test/verushash_tests.cpp`, `src/test/auxpow_tests.cpp`,
  `test/functional/feature_argentum_verus_swap.py`.
