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

> **Algo-height acceptance is window-only — keep it that way.** `IsAlgoAllowedAtHeight` restricts algos
> only inside the `(nMultiAlgoFork, nBIP146Height)` window (matching v14's inline early-algo check); below
> `nMultiAlgoFork` it stays permissive. This is load-bearing: some early sub-fork blocks are sha256d blocks
> whose `nVersion` algo field was mis-stamped at production, so they decode as value 2 or value 0 while
> carrying real sha256d work; v14 accepts them. A stricter below-fork rule would reject that valid history
> and stall reindex, so any future change to algo-height acceptance must preserve the permissive below-fork
> tier.

`GetAlgo(nVersion)` reads the algo field (`BLOCK_VERSION_ALGO` = bits 9-11 / `7<<9`) as the PoW
algorithm. **That 3-bit field meant different things in different eras**, because the algo set grew
over time:

| value (bits 9-11) | ARG v2.4 (2013-~2017) | v14 (argentumproject/argentum, ~2018+) | this port |
|---|---|---|---|
| 0 | scrypt | scrypt | scrypt |
| 1 (`1<<9`) | sha256d | sha256d | sha256d |
| 2 | **scrypt** (default) | lyra2re2 | lyra2re2 |
| 3 | **scrypt** (default) | groestl | groestl |
| 4 | **scrypt** (default) | argon2d | argon2d |
| 5 | **scrypt** (default) | yescrypt | yescrypt |
| 6 | **scrypt** (default) | **scrypt** (default) | **scrypt** (default) |
| 7 | scrypt (default) | scrypt (default) | scrypt (default) |

> The two **upgrade** algos are RESERVED values in the same 3-bit field — **verushash = 6**,
> **equihash = 7** — and are **not currently decoded** (`GetAlgo` has no case for either, so both fall
> through to SCRYPT). They are absent from all history, so the table above fully describes the decode.

**argentum is a SCRYPT-ONLY coin at origin.** scrypt is the *only* original algorithm. EVERY other
algo — including sha256d — was added later and assigned a value in the `7<<9` field over successive
codebases.

**A decoded algo does not mean that algorithm was mined.** Because the field was reused, a *historical*
block that today decodes as algo X may be an older block carrying a reinterpreted legacy version-signal
bit rather than a block produced by algorithm X. Treat a historical algo decode as an encoding artifact,
not as proof of which algorithm produced the block — the early chain is pure scrypt (value 0), and some
non-zero algo bits predate the algorithms the modern `GetAlgo` now reads them as.

### Which nVersion BITS are actually free (full-chain census)

OR of all **7,231,274** mainnet `nVersion`s (full-chain census, genesis → tip
7,231,273) = **`0x27ff0f07`**. A bit set to 0 here is never set on any historical block. This is the
authoritative "available bits" record (cited by `doc/argentum-version-bits.md`); the earlier
census OR was `0x24e30f07` — the delta is the live `0x23DF` chain-ID population (see #10):

| bit(s) | role | on-chain? |
|---|---|---|
| 0,1,2 | legacy version / CSV signal / LEGBIT+`BLOCK_VERSION_DEFAULT` | **set** — never reuse |
| **3** | **SEGWIT deployment bit** (BIP9, signalling starts 2026-08-18) | 0 blocks before assignment ✓ |
| **4** | **TAPROOT deployment bit** (BIP9, signalling starts 2026-08-18, co-armed with SegWit) | 0 blocks before assignment ✓ |
| **5–7** | free (preferred bits for the next BIP9 deployments) | **0 blocks — free** ✓ |
| 8 | auxpow flag | set |
| 9,10,11 | historical algo field (`7<<9`) | set (all three) |
| **12,13** | RESERVED for algo-field expansion (the upgrade algos sit on values 6/7 of the 9–11 field) | **0 blocks in history** ✓ |
| **14,15** | free (but version-roll-exposed) | **0 blocks — free** ✓ |
| 16,17,21,23,26 | auxpow chain ID (`0x24A3`/`0x23DF`/`0x0062` populations — see #10) | set |
| 18,19,20,24,25 | chain-ID field | **set since 7,219,232** (the `0x23DF` population) |
| 22 | chain-ID field | set on 19,350 blocks (`0x0062` era 13,371 + `0x23DF` 5,979) |
| 27,28 | chain-ID field | 0 blocks, but not deployment-usable |
| 29 | BIP9 top bit (folds into on-wire chain ID) | set |
| **30,31** | BIP9 top region | 0 blocks (top bits, not for deployments) |

Takeaway: the free deployment bits are now **5–7** (preferred) and **14–15** (roll-exposed) — bits 3–4
were census-clean and are spent on SegWit/Taproot. Bits **12–13** remain empirically never-set but
are RESERVED for algo-field expansion, not for deployments — bit 12 is additionally BELOW the BIP320 roll range. In the 3-bit value field, values
**6–7** are RESERVED for the upgrade algos and are not decoded. Re-run this census before
relying on any "free" bit at a future upgrade.

**Why it still validates:** the algo is unrestricted below `nMultiAlgoFork`, so a faithful
replay accepts these legacy version-signal patterns exactly as v14 did.

**The two traps this creates (both handled):**

- **Don't restrict algos below `nMultiAlgoFork`.** `IsAlgoAllowedAtHeight` (validation.cpp) replicates
  v14's inline early-algo check exactly: ONLY the window `(nMultiAlgoFork, nBIP146Height)` is
  restricted (to sha256d+scrypt); outside it, any historical algo is valid. A stricter below-fork rule rejects early value-2
  blocks and breaks replay, and regtest cannot catch it (`nMultiAlgoFork=0` there) so it surfaces only
  on a full mainnet reindex.
- **Upgrade algo values are RESERVED, not decoded.** Verushash = 6 and equihash = 7 are assigned in
  `pureheader.h` but have no case in `GetAlgo` or `GetVersionForAlgo`, so this client neither decodes
  nor produces them. The decode is context-free at
  every height — no height gate anywhere in it. Their *height* restriction (not valid below
  `nVerusSwapHeight`) lives in `IsAlgoAllowedAtHeight` in `ContextualCheckBlockHeader`. From
  `nStrictAlgoFieldHeight`, parked for now, a block whose field holds an unassigned value is
  refused there too; below it the block stays valid and reads as scrypt. Wiring the
  values up is an upgrade-only change; see the activation checklist beside `nVerusSwapHeight` in
  `src/kernel/chainparams.cpp`.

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

**The low-work headers check proves the work it counts.** Bitcoin Core proves every header's hash before it
adds up their claimed work. Here that early step has no height, so it checks structure only, and
`HeadersProveWork` does the proving once the height is known: only when the claims are what would clear the
threshold, largest claim first, stopping when enough is proved. It counts only headers the node does not
already have. The second phase of a headers sync applies the same per-header rule as the first.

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

`NUM_ALGOS`(2) / `NUM_ALGOS2`(6) / `NUM_ALGOS3`(4, post-swap) are difficulty/chainwork **era
pointers**, not algo counts. Difficulty regimes by height: Legacy (250-block) → DarkGravityWave3
(≥1,635,000) → StabilX (≥1,930,000) → DigiShield (≥2,977,000).

---

## 4. The algo swap (PARKED) — retire 4, add 2, at `nVerusSwapHeight`

**Parked until further notice.** The swap is designed and its code is present, but it is not scheduled: it
needs mining consensus that does not exist yet, so `nVerusSwapHeight` holds a placeholder on mainnet and
nothing about the active algorithm set changes. It is independent of the DigitalSilver subsidy schedule
(`nDigitalSilverHeight` = 7,300,000, `doc/argentum-digitalsilver.md`), which reads only its own height
and therefore ships scheduled while this stays parked.

At `nVerusSwapHeight` (H): retire lyra2re2/groestl/argon2d/yescrypt, admit **verushash + equihash** → active
set `{sha256d, scrypt, verushash, equihash}` = 4 (`NUM_ALGOS3`). Per-net H: `0x7FFFFFFF` on every net
(placeholder, to be set to a real height > tip if and when the swap is scheduled; regtest tests
override it via `-verusswapheight`). Below H the rule is
byte-faithful to v14 (#1, #3). The retarget count and the chainwork exponent drop from 6 to 4
above H. `nChainWork` is local fork-choice only (never serialized) → non-consensus.
Equihash is the only upgrade algo that CHANGES the header byte-layout (241-byte extended header:
nHeight + nReserved[7] + 256-bit nNonce256 + committed nSolution); verushash is layout-neutral (base
80-byte). Both are native-only (the auxpow allow-list stays sha256d/scrypt). Detail:
`doc/argentum-version-bits.md`. The chain-data case for *why* the set drops 6→4 (idle-algo
stalls, block-scheduling simulations): <https://plutus47.github.io/ARG-algo-upgrade/>.

---

## 5. AuxPoW (merge-mining) quirks

- Allowed **only on sha256d or scrypt** (`CheckAuxPowProofOfWork`); the other algos are native-only.
  "native" is a MODE (no-auxpow), not an algo class.
- Branches on the `block.auxpow` DATA POINTER, not the version flag (the flag is a consistency guard).
- `fStrictChainId = false` on all nets and stays false forever — the inherited seed-form checks are
  structurally inert on argentum (the on-wire chain ID folds the BIP9 top bit: `0x24A3` ≠ the
  registered seed `0x004A3`, so the own-ID form would reject every honest block and the parent form
  catches nothing — see #10). Do NOT flip it true; any real strict chain-ID check must be fold-aware
  (compare `0x24A3`, not the bare seed) and height-gated.
- `nStartAuxPow` (mainnet 1,825,000): auxpow blocks rejected below it.
- Namecoin is the auxpow authority (DGB has no auxpow; disregard unitus refs).

---

## 6. Other replay-critical quirks (port byte-exact)

- **Subsidy RNG**: heights 1500..1,825,000 pay a random 1–5 COIN seeded from the prev-hash via
  `boost::mt19937` / `uniform_int` (NOT `std::`). Overrides: h==1 → 200,000 premine, h<500 → 0,
  h<1000 → 1, h<1500 → 2; above 1,825,000 → flat 3 COIN. Superseded from `nDigitalSilverHeight`
  (7,300,000) by the DigitalSilver schedule. `MAX_MONEY = 47,000,000 × COIN`, set unconditionally in
  `consensus/amount.h` — it is a value-range bound and is NOT gated on any fork height.
- **Coinbase maturity** 10 → 100 at `nCoinbaseMaturityV2Start` (2,387,838) — same height as BIP65 and
  the geo-mean chainwork start.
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

**Capacity.** The algo field is 3 bits (9-11, `7<<9` = 8 values 0-7). Historical values 0-5 are the 6
legacy algos; values **6-7 are RESERVED** for the two upgrade algos and are not decoded.
That exhausts the 3-bit field: a 9th algo would require widening into bit 12, which is census-clean and
below the BIP320 roll range. You never need to reuse a populated value.

**Clean split vs dirty split — never reuse a populated value.** Adding a new algo at a *free* value is a
"clean split": old clients folded that value into scrypt, but **zero historical blocks** carry it, so the
gate's "below activation → scrypt" branch is a phantom (no block takes it) and the value has effectively
one live meaning. That is exactly the equihash/verushash situation — reserved at field values
6/7, which zero historical blocks carry, so each value has exactly one live meaning. **Reusing a retired algo's value**
(2 lyra2re2 / 4 argon2d / 5 yescrypt) is a "dirty split": those values carry 600k-740k *real* blocks
each, so a gate there would be load-bearing and the value would mean two live algos (two PoW functions)
split by height — genuinely ambiguous. Don't. Retired-from-mining ≠ free; assigned values are permanent.

**Prefer a dedicated never-set bit over a height-gated decode.** Two ways to make a new value unambiguous:
(1) **dedicated never-set bit (preferred):** place the algo on a bit the
full-chain census proves is never set (the 3-bit field is full at values 6-7, so widen into bit 12). `GetAlgo(nVersion)`
then decodes it correctly at EVERY height with NO height gate — the value simply never appears in history.
(2) **height-gated decode (only if forced to reuse an ambiguous value):** gate the decode by activation
height so pre-activation blocks read as scrypt. Whichever decode
you pick, the *activation-height* restriction is still enforced separately by `IsAlgoAllowedAtHeight`.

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
7. AuxPoW: only if the new algo is merge-mineable — extend the `CheckAuxPowProofOfWork` allow-list
   (currently sha256d/scrypt only). Otherwise it's native-only, no change.
8. Tests — `src/test/multialgo_tests.cpp` (timeline + dedicated-bit decode), a `*_tests.cpp` for the hash,
   `src/test/auxpow_tests.cpp` if mergeable, and a `test/functional/feature_argentum_*.py` boundary test.
9. **Prove it**: full mainnet `-reindex -assumevalid=0` must replay 0-fail (the new tier/decode is inert
   below the placeholder height), and a census must confirm 0 historical blocks at the new value.

---

## 8. v2 transport: 4-byte packet length (deliberate BIP324 deviation)

> **Full wire spec for third-party client implementers: [`doc/argentum-v2-transport.md`](argentum-v2-transport.md).**

argentum's encrypted P2P transport (`-v2transport`) is **BIP324 with one framing change: the
encrypted packet length field is 4 bytes little-endian, not 3** (`BIP324Cipher::LENGTH_LEN{4}`,
`src/bip324.h`; `EXPANSION` = 4 + 1 + 16 = 21 bytes/packet, not 20).

**Why.** Stock BIP324's 3-byte field caps one packet's contents at 16,777,215 bytes — sized to
Bitcoin's 4 MB message cap. argentum's wire envelope is **64 MiB**
(`MAX_PROTOCOL_MESSAGE_LENGTH` == `MAX_SIZE`; see §9 — this is decoupled from the 10 MB block cap),
and real traffic exceeds the 3-byte ceiling: **a full batch of 20,000 auxpow `headers` is ~57 MiB**
(each header carries its complete `CAuxPow` — parent header + coinbase + merkle branches;
serving caps `THRESHOLD_HEADERS_SIZE` 62 MiB soft / `MAX_HEADERS_SIZE` 64 MiB hard). With 3
bytes, v2 headers-first IBD would break over the auxpow region. 4 bytes (ceiling 2^32−1) is the
minimal byte width that clears the envelope; the binding limit becomes `MAX_CONTENTS_LEN`
(= 13-byte type prefix + 64 MiB, net.cpp), enforced on receive **before** any allocation, so the
attacker-forced allocation bound stays ~the v1 64 MiB class.

**Interop consequence (for third-party implementers).** argentum v2 is non-interoperable with a
stock (Bitcoin) BIP324 peer for **two** independent reasons: (1) the v2 HKDF salt is
`"argentum_v2_shared_secret" + <network magic>` (`bip324.cpp`), so v2 keys are network-scoped
(BIP324-standard behaviour; Bitcoin uses `"bitcoin_v2..."`) and a foreign peer fails at *key
derivation* before any packet is framed — the ElligatorSwift key *exchange* is stock; and (2) this
4-byte packet-length change. An argentum v2 client must use BOTH the argentum salt (coin string +
magic `fb c1 b8 dc`) AND the 4-byte length. (The salt string was renamed `digibyte`→`argentum` so no
foreign brand token is embedded in the wire protocol.)
Full spec + implementer guidance: [`doc/argentum-v2-transport.md`](argentum-v2-transport.md). v1
(plaintext) transport is unchanged and remains the default (`DEFAULT_V2_TRANSPORT = false`).

## 9. The P2P message envelope (64 MiB) is DECOUPLED from the block size (10 MB)

Three limits that BTC/DGB keep numerically equal are, in argentum, deliberately **different sizes**,
because the largest thing on argentum's wire is not a block — it's an auxpow `headers` batch.

| Limit | Value | What it bounds |
|---|---|---|
| `MAX_BLOCK_WEIGHT` / `MAX_BLOCK_SERIALIZED_SIZE` (`consensus/consensus.h`) | **40,000,000** | Consensus block size: **10 MB base** (== v14 `MAX_BLOCK_BASE_SIZE` × `WITNESS_SCALE_FACTOR`) |
| `MAX_PROTOCOL_MESSAGE_LENGTH` (`net.h`) == `MAX_SIZE` (`serialize.h`) | **64 MiB** | Largest single P2P message |
| `MAX_HEADERS_SIZE` / `THRESHOLD_HEADERS_SIZE` (`net_processing.h`) | **64 / 62 MiB** | Hard / soft byte cap on a `headers` message (new peers) |
| `LEGACY_MAX_HEADERS_SIZE` / `LEGACY_THRESHOLD_HEADERS_SIZE` (`net_processing.h`) | **32 / 30 MiB** | Hard / soft byte cap on a `headers` batch **served to a v14 peer** (v14's own wire cap) |
| `MAX_HEADERS_RESULTS` / `MAX_HEADERS_RESULTS_LEGACY` (`net_processing.h`) | **20,000 / 8,000** | Headers per batch, **version-gated** (new / legacy) |

**Block = 10 MB base.** `MAX_BLOCK_WEIGHT = 40,000,000` restores v14's flat 10 MB block cap as
the segwit-weight generalisation (base ≤ 10 MB, witness discounted 4:1, exactly as BTC's 1 MB→4 MB).
`MAX_BLOCK_SERIALIZED_SIZE` is kept == weight (BTC/DGB structure), so the separate serialized-size
consensus rule stays dead code. Sigops stay `MAX_BLOCK_SIGOPS_COST = 4,000,000` (v14's 1M =10MB/10,
× `WITNESS_SCALE_FACTOR`). Replay-safe: the largest block in all history is 2.5 MB ≪ 10 MB.

**Envelope = 64 MiB, bigger than a block.** Each merge-mined header carries a full `CAuxPow`, so an
auxpow `headers` batch dwarfs a block: a **20,000-header** batch is **~57 MiB** — larger than the
40 MB max block. The message envelope is sized to that batch (64 MiB), not to the block; a 40 MB
block therefore always fits one message with room to spare. This is why v2 needed the 4-byte packet
length (§8): its ceiling must clear 64 MiB, not just the block.

**20,000 headers is version-gated for v14 compatibility.** Header-batch caps are per peer: new peers
(`nVersion >= SIZE_HEADERS_LIMIT_VERSION`) use **20,000**, live v14 mainnet peers keep **8,000**.
`HeadersCountCap()` selects the cap and `IsHeadersListMax()` / the `GETHEADERS` handler compare against
the *peer's own* cap — so an 8,000 batch from a v14 peer is not misread as "peer done," and sync does
not stall. The receive-side reject accepts up to 20,000 from any peer. The per-peer split exists only
to stay compatible with live v14 nodes. Nothing retires it automatically: `HeadersCountCap()` keys
on the peer's `nVersion`, with no height or fork gate. The plan is to remove the legacy cap in code
at the algo fork (legacy sunset), leaving a flat 20,000.

**Serving a v14 peer is ALSO byte-bounded, at v14's own cap.** v14's wire cap is 32 MiB and it
disconnects on anything larger, so an 8,000-batch of auxpow headers averaging over 4 KiB would
wedge a v14 peer in a disconnect-retry loop. Batches served to a legacy peer therefore soft-stop
at 30 MiB with a 32 MiB hard guard (`LEGACY_THRESHOLD/MAX_HEADERS_SIZE`). The short batch costs
only a pause: v14 resumes from its locator on the next tip announcement (its continuation needs a
full 8,000-count batch, so a truncated one reads as "done" until then) — a crawl in a
would-overflow region, instead of a permanent wedge. Receive-side legacy handling stays
count-only: a real v14 sender has no size-stop, so a short batch from one still means "done."

**Flow-control buffers** (`DEFAULT_MAXRECEIVEBUFFER` / `DEFAULT_MAXSENDBUFFER`, `net.h`) are **kept at
the 5 MB / 1 MB baseline**. They are per-peer backpressure thresholds on the completed-message queue
(`fPauseRecv`/`fPauseSend`), **not** per-message caps: a full 64 MiB message (including a ~57 MiB
20,000-header batch) is reassembled and delivered in full regardless, because the pause check runs only
after a whole message is reassembled. Raising them would buy only marginal inter-message pipelining at a
large per-peer × `-maxconnections` memory cost, so they are left at baseline. Runtime-tunable
(`-maxreceivebuffer`/`-maxsendbuffer`).

## <a name="strict-chain-id"></a>10. Chain-ID populations & the fold

The chain-ID field (`nVersion` bits 16–28, `GetChainId() = nVersion >> 16`) has carried five
distinct values across history. **Every transition is an overlap, not a succession** — two
populations mine side by side for thousands of blocks while stacks upgrade, so no single height
cleanly separates one era from the next:

| on-wire field | who | first–last | blocks | density in span |
|---|---|---|---|---|
| `0x0000` | legacy v1 era — no chain ID stamped | 0–1,795,411 | 1,793,085 | 99.9% |
| `0x0062` | **pre-auxpow, pre-`nMultiAlgoFork`** stamp — 98.9% scrypt-stamped, zero auxpow; carries all 59 work-less pinned blocks | 1,792,033–1,816,878 | 13,371 | 53.8% |
| `0x04A3` | the **bare registered seed** `0x004A3` — auxpow era, before *and through* the fold | 1,802,676–2,976,981 | 1,137,110 | 96.8% |
| `0x24A3` | the registered seed `0x004A3` **with the BIP9 top bit folded in** (`0x004A3 \| (0x20000000 >> 16)`) — v14 and v26 alike | 2,876,579 → tip | 4,281,729 | 98.3% |
| `0x23DF` | correct algo/auxpow/legbit bits, wrong ID constant; all six algos incl. merge-mined sha256d | 7,219,232 → tip | 5,979 | 49.7% |

Counts are exact over heights 0–7,231,273 and **sum to every height on the chain** — there is no
sixth population. `→ tip` rows keep growing. Derived from the per-height `nVersion` census; re-derive rather than quoting these from memory.

**These spans do not line up with the coded fork heights, and that is the point.** `0x0062` is *not*
a multi-algo-era stamp: it ends at 1,816,878, which is 8,122 blocks below `nStartAuxPow` (1,825,000)
and 113,122 below `nMultiAlgoFork` (1,930,000), and 98.9% of its blocks stamp algo 0 (scrypt) with
the auxpow bit clear. What it actually spans is the BIP34/BIP66 activation (1,796,159) and the start
of the defective PoW window (`nPowWindowStart` 1,796,711) — and **all 59 work-less pinned blocks**
(`mapPowPinnedBlocks`, [1,801,975…1,802,065]) carry it. Two further alignments are exact rather than
approximate: the first block with a non-zero algo field is **1,796,711 == `nPowWindowStart`** (a
lyra2re2 stamp 133,289 blocks *below* `nMultiAlgoFork` — see the `IsAlgoAllowedAtHeight` comment in
`validation.cpp`, which is why algo restrictions must not key on `<= nMultiAlgoFork`), and the last
bare-seed block **2,976,981** sits 19 blocks below `nBIP146Height` (2,977,000), i.e. the fold
finished with the client upgrade that activated BIP146.

**The fold is the trap — and it is not a clean switch.** The first folded block is 2,876,579, but
folding was *not* universal from there: across the next 100,403 heights both forms mine side by
side and the **bare seed is still the majority** — 66,987 bare (66.7%) against 33,416 folded
(33.3%). The last bare-seed block is **2,976,981**; only above that height does every honest block
read `0x24A3`. Of the 1,137,110 bare-seed blocks, 1,070,123 sit below the fold start and 66,987
above it.

Namecoin (the auxpow authority) never folds — its miner hard-sets `SetBaseVersion(4, nChainId)` —
which is why Namecoin's seed-comparison `fStrictChainId` checks work there and are **structurally
inert here**: the own-ID seed form compares against the *bare* seed, so it would reject every
`0x24A3` block — all 4.28M of them, i.e. every honest block above 2,976,981 and a third of the
handover window — while the parent form catches no modern own-chain parent.
`fStrictChainId` therefore stays `false` forever on argentum. Any
future strict chain-ID check must be fold-aware (compare `0x24A3`, not the bare seed) and height-gated
**above 2,976,981 — the last bare-seed block — NOT above the fold *start* 2,876,579**, which would
reject 66,987 real historical blocks. Nothing enforces chain ID today: no such height gate exists in
the tree, and `fStrictChainId` is `false` on every net.

## Where these live in code

- Algo decode: `src/primitives/pureheader.{h,cpp}` (`GetAlgo`), `src/chain.cpp`
  (`CBlockIndex::GetAlgo`, `GetAlgoForBlockIndex`).
- Algo validity / PoW gate / diffbits: `src/validation.cpp` (`IsAlgoAllowedAtHeight`,
  `ContextualCheckBlockHeader`, `CheckAuxPowProofOfWork`).
- Difficulty / chainwork: `src/pow.cpp` (`DigiShield`, era dispatch), `src/chain.cpp`
  (`GetBlockProof`, `GetGeometricMeanPrevWork*`).
- nVersion bit map + deployment bits: `doc/argentum-version-bits.md`.
- Tests: `src/test/multialgo_tests.cpp` (algo timeline, NUM_ALGOS3), `src/test/verushash_tests.cpp`,
  `src/test/equihash_tests.cpp`, `src/test/auxpow_tests.cpp`,
  `test/functional/feature_argentum_verus_swap.py` + the `feature_argentum_equihash_*.py` suite.
