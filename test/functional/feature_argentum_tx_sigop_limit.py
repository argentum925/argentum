#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum per-transaction legacy sigop cap (BIP54) — P2P ACCEPT + REJECT across the upgrade height.

arg: from the consensus-cleanup height (nConsensusCleanupHeight), a transaction whose potentially-executed
legacy sigop count exceeds MAX_TX_LEGACY_SIGOPS (2500) is consensus-invalid (`bad-txns-legacy-sigops`).
Legacy signature hashing is quadratic in transaction size, so this bounds the worst-case single-tx
validation cost that the per-BLOCK sigop cap alone leaves open. This test proves the rule in BOTH
directions over the real P2P stack, plus its boundary and its height gate.

Sigop-dense outputs: a bare `OP_0 OP_0 OP_CHECKMULTISIG` scriptPubKey counts 20 legacy sigops (accurate
BIP16 counting: the CHECKMULTISIG is not preceded by OP_1..OP_16, so it counts as MAX_PUBKEYS_PER_MULTISIG
= 20) and is spendable with a single empty-dummy `OP_0` scriptSig (a 0-of-0 multisig, NULLDUMMY-clean).
So a transaction spending N such outputs has 20*N legacy sigops: 125 -> 2500 (at the cap, accepted),
126 -> 2520 (over the cap, rejected).

The rule is enforced two ways (Bitcoin Core master relay policy + the consensus soft fork):
  * RELAY FILTER (always-on, non-punishing): an over-cap tx is NON-STANDARD for relay
    (`bad-txns-nonstandard-inputs`, result TX_INPUTS_NOT_STANDARD), so it never enters the mempool or a
    block template -- independent of the activation height, and WITHOUT punishing the relaying peer.
  * NO-BAN: a P2P peer that relays an over-cap tx to a pre-activation node is NOT discouraged/disconnected
    (the reject is standardness, not consensus) -- proving upgraded nodes won't partition legacy peers.
  * LIVENESS: with the over-cap tx kept out of the mempool, a block template still builds (no mining halt).
  * INERT BELOW H (on the wire): the honest node ACCEPTS an over-cap block at height H-1 during
    headers-first IBD -- the CONSENSUS rule is off below its upgrade height.
  * EXACT HEIGHT BOUNDARY: an over-cap block at EXACTLY H is rejected (`bad-txns-legacy-sigops`) -- the
    gate is `>=` (active AT H), which a `>` off-by-one would wrongly accept.
  * P2P REJECT (adversarial): the honest node rejects the over-cap block over the wire, does not adopt
    it, and disconnects the rogue (Misbehaving 100). The exact 2500/2501 count boundary is proven in the
    unit test transaction_tests/bip54_legacy_sigops.
"""

from test_framework.messages import COIN, COutPoint, CTransaction, CTxIn, CTxOut, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.script import CScript, OP_0, OP_CHECKMULTISIG, OP_RETURN
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error
from test_framework.wallet import MiniWallet, MiniWalletMode

# 0-of-0 bare multisig: 20 accurate legacy sigops, spendable with scriptSig OP_0 (empty dummy).
SIGOP_SPK = CScript([OP_0, OP_0, OP_CHECKMULTISIG])
SIGOPS_PER_INPUT = 20
CAP = 2500                      # MAX_TX_LEGACY_SIGOPS
AT_CAP_INPUTS = CAP // SIGOPS_PER_INPUT           # 125 -> exactly 2500
OVER_CAP_INPUTS = AT_CAP_INPUTS + 1               # 126 -> 2520
ROGUE_H = 100000                # rogue: rule inert throughout
HONEST_H = 150                  # honest: rule enforced from here


class TxSigopLimitTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        # Rogue runs with standardness ON (-acceptnonstdtxn=0) so the always-on BIP54 relay filter is
        # active there; its consensus cleanup height is far away so its CONSENSUS rule stays inert.
        self.extra_args = [[f"-consensuscleanupheight={ROGUE_H}", "-acceptnonstdtxn=0", "-dandelion=0"],
                           [f"-consensuscleanupheight={HONEST_H}", "-dandelion=0"]]

    def setup_network(self):
        # Start disconnected so the rogue builds the whole chain in isolation; the honest node
        # then headers-first-IBDs it (the receive path under test).
        self.setup_nodes()

    def fund_sigop_outputs(self, wallet, node, n_outputs):
        """Create n_outputs sigop-dense UTXOs via a funding tx mined into a block; return their outpoints."""
        utxo = wallet.get_utxo()
        tx = CTransaction()
        tx.vin = [CTxIn(COutPoint(int(utxo["txid"], 16), utxo["vout"]))]
        value_each = 10000
        tx.vout = [CTxOut(value_each, SIGOP_SPK) for _ in range(n_outputs)]
        change = int(utxo["value"] * COIN) - value_each * n_outputs - 100000  # leave fee
        tx.vout.append(CTxOut(change, wallet.get_scriptPubKey()))
        wallet.sign_tx(tx)
        txid = node.generateblock(output=wallet.get_descriptor(), transactions=[tx.serialize().hex()],
                                  invalid_call=False)["hash"]
        block = node.getblock(txid, 2)
        funding_txid = block["tx"][1]["txid"]
        return [COutPoint(int(funding_txid, 16), i) for i in range(n_outputs)]

    def spend_tx(self, outpoints):
        """A tx spending the given 0-of-0 multisig outpoints (each scriptSig = OP_0 empty dummy)."""
        tx = CTransaction()
        tx.vin = [CTxIn(op, CScript([OP_0])) for op in outpoints]
        tx.vout = [CTxOut(0, CScript([OP_RETURN, b"\x01"]))]
        return tx

    def run_test(self):
        rogue, honest = self.nodes
        wallet = MiniWallet(rogue, mode=MiniWalletMode.RAW_OP_TRUE)
        self.generate(wallet, 120, sync_fun=self.no_op)   # mature coins (regtest maturity 100)

        # --- RELAY FILTER + LIVENESS (always-on, non-punishing) ---
        # The rogue runs with standardness ON and its CONSENSUS rule inert (height far away), so an
        # over-cap tx is rejected by the relay FILTER (TX_INPUTS_NOT_STANDARD / bad-txns-nonstandard-inputs),
        # never the consensus path -- and it never enters the mempool, so a block template still builds.
        self.log.info("relay: over-cap tx rejected as non-standard (non-punishing); mining stays live")
        mp_ops = self.fund_sigop_outputs(wallet, rogue, OVER_CAP_INPUTS)
        mp_over = self.spend_tx(mp_ops)
        # Match the BIP54 filter's DISTINCT debug message (carried in state.ToString()), not just the
        # shared "bad-txns-nonstandard-inputs" reason -- so the assertion pins THIS filter (which runs
        # before AreInputsStandard), and would fail if the filter were removed (AreInputsStandard's own
        # reject of the 0-of-0-multisig inputs carries a different debug message).
        assert_raises_rpc_error(-26, "non-witness sigops exceed bip54 limit", rogue.sendrawtransaction,
                                mp_over.serialize().hex(), 0)
        assert_equal(rogue.getrawmempool(), [])           # nothing pinned the mempool
        self.generate(wallet, 1, sync_fun=self.no_op)     # a template still builds -> no halt

        # --- NO-BAN: a peer relaying an over-cap tx pre-activation is NOT discouraged/disconnected ---
        # (A consensus-severity reject would Misbehaving(100) and drop the peer; standardness never does.)
        self.log.info("p2p: relaying an over-cap tx does NOT ban the peer (non-punishing)")
        nb_over = self.spend_tx(self.fund_sigop_outputs(wallet, rogue, OVER_CAP_INPUTS))
        peer = rogue.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_tx(nb_over))               # relay the over-cap tx
        assert_equal(rogue.getrawmempool(), [])           # the tx WAS rejected (not silently accepted)...
        assert_equal(len(rogue.getpeerinfo()), 1)         # ...yet the peer stays connected -> not banned
        peer.peer_disconnect()
        self.wait_until(lambda: len(rogue.getpeerinfo()) == 0, timeout=30)

        # --- P2P block ACCEPT/REJECT across the EXACT upgrade height H = HONEST_H ---
        # Pre-fund three sigop-dense sets (each = one funding block), then straddle H so headers-first IBD
        # exercises: at-cap (2500) at H-2 accepted; over-cap (2520) at H-1 accepted (rule INERT below H,
        # on the wire); over-cap (2520) at EXACTLY H rejected (the '>=' gate a '>' off-by-one would miss).
        atcap_ops = self.fund_sigop_outputs(wallet, rogue, AT_CAP_INPUTS)
        below_ops = self.fund_sigop_outputs(wallet, rogue, OVER_CAP_INPUTS)
        ath_ops = self.fund_sigop_outputs(wallet, rogue, OVER_CAP_INPUTS)

        fill_to = HONEST_H - 3
        assert rogue.getblockcount() <= fill_to, "warm-up overshot the boundary"
        self.generate(wallet, fill_to - rogue.getblockcount(), sync_fun=self.no_op)

        def mine_spend(ops):
            return rogue.generateblock(output=wallet.get_descriptor(),
                                       transactions=[self.spend_tx(ops).serialize().hex()],
                                       invalid_call=False)["hash"]

        atcap_hash = mine_spend(atcap_ops)   # height H-2
        below_hash = mine_spend(below_ops)   # height H-1
        ath_hash = mine_spend(ath_ops)       # height H
        assert_equal(rogue.getblock(atcap_hash)["height"], HONEST_H - 2)
        assert_equal(rogue.getblock(below_hash)["height"], HONEST_H - 1)
        assert_equal(rogue.getblock(ath_hash)["height"], HONEST_H)

        self.log.info(f"honest (-consensuscleanupheight={HONEST_H}): headers-first IBD -- ACCEPT at-cap@H-2 "
                      "and over-cap@H-1 (rule inert below H, on the wire), REJECT over-cap@H exactly "
                      "(bad-txns-legacy-sigops), disconnect the rogue")
        self.connect_nodes(0, 1)
        self.wait_until(lambda: "bad-txns-legacy-sigops" in honest.debug_log_path.read_text(encoding="utf-8"), timeout=60)
        assert_equal(honest.getbestblockhash(), below_hash)                    # tip stops at H-1
        assert_equal(honest.getblock(atcap_hash)["confirmations"] >= 1, True)
        assert_equal(honest.getblock(below_hash)["confirmations"] >= 1, True)  # inert below H, on the wire (E) + H-1 accept (D)
        assert_equal(honest.getblock(ath_hash)["confirmations"], -1)           # H reject: the '>=' boundary (D)
        for tip in honest.getchaintips():
            if tip["hash"] == ath_hash:
                assert_equal(tip["status"], "invalid")
        # invalid block over the block-download path -> Misbehaving(100) + disconnect.
        self.wait_until(lambda: len(honest.getpeerinfo()) == 0, timeout=30)

        self.log.info("BIP54 sigop cap OK: relay non-punishing + no-ban, inert below H (wire), rejected at exactly H, disconnect")


if __name__ == "__main__":
    TxSigopLimitTest().main()
