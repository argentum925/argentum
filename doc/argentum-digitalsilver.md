DigitalSilver — the argentum block-reward glide-path
====================================================

**A four-and-a-half-year plan to take argentum from ~9.5% annual inflation
down to a sub-1% perpetual tail — without gutting miner rewards overnight.**

> Companion reading — the chain-data case for the separate, parked algorithm
> change: **[argentum · why four algorithms](https://plutus47.github.io/ARG-algo-upgrade/)**.

DigitalSilver replaces the flat block reward with a stepped schedule that winds
inflation down on a predictable, multi-year path.

It ships **on its own**, at its own height. A separate change retires four idle
mining algorithms and admits VerusHash + Equihash (see
[argentum-version-bits.md](argentum-version-bits.md) and
[argentum-oddities.md](argentum-oddities.md) §4); that one is **parked** — it
needs mining consensus that does not exist yet, so `nVerusSwapHeight` holds a
placeholder and nothing about the active algorithm set changes. The two were
once planned as halves of a single fork; they are now independent, and the
subsidy schedule reads only its own height parameter.

The problem: 9.5% is too much
-----------------------------

argentum has paid a flat **3.0 ARG** per block since block 1,825,001. At a
45-second block target that is about 700,800 blocks a year, or ~2.1M new ARG
minted annually against a supply of 22.10M ARG at block 7,300,000 — an
inflation rate of roughly **9.5% per year**.

For a network launched in 2013 that is unsustainable. For comparison, Dogecoin —
the best-known intentionally-inflationary coin, with no supply cap at all — runs
near **3.4% in 2026** and eases lower every year as its base grows. argentum, a
well-established chain, has been inflating at nearly three times that rate.

But deflation for its own sake is not the goal. Slashing the reward to near-zero
overnight does not make a coin scarce in any meaningful way — it just
annihilates the rewards that keep miners securing the chain, with nothing to
show for it if demand does not follow. The answer is a **measured glide-path**:
a half-year bootstrap so that nothing changes abruptly, then steady steps of
about a year each down to a low, permanent floor.

The schedule
------------

DigitalSilver activates at **block 7,300,000** (`nDigitalSilverHeight`). From
that height the reward follows this fixed table:

| Regime      | Reward / block | From block     | Blocks    | ≈ Annual inflation\* |
|-------------|---------------:|---------------:|----------:|---------------------:|
| Bootstrap   |       3.00 ARG |      7,300,000 |   350,000 |               ~9.5%  |
| Step 1      |       2.00 ARG |      7,650,000 |   700,000 |               ~6.1%  |
| Step 2      |       1.50 ARG |      8,350,000 |   700,000 |               ~4.3%  |
| Step 3      |       1.00 ARG |      9,050,000 |   700,000 |               ~2.7%  |
| Step 4      |       0.50 ARG |      9,750,000 |   700,000 |               ~1.3%  |
| **Floor**   |   **0.25 ARG** | **10,450,000** | perpetual |       ~0.66% → 0     |

The floor begins 3,150,000 blocks after activation — the 350,000-block
bootstrap, then four steps of 700,000 — at block **10,450,000**: about four and
a half years at the 45-second target, around March 2031.

\* The reward values and the regime lengths (350,000 blocks of bootstrap, then
four steps of 700,000) are fixed in consensus; the percentages are not, and
simply track the supply. Each is a year's issuance at that reward divided by
the supply at the start of the regime. The base is measured, not estimated:
**22,103,778 ARG had been minted before block 7,300,000**, about 593 of them
unspendable (the coin-statistics index's count at block 7,293,809, plus each
later block's coinbase less its fees, read from the chain: every one of those
blocks minted exactly 3 ARG). The 45-second target gives 700,800 blocks per
365-day year. Blocks have often come slower than that (about 71 seconds on
average from 2022 to 2026), which stretches every regime in calendar time.

Two deliberate design choices:

- **The bootstrap holds the reward at 3.0 ARG — exactly what miners earn
  today.** There is no reward shock at activation. The reduction begins at
  block 7,650,000, half a year in, and then arrives in gentle, pre-announced
  steps of about a year.
- **The floor is permanent, not a cliff to zero.** From block 10,450,000 on,
  every block still mints 0.25 ARG (~175,200 ARG a year at the 45-second
  target). Issuance never stops, so the chain always has a block subsidy to
  pay for security — but because the supply keeps growing underneath it, the
  *rate* of inflation keeps falling, trending toward zero without ever quite
  reaching it.

Terminal supply and the number 47
----------------------------------

Following the glide-path, the supply settles near **26.65M ARG** when the floor
begins. After that the 0.25 ARG floor carries it upward very slowly — about
116 years at the 45-second target to approach the **47,000,000 ARG** ceiling
(`MAX_MONEY`, a value-range bound rather than a hard cap).

That ceiling is not arbitrary. **argentum** is Latin for silver — the source of
silver's chemical symbol, **Ag** — and silver's atomic number is **47**. A coin
named for silver, capped at 47 million: the metal is written into the money
supply.

How it works in consensus
-------------------------

The schedule lives in `GetDigitalSilverSubsidy()` (`src/validation.cpp`), gated
by `GetBlockSubsidy()`:

- **Inert below the fork.** Below `nDigitalSilverHeight` the entire historical
  chain replays under the original subsidy rules, byte-for-byte. The new
  schedule cannot affect a single existing block.
- **Fixed regime lengths.** On mainnet `nDsBootstrapBlocks = 350000` (the
  bootstrap, half a year) and `nDsStepBlocks = 700000` (each step, about a
  year). Both come from consensus parameters, and the test networks scale them
  down so the curve can actually be reached: testnet uses 1,920 blocks — one
  testnet day at the 45s target, the same unit `nMinerConfirmationWindow` uses
  there — putting the floor at block 10,600, under six days in; regtest uses 4
  and 2 so the whole boundary walk fits in a handful of blocks under test. The
  subsidy amounts never vary by network, only the regime lengths.
- **v14 nodes stay in consensus through the whole bootstrap regime.** It pays a
  flat 3.0 ARG — exactly what they already pay — so there is no divergence for
  350,000 blocks. They first fall out of consensus at the step-1 boundary
  (block 7,650,000), when the reward drops to 2.0 ARG; from the same block a
  block whose algorithm field holds no assigned value is refused
  (`nStrictAlgoFieldHeight`). Nothing else forks them earlier: the algorithm
  swap that would have is parked.

See also
--------

- [argentum · why four algorithms](https://plutus47.github.io/ARG-algo-upgrade/) — the chain-data case for the algorithm side of the upgrade.
- [release-notes.md](release-notes.md) — the full v5.26.2 change list, including the staged network upgrade.
- [argentum-version-bits.md](argentum-version-bits.md) · [argentum-oddities.md](argentum-oddities.md) — the algorithm-swap mechanics.
