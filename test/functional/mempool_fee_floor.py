#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test argentum's launch-protective fee floors as SHIPPED DEFAULTS (launch fee bundle).

The node runs with DEFAULT fee settings (no -minrelaytxfee/-dustrelayfee overrides), so the
shipped constants themselves are exercised:
  DEFAULT_MIN_RELAY_TX_FEE / DEFAULT_INCREMENTAL_RELAY_FEE = 200,000 sat/kvB (0.002 ARG/kvB)
  DUST_RELAY_TX_FEE = 1,000,000 sat/kvB  (P2PKH output dust below 182,000 sat)
  DEFAULT_MAX_RAW_TX_FEE_RATE = COIN/2 per kvB (absurd-feerate broadcast ceiling, = maxtxfee)

Coverage:
1. RPC-visible values: getnetworkinfo relayfee/incrementalfee, getmempoolinfo mempoolminfee.
2. RPC REJECT below the floor ("min relay fee not met") / ACCEPT above it.
3. P2P: a peer relaying a below-floor tx gets it refused but is NOT punished (policy, not
   invalidity); an above-floor tx from the same peer is accepted.
4. Dust boundary at the shipped dust rate: P2PKH 181,999 sat rejected "dust", 182,000 accepted;
   OP_RETURN (unspendable) exempt.
5. Broadcast ceiling: a tx paying above 0.5 ARG/kvB is refused by sendrawtransaction's default
   maxfeerate, and accepted when the ceiling is explicitly lifted (maxfeerate=0).
6. Runtime override: lowered -minrelaytxfee/-blockmintxfee/-dustrelayfee take effect.
7. Eviction ratchet fires at the shipped defaults and rejects floor-rate txs afterwards.
8. Launch-state wallet coherence: with an EMPTY fee estimator and fallback at
   its shipped value (= the floor), a real-wallet consolidation far above
   25 kvB must clear DEFAULT_TRANSACTION_MAXFEE (the old 10x-floor fallback made any tx
   over 25 kvB abort MAX_FEE_EXCEEDED).
"""

from decimal import Decimal

from test_framework.messages import COIN, CTxOut
from test_framework.p2p import P2PDataStore
from test_framework.script import CScript, OP_DUP, OP_HASH160, OP_EQUALVERIFY, OP_CHECKSIG, OP_RETURN
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_greater_than,
    assert_raises_rpc_error,
)
from test_framework.wallet import MiniWallet

FLOOR = Decimal("0.00200000")       # DEFAULT_MIN_RELAY_TX_FEE, ARG/kvB
DUST_P2PKH = 182000                 # sat: 182 vB spend-footprint * 1,000,000 sat/kvB / 1000


class MempoolFeeFloorTest(DigiByteTestFramework):
    def add_options(self, parser):
        # §8 uses a real wallet (fallback-fee path); §1-7 are MiniWallet and don't need one.
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        # dandelion off so tx propagation/logging is direct; NO fee overrides — defaults on trial
        self.extra_args = [["-dandelion=0"]]

    def make_tx_with_extra_output(self, value_sat, script):
        """A high-fee self-transfer with one extra output appended (inputs are OP_TRUE: no re-sign)."""
        tx = self.wallet.create_self_transfer(fee_rate=10 * FLOOR)["tx"]
        tx.vout[0].nValue -= (value_sat + 100000)  # keep the fee comfortably above the floor
        tx.vout.append(CTxOut(value_sat, script))
        return tx

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 105)  # mature some coins

        self.log.info("1) Shipped defaults are RPC-visible")
        netinfo = node.getnetworkinfo()
        assert_equal(netinfo["relayfee"], FLOOR)
        assert_equal(netinfo["incrementalfee"], FLOOR)
        assert_equal(node.getmempoolinfo()["mempoolminfee"], FLOOR)

        self.log.info("2) RPC: below-floor tx rejected, above-floor accepted")
        tx_low = self.wallet.create_self_transfer(fee_rate=FLOOR / 2)
        testres = node.testmempoolaccept([tx_low["hex"]])[0]
        assert_equal(testres["allowed"], False)
        assert_equal(testres["reject-reason"], "min relay fee not met")
        assert_raises_rpc_error(-26, "min relay fee not met",
                                node.sendrawtransaction, tx_low["hex"])
        tx_ok = self.wallet.create_self_transfer(fee_rate=2 * FLOOR)
        node.sendrawtransaction(tx_ok["hex"])
        assert tx_ok["txid"] in node.getrawmempool()

        self.log.info("3) P2P: below-floor tx refused but peer NOT punished; above-floor accepted")
        peer = node.add_p2p_connection(P2PDataStore())
        tx_low2 = self.wallet.create_self_transfer(fee_rate=FLOOR / 2)
        peer.send_txs_and_test([tx_low2["tx"]], node, success=False,
                               reject_reason="min relay fee not met")
        assert tx_low2["txid"] not in node.getrawmempool()
        peer.sync_with_ping()
        assert_equal(len(node.getpeerinfo()), 1)  # policy rejection is not misbehavior
        tx_p2p_ok = self.wallet.create_self_transfer(fee_rate=2 * FLOOR)
        peer.send_txs_and_test([tx_p2p_ok["tx"]], node, success=True)
        assert tx_p2p_ok["txid"] in node.getrawmempool()
        node.disconnect_p2ps()

        self.log.info("4) Dust boundary: P2PKH %d sat is dust, %d sat is not; OP_RETURN exempt"
                      % (DUST_P2PKH - 1, DUST_P2PKH))
        p2pkh_script = CScript([OP_DUP, OP_HASH160, b'\x01' * 20, OP_EQUALVERIFY, OP_CHECKSIG])
        tx_dust = self.make_tx_with_extra_output(DUST_P2PKH - 1, p2pkh_script)
        testres = node.testmempoolaccept([tx_dust.serialize().hex()])[0]
        assert_equal(testres["allowed"], False)
        assert_equal(testres["reject-reason"], "dust")
        tx_not_dust = self.make_tx_with_extra_output(DUST_P2PKH, p2pkh_script)
        node.sendrawtransaction(tx_not_dust.serialize().hex())
        assert tx_not_dust.rehash() in node.getrawmempool()
        tx_opreturn = self.make_tx_with_extra_output(0, CScript([OP_RETURN, b'arg']))
        node.sendrawtransaction(tx_opreturn.serialize().hex())
        assert tx_opreturn.rehash() in node.getrawmempool()

        self.log.info("5) Broadcast ceiling: >0.5 ARG/kvB refused by default, sendable with maxfeerate=0")
        tx_rich = self.wallet.create_self_transfer(fee_rate=Decimal("1.0"))  # 2x the ceiling
        assert_raises_rpc_error(-25, "Fee exceeds maximum configured by user",
                                node.sendrawtransaction, tx_rich["hex"])
        node.sendrawtransaction(tx_rich["hex"], 0)  # explicit maxfeerate=0 lifts the ceiling
        assert tx_rich["txid"] in node.getrawmempool()

        self.log.info("Floor sanity: everything accepted above still confirms into a block")
        self.generate(self.wallet, 1)
        assert_equal(node.getrawmempool(), [])

        self.log.info("6) Runtime override: the floors are policy knobs — lowering them takes effect")
        self.restart_node(0, extra_args=["-dandelion=0", "-minrelaytxfee=0.00001",
                                         "-blockmintxfee=0.00001", "-dustrelayfee=0.00001"])
        assert_equal(node.getnetworkinfo()["relayfee"], Decimal("0.00001000"))
        # 10x the lowered floor but 1/20 of the shipped default — accepted only because of the override
        tx_cheap = self.wallet.create_self_transfer(fee_rate=Decimal("0.0001"))
        node.sendrawtransaction(tx_cheap["hex"])
        assert tx_cheap["txid"] in node.getrawmempool()
        self.generate(self.wallet, 1)  # lowered blockmin sweeps it
        assert_equal(node.getrawmempool(), [])

        self.log.info("7) Eviction ratchet at the SHIPPED defaults: rolling minfee climbs above the floor")
        self.restart_node(0, extra_args=["-dandelion=0", "-maxmempool=5", "-datacarriersize=100000"])  # datacarrier = OP_RETURN-size knob for the padded txs, NOT a fee floor
        self.generate(self.wallet, 200)  # mature enough coinbases to fund ~80 big-tx fees
        self.wallet.rescan_utxos()  # redundant: self.generate(self.wallet, 200) above already rescans
        # Gather MATURE utxos largest-first until the fee budget is covered (shape-agnostic:
        # works from a premine lineage or a pile of 3-ARG coinbases alike).
        tip = node.getblockcount()
        mature = sorted((u for u in list(self.wallet._utxos) if 0 < u["height"] <= tip - 100),
                        key=lambda u: -u["value"])
        self.log.debug("largest mature utxo: %s" % (mature[0]["value"] if mature else "none"))
        funding_inputs, total = [], 0
        for u in mature:
            funding_inputs.append(self.wallet.get_utxo(txid=u["txid"], vout=u["vout"]))
            total += int(u["value"] * COIN)
            if total >= 500 * COIN:
                break
        assert total >= 500 * COIN, "not enough mature funds: %d" % total
        funding = self.wallet.send_self_transfer_multi(
            from_node=node, utxos_to_spend=funding_inputs,
            num_outputs=80, amount_per_output=6 * COIN)
        self.generate(self.wallet, 1)
        bumped = False
        with node.assert_debug_log(["rolling minimum fee bumped"]):
            for i, utxo in enumerate(funding["new_utxos"]):
                # ~65 kvB txs (PUSHDATA2-safe padding) at feerates stepping up from the floor;
                # rate capped so late-rung fees stay within the 6-ARG funding outputs
                self.wallet.send_self_transfer(
                    from_node=node, utxo_to_spend=utxo,
                    fee_rate=FLOOR * (1 + min(i, 24)), target_weight=260000)
                if node.getmempoolinfo()["mempoolminfee"] > FLOOR:
                    bumped = True
                    break
        assert bumped, "mempool min fee never rose above the floor"
        # a floor-rate tx is now below the ratcheted minimum: rejected as mempool policy, not relay
        tx_floor = self.wallet.create_self_transfer(fee_rate=FLOOR)
        testres = node.testmempoolaccept([tx_floor["hex"]])[0]
        assert_equal(testres["allowed"], False)
        assert_equal(testres["reject-reason"], "mempool min fee not met")

        self.log.info("8) Launch-state wallet: >25kvB consolidation at the shipped fallback clears maxtxfee")
        if not self.is_wallet_compiled():
            self.log.info("   (skipped: wallet not compiled)")
            return
        # Simulate a fresh network: no fee estimates on disk, fallback explicitly at the SHIPPED
        # default. The harness now writes that same 0.002, but pin it here anyway so this section
        # still proves the shipped rate if the harness default ever moves again — the adversarial
        # review caught fallback 10x floor x >25kvB > maxtxfee 0.5.
        self.stop_node(0)
        (node.chain_path / "fee_estimates.dat").unlink(missing_ok=True)
        self.start_node(0, extra_args=["-dandelion=0", "-fallbackfee=0.002"])
        node.createwallet("launchwallet")
        w = node.get_wallet_rpc("launchwallet")
        self.generatetoaddress(node, 2, w.getnewaddress())   # two 3-ARG coinbases to the wallet
        self.generate(self.wallet, 100)                      # mature them
        for _ in range(3):                                   # each round nets ~100 outputs (coin
            w.sendmany("", {w.getnewaddress(): Decimal("0.015") for _ in range(100)})  # selection reuses some)
            self.generate(self.wallet, 1)
        # need >170 P2PKH inputs so the sendall consolidation exceeds 25 kvB (170 * ~148 vB); the
        # 3 rounds net ~197 spendable utxos (sendmany consumes prior outputs, so not a clean 300).
        assert_greater_than(len(w.listunspent()), 170)
        res = w.sendall([w.getnewaddress()])                 # consolidate EVERYTHING in one tx
        tx_info = w.gettransaction(res["txid"], True, True)   # include_watchonly, verbose (for "decoded")
        vsize = tx_info["decoded"]["vsize"]
        assert_greater_than(vsize, 25000)                    # firmly in the previously-refused regime
        fee = -tx_info["fee"]
        expected = Decimal(vsize) * Decimal("0.002") / 1000  # fallback rate = the floor
        assert Decimal("0.9") * expected <= fee <= Decimal("1.1") * expected, \
            "fee %s not at the fallback rate (expected ~%s)" % (fee, expected)

        # 9) The WALLET side of the floor. settxfee refuses a rate below the shipped relay
        # floor and names it, and accepts the floor exactly. Nothing else asserts this: the
        # other sections come at the floor from the mempool side (RPC/P2P submission), while
        # the wallet path has its own guard in settxfee plus a final lift in
        # GetMinimumFeeRate. A wallet that silently paid below the floor would build
        # transactions its own node will not relay.
        self.log.info("9) Wallet: settxfee below the shipped floor is refused, the floor itself is accepted")
        assert_raises_rpc_error(-8, "txfee cannot be less than min relay tx fee (%s ARG/kvB)" % FLOOR,
                                w.settxfee, FLOOR - Decimal("0.00000001"))
        assert_equal(w.settxfee(FLOOR), True)


if __name__ == '__main__':
    MempoolFeeFloorTest().main()
