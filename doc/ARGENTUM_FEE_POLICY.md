# argentum* Fee Policy

> **argentum\*** is a working name; the final product name is not yet decided.

argentum uses Bitcoin's **fee-per-kilo-virtual-byte** model: the fee for a
transaction is `feerate × vsize ÷ 1000` (`CFeeRate::GetFee`,
`src/policy/feerate.cpp`). Fees are **purely rate-based — there is no absolute
minimum fee.**

## Fee constants (verified from source)

Values are satoshis per kvB unless noted. 1 ARG = 100,000,000 sat.

| Constant | Value (sat/kvB) | ARG/kvB | Source | Purpose |
|---|---|---|---|---|
| `DEFAULT_MIN_RELAY_TX_FEE` | 1,000 | 0.00001 | `policy/policy.h` | Network relay minimum |
| `DUST_RELAY_TX_FEE` | 1,000 | 0.00001 | `policy/policy.h` | Dust output threshold |
| `DEFAULT_BLOCK_MIN_TX_FEE` | 1,000 | 0.00001 | `policy/policy.h` | Block-template minimum |
| `DEFAULT_INCREMENTAL_RELAY_FEE` | 1,000 | 0.00001 | `policy/policy.h` | Mempool/RBF relay increment |
| `DEFAULT_TRANSACTION_MINFEE` | 1,000 | 0.00001 | `wallet/wallet.h` | Wallet minimum (`-mintxfee`) |
| `WALLET_INCREMENTAL_RELAY_FEE` | 5,000 | 0.00005 | `wallet/wallet.h` | Wallet RBF bump increment |
| `DEFAULT_FALLBACK_FEE` | 10,000 | 0.0001 | `wallet/wallet.h` | Used when fee estimation has no data |
| `DEFAULT_DISCARD_FEE` | 10,000 | 0.0001 | `wallet/wallet.h` | Change-discard threshold |
| `DEFAULT_PAY_TX_FEE` | 0 | 0 | `wallet/wallet.h` | No fixed pay-fee (use estimation) |
| `DEFAULT_TRANSACTION_MAXFEE` | 1,000,000 | **0.01 ARG** | `wallet/wallet.h` | Wallet max-fee safety cap (`COIN/100`) |

## Policy decisions

argentum is based on DigiByte Core v8.26.2, which ships **inflated** fees
(100×–10,000× Bitcoin) and explored an absolute-minimum fee (~0.1 DGB) for spam
protection, justified by DigiByte's much larger coin supply. **argentum does not
follow that approach:**

- **Low, standard-Bitcoin fees.** Every fee constant was reverted to the
  v14 / Bitcoin defaults — i.e. what the original argentum network
  actually relayed and mined (reversion commit `fc01d55d31`).
- **No absolute minimum fee.** Enforcement is purely rate-based; there is no
  `ABSOLUTE_MIN_TX_FEE` constant or check anywhere.
- **No coin-age priority / free transactions.** Priority relay was removed (as
  in modern Bitcoin Core and DigiByte).
- **Tighter wallet max-fee cap.** `DEFAULT_TRANSACTION_MAXFEE` is **0.01 ARG**
  (vs 0.1 in v14/Bitcoin, and 100 in DigiByte) — a deliberate, tighter
  guard against accidental fee overpayment.

## Worked example

At the relay/wallet minimum (1,000 sat/kvB = 0.00001 ARG/kvB):

| Tx size | Fee |
|---|---|
| 200 vB | 0.000002 ARG |
| 1,000 vB (1 kvB) | 0.00001 ARG |
| 2,500 vB | 0.000025 ARG |

There is no floor below the rate-based amount; a smaller transaction simply pays
proportionally less.

## Forward note — Sterling stablecoin

These parameters cover ordinary argentum (ARG) transactions only. When the
**Sterling** stablecoin (DigiDollar) feature goes live, its mint/redeem
transactions may warrant their own fee treatment — DigiByte's DigiDollar work
includes a dedicated stablecoin fee floor and redemption-fee hardening. **Revisit
this policy at that time.**
