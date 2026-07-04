# argentum `nVersion` bit layout — consensus, mining & deployment guide

argentum packs **consensus-critical data into the 32-bit block `nVersion`** (multi-algo
selector, auxpow/merge-mining flag, chain ID) *and* uses the same field for BIP9 versionbits
signaling. Anyone touching block construction — **mining pools, Stratum servers, miners,
and future soft-fork authors** — must understand this layout. Getting it wrong produces
rejected or semantically-broken blocks.

All facts below were verified against a fully-synced original-argentum node (full-chain parse
of all 7.2M blocks + BIP9 RPC state).

## Bit map

| bit(s) | meaning | notes |
|--------|---------|-------|
| 0 | legacy version-number bit / historical CSV signaling | set on early v1/v3 blocks + the CSV window; **avoid reuse** |
| 1 | legacy version-number bit | set on early v2/v3 blocks; **avoid reuse** |
| 2 | **LEGBIT** + `BLOCK_VERSION_DEFAULT` | set on ~all blocks — historically by legbit, and on **every block we mine** via `BLOCK_VERSION_DEFAULT = 4` (`0b100`) in `ComputeBlockVersion`; **NEVER reuse** |
| 3–7 | **free** | **verified never set across all 7,209,039 mainnet blocks** (full-chain census) — safe for future BIP9 deployments (preferred) |
| 8 | **auxpow flag** (`VERSION_AUXPOW = 1<<8`) | gates auxpow payload (de)serialization; set **only on merge-mined scrypt/sha256d** blocks |
| 9–12 | **algo selector** (`BLOCK_VERSION_ALGO = 15<<9`) | bits 9–11 hold the 6 historical algos (values 0–5); verushash = the dedicated **bit 12** (value 8), a never-set bit → unambiguous decode, no height gate — see below |
| 13 | **reserved (algo expansion)** | bit 12 is now the verushash algo bit; bit 13 stays reserved to widen the field further; **verified never set on-chain** — do **not** use for deployments |
| 14–15 | **free** | **verified never set on-chain**, but version-roll-exposed (inside `0x1fffe000`) |
| 16–28 | **auxpow chain ID** | registered seed `0x004A3`; on-wire `0x24A3` once the BIP9 top bit is folded in |
| 29–31 | **BIP9 versionbits top bits** | fixed `001` |

**CSV is resolved (not an open versionbits item):** CSV (BIP68/112/113) signaled on bit 0 and
activated at height **3,064,320** (buried `consensus.CSVHeight`), determined from the bit-0
signaling that stopped exactly there. It is set; the remaining sync-derived params (`defaultAssumeValid`, checkpoints, `chainTxData`)
have since been filled in from a fully-synced node.

## Algorithm field & numbering

The algo is a **value** field at bits 9–12 (`BLOCK_VERSION_ALGO = 15<<9`). `GetAlgo()` masks it, so
unrelated bits never misdirect the algo. The **6 historical algos are values 0–5** in bits 9–11 (0
scrypt, 1 sha256d, 2 lyra2re2, 3 groestl, 4 argon2d, 5 yescrypt). **Verushash is a DEDICATED bit:
value 8 = bit 12** (`8<<9`).

**Why a dedicated bit (not value 6/7 in the old field).** Bits 9–11 were historically *reused* for
legacy version-signal bits (see `doc/argentum-oddities.md` #algo-field-reuse), so legacy blocks carry
arbitrary patterns there. But the full-chain census found **zero blocks with bit 12 or 13 set** across
all 7,209,039 blocks. Putting verushash on the never-set **bit 12** makes its decode **unambiguous at
every height** — no legacy block can read as verushash — so there is **no height-gated decode**.
Verushash's height RESTRICTION (mineable only ≥ `nVerusSwapHeight`) lives solely in the acceptance rule
`IsAlgoAllowedAtHeight`, not the decode. (This replaced an earlier value-6 + height-gate scheme, whose
gate had to be applied on every decode path and was a recurring bug source — the headers presync path, the auxpow
algoOverride, the getblock RPC.)

**"Assigned" ≠ "mineable", and assigned values can NEVER be reclaimed.** The algo-swap retires
lyra2re2/argon2d/yescrypt (values 2, 4, 5) from *mining* at `nVerusSwapHeight`, but those values stay
permanently assigned — historical blocks carry them and `GetAlgo` must keep decoding them for replay.
The now-unassigned old values 6–7 (bits 9–11) decode as SCRYPT (default). A 9th+ algo widens the field
into bit 13 (9–12 → 9–13), replay-safe for the same never-set reason.

**Two numbering schemes — do not confuse them.** The internal `ALGO_*` enum and the nVersion
field value disagree on scrypt vs sha256d:

| algo | `ALGO_*` enum (internal id) | nVersion field value (bits 9–11) |
|------|-----------------------------|----------------------------------|
| sha256d | 0 | 1 |
| scrypt | 1 | 0 (no bits) |
| lyra2re2 | 2 | 2 |
| groestl | 3 | 3 |
| argon2d | 4 | 4 |
| yescrypt | 5 | 5 |

`GetAlgo(nVersion)` reads the field value and returns the enum id (bridging the swap). Software
that parses/selects an algo **from the block version** must use the **nVersion field** numbering
(scrypt = 0); the RPC `pow_algo` / `pow_algo_id` fields report the **enum** id.

## Merge-mining (auxpow) — which algos, and what "native" means

"**Native**" here means **no auxpow** — bit 8 is clear and the block carries its own
proof-of-work for its algo. "**Merge-mined**" means bit 8 is set and the block carries an
auxpow payload proving work done on a parent chain. These are *mining modes*, not algos.

- **Only scrypt and sha256d may be merge-mined.** Each can be mined **either native or
  merge-mined** (miner's choice) — scrypt is argentum's original algo and gained auxpow
  later; sha256d is merge-mined against Bitcoin. The aux block's algo selects which PoW hash
  of the *parent* is verified.
- **lyra2re2, groestl, argon2d, yescrypt are native-only** — bit 8 must be clear; they can
  never be merge-mined.
- Enforced in `CheckAuxPowProofOfWork` (`validation.cpp`): any algo other than sha256d/scrypt
  carrying auxpow is rejected with `AUX POW is not allowed on this algo`.

Verified on-chain (fully-synced node): **native** scrypt at heights 1,000,000
(`verHex 00000001`) and 1,850,000 (`04a30003`, i.e. native even after the auxpow start height
1,825,000); **merge-mined** scrypt at 2,000,000 (`04a30103`); **merge-mined** sha256d at
1,960,000 (`04a30303`); and lyra2re2 / argon2d / groestl blocks (3,064,320 / 5,000,000 /
7,000,000) with bit 8 always clear.

## For mining pools / Stratum servers / miners — IMPORTANT

1. **Use the `version` from `getblocktemplate` verbatim.** It already carries the algo,
   auxpow flag, chain ID, and top bits. Software that recomputes or overwrites the version
   (assuming plain Bitcoin versionbits) will drop the chain ID / algo → the node rejects or
   mis-files the block.
2. **Do NOT version-roll (BIP310/BIP320) bits 8–31.** The common version-rolling mask
   `0x1fffe000` (bits 13–28) **overlaps the chain-ID field (16–28)** — rolling it corrupts
   the chain ID. A wider mask touching bits 8–13 would corrupt the auxpow flag / algo /
   algo-expansion bits.
   - For a **native** block (bit 8 clear — any algo: scrypt/sha256d mined solo, or one of the
     native-only algos lyra2re2/groestl/argon2d/yescrypt): disable version rolling on the
     argentum `nVersion`, or restrict the mask to the genuinely-free bits only (3–7). It is not
     worth the few bits.
   - For a **merge-mined** block (bit 8 set — only scrypt or sha256d): AsicBoost / version
     rolling happens on the **parent** block (Bitcoin for sha256d, Litecoin for scrypt), never
     on the argentum `nVersion`. The argentum `nVersion` only carries the algo + auxpow flag +
     chain ID and is left untouched. That is fine and unaffected.

## For future soft-fork (BIP9) authors

- **Free deployment bits: 3–7 (preferred) and 14–15** — all verified never-set across the full
  7.2M-block chain. **Bit 3 is already earmarked** for the placeholder Taproot deployment (see
  below), so a *new* deployment should take **4–7** (then 14–15). Do **not** use bits 0, 1, or 2
  (legacy version-number bits / legbit — set on historical and/or live blocks, would spuriously
  lock in during replay or live mining), and **not** bits 12–13 (reserved for algo-field expansion).
- **Prefer bits 3–7.** They sit *below* the BIP320 version-rolling mask `0x1fffe000` (bits
  13–28), so a miner rolling versions cannot randomize their signaling. Bits 14–15 are free
  but roll-exposed.
- The placeholder Taproot deployment uses **bit 3** (`DEPLOYMENT_TAPROOT`), with a future
  start time (2027-01-01 UTC) and `NO_TIMEOUT` so it cannot activate during IBD replay.
- Start any real future deployment strictly **after** the upgrade/fork height.

## Chain ID and `fStrictChainId`

`fStrictChainId = false` on all nets and **must stay false**. The on-wire `GetChainId()`
(`nVersion >> 16`) evolved across history — `0` (legacy v1) → `0x0062` (early multi-algo)
→ `0x04A3` (= the registered seed) → `0x24A3` (= seed + the BIP9 top bit, on every modern
block). Because versionbits signaling folds the top bit into the chain-ID field, modern
blocks report `0x24A3`, not the seed `0x004A3`, so a strict equality check would reject the
entire live chain. The auxpow chain ID is still enforced where it matters — via the merkle
position (`getExpectedIndex`), independent of `fStrictChainId`.

## Soft-fork script-flag handling

- **Segwit and Taproot are not yet activated on argentum** (planned for the network upgrade). The
  historical chain validated every block *without* witness/taproot script rules, so
  `GetBlockScriptFlags` gates `SCRIPT_VERIFY_WITNESS` on `DEPLOYMENT_SEGWIT` (buried,
  `SegwitHeight`) and `SCRIPT_VERIFY_TAPROOT` on `DEPLOYMENT_TAPROOT` (versionbits) — upstream
  Bitcoin behaviour. They are **off through the historical/replay phase** and switch on
  automatically when the network upgrade sets the segwit height / taproot activation. The base flag
  set is `P2SH` only (matching v14 `validation.cpp:1813`). DGB shipped `P2SH|WITNESS|TAPROOT`
  always-on because DigiByte had activated both; that hardcode was removed for argentum.
  (Segwit is buried in v26 per BIP90 — *not* a versionbits deployment — so its argentum
  activation is a future `SegwitHeight`, set above the tip at upgrade time and at/before taproot.)
  Validate end-to-end in the full block-connect IBD.
- The bare scalar `difficulty` field (`getblockchaininfo` / `getmininginfo`) defaults to
  **scrypt** (`ALGO_SCRYPT`), argentum's primary algo — fixed (was a DGB-inherited literal `2`,
  which is lyra2re2 in argentum's algo enum). The per-algo `difficulties{}` object is unchanged.
