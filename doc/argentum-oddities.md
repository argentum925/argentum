# argentum oddities — the non-obvious, easy-to-break things

argentum is a 2013 multi-algo PoW coin re-ported onto DigiByte Core v8.26.2. Its long history
(three distinct codebases: **ARG v2.4** (`argentumproject/argentum-old`) → **v14**
(`argentumproject/argentum`) → this **port**) left a number of consensus quirks that are NOT
obvious from the code and that a faithful replay must reproduce byte-for-byte. This file collects
them in one place.

> **Authority for exact numbers is `src/kernel/chainparams.cpp`, never this file.** Heights/values
> here are orientation; verify against the source before coding.

Reference sources (external projects): ARG v2.4 (`argentumproject/argentum-old`, Bitcoin-0.8
era), v4.14.x (`argentumproject/argentum`, the legacy consensus source of truth), DigiByte
Core v8.26.2 (the base), and Namecoin (auxpow authority).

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
> **B. value-6 decode divergence (value 6 — empty).** v14 `default → SCRYPT`; S2 added
> `6 → VERUSHASH`. Divergent only on a value-6 block; census = 0/7,209,039 → inert in replay (the
> window-only fix passes with or without it). `GetAlgo(nVersion, nHeight, params)` gates `6 → SCRYPT`
> below `nVerusSwapHeight` → replay-safe by construction, not by census.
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

**A decoded algo does NOT mean that algorithm was mined.** Because the field was reused, a *historical*
block that today decodes as algo X may simply be a scrypt block carrying a reinterpreted legacy
version-signal bit. The reliable line is the PoW gate (#2): **below height 2,387,838 the PoW hash is
not enforced** (grandfathered), so a sub-gate decode is not proof of real mining; **above the gate the
PoW is enforced**, so an above-gate block genuinely hashes under its decoded algo.

**Consequence — legacy blocks carry "reused" bits.** On mainnet the first block with any non-zero
algo bit is **height 1,796,711** (mined 2016-06-29, value 2). lyra2re2 *did not exist* in 2016, so
that bit was a version-signal under the live code — but the modern multi-algo `GetAlgo` now reads it
as "lyra2re2". The chain is pure scrypt (value 0) for all 1,796,711 blocks 0..1,796,710; non-zero
algo bits only start at 1,796,711.

### The algo-bit census (full mainnet chain, genesis → tip 7,209,038)

Decoded `(nVersion>>9)&7` over every block (`-reindex -assumevalid=0`, 0 consensus failures). "first
decode" is the first height that bit-pattern appears; "grandfathered" is how many are below the PoW
gate (2,387,838) where the decode is **not** PoW-verified:

| value | algo (modern decode) | total blocks | first decode @ | grandfathered (< 2,387,838) | first PoW-enforced @ |
|---|---|---:|---:|---:|---:|
| 0 | scrypt | 3,175,032 | 0 (genesis) | 2,136,152 | — (origin algo) |
| 1 | sha256d | 1,293,882 | **1,908,552** | 251,043 | 2,387,839 |
| 2 | lyra2re2 | 738,469 | **1,796,711** | **643** | 2,977,002 |
| 3 | groestl | 702,987 | 2,977,021 | **0** | 2,977,021 |
| 4 | argon2d | 607,126 | 2,977,025 | **0** | 2,977,025 |
| 5 | yescrypt | 691,543 | 2,977,026 | **0** | 2,977,026 |
| 6 | verushash | **0 — never appears** | — | — | — |
| 7 | (unknown → scrypt) | **0 — never appears** | — | — | — |

How to read it:
- **scrypt** is the sole origin algo and the *only* algo for the first 1,796,711 blocks (0..1,796,710).
- **sha256d** does NOT exist from genesis — its bit-pattern first appears at **1,908,552** (≈ the
  `nMultiAlgoFork` difficulty fork, 1,930,000). It is a real, PoW-enforced algo above the gate (first
  enforced block 2,387,839), but it was *added*, not original. (Don't claim "sha256d from the start".)
- **lyra2re2** first *decodes* at 1,796,711, but only **643** such blocks are below the gate — those
  are the reinterpreted sub-fork version-signal blocks (the "1,796,711 isn't really lyra2re2" case).
  Real lyra2re2 mining only starts in the 6-algo era (PoW-enforced from 2,977,002).
- **groestl / argon2d / yescrypt** have **zero** sub-gate blocks — they appear *only* from
  `nBIP146Height` (2,977,00x) onward, so every one is a genuine, PoW-enforced block of that algo. No
  reinterpreted/"fake" history for these three.
- **verushash (6) and value 7 never appear in 7,209,039 blocks** — which is exactly why the
  height-gated value-6 decode (below) is correct-by-construction insurance, not a fix for an observed
  block.

So the only algo with reinterpreted *sub-fork* history is **value 2 (lyra2re2, 643 blocks)**; sha256d
is a genuine-but-added algo (first decode 1,908,552, never genesis); groestl/argon2d/yescrypt are clean
(real only, from 2,977,00x). The single mismatch between this port and v14's decode is value 6
(verushash), and the chain contains none.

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
  `GetAlgoForBlockIndex`, and the PoW-hash check (`CheckAuxPowProofOfWork`'s `algoOverride`). This
  makes the algo swap replay-safe **by construction**, not by assuming "no value-6 block exists".

Other `GetAlgo` quirks:
- The `case 1: return ALGO_SCRYPT;` is **dead code** — `nVersion & (7<<9)` is always a multiple of
  `1<<9`, so it can never equal `1`. Preserved verbatim from v14 for fidelity.
- The nVersion algo VALUE differs from the `ALGO_*` enum: in nVersion scrypt=0/sha256d=1, but in the
  enum `ALGO_SHA256D=0`/`ALGO_SCRYPT=1`. `GetAlgo()` bridges. Don't conflate them.

---

## <a name="defective-pow"></a>2. A bounded window of historical blocks has "defective" PoW (grandfathered)

PoW (`hash <= target`) is **height-gated**: enforced only at `nHeight > nCoinbaseMaturityV2Start`
(2,387,838); grandfathered at/below it. The gate lives in `ContextualCheckBlockHeader` (the one site
that knows height); `CheckProofOfWork` itself is a pure leaf, and `CheckBlockHeader` (context-free)
passes `fCheckHash=false`.

Reason: a rebase-era inheritance left `hash<=target` unenforced for a bounded set of historical
blocks. Full-tip IBD (genesis → 7,209,038) measured it: **32,088 blocks in heights
1,796,711..2,387,742** are grandfathered (≈5% of that span), and **ZERO** failures at/above the gate.
The window starts at exactly 1,796,711 — the same block where reused algo bits first appear (#1) —
because the mis-decoded algo makes the modern node compute the "wrong" PoW hash.

- Don't phrase this as "every sub-gate block fails PoW." It's a bounded inherited defect; cite the set.
- The gate uses strict `>` (block 2,387,838 itself is grandfathered), byte-faithful to v14
  `pow.cpp:380`. On the real chain `>` vs `>=` is behavior-equivalent (2,387,838's hash is valid).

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
- `nStartAuxPow` (mainnet 1,825,000): auxpow blocks rejected below it. Note 1,796,711 < 1,825,000, so
  the first reused-algo-bit blocks are pre-auxpow.
- Namecoin is the auxpow authority (DGB has no auxpow; disregard unitus refs).

---

## 6. Other replay-critical quirks (port byte-exact)

- **Subsidy RNG**: heights 1500..1,825,000 pay a random 1–5 COIN seeded from the prev-hash via
  `boost::mt19937` / `uniform_int` (NOT `std::`). Overrides: h==1 → 200,000 premine, h<500 → 0,
  h<1000 → 1, h<1500 → 2; above 1,825,000 → flat 3 COIN. `MAX_MONEY = 64,000,000 × COIN`.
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
2. `src/primitives/pureheader.cpp` — `GetAlgo` raw case (value N → `ALGO_NEW`); the **height-gated**
   `GetAlgo(nVersion,nHeight,params)` (gate value N below `nNewAlgoHeight`); `GetPoWHash` dispatch to the
   new hash; `GetAlgoName` / `GetAlgoByName` (+ aliases).
3. `src/crypto/` + `src/Makefile.am` — the hash implementation (convenience lib; **`-fno-strict-aliasing`**;
   if it has an opt+port path, prove opt==port determinism with a KAT).
4. `src/consensus/params.h` + `src/kernel/chainparams.cpp` — `nNewAlgoHeight` per net (mainnet = far-future
   placeholder until scheduled, like `nVerusSwapHeight`).
5. `src/validation.cpp` — `IsAlgoAllowedAtHeight` (add the activation tier); the algo decode in
   `ContextualCheckBlockHeader` already routes through the gated `GetAlgo`.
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
