DigitalSilver — the argentum block-reward glide-path
====================================================

**A five-year plan to take argentum from ~9.6% annual inflation down to a
sub-1% perpetual tail — without gutting miner rewards overnight.**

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

The problem: 9.6% is too much
-----------------------------

argentum has paid a flat **3.0 ARG** per block since block 1,825,000. At a
45-second block target that is about 700,800 blocks a year, or ~2.1M new ARG
minted annually against a measured circulating supply of 21.97M — an
inflation rate of roughly **9.6% per year**.

For a network launched in 2013 that is unsustainable. For comparison, Dogecoin —
the best-known intentionally-inflationary coin, with no supply cap at all — runs
near **3.4% in 2026** and eases lower every year as its base grows. argentum, a
well-established chain, has been inflating at nearly three times that rate.

But deflation for its own sake is not the goal. Slashing the reward to near-zero
overnight does not make a coin scarce in any meaningful way — it just
annihilates the rewards that keep miners securing the chain, with nothing to
show for it if demand does not follow. The answer is a **measured glide-path**:
enough of a bootstrap year that nothing changes abruptly, then steady annual
steps down to a low, permanent floor.

The schedule
------------

DigitalSilver activates at **block 7,300,000** (`nDigitalSilverHeight`). From
that height the reward follows this fixed table:

| Regime      | Reward / block | Window     | Blocks    | ≈ Annual inflation\* |
|-------------|---------------:|------------|----------:|---------------------:|
| Bootstrap   |       3.00 ARG | year 0–1   |   700,800 |               ~9.5%  |
| Step 1      |       2.00 ARG | year 1–2   |   700,800 |               ~5.8%  |
| Step 2      |       1.50 ARG | year 2–3   |   700,800 |               ~4.1%  |
| Step 3      |       1.00 ARG | year 3–4   |   700,800 |               ~2.6%  |
| Step 4      |       0.50 ARG | year 4–5   |   700,800 |               ~1.3%  |
| **Floor**   |   **0.25 ARG** | year 5 →   | perpetual |       ~0.63% → 0     |

The floor begins 3,504,000 blocks after activation — five 700,800-block years —
at block **10,804,000**.

\* The reward values, the one-year bootstrap, and the four one-year steps are
fixed in consensus; the percentages are not, and simply track the circulating
supply. Each is that year's issuance divided by the supply at the start of the
year. The base is a measured figure, not an estimate: the UTXO set held
21,970,582 ARG at block 7,255,798, and the remaining blocks to activation each
pay the flat 3 ARG, giving **22,103,185 ARG at block 7,300,000**. The
45-second target gives 700,800 blocks per 365-day year.

Two deliberate design choices:

- **The bootstrap year holds the reward at 3.0 ARG — exactly what miners earn
  today.** There is no reward shock at activation. The reduction only begins a
  full year in, and then arrives in gentle, pre-announced annual steps.
- **The floor is permanent, not a cliff to zero.** From year five on, every
  block still mints 0.25 ARG (~175,200 ARG/year). Issuance never stops, so the
  chain always has a block subsidy to pay for security — but because the supply
  keeps growing underneath it, the *rate* of inflation keeps falling, trending
  toward zero without ever quite reaching it.

Terminal supply and the number 47
----------------------------------

Following the glide-path, the supply settles near **27.71M ARG** at the end of
year five. After that the 0.25 ARG floor carries it upward very slowly — about
110 years to approach the **47,000,000 ARG** ceiling (`MAX_MONEY`, a
value-range bound rather than a hard cap).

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
- **Fixed regime lengths.** On mainnet `nDsBootstrapBlocks = 700800` (the
  bootstrap year) and `nDsStepBlocks = 700800` (each step). Both come from
  consensus parameters, and the test networks scale them down so the curve can
  actually be reached: testnet uses 1,920 blocks — one testnet day at the 45s
  target, the same unit `nMinerConfirmationWindow` uses there — putting the
  floor at block 10,600, under six days in; regtest uses 4 and 2 so the whole
  boundary walk fits in a handful of blocks under test. The subsidy amounts
  never vary by network, only the regime lengths.
- **v14 nodes stay in consensus through the whole bootstrap regime.** It pays a
  flat 3.0 ARG — exactly what they already pay — so there is no divergence for
  700,800 blocks. They first fall out of consensus at the step-1 boundary
  (block 8,000,800), when the reward drops to 2.0 ARG. Nothing else forks them
  earlier: the algorithm swap that would have is parked.

See also
--------

- [argentum · why four algorithms](https://plutus47.github.io/ARG-algo-upgrade/) — the chain-data case for the algorithm side of the upgrade.
- [release-notes.md](release-notes.md) — the full v5.26.2 change list, including the staged network upgrade.
- [argentum-version-bits.md](argentum-version-bits.md) · [argentum-oddities.md](argentum-oddities.md) — the algorithm-swap mechanics.
