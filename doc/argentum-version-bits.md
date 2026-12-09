# argentum `nVersion` bit layout — consensus, mining & deployment guide

argentum packs **consensus-critical data into the 32-bit block `nVersion`** (multi-algo
selector, auxpow/merge-mining flag, chain ID) *and* uses the same field for BIP9 versionbits
signaling. Anyone touching block construction — **mining pools, Stratum servers, miners,
and future soft-fork authors** — must understand this layout. Getting it wrong produces
rejected or semantically-broken blocks.

All facts below were verified against a fully-synced node. Bit-occupancy figures come from the
**full-chain census** (every block, genesis → tip 7,231,273; per-bit counts with
first/last-seen heights), which re-confirmed and superseded the earlier census. Re-run a
census before assigning any new bit.

## Bit map

| bit(s) | meaning | notes |
|--------|---------|-------|
| 0 | legacy version-number bit / historical CSV signaling | set on early v1/v3 blocks + the CSV window; **avoid reuse** |
| 1 | legacy version-number bit | set on early v2/v3 blocks; **avoid reuse** |
| 2 | **LEGBIT** + `BLOCK_VERSION_DEFAULT` | set on ~all blocks — historically by legbit, and on **every block we mine** via `BLOCK_VERSION_DEFAULT = 4` (`0b100`) in `ComputeBlockVersion`; **NEVER reuse** |
| 3 | **SEGWIT deployment** (`DEPLOYMENT_SEGWIT`) | BIP9 signaling bit — signalling starts 2026-08-18, `NO_TIMEOUT`, 95% per-deployment threshold; was verified never set across all 7,231,274 blocks (census) before assignment |
| 4 | **TAPROOT deployment** (`DEPLOYMENT_TAPROOT`) | BIP9 signaling bit — signalling starts 2026-08-18 (co-armed with SegWit), `NO_TIMEOUT`, 95% per-deployment threshold; census-clean like bit 3 |
| 5–7 | **free** | **verified never set across all 7,231,274 mainnet blocks** (full-chain census) — the preferred bits for future BIP9 deployments |
| 8 | **auxpow flag** (`VERSION_AUXPOW = 1<<8`) | gates auxpow payload (de)serialization; set **only on merge-mined scrypt/sha256d** blocks |
| 9–11 | **algo selector** (`BLOCK_VERSION_ALGO = 7<<9`) | holds the 6 algos as values 0–5; values **6–7 are RESERVED** for the upgrade algos and are **not decoded** — see below |
| 12 | **free** | **verified never set on-chain** (census) and BELOW the BIP320 roll range (`0x1fffe000` = bits 13–28) |
| 13 | **free** | **verified never set on-chain** (census), but version-roll-exposed (inside `0x1fffe000`), so a deployment on it would be signalled by miners that never opted in |
| 14–15 | **free** | **verified never set on-chain** (census), but version-roll-exposed (inside `0x1fffe000`), so a deployment on either would be signalled by miners that never opted in |
| 16–28 | **auxpow chain ID** | registered seed `0x004A3`; on-wire `0x24A3` once the BIP9 top bit is folded in. ⚠️ a further population stamps `0x23DF` from ~7,219,232 — three historical chain-ID populations (`0x0062` era, `0x24A3`, `0x23DF`) make this field permanently unusable for anything else; from `nStrictChainIdHeight` every block but a version-1 one must carry `0x24A3` |
| 29–31 | **BIP9 versionbits top bits** | fixed `001` |

**CSV is resolved (not an open versionbits item):** CSV (BIP68/112/113) signaled on bit 0 and
activated at height **3,064,320** (buried `consensus.CSVHeight`), determined from the bit-0
signaling that stopped exactly there. It is set; the remaining sync-derived params (`defaultAssumeValid`, checkpoints, `chainTxData`)
have since been filled in from a fully-synced node.

**Census detail.** The OR of all 7,231,274 mainnet `nVersion`s (genesis → tip 7,231,273) is
`0x27ff0f07`: bits 3–7, 12–15, 27–28 and 30–31 were never set on any block up to that tip (bits 3
and 4 were assigned to SegWit and Taproot after it). An earlier census gave `0x24e30f07`; the
difference is the `0x23DF` chain-ID population, which sets bits 18–20 and 24–25 from 7,219,232.
Bit 22 is set on 19,350 blocks (13,371 of the `0x0062` population and 5,979 of `0x23DF`).

## Algorithm field & numbering

The algo is a **value** field at bits 9–11 (`BLOCK_VERSION_ALGO = 7<<9`), the same width as the v14
reference tree. `GetAlgo()` masks it, so unrelated bits never misdirect the algo. The **6 algos are
values 0–5** (0 scrypt, 1 sha256d, 2 lyra2re2, 3 groestl, 4 argon2d, 5 yescrypt). Values 6 and 7 are
reserved and are not decoded, and `GetAlgo()` behaves exactly as the v14 reference tree does. The
field is entirely BELOW the BIP320 version-roll range (`0x1fffe000` = bits 13–28), so
version-rolling cannot disturb the algo selector.

**Values 6–7 are RESERVED for the two upgrade algos (verushash = 6, equihash = 7).** They are
assigned in `pureheader.h` but deliberately **not wired into `GetAlgo` or `GetVersionForAlgo`**, so
today they neither decode nor can be produced by this client. Wiring them up is an upgrade-only
change; see the activation checklist beside `nVerusSwapHeight` in `src/kernel/chainparams.cpp`.
Their height RESTRICTION (mineable only ≥ `nVerusSwapHeight`) lives in the acceptance rule
`IsAlgoAllowedAtHeight`, never in the decode — the decode stays context-free at every height.

**From `nStrictAlgoFieldHeight` a value with no algorithm is refused.** On mainnet that height is block
7,650,000, the first subsidy step-down; on testnet it applies from the start; it is parked on signet and
regtest. At and above it a block whose field holds an unassigned value is invalid (`bad-algo-value`). Below
it such a block stays valid and reads as scrypt, as on the v14 reference tree. Bits outside the field are
no part of this rule.

**"Assigned" ≠ "mineable", and assigned values can NEVER be reclaimed.** The algo-swap retires
lyra2re2/groestl/argon2d/yescrypt (values 2, 3, 4, 5) from *mining* at `nVerusSwapHeight`, but those values
stay permanently assigned — historical blocks carry them and `GetAlgo` must keep decoding them for replay.
Values 6–7 are reserved for verushash and equihash respectively but are **not yet decoded**.
A 9th algo would need a wider field.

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
| verushash | 6 | 6 — *reserved, not decoded* |
| equihash | 7 | 7 — *reserved, not decoded* |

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

**From block 7,650,000 every block must carry the chain ID `0x24A3` in version bits 16–31**,
or the network refuses it. Blocks built from `getblocktemplate`, or for merge mining from
`createauxblock`, already do. A merge-mining setup that builds its own merkle tree must also
use the `chainid` that `createauxblock` returns, 9379 (`0x24A3`), to place our block in it.
To check, look at the version of one of your recent blocks: it must start with `24a3` (for
example `24a30304`). A version that starts with `23df` is refused from that block.

1. **Use the `version` from `getblocktemplate` verbatim.** It already carries the algo,
   auxpow flag, chain ID, and top bits. Software that recomputes or overwrites the version
   (assuming plain Bitcoin versionbits) will drop the chain ID / algo → the node rejects or
   mis-files the block.
2. **Do NOT version-roll (BIP310/BIP320) bits 8–31.** The common version-rolling mask
   `0x1fffe000` (bits 13–28) **overlaps the chain-ID field (16–28)** — rolling it corrupts
   the chain ID, and from `nStrictChainIdHeight` such a block is invalid. A wider mask
   touching bits 8–11 would corrupt the auxpow flag / algo field.
   - For a **native** block (bit 8 clear — any algo: scrypt/sha256d mined solo, or one of the
     native-only algos lyra2re2/groestl/argon2d/yescrypt): disable version rolling on the
     argentum `nVersion`. Do not roll the low bits either: bits 3–4 are LIVE BIP9 deployment
     bits (SegWit/Taproot), so rolling them is false signaling, and bits 5–7 are the preferred
     bits for future deployments, so rolling them would signal those deployments by chance. It
     is not worth the few bits.
   - For a **merge-mined** block (bit 8 set — only scrypt or sha256d): AsicBoost / version
     rolling happens on the **parent** block (Bitcoin for sha256d, Litecoin for scrypt), never
     on the argentum `nVersion`. The argentum `nVersion` only carries the algo + auxpow flag +
     chain ID and is left untouched. From `nStrictChainIdHeight`, the parent's version may not
     carry our chain ID `0x24A3` in bits 16–31 (leave bit 16 out of the rolling mask).

## For future soft-fork (BIP9) authors

- **Free deployment bits: 5–7 (preferred) and 14–15** — all verified never-set across the full
  chain (census at tip 7,231,273). **Bit 3 = SegWit, bit 4 = Taproot** (both
  census-clean at assignment). Do **not** use bits 0, 1, or 2
  (legacy version-number bits / legbit — set on historical and/or live blocks, would spuriously
  lock in during replay or live mining), **not** bits 9–11 (the algo-selector field — historical
  algos on 9–11), and **not** bits 16–28 (chain ID —
  live/historical populations occupy 11 of its 13 bits; only bits 27–28 are unset, and they are
  still off-limits: they sit inside the chain-ID field, so setting them changes the on-wire chain ID, and from
  `nStrictChainIdHeight` that makes the block invalid).
- **Prefer bits 5–7.** They sit *below* the BIP320 version-rolling mask `0x1fffe000` (bits
  13–28), so a miner rolling versions cannot randomize their signaling. Bits 14–15 are free
  but roll-exposed.
- **SegWit** (`DEPLOYMENT_SEGWIT`, bit 3) is ARMED: nStartTime 1787011200 (2026-08-18 00:00:00 UTC), `NO_TIMEOUT`, and a
  **per-deployment 95% threshold** (`BIP9Deployment::threshold` — main 25,536 of 26,880) while
  the chain-wide default `nRuleChangeActivationThreshold` stays 75% for other deployments. It
  activates if and only if 95% of a full window signals — never forced, never expires.
- **Taproot** (`DEPLOYMENT_TAPROOT`, bit 4) is ARMED and **co-armed with SegWit**: the same
  nStartTime (1787011200 = 2026-08-18 00:00:00 UTC), `NO_TIMEOUT`, and the same 95% threshold. The default block template
  signals every started bit, so bits 3 and 4 are signaled together and activate at the same
  height. Taproot cannot take effect before SegWit: it is witness v1, and the script interpreter
  only reaches taproot rules inside witness-program evaluation, which requires SegWit's
  `SCRIPT_VERIFY_WITNESS` — a witness-v1 output is anyone-can-spend until SegWit activates.
- New deployments: pick a census-clean bit, set a real `nStartTime`, prefer `NO_TIMEOUT`
  (miner-adoption-driven, never forced), and set a per-deployment `threshold` explicitly so
  the 75% default is a choice, not an accident. Re-run the census first.

## Chain ID and `fStrictChainId`

`fStrictChainId = false` on all nets and **must stay false**. The on-wire `GetChainId()`
(`nVersion >> 16`) took five values across history — `0x0000` (legacy v1), `0x0062` (early
multi-algo), `0x04A3` (= the registered seed), `0x24A3` (= seed + the BIP9 top bit), and the
anomalous `0x23DF`. These are **overlapping populations, not a clean succession**: each new
form appears while the previous one is still being mined, and the `0x04A3` → `0x24A3` handover
alone runs 100,403 heights with the bare seed in the majority for most of it. Because
versionbits signaling folds the top bit into the chain-ID field, modern blocks report `0x24A3`,
not the seed `0x004A3`, so a strict equality check would reject the entire live chain. The rule
that enforces the chain ID is `nStrictChainIdHeight` (`CheckStrictChainId`): from it every block
but a version-1 one must carry the folded `0x24A3`, and a merge-mining proof whose header carries
`0x24A3` is refused. On mainnet it applies from block 7,650,000, the first subsidy step-down.

Exact spans and counts, from the per-height `nVersion` census over heights 0–7,231,273. The counts
sum to every height on the chain; the `→ tip` rows keep growing.

| on-wire field | who | first–last | blocks | density in span |
|---|---|---|---|---|
| `0x0000` | legacy v1 era — no chain ID stamped | 0–1,795,411 | 1,793,085 | 99.9% |
| `0x0062` | pre-auxpow, pre-`nMultiAlgoFork` stamp — 98.9% scrypt-stamped, zero auxpow; carries all 59 work-less pinned blocks | 1,792,033–1,816,878 | 13,371 | 53.8% |
| `0x04A3` | the bare registered seed `0x004A3` — auxpow era, before and through the fold | 1,802,676–2,976,981 | 1,137,110 | 96.8% |
| `0x24A3` | the registered seed `0x004A3` with the BIP9 top bit folded in (`0x004A3 \| (0x20000000 >> 16)`) | 2,876,579 → tip | 4,281,729 | 98.3% |
| `0x23DF` | correct algo/auxpow/legbit bits, wrong ID constant; all six algos incl. merge-mined sha256d | 7,219,232 → tip | 5,979 | 49.7% |

The spans do not line up with the coded fork heights. `0x0062` ends 8,122 blocks below
`nStartAuxPow` (1,825,000) and 113,122 below `nMultiAlgoFork` (1,930,000). The first block with a
non-zero algo field is 1,796,711, which is `nPowWindowStart`. The last bare-seed block, 2,976,981,
is 19 blocks below `nBIP146Height` (2,977,000).

The fold is not a clean switch. Across the 100,403 heights 2,876,579–2,976,981 both forms are
mined, and the bare seed is still the majority: 66,987 bare (66.7%) against 33,416 folded (33.3%).
Of the 1,137,110 bare-seed blocks, 1,070,123 sit below the fold start. So a strict chain-ID check
must start above 2,976,981, the last bare-seed block, not above the fold start 2,876,579, which
would refuse 66,987 real blocks.

## Soft-fork script-flag handling

- **Segwit and Taproot are not yet activated on argentum.** The historical chain validated
  every block *without* witness/taproot script rules, so `GetBlockScriptFlags` gates
  `SCRIPT_VERIFY_WITNESS` on `DEPLOYMENT_SEGWIT` and `SCRIPT_VERIFY_TAPROOT` on
  `DEPLOYMENT_TAPROOT` — **both BIP9 versionbits deployments** (SegWit's
  earlier buried/height form was scratched — a height deadline can't be made safe when
  pool/miner upgrades can't be forced; activation is by demonstrated 95% miner signaling
  only). They are **off through the historical/replay phase** and switch on automatically at
  the first signaling-window (`nMinerConfirmationWindow` = 26,880-block period) boundary after
  LOCKED_IN — argentum retargets difficulty every block (DigiShield), so there is no "retarget
  boundary"; the BIP9 state machine advances only at these period boundaries. The base flag set is `P2SH` only (matching v14
  `validation.cpp:1813`). DGB shipped `P2SH|WITNESS|TAPROOT` always-on because DigiByte had
  activated both; that hardcode was removed for argentum. SegWit and Taproot are co-armed and
  activate together; even so, the interpreter's witness gating keeps taproot rules inert until
  SegWit is active. Validate end-to-end in the full block-connect IBD.
- **The premature-witness checks serve only the pre-activation window.** A block that carries
  witness data is invalid until SegWit is active, and until then the block rules let anyone spend
  a v0 witness output. So, until SegWit is active for the next block, the mempool refuses a
  transaction that carries witness data (`no-witness-yet`, `src/validation.cpp`; the debug option
  `-prematurewitness` lifts this one) and a payment to a v0 witness output (`scriptpubkey`,
  `src/policy/policy.cpp`; a standardness rule, so `-acceptnonstdtxn` lifts it on test networks).
  The block assembler also leaves witness transactions out of the template until SegWit is active
  for the block being built (`src/node/miner.cpp`, `fIncludeWitness`), so that one already in the
  mempool (on a node run with `-prematurewitness`, or accepted while SegWit was active for the
  next block, before a reorg takes the tip back below activation) cannot make `getblocktemplate`,
  `generatetoaddress`, `generatetodescriptor`, `createauxblock` or `getauxblock` fail. Bitcoin
  Core shipped the two mempool checks from 0.13.0 (`8b49040854`, and `1ffaff2f74` as the backport
  `f84ee3dab6`) and removed them in 0.17.0 (`fa7a6cf1b3`); it carried the assembler check from
  0.13.0 (`8b49040854`, `6dd4bc289c`) and removed it in 24.0 (`40e871d9b4`), once a reorg back
  below its SegWit activation was no longer a concern. Remove all three on that condition after
  argentum's SegWit activates. The other `DEPLOYMENT_SEGWIT` gates stay: Bitcoin Core 26 still has
  them.
- **The Taproot output check serves only the window before both activations.** A Taproot (v1)
  output is anyone-can-spend until SegWit and Taproot are both active, so until both are active for
  the next block the mempool also refuses a payment to a v1 or later witness output (`scriptpubkey`;
  a second standardness check in `IsStandard`, `src/policy/policy.cpp`, so `-acceptnonstdtxn` also
  lifts it on test networks). Bitcoin Core refused those payments until 0.19 (`c634b1e207`) under a
  broader rule: it treated every unknown witness version as nonstandard, at all times. Remove this
  check once a reorg back below the later of the two activations is no longer a concern.
- The bare scalar `difficulty` field (`getblockchaininfo` / `getmininginfo`) defaults to
  **scrypt** (`ALGO_SCRYPT`), argentum's primary algo — fixed (was a DGB-inherited literal `2`,
  which is lyra2re2 in argentum's algo enum). The per-algo `difficulties{}` object is unchanged.

## Header serialization — byte-exact, per algo (SPV / wallet / explorer spec)

argentum's block header is **variable-length by algo**. A light client / wallet / explorer MUST parse
per-algo (the algo is bits 9–11 of `nVersion`; see the bit map above). This is the same obligation AuxPoW
already imposed since 2016 (merge-mined headers are variable-length), so equihash's solution field is one
more branch, not a new category. Source of truth: `src/primitives/pureheader.h` `SERIALIZE_METHODS`.

**Every algo EXCEPT equihash — the historical 80-byte header (unchanged since genesis):**

| field | bytes | notes |
|-------|-------|-------|
| nVersion | 4 | LE int32 (algo/auxpow-flag/chain-ID packed) |
| hashPrevBlock | 32 | |
| hashMerkleRoot | 32 | |
| nTime | 4 | LE uint32 |
| nBits | 4 | LE uint32 (compact target) |
| nNonce | 4 | LE uint32 |
| **total** | **80** | |

Then, if `nVersion` bit 8 (auxpow) is set (scrypt/sha256d only), the AuxPoW blob follows (variable-length).

**Equihash (reserved value 7; not currently decoded) — the Equihash-BTG 241-byte header:**

| field | bytes | notes |
|-------|-------|-------|
| nVersion | 4 | |
| hashPrevBlock | 32 | |
| hashMerkleRoot | 32 | |
| nHeight | 4 | LE uint32 — the block's OWN height, consensus-validated == chain height |
| nReserved[7] | 28 | 7 × LE uint32, consensus all-zero (no length prefix) |
| nTime | 4 | |
| nBits | 4 | |
| nNonce256 | 32 | 256-bit nonce (replaces the 4-byte `nNonce`) |
| nSolution | 1 + 100 | CompactSize(100) + the 100-byte Wagner solution |
| **total** | **241** | |

- **`CEquihashInput`** = the first **108 bytes** (nVersion … through nBits, i.e. everything EXCEPT nNonce256
  + nSolution). The BLAKE2b PoW pre-image = `CEquihashInput ‖ nNonce256` = **140 bytes**; personalization =
  `"argentum"` (8 bytes) ‖ LE(N=144) ‖ LE(K=5). Solution size is fixed at 100 bytes = `2^K·(N/(K+1)+1)/8`.
- Equihash blocks are **native-only** (never auxpow) → no AuxPoW blob ever follows an equihash header.
- The **block id + PoW leaf** = double-SHA256 over the full 241-byte header (solution included).

**AuxPoW PARENT header — ALWAYS the base 80-byte format, regardless of its version bits.** The parent is a
FOREIGN chain header (Bitcoin for sha256d, Litecoin for scrypt); its `nVersion` is outside argentum's control
(BIP320 version-rolling sets bits 13–28, above the algo field at bits 9–11). A parser MUST read the parent as the
plain 80-byte header and MUST NOT apply argentum's algo-gating to it — exactly as Namecoin/DigiByte do.
(`src/auxpow.h` `CAuxPow` serializes the parent's base fields directly; a bug where the parent went through
the algo-gated path — so a version-rolled parent mis-decoded as the equihash layout — was fixed.)

**Pre/post-cutover duality.** Equihash is INERT below `nVerusSwapHeight` (mainnet placeholder `0x7FFFFFFF`):
no mainnet block below it is equihash, so a client parsing the historical chain only needs the 80-byte +
AuxPoW forms; the 241-byte equihash form appears only at/after the algo-swap fork. BIP157/158 compact block
filters are unaffected (they cover block *content*, not header layout).
