argentum v5.26.2 Release Notes
==============================

argentum version v5.26.2 is the modernized argentum client: the argentum
network's consensus rules and full block history, carried onto a current
Bitcoin Core (v26-era) codebase. It replaces the legacy 4.14.x (v14) client
generation.

> **Miners and pools: action needed before block 7,650,000.** From that block, a
> block whose version starts with `23df` is refused. Your block version must start
> with `24a3`. Check one of your recent blocks now. Details:
> [doc/argentum-version-bits.md](../argentum-version-bits.md).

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
  chain state is in a format this client does not read: the node stops and
  asks for a restart with `-reindex`. Use `-reindex`, not
  `-reindex-chainstate`: only `-reindex` rebuilds the block index and checks
  every block header again under this client's rules. A fresh node with
  no data directory performs an ordinary initial block download instead.
- **`peers.dat`**: a v14 `peers.dat` stores peer addresses in a format this
  client cannot decode. It is replaced automatically on first start and the
  original is kept as `peers.dat.bak`; the node then rebuilds its address
  set from the network. Nothing needs to be done by hand. (Builds before
  this release stopped with an "Invalid or corrupt peers.dat" error instead;
  if you meet that, delete the file and start again.)
- **Wallets**: **migrating is not required yet.** A 4.14.x `wallet.dat`
  opens and works in this client as it is. Its wallet type is deprecated,
  and a future release will stop opening it, so plan to migrate before then.
  Migration converts a wallet to a modern descriptor wallet. **The 4.14.x
  client cannot open a wallet that this client created or migrated**: both
  are SQLite descriptor wallets, which 4.14.x does not support. By default a
  4.14.x wallet keeps 100 keys ready in its key pool; this client expects
  1,000, and migration needs them. An unencrypted wallet fills its key pool
  when it is loaded, so load it and run `migratewallet "<name>"`. For an
  encrypted wallet, load it, unlock it with
  `walletpassphrase "<passphrase>" 600` (this fills the key pool), then run
  `migratewallet "<name>" "<passphrase>"`. Give the passphrase to
  `migratewallet` as well: migration opens the wallet again, locked. The
  usual 4.14.x wallet, `wallet.dat` in the data directory, has the empty
  name `""`. In the graphical wallet, type the same `walletpassphrase`
  command in Window > Console first, then choose File > Migrate Wallet.
  Without that unlock, an encrypted 4.14.x wallet is refused with "This
  wallet has fewer derived keys than the current keypool size"; the wallet
  is left as it was, and you can try again. This path has been verified
  against real v14 HD wallets. Back up `wallet.dat` before you first start
  this client: it opens an existing `wallet.dat` at startup and, for an
  unencrypted wallet, adds keys to it. A 4.14.x wallet that this client has
  opened but not migrated still opens in 4.14.x. Migration replaces
  `wallet.dat` with the new wallet, under the same name, and keeps the old
  file in the wallet directory as `<name>-<timestamp>.legacy.bak`, or
  `default_wallet-<timestamp>.legacy.bak` for an unnamed wallet. 4.14.x
  cannot read the new `wallet.dat` and stops at startup with "wallet.dat
  corrupt, salvage failed". To go back to 4.14.x, move the new `wallet.dat`
  aside and rename the `.legacy.bak` file to `wallet.dat`.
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

Changes that may need action
----------------------------

These commands, settings and files work differently from the 4.14.x
client. Check the ones you use before you upgrade.

**Miners and pools**

- **Block size settings**: `-blockmaxsize` and `-blockprioritysize` are
  gone; on the command line they stop startup, but in `argentum.conf` they
  are skipped with only a `debug.log` line. Block templates can now fill
  nearly the whole 10 MB block, not 500,000 bytes. To limit them, use
  `-blockmaxweight`: until SegWit activates a byte counts as 4, so
  `-blockmaxweight=2000000` keeps the old 500,000 bytes.
- **Algorithm names in lowercase**: `pow_algo` in `getmininginfo`,
  `getblock` and `getblockheader` now reads `sha256d`, `scrypt`,
  `lyra2re2`, `groestl`, `argon2d` or `yescrypt`, not `Sha256d`, `Scrypt`
  and so on. A script that compares the old names exactly stops matching;
  compare without case, or use `pow_algo_id`, whose numbers are unchanged.
- **Mining status fields**: `getmininginfo` has no `currentblocksize`;
  `currentblockweight` and `currentblocktx` appear only after the node has
  built a block template, and `errors` is now `warnings`.
- **Unknown `-algo` names**: a name this client does not know now stops
  startup with an error; 4.14.x mined scrypt in its place. Every name
  4.14.x accepted still works, in any case. The calls that take an
  algorithm name (`getblocktemplate`, `getnetworkhashps`,
  `generatetoaddress`, `generatetodescriptor`, `generateblock`) return an
  error for an unknown name as well.

**Exchanges, explorers and scripts**

- **Output addresses in transaction JSON**: in `getrawtransaction`,
  `decoderawtransaction`, `gettxout`, the REST interface,
  `argentum-tx -json` and the `auxpow` transaction in `getblock`, each
  output's `scriptPubKey` has one `address` field in place of the
  `addresses` list, and no `reqSigs`, so code that reads `addresses` finds
  nothing. `decodescript` makes the same change in its top-level fields.
  Pay-to-public-key and bare multisig outputs have no `address` at all;
  their keys are still in `asm`.
- **Raw transactions**: `signrawtransaction` is gone: use
  `signrawtransactionwithwallet`, or `signrawtransactionwithkey`, which
  takes the private keys second and the previous outputs third, the reverse
  of the old order. The second argument of `sendrawtransaction` is now a
  maximum fee rate in ARG per 1,000 virtual bytes, and `true` or `false`
  there gives an error: pass 0 for no limit, or leave it out for the
  default limit of 0.5 ARG per 1,000 virtual bytes. Its error messages
  changed too: a rejection no longer starts with a number code, and
  `Missing inputs` is now `bad-txns-inputs-missingorspent`.
- **Fee estimates**: `estimatefee` is gone; use `estimatesmartfee`. When it
  has no estimate, it returns an `errors` list and no `feerate` field, where
  the 4.14.x client returned a `feerate` of -1, so check for the missing
  field instead. `estimatepriority` and `estimatesmartpriority` are gone
  too.
- **Address ownership**: `validateaddress` still says whether an address is
  valid, but no longer whether the wallet owns it. Read `ismine`, `pubkey`
  and `hdkeypath` from `getaddressinfo`, which also gives `labels` in place
  of `account`.
- **Mempool entry fields**: `getmempoolentry` and the verbose forms of
  `getrawmempool`, `getmempoolancestors` and `getmempooldescendants` give
  `vsize` in place of `size`, and a `fees` object (`base`, `modified`,
  `ancestor`, `descendant`) in place of `fee`, `modifiedfee`, `ancestorfees`
  and `descendantfees`. All four are in ARG; the 4.14.x `ancestorfees` and
  `descendantfees` counted units of 0.00000001 ARG. `startingpriority` and
  `currentpriority` are gone.

**Wallets**

- **No wallet is created for you**: 4.14.x created `wallet.dat` on first
  start, and created any missing wallet named by `-wallet`. This client does
  neither, and skips a missing `-wallet` with a warning. Until a wallet is
  loaded, wallet calls such as `getnewaddress` fail: run `createwallet`, or
  choose Create Wallet in the GUI's File menu.
- **Received totals include mined coins**: `getreceivedbyaddress` and
  `listreceivedbyaddress` now count mature block rewards, which 4.14.x left
  out; no option brings back the old totals. For an address the wallet does
  not own, `getreceivedbyaddress` now returns the error "Address not found
  in wallet", not 0.
- **Low `paytxfee` stops the wallet**: if `argentum.conf` sets `paytxfee`
  below the minimum relay fee, 0.002 ARG/kvB by default, no wallet will
  load, and the node stops at startup if it has one. 4.14.x accepted rates
  down to 0.00001. Raise the value or remove the line; `settxfee` refuses
  such rates too.
- **`listsinceblock` with an unknown block**: for a block hash it did not
  know, 4.14.x returned every wallet transaction; this client returns the
  error "Block not found". A deposit scanner that may pass such a hash must
  handle the error, for example by calling again with an empty hash.
- **`sendmany` and `fundrawtransaction`**: `sendmany` now puts the payments
  in random order; 4.14.x kept the order you gave. Find each payee's output
  by its address, not its position. `fundrawtransaction` refuses the 4.14.x
  `reserveChangeKey` option; leave it out.

**Node operators**

- **RPC from other computers**: `rpcallowip` on its own no longer opens
  RPC to other computers; RPC then listens on this computer only. For a
  pool, explorer or wallet on another computer to connect, `argentum.conf`
  needs two lines: `rpcallowip`, which says who may connect, and
  `rpcbind=<address>`, which says where this computer listens.
  `<address>` is one of this computer's own addresses: `rpcbind=0.0.0.0`
  listens on all of its IPv4 addresses.
- **Unknown config-file options are skipped**: an `argentum.conf` line
  that this client does not know is skipped, and only an "Ignoring
  unknown configuration value" line in `debug.log` records it; check the
  log after the first start. Gone options include `banscore`,
  `blockmaxsize`, `blockprioritysize` and `usehd`. A `debug=` category the
  client does not know, such as `db` (now `walletdb`), stops the node.
- **RPC passwords**: an `rpcpassword` line in `argentum.conf` with a `#`
  anywhere after `rpcpassword`, even in a comment at the end of the line,
  now stops the node at startup; change the password, or put the comment on
  its own line (a commented-out `#rpcpassword=` line is fine). An `rpcauth`
  line not in the form `<user>:<salt>$<hash>` now stops the node too,
  including forms 4.14.x accepted, such as `<user>:<salt>:<hash>`.
- **Old files in the data directory**: bans saved in `banlist.dat` are not
  loaded; set them again with `setban`. A node that made its own Tor onion
  service (`-listenonion`, on by default) does not use its
  `onion_private_key`: it makes a new Tor v3 key, so its `.onion` address
  changes; give peers the new one. A `bootstrap.dat` is not loaded; use
  `-loadblock=<file>`.
- **Light wallets**: the node no longer serves bloom-filter (BIP37) light
  wallets by default, and disconnects one that sends a filter. To serve
  them, set `peerbloomfilters=1`.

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
- **Algorithm timeline enforcement** (ARG): each block's algorithm is
  checked against the set permitted at its height. A block outside that
  set is rejected outright (`bad-algo-for-height`), including when a peer
  sends it over the P2P network. The same rule will retire algorithms
  once a future algorithm change is scheduled.
- **Strict header anti-DoS** (ARG/BTC): headers-first sync with
  low-work-headers presync, size-bounded headers batches, and
  checkpoint-anchored acceptance in the historical window. A header whose
  merge-mining proof is larger than any valid block can hold (10,000,000
  bytes) is refused, and the peer that sent it is treated as misbehaving.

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
- **DigitalSilver economics** (ARG): active since **block 7,300,000** — its own
  height, independent of the parked algorithm swap. The block subsidy follows a
  stepped schedule — a 350,000-block bootstrap at 3.0 ARG, then steps of
  700,000 blocks at 2.0, 1.5, 1.0 and 0.5 ARG from block 7,650,000 (the first
  block where the reward changes), settling to a perpetual 0.25 ARG floor at block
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
  supply reaches about 26.65M when the floor starts (block 10,450,000) and then
  grows by about 175,320 ARG a year, so it would take about 116 years to
  approach 47M. The emission floor, not the ceiling, is what bounds inflation.
- **Algorithm field values with no algorithm** (ARG): from **block 7,650,000**,
  the DigitalSilver step-1 boundary, a block whose algorithm field holds a
  value that no algorithm uses is rejected (`bad-algo-value`). Below that
  height such a block stays valid and reads as scrypt, as on v14. Details:
  `doc/argentum-version-bits.md`.
- **Strict chain ID** (ARG): from the same **block 7,650,000**, every block
  except a version-1 block must carry argentum's chain ID, `0x24A3`, in
  version bits 16-31, as this client's block templates already do. A
  merge-mined block is also refused if the parent block header in its proof
  carries that ID. Many recent blocks carry a different ID, `0x23DF` (30,582
  of the 116,009 blocks from 7,300,000 to 7,416,008): miners whose software
  writes the block version itself must change it before block 7,650,000, or
  their blocks are refused from then on. A merge-mining setup that builds its
  own merkle tree must also place the block with the chain ID that
  `createauxblock` returns, 9379 (`0x24A3`). To check, look at the version of
  one of your recent blocks: it must start with `24a3`, not `23df`. Details:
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
  management and eclipse-attack mitigations. By default, two of the node's
  outbound connections carry only blocks, never transactions or peer
  addresses, which makes it harder to cut the node off from the real chain.
  After a clean shutdown, the node tries those two peers again at the next
  start (anchors).
- **Per-peer permissions** (BTC): `-whitelist` and `-whitebind` take a list
  of permissions, so a trusted peer gets only the rights it needs, for
  example `-whitelist=noban,relay@<address>`. The permissions are
  bloomfilter, noban, forcerelay, relay, mempool, download and addr. With no
  list, a whitelisted peer gets download, noban, mempool and relay. Unlike
  the 4.14.x client, a whitelisted peer's transactions must now meet the
  node's relay rules.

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
- **Old key commands need a legacy wallet** (BTC): a descriptor wallet
  refuses `dumpprivkey`, `dumpwallet`, `importprivkey`, `importwallet`,
  `importaddress`, `importpubkey` and `importmulti`. `migratewallet` always
  produces a descriptor wallet. Use `listdescriptors true` to see the
  wallet's private descriptors, and `importdescriptors` to import private
  keys; addresses and public keys import only into a wallet created with
  `disable_private_keys`. Change any script that uses the old commands
  before you migrate.
- **A backup never replaces a file** (ARG): the `backupwallet` RPC and the
  GUI's `Backup Wallet` action fail when the destination file already
  exists. The v14 client and Bitcoin Core overwrite it. A v14 data directory
  keeps its wallet as `wallet.dat` in the directory itself, so a backup of
  another wallet into that directory could replace it. A script that backs
  up to a fixed file name must move or remove the old file first.
  `migratewallet` still names its own backup `<name>-<time>.legacy.bak`, or
  `default_wallet-<time>.legacy.bak` for the unnamed `wallet.dat`; a
  further attempt in the same second adds `-2`, `-3`, and so on before
  `.legacy.bak`.
- **No upper limit on a coin's confirmations** (ARG): the v14 client and
  Bitcoin Core treat 9,999,999 confirmations as "no limit" (the `listunspent`
  `maxconf` default). On argentum's chain a coin passes that from block
  10,000,000, and would then drop out of `listunspent`, the coin list and
  coin selection. There is no such limit now; a `maxconf` you pass is still
  obeyed.
- **A failed restore cleans up after itself** (ARG): when restoring a legacy
  wallet backup fails, the wallet folder the restore created is removed with
  everything Berkeley DB wrote into it. A folder that already existed is left
  as it was.
- **Partially Signed Transactions (PSBT, BIP174)** (BTC): standard
  multi-party and offline signing workflows. `analyzepsbt` shows what each
  input still needs and which step comes next, with the fee rate once it can
  be worked out. `joinpsbts` merges several PSBTs into one.
- **Hardware wallet support** (BTC): external-signer integration (HWI).
- **HD by default** (BTC): BIP32 hierarchical-deterministic keys
  (BIP44 coin type 45).
- **bech32 and bech32m addresses** (BTC/ARG): native-witness `ag1…`
  addresses. SegWit version 0 addresses start with `ag1q` and use bech32
  (BIP 173). Taproot addresses start with `ag1p` and use the newer bech32m
  checksum (BIP 350); a Taproot address written with the old checksum is
  refused. Until SegWit activates, the wallet gives out no witness
  addresses, for receiving or for change, and the node refuses to relay a
  payment to one. Taproot addresses also wait for Taproot to activate. Both
  turn on automatically at activation, with one exception: Taproot addresses
  need a descriptor wallet. A legacy wallet, such as a 4.14.x `wallet.dat`
  that has not been through `migratewallet`, never gives them out.
- **Multiwallet, coin selection, fee estimation** (BTC): multiple loaded
  wallets, modern coin-selection algorithms, and smart fee estimation. When
  more than one wallet is loaded, a call that works on one wallet must name
  it, for example `argentum-cli -rpcwallet=<name> getbalance`; without a
  name it fails with "Wallet file not specified".
- **Open, create and close wallets without a restart** (BTC): the
  `createwallet`, `loadwallet` and `unloadwallet` RPCs, and the GUI's File
  menu items Create Wallet, Open Wallet and Close Wallet, work while the
  program runs. Restore Wallet, in the same menu, loads a wallet from a
  backup file under a name you choose. A new wallet can be encrypted as it
  is created. Encrypting a wallet no longer shuts the program down, as the
  4.14.x client did. Wallets created, opened or restored in the GUI open
  again at the next start; a wallet closed there does not. Over RPC, the
  `load_on_startup` option of `createwallet`, `loadwallet`, `restorewallet`
  and `unloadwallet` sets this. A wallet named by a `-wallet` setting in
  `argentum.conf` or on the command line opens at every start either way.
- **Labels replace accounts** (BTC): an address can carry a label.
  `setlabel` sets one, `getaddressesbylabel` and `listlabels` find addresses
  and labels, and `getreceivedbylabel` and `listreceivedbylabel` total what
  each label received. `listtransactions` can show only the incoming
  payments for one label. A label has no balance and cannot be spent from.
  The 4.14.x account calls (`getaccount`, `setaccount`, `move`, `sendfrom`
  and the rest) are gone.
- **A fee rate for each payment** (BTC): `sendtoaddress`, `sendmany`,
  `fundrawtransaction` and `walletcreatefundedpsbt` take a `fee_rate` option
  in sat/vB, so one payment can use its own rate without changing the
  wallet-wide `settxfee`. The new `send` command takes the same options; it
  is marked experimental and may change. `sendtoaddress`, `sendmany` and
  `send` refuse a rate below the wallet's minimum (the higher of `-mintxfee`
  and `-minrelaytxfee`).
- **Rescan without a restart** (BTC): the `rescanblockchain` RPC searches
  the chain for a wallet's transactions, from a start height to an optional
  stop height, while the node keeps running. `getwalletinfo` shows its
  progress, and `abortrescan` stops it. It replaces the 4.14.x `-rescan`
  start-up option, which this client does not have.
- **Send everything in one step** (BTC): the experimental `sendall` RPC
  spends all of the wallet's coins, or only the coins you list, to one or
  more addresses, and makes no change output. The fee is taken from the
  amount sent. When it spends all coins, it leaves out locked coins, mined
  coins that are not yet mature, and unconfirmed payments to you. Use it to
  empty a wallet into a new one.
- **Offline wallet tool** (BTC): the `argentum-wallet` program works on
  wallet files without starting the node. It creates a wallet, shows a
  wallet's basic facts (encrypted or not, HD or not, how many transactions
  and address-book entries), writes a wallet's records to a file, and builds
  a new wallet from such a file. Its experimental `salvage` command tries to
  recover keys from a damaged Berkeley DB wallet.

Node and RPC
------------

- **Multi-algorithm mining RPCs** (ARG/DGB): `getblocktemplate` with
  algorithm selection, `generatetoaddress` and `generatetodescriptor` with
  an algorithm argument (when it is left out, the node's `-algo` setting),
  and merged-mining RPCs `createauxblock`/`submitauxblock`. As in 4.14.x,
  `getauxblock` builds work for the algorithm set by `-algo`, and the
  single `difficulty` field of `getblockchaininfo` shows that algorithm's
  difficulty. `createauxblock` also uses `-algo` when the call leaves out
  its algorithm. Merge mining takes only `sha256d` or `scrypt`: with any
  other `-algo`, `getauxblock` refuses, and `createauxblock` refuses
  unless the call names one of those two. `getblockreward`
  (DGB) returns the reward of the block at the chain tip, in ARG: the newly
  created coins, not counting fees.
- **Pools must send the "segwit" rule** (BTC): `getblocktemplate` now
  refuses every template request that does not list `"segwit"` in its rules,
  even before SegWit activates. Call it with `{"rules": ["segwit"]}`. The
  4.14.5 client did not ask for this, so pool software that calls
  `getblocktemplate` without rules must be changed before it uses this
  release. Listing `"segwit"` is not a vote: it tells the node that the pool
  software can build SegWit blocks. The vote is in each block's version:
  bit 3 for SegWit and bit 4 for Taproot. While the votes are open, the
  `version` in the template has both bits set, so a pool that uses it as
  given votes for both. Pool software that writes its own version must set
  bits 3 and 4 to vote; see `doc/argentum-version-bits.md`.
- **Watch SegWit and Taproot signaling** (BTC): `getdeploymentinfo` shows
  the state of SegWit, Taproot and the older soft forks, at the chain tip or
  at a block you name. The height-based changes under "Staged changes", such
  as DigitalSilver, are not listed there. While a vote is open, it shows how
  many blocks of the current 26,880-block period (two weeks of 45-second
  blocks) have signaled, how many are needed (25,536, which is 95%), and
  whether the period can still reach it. It replaces the `softforks` and
  `bip9_softforks` sections of the 4.14.x `getblockchaininfo`.
- **Indexes** (BTC): compact block filters (BIP157/158) and a
  coin-statistics index, beside the transaction index. The filter index's
  checkpoint cache is sized for argentum's chain length (ARG), so repeated
  `getcfcheckpt` requests are answered from memory for the whole chain; with
  Bitcoin Core's size, most of it would go back to the database. A node
  started with `-blockfilterindex=1 -peerblockfilters=1` also serves the
  filters to other nodes (BIP157), so light wallets that use them can sync
  from it; both are off by default. On a node that still has all its blocks,
  `-txindex`, `-blockfilterindex` and `-coinstatsindex` can be turned on
  without `-reindex`: the node builds the index while it runs, and
  `getindexinfo` shows how far it has got. `-txindex` cannot be combined
  with `-prune`.
- **Transaction and block lookups** (BTC): `getrawtransaction` takes a block
  hash as a third argument and finds the transaction in that block, even
  without a transaction index, if the node still has the block. Without
  either, it finds only transactions in the mempool; the 4.14.x client also
  found transactions that still had unspent outputs. `getblock <hash> 3`
  shows, for each input, the coin it spends: its value, script and address,
  the height it was created at, and whether it was a block reward.
- **Find coins without a wallet** (BTC): `scantxoutset` searches the unspent
  coins for an address, `addr(<address>)`, or a public key, `pkh(<pubkey>)`
  or `combo(<pubkey>)`, and returns each match and their total. No wallet is
  needed. It sees only unspent coins, not past payments.
- **Mempool tools** (BTC): `testmempoolaccept` says whether this node would
  accept one or more raw transactions, and if not, why, without sending or
  storing them. Use it to check a transaction against the fee floors before
  you broadcast it. `savemempool` writes the waiting transactions to
  `mempool.dat` at any time once the node has loaded its mempool at startup,
  not only at shutdown. `importmempool` tries to add the transactions in
  such a file to the running mempool once the node has synced; import only
  files you trust.
- **Hash rate and difficulty for each algorithm** (ARG/BTC/DGB):
  `getnetworkhashps` and `getmininginfo` do not count the work of the oldest
  block in the window, which was done before the measured time began. This
  is Bitcoin Core's rule. DigiByte's per-algorithm version, which argentum
  uses, counts it, so argentum's figures are lower than DigiByte's method
  gives: one block's work less over the same time, a larger share for an
  algorithm with few blocks in the window. `getmininginfo` lists an
  estimated hash rate for each algorithm that can be mined at the next
  block, under `networkhashesps`, and `getnetworkhashps` takes an algorithm
  name as its third argument. Without a name, `getnetworkhashps` and the
  `networkhashps` field of `getmininginfo` give the rate of the algorithm
  set by `-algo` (scrypt by default), not of the whole network.
  `getdifficulty` returns an object whose `difficulties` field has one entry
  for each algorithm that can be mined at the next block, not one number,
  and `getmininginfo` and `getblockchaininfo` carry the same object in place
  of the 4.14.x `difficulty_<algo>` fields. Check any monitoring that reads
  them.
- **Address errors** (BTC/ARG): `validateaddress` says what is wrong
  with a bech32 address that does not decode (bad checksum, character,
  length or separator) and where. A mixed-case string gets the base58
  error, since a legacy address can start with "AG".
- **ZMQ notifications** (BTC): block/transaction pub notifications for
  infrastructure integration.
- **`argentum-cli -getinfo`** (BTC): one command shows a summary of the node
  and its wallet: version, blocks and headers, sync progress, connections,
  difficulty and balance. It replaces the `getinfo` RPC, which is gone.
  `argentum-cli -stdinrpcpass` reads the RPC password from standard input,
  so the password stays off the command line.
- **Limit what each RPC login can run** (BTC):
  `-rpcwhitelist=<user>:<rpc 1>,<rpc 2>` lets a login call only the listed
  commands, for example a monitoring login that may read the chain but not
  touch the wallet. Once any list is set, a login without one can call
  nothing, unless `-rpcwhitelistdefault=0` is set.
- **One config file for several networks** (BTC): `argentum.conf` can hold a
  `[regtest]` section, or lines such as `regtest.rpcport=<port>`, so each
  network keeps its own settings in one file. `includeconf=<file>` reads
  more settings from another file; it works only in the main config file,
  not on the command line or inside an included file. In the config file,
  `addnode`, `bind`, `connect`, `port`, `rpcbind`, `rpcport`, `wallet` and
  `walletdir` apply only to mainnet unless they sit in a network's section.
- **Blocks and wallets on other disks** (BTC): `-blocksdir=<dir>` keeps the
  block files in a folder you choose, for example on a large disk; the node
  puts them in a `blocks` folder that it makes inside that folder. The block
  index and the chain state stay in the data directory. `-walletdir=<dir>`
  keeps the wallets in a folder you choose; give it a full path. Both
  folders you choose must already exist. A new data directory gets a
  `wallets` folder for new wallets; a 4.14.x data directory has none, so its
  wallets stay where they are.
- **Pruning, assumevalid, and performance** (BTC): modern validation
  performance and storage options; multi-algorithm chain-index lookups are
  optimized for the multi-algo chain (fast per-algorithm ancestor walks).
  The assumed-valid block and the last checkpoint are block 7,450,000 (ARG):
  a new node does not check the signatures in the blocks on the chain that
  leads to it (`-assumevalid=0` checks them all).
- **Pruned nodes keep two days of blocks** (ARG): a node started with `-prune`
  keeps the last 3,840 blocks, two days at 45-second blocks, as the 4.14.x
  client did. It now also tells peers that it keeps them
  (NODE_NETWORK_LIMITED, BIP 159); 4.14.x pruned nodes did not advertise any
  blocks. Bitcoin keeps and serves 288 blocks, two days at 10-minute blocks.
  The `-prune` size is a target, not a cap: the last 3,840 blocks are never
  deleted, so large blocks can need far more space than the 550 MiB minimum
  (using Bitcoin's own formula, about 53 GB while blocks are limited to 10 MB,
  and about 212 GB at 40 MB once SegWit is active).
- **Qt5 GUI** (BTC/ARG): the modern graphical client, argentum-branded. The
  send screen has a "Use available balance" button, which fills in the rest
  of your spendable balance and takes the fee out of that amount. The
  transaction list can be searched by transaction ID, as well as by address
  and label.

Windows downloads are not code-signed
=====================================

The Windows installer and executables are not signed with a code-signing
certificate. Windows will warn that the publisher is unknown when you run
them. Check the download against `SHA256SUMS` before you run it.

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
