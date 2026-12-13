# argentum Fee Policy

argentum uses Bitcoin's **fee-per-kilo-virtual-byte** model: the fee for a
transaction is `feerate × vsize ÷ 1000` (`CFeeRate::GetFee`,
`src/policy/feerate.cpp`). Fees are **purely rate-based — there is no absolute
minimum fee.**

> ⚠️ **All values below are PROVISIONAL launch-protective placeholders** (launch fee
> bundle). They are deliberately set high to price out spam while the coin's
> market value is low, and will be **lowered when economic incentive demands**
> (real fee pressure, micro-payment demand). Every one of them is relay/wallet
> **policy** — changing them requires no fork and no coordination. Do not treat
> them as design truths.

## Fee constants (verified from source)

Values are satoshis per kvB unless noted. 1 ARG = 100,000,000 sat.

| Constant | Value (sat/kvB) | ARG/kvB | Source | Purpose |
|---|---|---|---|---|
| `DEFAULT_MIN_RELAY_TX_FEE` | 200,000 | 0.002 | `policy/policy.h` | Network relay floor — the price of blockspace |
| `DUST_RELAY_TX_FEE` | 1,000,000 | 0.01 | `policy/policy.h` | Dust output threshold (5× floor) |
| `DEFAULT_BLOCK_MIN_TX_FEE` | 200,000 | 0.002 | `policy/policy.h` | Block-template minimum (aligned with floor) |
| `DEFAULT_INCREMENTAL_RELAY_FEE` | 200,000 | 0.002 | `policy/policy.h` | Mempool-limiting relay increment / eviction-ratchet step |
| `DEFAULT_TRANSACTION_MINFEE` | 200,000 | 0.002 | `wallet/wallet.h` | Wallet minimum (`-mintxfee`, aligned with floor) |
| `DEFAULT_FALLBACK_FEE` | 200,000 | 0.002 | `wallet/wallet.h` | Used when fee estimation has no data — **= the floor**: on a low-traffic chain the estimator is normally empty, so this IS the rate default wallets pay (non-zero = enabled on all nets) |
| `DEFAULT_DISCARD_FEE` | 1,000,000 | 0.01 | `wallet/wallet.h` | Change-discard threshold (= dust relay rate, which `GetDiscardRate` floors it at anyway) |
| `DEFAULT_CONSOLIDATE_FEERATE` | 200,000 | 0.002 | `wallet/wallet.h` | Max feerate at which UTXO consolidation is attempted (= floor, so consolidation stays subsidized in the expected low-fee state) |
| `DEFAULT_PAY_TX_FEE` | 0 | 0 | `wallet/wallet.h` | No fixed pay-fee (use estimation/fallback) |
| `DEFAULT_TRANSACTION_MAXFEE` | 50,000,000 sat total | **0.5 ARG** | `wallet/wallet.h` | Wallet absolute max-fee cap (`COIN/2`); clears a max-standard 100 kvB tx at **every** default rate the wallet can pay — floor and fallback are both 0.002/kvB → 0.2 ARG, 2.5× headroom |
| `DEFAULT_MAX_RAW_TX_FEE_RATE` | 50,000,000 | 0.5 | `node/transaction.h` | Absurd-feerate ceiling for `sendrawtransaction`/GUI broadcast — kept **equal to `DEFAULT_TRANSACTION_MAXFEE`** like upstream (the GUI PSBT path applies `GetFeePerK()` as an absolute cap, so equality keeps GUI and wallet caps coherent) |
| `CHANGE_LOWER` / `CHANGE_UPPER` | 500,000 / 10,000,000 sat | 0.005 / 0.1 | `wallet/coinselection.h` | Target band for change outputs — rescaled so the lower bound clears worst-case change viability (dust at the discard rate, 182,000–364,000 sat); change targeted below viability would be silently burned to fee |

## Policy decisions

- **Launch-protective floor (anti-spam).** The relay floor is the sole deterrent
  against non-miner block-filling: at 200,000 sat/kvB, saturating one block
  (max vsize 10,000 kvB = `MAX_BLOCK_WEIGHT` 40,000,000 ÷ 4) costs ~20 ARG
  in fees (paid to miners), ~38,400 ARG/day sustained at 45 s spacing.
  Sustained mempool flooding additionally triggers the built-in eviction ratchet
  (`TrimToSize` → rolling minimum = evicted rate + incremental, 12 h half-life),
  so above-throughput spam bids against itself. Deterrence in real terms scales
  automatically with the coin's price.
- **Dust prices UTXO permanence, not blockspace.** `DUST_RELAY_TX_FEE` at 5× the
  floor forces every spendable output to carry meaningful value, defending the
  chainstate DB against forever-outputs. At 1,000,000 sat/kvB the thresholds
  are: **P2PKH < 182,000 sat**, **P2WPKH < 98,000 sat**, `OP_RETURN` exempt.
  Empirically (full-chain scan, 4 eras) real argentum usage has a de-facto
  ~0.01 ARG output floor, so this flags ≲0.03 % of historical-pattern outputs.
- **No absolute minimum fee.** Enforcement is purely rate-based; there is no
  `ABSOLUTE_MIN_TX_FEE` constant or check anywhere. (DigiByte upstream explored
  one; argentum does not follow it.)
- **No coin-age priority / free transactions.** Priority relay was removed (as
  in modern Bitcoin Core and DigiByte).
- **Nothing honest may get stuck.** The wallet cannot underpay the floor by
  default; fallback is enabled on all nets (non-zero) **and equals the floor**,
  so sends — including a max-standard 100 kvB consolidation (0.2 ARG, under the
  0.5 cap) — work even with an empty fee estimator, which is the normal state on
  a low-traffic chain; a hand-set below-floor fee fails loudly at the sender's
  own node; CPFP remains the fee-bump path. (Note the fallback must equal — not
  exceed — the floor: a fallback well above the floor makes a large default-wallet
  consolidation exceed the total-fee cap and be refused.)
- **Overpayment guards scale with the floor.** The wallet total-fee cap is
  0.5 ARG (a max-standard 100 kvB transaction at the floor already costs
  0.2 ARG) and the raw-broadcast feerate ceiling equals it at 0.5 ARG/kvB —
  both overridable per call/wallet.

## Worked example

At the relay/wallet floor (200,000 sat/kvB = 0.002 ARG/kvB):

| Tx size | Fee |
|---|---|
| 226 vB (typical payment, 1-in 2-out P2PKH) | 0.000452 ARG |
| 141 vB (1-in 2-out P2WPKH / segwit) | 0.000282 ARG |
| ~498 vB (1 input, 10 outputs, P2PKH) | ~0.001 ARG |
| 1,000 vB (1 kvB) | 0.002 ARG |
| 2,500 vB | 0.005 ARG |
| 100,000 vB (`MAX_STANDARD_TX_WEIGHT`, the max **relay-standard** size) | 0.2 ARG |

A transaction has no fixed size — it scales with its inputs and outputs (~0.000002 ARG
per vByte at the floor), so the 226 vB figure is just the common 1-in-2-out case. There is
no floor below the rate-based amount; a smaller transaction simply pays proportionally less.
`MAX_STANDARD_TX_WEIGHT` (400,000 weight = 100,000 vB) is a **relay-policy** cap — a larger
tx is non-standard (`tx-size`), not a consensus-invalid one.

## Mining pools & batched payouts

The floor is **relay/mempool policy, not a mining rule** — a miner who includes a
transaction *collects* its fee; miners never pay a floor to mine. So pools are largely
outside the fee-floor's reach:

- **Coinbase (block reward) is exempt.** It is created inside the block and never relayed
  through a mempool, so no relay fee ever touches a pool's reward output.
- **Payout transactions do pay the floor**, like any ordinary transaction (a pool
  distributing earnings is typically 1–few inputs → many outputs). But **batching amortises
  it to nothing**: a 1,000-output P2PKH payout is ~34 kvB → ~0.068 ARG total, i.e.
  **~0.00007 ARG per recipient**.
- **The binding constraint on payouts is dust, not the floor.** Each output must clear the
  dust threshold — P2PKH < 182,000 sat (0.00182 ARG) or P2WPKH < 98,000 sat (0.00098 ARG)
  is non-standard and rejected — so a pool must let a miner's balance accumulate to at least
  that before paying. This coincides with the minimum-payout thresholds pools already run.
- **`DEFAULT_BLOCK_MIN_TX_FEE` (200,000, = the relay floor)** is what a pool's node uses to
  select transactions for a block template; it is overridable per-pool via `-blockmintxfee`.
  Because it equals the relay floor, everything that relays is includable — the pool never
  loses fee income to it.

Net effect: pools collect fees rather than pay them, their payouts cost a negligible
per-recipient amount, and the only real limit is the dust threshold setting a sensible
minimum payout — all of which loosens further whenever the launch-protective values are
lowered.

## How these values are tested

Two functional tests exercise the shipped values above:

- `test/functional/mempool_fee_floor.py` — rejection and acceptance at the relay
  floor, the P2PKH dust boundary (181,999 sat rejected, 182,000 accepted), the
  broadcast ceiling, runtime overrides, the eviction ratchet, the wallet paying
  the fallback rate, and the wallet guard that refuses a rate below the floor.
- `test/functional/mempool_dust.py` — sweeps the dust rate across ten configured rates
  from 0 to 5,000,000 sat/kvB, then the shipped 1,000,000 sat/kvB, run last
  and unoverridden, so a wrong default cannot hide behind a configured one.

`src/test/transaction_tests.cpp` checks the dust thresholds at the shipped dust
rate.

**Most other tests deliberately do not use these values.** Of the 310
functional tests, 38 override a shipped floor through `extra_args`: 36 pin one
BELOW its shipped value, 5 pin one above, and three do both. Their fee
arithmetic was written upstream, against far lower floors, and rewriting every
amount and expected value would be a large change with no gain — the shipped
values are covered by the tests above. A few pin low for a reason of their
own: `mempool_limit.py` needs a large low-fee pool to exercise mempool
trimming.

The functional harness writes `fallbackfee` into every node's config
(`test/functional/test_framework/util.py`). It used to write upstream's
`0.0002` — a tenth of the shipped value — so every test ran at a fallback rate
no real node uses. Upstream needs that line because Bitcoin ships the fallback
DISABLED (`DEFAULT_FALLBACK_FEE = 0`) and its tests must switch it on; argentum
enables it by default, so the line now writes argentum's own `0.002`.

When you change a value in the table above, the tests above are what must be
re-run. A test that pins its own floors will not notice.

## Forward note — Sterling stablecoin

These parameters cover ordinary argentum (ARG) transactions only. When the
**Sterling** stablecoin (DigiDollar) feature goes live, its mint/redeem
transactions may warrant their own fee treatment — DigiByte's DigiDollar work
includes a dedicated stablecoin fee floor and redemption-fee hardening. **Revisit
this policy at that time.**
