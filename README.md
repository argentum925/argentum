
argentum integration/staging tree
=====================================

<div align="center">

### 🪙 [DigitalSilver](doc/argentum-digitalsilver.md) &nbsp;·&nbsp; 📄 [Release notes](doc/argentum-release-notes/release-notes-5.26.2.md) &nbsp;·&nbsp; ⚙️ [Why four algorithms](https://plutus47.github.io/ARG-algo-upgrade/)

*The block-reward glide-path &nbsp;·&nbsp; the full v5.26.2 change list &nbsp;·&nbsp; the chain-data case for the network upgrade*

</div>

> **Miners and pools: action needed before block 7,650,000.** From that block, a
> block whose version starts with `23df` is refused. Your block version must start
> with `24a3`. Check one of your recent blocks now. Details:
> [doc/argentum-version-bits.md](doc/argentum-version-bits.md).


What is argentum?
---------------------

argentum connects to the argentum peer-to-peer network to download and fully
validate blocks and transactions. It also includes a wallet and graphical user
interface, which can be optionally built.

Further information about argentum is available in the [doc folder](/doc).

## About argentum

argentum (ARG) is a proof-of-work cryptocurrency originally launched in 2013. It
uses multiple independent mining algorithms and supports merge-mining (AuxPoW),
and has been re-based onto a modern Bitcoin Core codebase.

## argentum FAQ

**Launch**: 2013

**Ticker Symbol**: ARG

**Brand colors**: red `#9e141a` · silver `#C3C7C7`

**Blockchain Type**: Public, decentralized, UTXO-based, multi-algorithm proof-of-work

**Genesis headline**: "Edward Snowden says he's behind NSA leaks - CNN - June 10 2013"

**Maximum value per amount** (`MAX_MONEY`): 47,000,000 ARG. This bounds a single
value; it is not a total-supply cap.

**Block reward**: 3 ARG (since block 1,825,001)

**Block target**: 45 seconds

**Mining algorithms**: Six independent algorithms — SHA256D, Scrypt, Lyra2RE2,
Groestl, Argon2d and Yescrypt. The default mining algorithm is Scrypt.

**Merge-mining (AuxPoW)**: Supported on the SHA256D and Scrypt algorithms.

Mining is spread across six independent algorithms, so no single class of mining
hardware controls block production.

## What's new in argentum v5

The v5 client carries the argentum network onto a current Bitcoin Core (v26-era)
codebase — roughly nine years of protocol, wallet, and node development over the
legacy 4.14.x client. Highlights:

- **Modern node**: headers-first sync with strict anti-DoS, compact block relay,
  encrypted v2 (BIP324) P2P transport, Tor v3 / I2P / CJDNS support.
- **Modern wallet**: new wallets are descriptor wallets backed by SQLite —
  replacing v14's Berkeley DB `wallet.dat` — plus PSBT, hardware-wallet
  signing and HD keys. Existing legacy wallets still open and work, so
  migrating is not required yet; `migratewallet` converts them, and that
  path is verified against real v14 wallets. A wallet created or migrated
  here does not open in the 4.14.x client.
- **Privacy relay**: Dandelion++ transaction forwarding, on by default.
- **First-seen mempool**: replace-by-fee (RBF) removed from the code entirely.
- **Proof-of-work checked at every height**, including full validation of the
  historical mis-stamped window (see `doc/argentum-pow-verification.md`).
- **SegWit ships enabled for signalling** (bit 3): argentum blocks signal
  readiness by default, and it activates once 95% of miners signal. No timeout.
  **Taproot** (bit 4) signals alongside it and activates together.
- **The algorithm swap is designed, and PARKED until further notice.** It needs
  mining consensus that does not exist yet. No height is set:
  `nVerusSwapHeight` holds a placeholder, so nothing activates and the two
  upgrade algorithms are not mineable. If and when it is scheduled, the four
  algorithms that could not sustain year-round miner presence retire and
  VerusHash and Equihash (144,5) join SHA256D and Scrypt. The chain data behind
  the four-algorithm decision is at
  [Why four algorithms](https://plutus47.github.io/ARG-algo-upgrade/).
- **DigitalSilver activates at block 7,300,000**, independently of the swap
  above: the block subsidy leaves the flat 3 ARG for a stepped glide-path,
  stepping down first at block 7,650,000, to a perpetual 0.25 ARG floor at
  block 10,450,000, about four and a half years later at the 45-second target.
  That takes annual inflation from ~9.5% at activation to ~0.66% at the floor,
  and lower every year after. The bootstrap regime pays the same 3 ARG miners
  earn today, so there is no reward shock at activation. Full schedule in
  [doc/argentum-digitalsilver.md](doc/argentum-digitalsilver.md).
- **Strict chain ID from block 7,650,000**: from the first step-down, every
  block except a version-1 block must carry argentum's chain ID, `0x24A3`, in
  its version. Miners whose software writes the block version itself must
  check it before then; see
  [doc/argentum-version-bits.md](doc/argentum-version-bits.md).
- **Consensus cleanup** (BIP53/54): at a dedicated activation height, not yet
  scheduled, 64-byte
  transactions (which enable forged SPV inclusion proofs) and transactions
  with more than 2500 legacy signature operations (a validation-DoS vector)
  become invalid. No existing coins are affected.

The complete feature list is in
[doc/argentum-release-notes/release-notes-5.26.2.md](doc/argentum-release-notes/release-notes-5.26.2.md).

Built on
--------

argentum builds on the work of several open-source projects:

- **Bitcoin Core** — the base node and protocol.
- **DigiByte Core** — the multi-algorithm proof-of-work base argentum is derived from.
- **Namecoin Core** — the merged-mining (AuxPoW) implementation.
- **Bitcoin Gold** — the Equihash (144,5) proof-of-work.
- **Verus** — the VerusHash proof-of-work.

License
-------

argentum is released under the terms of the MIT license. See [COPYING](COPYING) for more
information or see https://opensource.org/licenses/MIT.

Development Process
-------------------

The `master` branch is regularly built (see `doc/build-*.md` for instructions) and tested, but it is not guaranteed to be
completely stable. [Tags](https://github.com/argentum925/argentum/tags) are created
regularly from release branches to indicate new official, stable release versions of argentum.

The contribution workflow is described in [CONTRIBUTING.md](CONTRIBUTING.md)
and useful hints for developers can be found in [doc/developer-notes.md](doc/developer-notes.md).

argentum v5 was developed with AI assistance (Claude, by Anthropic).

Testing
-------

Testing and code review is the bottleneck for development; we get more pull
requests than we can review and test on short notice. Please be patient and help out by testing
other people's pull requests, and remember this is a security-critical project where any mistake might cost people
lots of money.

### Automated Testing

Developers are strongly encouraged to write [unit tests](src/test/README.md) for new code, and to
submit new unit tests for old code. Unit tests can be compiled and run
(assuming they weren't disabled in configure) with: `make check`. Further details on running
and extending unit tests can be found in [/src/test/README.md](/src/test/README.md).

There are also [regression and integration tests](/test), written
in Python.
These tests can be run (if the [test dependencies](/test) are installed) with: `test/functional/test_runner.py`

The CI (Continuous Integration) systems make sure that every pull request is built for Linux and macOS,
and that unit/sanity tests are run automatically.

### Manual Quality Assurance (QA) Testing

Changes should be tested by somebody other than the developer who wrote the
code. This is especially important for large or high-risk changes. It is useful
to add a test plan to the pull request description if testing the changes is
not straightforward.

Translations
------------

Translation infrastructure (e.g. a Transifex project) is not yet set up for argentum. Until it
is, translation contributions can be submitted directly as GitHub pull requests against this
repository.
