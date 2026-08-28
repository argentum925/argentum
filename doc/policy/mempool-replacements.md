# Mempool Replacements

## argentum: there are none — first-seen-final

argentum has **removed replace-by-fee (BIP125/RBF) entirely**. The mempool is
**first-seen-final**: a transaction that spends any input already spent by an
in-mempool transaction is rejected outright (`txn-mempool-conflict`), regardless
of its fees or `nSequence` values. There is no opt-in signaling, no
`-mempoolfullrbf` option, no `bumpfee` RPC, and no replacement code path.

A first-seen transaction can only leave the mempool by being:

1. **mined** into a block,
2. **evicted by a block-conflict** — a block containing a *different* spend of
   one of its inputs is connected (`MemPoolRemovalReason::CONFLICT`),
3. **expired** (default 336 hours),
4. **evicted by mempool size limiting** (lowest descendant-feerate first), or
5. **removed during a reorg** — after blocks are disconnected, a transaction is
   removed with its descendants if it is no longer final, its sequence locks are
   not met, it spends a coinbase output that is now immature (or, as a coinbase
   spender, an output that is now spent), or it depends on a disconnected-block
   transaction that is not re-added (`MemPoolRemovalReason::REORG`); a
   transaction whose ancestor count or size now exceeds the limits is removed
   too (`MemPoolRemovalReason::SIZELIMIT`).

*Rationale*: replace-by-fee is what destroyed the usability of 0-conf payments
on Bitcoin. argentum's block capacity (10 MB base) and low uniform relay floor
mean transactions do not compete for block space, so the one legitimate use of
RBF — un-sticking a low-fee transaction — does not apply. Fee-bumping a stuck
*chain* remains possible via CPFP (child-pays-for-parent): block assembly is
ancestor-feerate-based, and the wallet's coin selection accounts for bumping
the unconfirmed ancestors it spends.

## History

* Opt-in replace-by-fee (BIP125) existed in the Bitcoin/DigiByte lineage this
  codebase derives from (opt-in RBF as of v0.12, full-RBF option as of v24).
  DigiByte disabled RBF in its GUI/wallet defaults but retained the mempool
  replacement path.
* argentum removed the replacement path and every RBF surface (mempool policy,
  wallet, RPC, GUI, tx utility) at the network upgrade (2026), enforcing first-seen-final.
