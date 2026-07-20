DigitalSilver — the argentum block-reward glide-path
====================================================

**A five-year plan to take argentum from ~9.6% annual inflation down to a
sub-1% perpetual tail — without gutting miner rewards overnight.**

> Companion reading — the chain-data case for the algorithm side of the same
> network upgrade: **[argentum · why four algorithms](https://plutus47.github.io/ARG-algo-upgrade/)**.

DigitalSilver is the economic half of the argentum network upgrade. The other
half retires four idle mining algorithms and admits VerusHash + Equihash (see
[argentum-version-bits.md](argentum-version-bits.md) and
[argentum-oddities.md](argentum-oddities.md) §4); DigitalSilver replaces the
flat block reward with a stepped schedule that winds inflation down on a
predictable, multi-year path.

The problem: 9.6% is too much
-----------------------------

argentum has paid a flat **3.0 ARG** per block since block 1,825,000. At a
45-second block target that is about 700,800 blocks a year, or ~2.1M new ARG
minted annually against a circulating supply near 21.8M — an inflation rate of
roughly **9.6% per year**.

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

DigitalSilver activates at a single announced height (`nDigitalSilverHeight`,
set equal to the algo-swap height `nVerusSwapHeight` — one network upgrade, one
fork). From that height the reward follows this fixed table:

| Regime      | Reward / block | Window     | Blocks    | ≈ Annual inflation\* |
|-------------|---------------:|------------|----------:|---------------------:|
| Bootstrap   |       3.00 ARG | year 0–1   |   700,800 |               ~9.6%  |
| Step 1      |       2.00 ARG | year 1–2   |   700,800 |               ~5.9%  |
| Step 2      |       1.50 ARG | year 2–3   |   700,800 |               ~4.2%  |
| Step 3      |       1.00 ARG | year 3–4   |   700,800 |               ~2.7%  |
| Step 4      |       0.50 ARG | year 4–5   |   700,800 |               ~1.3%  |
| **Floor**   |   **0.25 ARG** | year 5 →   | perpetual |        ~0.6% → 0     |

\* The reward values, the one-year bootstrap, and the four one-year steps are
fixed in consensus. The percentages are approximate and simply track whatever
the circulating supply is when the fork activates — the figures above assume
activation near today's supply (~21.8M ARG).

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

Following the glide-path, the supply settles near **27.41M ARG** at the end of
year five. After that the 0.25 ARG floor carries it upward very slowly — on the
order of a century to approach the **47,000,000 ARG** ceiling
(`MAX_MONEY`, a value-range bound rather than a hard cap).

That ceiling is not arbitrary. **argentum** is Latin for silver — the source of
silver's chemical symbol, **Ag** — and silver's atomic number is **47**. A coin
named for silver, capped at 47 million: the metal is written into the money
supply.

How it works in consensus
-------------------------

The schedule lives in `GetDigitalSilverSubsidy()` (`src/validation.cpp`), gated
by `GetBlockSubsidy()`:

- **Inert below the fork.** On mainnet `nDigitalSilverHeight` is the placeholder
  `0x7FFFFFFF` until a height is announced, so the entire historical chain
  replays under the original subsidy rules, byte-for-byte. The new schedule
  cannot affect a single existing block.
- **Fixed regime lengths.** `nDsBootstrapBlocks = 700800` (the bootstrap year)
  and `nDsStepBlocks = 700800` (each step) come from consensus parameters;
  regtest scales them down so the boundary can be walked in a handful of blocks
  under test.
- **v14 peers are unaffected until activation.** Like every staged change in
  this release, DigitalSilver does nothing until its announced height — it never
  activates silently.

See also
--------

- [argentum · why four algorithms](https://plutus47.github.io/ARG-algo-upgrade/) — the chain-data case for the algorithm side of the upgrade.
- [release-notes.md](release-notes.md) — the full v5.26.2 change list, including the staged network upgrade.
- [argentum-version-bits.md](argentum-version-bits.md) · [argentum-oddities.md](argentum-oddities.md) — the algorithm-swap mechanics.
