argentum v5.26.2 Release Notes
==============================

argentum version v5.26.2 is the modernized argentum client: the argentum
network's consensus rules and full block history, carried onto a current
Bitcoin Core (v26-era) codebase. It replaces the legacy 4.14.x (v14) client
generation.

**Why the network upgrade — the chain data behind argentum's move to four
algorithms:** <https://plutus47.github.io/ARG-algo-upgrade/>

  Website:     <https://argentum925.github.io>
  Source code: <https://github.com/argentum925/argentum>

Please report bugs using the issue tracker at GitHub:

  <https://github.com/argentum925/argentum/issues>

Upgrading from a v14 (4.14.x) client
====================================

v5.26.2 validates and replays the complete existing argentum chain, and
speaks the network protocol with v14 peers in both directions. Notes for
upgraders:

- **Block data**: the on-disk database formats have changed since the 0.14
  era, but the block files themselves are still readable. A v14 data
  directory can be reused by starting once with `-reindex`, which rebuilds
  the chain state and indexes from the existing blocks instead of
  downloading them again:

      argentumd -reindex -dbcache=8192

  This has been verified against a full v14 data directory: the rebuild
  reproduced the same chain tip with every block validated, taking about
  three hours. Starting without `-reindex` will not work, because the v14
  chain state is in a format this client does not read. A fresh node with
  no data directory performs an ordinary initial block download instead.
- **`peers.dat`**: a v14 `peers.dat` stores peer addresses in a format this
  client cannot decode. It is replaced automatically on first start and the
  original is kept as `peers.dat.bak`; the node then rebuilds its address
  set from the network. Nothing needs to be done by hand. (Builds before
  this release stopped with an "Invalid or corrupt peers.dat" error instead;
  if you meet that, delete the file and start again.)
- **Wallets**: v14 wallet files are supported through the wallet migration
  path — load the wallet, unlock it if encrypted, and run the
  `migratewallet` RPC to convert it to a modern descriptor wallet. This
  path has been verified against real v14 HD wallets. Keeping a backup of
  the original `wallet.dat` before migrating is strongly recommended.
- **Configuration**: the data directory (`~/.argentum`), configuration file
  (`argentum.conf`), and RPC port (13581) are unchanged. Some 0.14-era
  options have been renamed or removed; `argentumd -help` is authoritative.
- **GUI settings (Windows)**: on Windows, the graphical wallet's settings
  store and the 4.14.x wallet's resolve to the same registry location (the
  names differ only by case, which the registry ignores). The first start of
  argentum-qt imports those stored options as its own starting configuration,
  after writing a complete backup to `guisettings.migrate.bak` in the data
  directory; nothing is deleted from the registry. Running the old wallet
  again after the new one has been used is not supported: both programs
  write the same registry keys and the same data directory, and the old
  client may misread what the new one wrote. Finish migrating, then retire
  the 4.14.x install.
- **Coexistence**: v14 nodes remain valid peers on the network today.
  Consensus changes shipped in this release that v14 cannot follow (see
  "Staged changes" below) activate only by miner signalling or at an
  announced network-upgrade height — never silently.

What's new versus the v14 client
================================

argentum's last client generation was based on Bitcoin 0.14. This release
brings roughly nine years of upstream protocol, wallet, and node development,
plus argentum-specific work. Provenance is noted per area: Bitcoin Core
(BTC), DigiByte (DGB, the multi-algorithm base), Namecoin (NMC, merged
mining), and argentum-specific (ARG).

Consensus and proof of work — active now
----------------------------------------

- **Six mining algorithms** (ARG/DGB base): SHA256D, Scrypt, Lyra2RE2,
  Groestl, Argon2d, Yescrypt — with per-algorithm difficulty (DigiShield)
  and geometric-mean chainwork, exactly replaying the historical rules.
- **Merged mining (AuxPoW)** (NMC): SHA256D and Scrypt blocks can be
  merge-mined. The auxpow implementation is a faithful port of Namecoin's
  modern codebase.
- **Proof-of-work enforced at every height** (ARG): the client validates
  `hash <= target` for every block in the chain except 59 historical
  mainnet blocks that carry no reconstructable proof-of-work, which are
  accepted only by an exact (height, hash) pin. In the historical window,
  where a bounded defect in pre-v14 code left `hash <= target` unenforced,
  ~32,029 blocks whose algorithm field was mis-set are validated under their
  real sha256d work. Details: `doc/argentum-pow-verification.md`.
- **Algorithm timeline enforcement** (ARG): a block whose algorithm is not
  permitted at its height is rejected outright (`bad-algo-for-height`),
  including over the P2P network — retired algorithms cannot be revived by
  a rogue miner.
- **Strict header anti-DoS** (ARG/BTC): headers-first sync with
  low-work-headers presync, size-bounded headers batches, and
  checkpoint-anchored acceptance in the historical window.

Staged changes — shipped in this release, activating later
----------------------------------------------------------

Each of these is inert until its activation condition is met; v14 peers are
unaffected until then.

- **Segregated Witness (SegWit)** — ships enabled for signalling as a BIP9
  version-bits deployment (**bit 3**): argentum blocks signal readiness by
  default, and it activates once 95% of miners signal. No timeout. Once
  active, witness transactions and bech32 (`ag1…`) spending become
  available. Miner signalling guidance: `doc/argentum-version-bits.md`.
- **Taproot (BIPs 340-342)** — signals alongside SegWit as its own BIP9
  deployment (bit 4, 95% threshold, no timeout); argentum blocks signal it by
  default. It is gated so it can never take effect before SegWit, which it
  builds on, so with both bits signaled by default SegWit and Taproot activate
  together.
- **Algorithm swap — PARKED until further notice** (ARG): the swap is designed
  and its code is present, but it is **not scheduled**. `nVerusSwapHeight` holds
  a placeholder on every network, so nothing activates: the six current
  algorithms all stay valid, and the two upgrade algorithms are not mineable —
  their algo-field values are reserved but not decoded. When it is scheduled,
  the network upgrade retires Lyra2RE2, Groestl, Argon2d and Yescrypt —
  algorithms that could not sustain year-round miner presence — and admits
  **VerusHash** and **Equihash (144,5)**, for an active set of four:
  SHA256D, Scrypt, VerusHash, Equihash. Per-algorithm difficulty carries
  over; retired algorithms are rejected from the swap height on. The chain
  data behind the four-algorithm decision: <https://plutus47.github.io/ARG-algo-upgrade/>.
- **DigitalSilver economics** (ARG): at **block 7,300,000** — its own height,
  independent of the parked algorithm swap — the block
  subsidy changes from the flat 3 ARG to a stepped schedule — a 350,000-block
  bootstrap at 3.0 ARG, then steps of 700,000 blocks at 2.0, 1.5, 1.0 and 0.5
  ARG from block 7,650,000, settling to a perpetual 0.25 ARG floor at block
  10,450,000, about four and a half years after activation at the 45-second
  target. Annual inflation falls from ~9.5% at activation to ~0.66% at the
  floor, and keeps falling as the supply grows beneath a fixed issuance.
  Because the bootstrap regime pays the same flat 3 ARG that miners earn
  today, v14 nodes remain in consensus for the whole bootstrap and first
  diverge at the step-1 boundary (block 7,650,000). Rationale and the full
  glide-path: `doc/argentum-digitalsilver.md`.
  `MAX_MONEY` is 47,000,000 ARG — the atomic number of silver, the metal
  argentum is named for. It is a value-range bound rather than a supply cap, and
  unlike the schedule above it is **not** staged: it applies from this release,
  unconditionally, at every height. It is also not the meaningful number — the
  supply settles near 26.65M and the floor would take about 116 years to
  approach 47M. The emission floor, not the ceiling, is what bounds inflation.
- **Algorithm field values with no algorithm** (ARG): from **block 7,650,000**,
  the DigitalSilver step-1 boundary, a block whose algorithm field holds a
  value that no algorithm uses is rejected (`bad-algo-value`). Below that
  height such a block stays valid and reads as scrypt, as on v14. Details:
  `doc/argentum-version-bits.md`.
- **64-byte transaction ban (BIP53)** (ARG): from a dedicated consensus-cleanup
  activation height (announced separately from the algo swap),
  transactions whose serialized size without witness data is exactly 64
  bytes are consensus-invalid. A 64-byte transaction is indistinguishable
  from an inner node of the block merkle tree, which enables forged SPV
  inclusion proofs against light clients. The historical chain contains no
  such transaction, and they are already non-standard for relay, so no
  existing coins or users are affected.
- **Per-transaction legacy sigop limit (BIP54)** (ARG): a transaction may carry
  at most 2500 potentially-executed legacy (pre-SegWit) signature operations.
  Legacy signature hashing is quadratic in transaction size, so without this a
  single transaction could consume the entire per-block sigop budget and take
  many minutes to validate; the cap bounds any one transaction's worst-case cost
  to seconds. It is enforced as relay standardness always (such transactions
  never enter the mempool or a block template) and as consensus from the same
  consensus-cleanup activation height as the 64-byte ban above. Witness
  (SegWit/Taproot) spends are unaffected. No standard transaction approaches
  this limit.

Peer-to-peer network
--------------------

- **Encrypted transport (v2/BIP324)** (BTC + ARG): opt-in encrypted P2P
  connections (`-v2transport`). argentum's variant uses a 4-byte packet
  length to carry its larger messages; implementers see
  `doc/argentum-v2-transport.md`.
- **Compact block relay (BIP152)** (BTC): bandwidth-efficient block
  propagation.
- **Dandelion++ transaction relay** (DGB): stem-phase transaction
  forwarding for improved relay privacy (`-dandelion`, on by default;
  off by default on regtest, where the embargo would break the
  submit-then-observe pattern tooling relies on).
- **First-seen mempool** (ARG): replace-by-fee (RBF) is removed from the code
  entirely (`policy/rbf.*` deleted, no `-mempoolfullrbf`); the first transaction
  accepted into the mempool is final.
- **Launch-protective fee floors** (ARG): minimum relay and mempool fees
  ship deliberately high for the upgrade period and can be lowered by
  policy later; they are relay policy, not consensus.
- **Uncapped OP_RETURN data carrier** (ARG): `-datacarriersize` defaults to
  100,000 bytes, and multiple OP_RETURN outputs per transaction are relayed.
  OP_RETURN outputs are provably unspendable and never enter the UTXO set,
  making them the least harmful place for data; the fee floors price it.
- **Tor v3, I2P and CJDNS support** (BTC): modern privacy-network
  integrations, including automatic Tor onion service creation.
- **addrv2, anchors, and eviction protections** (BTC): modern peer
  management and eclipse-attack mitigations.

Wallet
------

- **Descriptor wallets, backed by SQLite** (BTC): watch-only and spending
  wallets described by output descriptors. This is the new default and
  replaces the v14 arrangement, where every wallet was a Berkeley DB
  `wallet.dat`: `createwallet` now produces a descriptor/SQLite wallet, and
  the GUI creates that kind only. Creating a *legacy* BDB wallet is
  deprecated and possible only over RPC with `-deprecatedrpc=create_bdb`.
  **Existing legacy wallets remain supported** — the default build ships both
  backends, so it opens a v14 `wallet.dat` and converts it with
  `migratewallet`. Berkeley DB 5.1.29 is required only for that; new SQLite
  wallets do not use it. See `doc/managing-wallets.md`.
- **A backup never replaces a file** (ARG): the `backupwallet` RPC and the
  GUI's `Backup Wallet` action fail when the destination file already
  exists. The v14 client and Bitcoin Core overwrite it. A v14 data directory
  keeps its wallet as `wallet.dat` in the directory itself, so a backup of
  another wallet into that directory could replace it. A script that backs
  up to a fixed file name must move or remove the old file first.
  `migratewallet` still names its own backup `<name>-<time>.legacy.bak`; a
  further attempt in the same second adds `-2`, `-3`, and so on before
  `.legacy.bak`.
- **Partially Signed Transactions (PSBT, BIP174)** (BTC): standard
  multi-party and offline signing workflows.
- **Hardware wallet support** (BTC): external-signer integration (HWI).
- **HD by default** (BTC): BIP32 hierarchical-deterministic keys
  (BIP44 coin type 45).
- **bech32 addresses** (BTC/ARG): native-witness `ag1…` addresses; the
  wallet declines to create witness outputs until SegWit activates on the
  network, then enables them automatically.
- **Multiwallet, coin selection, fee estimation** (BTC): multiple loaded
  wallets, modern coin-selection algorithms, and smart fee estimation.

Node and RPC
------------

- **Multi-algorithm mining RPCs** (ARG/DGB): `getblocktemplate` with
  algorithm selection, `generatetoaddress` with an algorithm argument, and
  merged-mining RPCs `createauxblock`/`submitauxblock`.
- **Indexes** (BTC): optional transaction index, compact block filters
  (BIP157/158), and coin-statistics index.
- **ZMQ notifications** (BTC): block/transaction pub notifications for
  infrastructure integration.
- **Pruning, assumevalid, and performance** (BTC): modern validation
  performance and storage options; multi-algorithm chain-index lookups are
  optimized for the multi-algo chain (fast per-algorithm ancestor walks).
- **Pruned nodes keep two days of blocks** (ARG): a node started with `-prune`
  keeps the last 3,840 blocks, two days at 45-second blocks, as the 4.14.x
  client did. It now also tells peers that it keeps them
  (NODE_NETWORK_LIMITED, BIP 159); 4.14.x pruned nodes did not advertise any
  blocks. Bitcoin keeps and serves 288 blocks, two days at 10-minute blocks.
  The `-prune` size is a target, not a cap: the last 3,840 blocks are never
  deleted, so large blocks can need far more space than the 550 MiB minimum
  (using Bitcoin's own formula, about 53 GB while blocks are limited to 10 MB,
  and about 212 GB at 40 MB once SegWit is active).
- **Qt5 GUI** (BTC/ARG): the modern graphical client, argentum-branded.

Credits
=======

Thanks to everyone who directly contributed to this release, and to the
upstream projects this client is built from:

- **Bitcoin Core** — the base protocol and node implementation.
- **DigiByte Core** — the multi-algorithm proof-of-work base this client
  is derived from.
- **Namecoin Core** — the merged-mining (AuxPoW) implementation.
- **Bitcoin Gold** — the Equihash (144,5) proof-of-work.
- **Verus** — the VerusHash proof-of-work.
- The original **argentum** developers, whose 2013 network this project
  carries forward.

argentum v5 was developed with AI assistance (Claude, by Anthropic).
