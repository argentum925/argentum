# Verifying the argentum proof-of-work chain

This is the complete rule for validating argentum block-header proof-of-work. It applies to full nodes
**and** to SPV / light clients / block explorers / any software that checks the header chain. Read this
before implementing header verification — a verifier that only checks `hash ≤ target` under each block's
declared algorithm **will incorrectly reject a range of valid historical mainnet blocks** and fail to
sync past them.

## Normal rule (every height except the window below)

Argentum is multi-algo. Each block names its PoW algorithm in the `nVersion` algo field (bits 9–11;
see `doc/argentum-version-bits.md`, which also says when a value with no algorithm is refused). A block
is valid when:

    PoW_hash(block, declared_algo)  ≤  target(block.nBits)

- **Native block:** `PoW_hash` is that algorithm applied to the block's serialized header — 80 bytes
  for every algorithm except equihash, whose extended 241-byte header (nHeight, nReserved[7],
  nNonce256, nSolution) is the pre-image; the equihash difficulty hash is dbl-SHA256 over that full
  header, with the Wagner solution's validity checked separately.
- **Merge-mined (auxpow) block** (sha256d or scrypt only): the algorithm is applied to the **parent**
  block's header (`getParentBlockPoWHash`), after validating the auxpow structure.

This is the only rule at every height **outside** the window described next. A new block must always meet
target under its own declared algorithm — there are no exceptions going forward.

## The historical PoW window — mainnet heights [1,796,711 … 2,387,742]

Within this **closed, fixed height range**, some historical mainnet blocks do not satisfy the normal
check above. They are permanent, deeply-buried consensus history and every conforming verifier must
accept them. A block in this height range is valid if **any** of the following holds:

1. **Declared-algo PoW passes** — the normal rule above. (Most blocks in the range pass here.)
2. **sha256d PoW passes** — `sha256d_hash ≤ target(nBits)`, computed **auxpow-aware**: for a native
   block, the sha256d of its own 80-byte header; for an auxpow block, the parent's sha256d PoW hash.
   *(The large majority of the in-window exceptions are valid sha256d proof-of-work whose `nVersion`
   algo field was set to a different algorithm at production, so the declared-algo check misses them —
   this arm recovers them.)*
3. **Exact pin** — the block's `(height, hash)` matches one of a small fixed set of pinned blocks that
   carry no reconstructable proof-of-work under any algorithm. These are listed as
   `mapPowPinnedBlocks` in `src/kernel/chainparams.cpp` (mainnet: 59 blocks in the sub-range
   [1,801,975 … 1,802,065]). A block at one of these heights that meets target under neither its
   declared algorithm nor sha256d is accepted **only** if its hash matches the pinned hash exactly.

Outside the window (below 1,796,711 or above 2,387,742) rules 2 and 3 do **not** apply — only the
normal declared-algo check.

On **fresh networks** (testnet, regtest, signet) the window is empty (`nPowWindowEnd < Start`) and
`mapPowPinnedBlocks` is empty, so the normal rule applies from height 1.

## Light clients (Electrum, mobile SPV, Neutrino/BIP157-158, explorers)

**One fact covers every light client:** the PoW window only ever touches **block-header
proof-of-work verification**. Everything else a light client does — compact filters, filter headers,
bloom matching, address/UTXO queries, the block-id hash — is keyed on the sha256d block hash and is
completely **algo-independent and window-independent**. So the whole light-client problem reduces to:
*how do you verify historical block-header PoW?* — and the answer is the same as Bitcoin: **anchor on a
checkpoint above the window.**

Argentum ships a mainnet checkpoint at **height 2,387,838**
(`00000000000000254214c9f9fbdd39c07072b43df52f35a910509f4c5406c272`) — 96 blocks past the window end —
plus checkpoints roughly every 500k blocks above it. The entire PoW window [1,796,711 … 2,387,742]
lies **below** that checkpoint, so any client anchored at 2,387,838 or higher **never verifies an
in-window block** and needs none of the window handling above — no sha256d recovery arm, no pins.

General recipe (all client types):
1. **Embed a checkpoint anchor.** The 2,387,838 checkpoint clears the PoW window. But there is a
   better anchor for keeping clients small (see next paragraph). History below the anchor is trusted via
   the checkpoint chain.
2. **Verify block-header PoW normally above the anchor** — compute each header's declared-algo hash
   (header is the standard 80 bytes, 241 for equihash).

**Anchor past the algo fork to avoid implementing the retired algorithms.** ⚠️ This strategy is not
available yet: the algo-swap fork is **PARKED until further notice** and `nVerusSwapHeight` holds a
placeholder, so every header on the chain today is one of the six current algorithms and a light client
must implement all six. The rest of this section describes the position once the swap is scheduled.
Argentum's algo-swap fork (at
`nVerusSwapHeight`) retires lyra2re2/groestl/argon2d/yescrypt and activates verushash + equihash, leaving
the active set **{sha256d, scrypt, verushash, equihash}**. A light client whose anchor is **at or after
that fork height only ever verifies post-fork headers, so it only needs those four algorithms — it never
has to implement the four retired ones.** Checkpoints are placed to make this easy: there is a checkpoint
at height **7,000,000** today (near the tip; hash
`03f3d9df99bfecae16ca89d6741c106c6116636bb7fc21966ade1651eaf4738e`), and a checkpoint will be published
just after the algo fork at the network upgrade. **Recommended anchor: the most recent checkpoint you ship** — it is
above both the PoW window and (post-upgrade) the algo fork, so the client needs neither the window
handling nor the retired algorithms.

Light clients also apply the strict chain ID rule from `nStrictChainIdHeight` (block 7,650,000 on
mainnet): every header except a version-1 one must carry `0x24A3` in `nVersion` bits 16–31,
and the proof header of a merge-mined block may not. If a header fails only because of its proof, do
not mark its hash as bad: the same block can still arrive with a valid proof.

Per client type:

- **Electrum (client + ElectrumX-style server):** ship a `checkpoints` list whose earliest entry is
  ≥ 2,387,838; verify chunks forward as Bitcoin Electrum does. Cross-checking multiple servers is a cheap
  extra margin for the recent chunk.
- **Mobile SPV (BIP37 bloom):** headers + bloom-filtered merkleblocks. Bloom matching is algo-independent;
  only the header-chain PoW needs the anchor. Full nodes do not serve BIP37 by default; a node serves it
  only when started with `-peerbloomfilters`.
- **Neutrino (BIP157/158 compact block filters):** the modern, privacy-preserving path, and argentum
  supports it out of the box. Full nodes serve it with `-blockfilterindex=1 -peerblockfilters=1`
  (signals `NODE_COMPACT_FILTERS`). The BIP158 filters are SipHash-keyed on the sha256d block hash, so the
  multi-algo chain adds **zero** filter complexity; the BIP157 cfheader chain is an independent commitment
  unaffected by the window. A neutrino client verifies the block-header chain (anchor at 2,387,838), then
  the cfheader chain, then pulls filters — none of which touch the PoW window.
- **Block explorers / indexers:** run or trust a full node; the full node applies the complete rule, so
  the explorer sees a fully-validated chain with no special handling.

Do **not** skip PoW verification above your anchor. Only implement the full three-part rule if you verify
the window trustlessly from genesis (next section) — for anchored light clients it is unnecessary.

## Verifying the window trustlessly (full nodes; rarely, from-genesis light clients)

Only relevant if you validate from genesis without trusting a checkpoint past the window (full nodes do
this). Implement the three-part rule above: declared-algo, or — in-window only — auxpow-aware sha256d, or
the exact pin. The order does not change the answer. sha256d is the cheapest, so try it first in the window.
`nPowWindowStart`/`nPowWindowEnd` and `mapPowPinnedBlocks` in
`src/kernel/chainparams.cpp` are the authoritative bounds and pin set.

## Reference values (mainnet)

| Item | Value |
|---|---|
| Window start (`nPowWindowStart`) | 1,796,711 |
| Window end (`nPowWindowEnd`) | 2,387,742 |
| Normal enforcement resumes at | 2,387,743 (and everything below 1,796,711) |
| Pinned residual (`mapPowPinnedBlocks`) | 59 blocks, heights [1,801,975 … 1,802,065] |

The authoritative window bounds and pinned `(height, hash)` list live in `src/kernel/chainparams.cpp`.
