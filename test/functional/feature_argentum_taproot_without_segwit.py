#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Taproot active while SegWit is not changes nothing; SegWit's activation then turns the Taproot rules on.

SegWit (bit 3) and Taproot (bit 4) are separate BIP9 deployments. GetBlockScriptFlags sets
SCRIPT_VERIFY_TAPROOT from DEPLOYMENT_TAPROOT alone, but the interpreter reaches the Taproot rules only inside
witness-program evaluation, which needs SegWit's SCRIPT_VERIFY_WITNESS. feature_argentum_taproot_activation.py
covers co-activation and feature_argentum_segwit_premature_reject.py covers SegWit without Taproot; this test
covers Taproot without SegWit.

  node0  Taproot always active, SegWit on a BIP9 walk (active from block 432, every block signals).
  node1  SegWit on the same walk, Taproot never active: the control for the last arm.

  inert     node0, before SegWit: a block that spends a P2TR output with no witness and an empty scriptSig is
            accepted. The Taproot rules would refuse it (an empty witness).
  witness   node0, before SegWit: a block whose spend of a P2TR output carries a witness is refused
            (unexpected-witness), so no Taproot signature can reach a block.
  at_once   node0, once SegWit is active: the same kind of spend as in inert is refused, because the Taproot
            rules now apply. node1 (SegWit active, Taproot never) accepts it, so the refusal comes from Taproot.

The spends are mined with generateblock, so only the block rules decide; the mempool's own refusals of these
payments are covered by feature_argentum_segwit_premature_reject.py.
"""

from decimal import Decimal

from test_framework.authproxy import JSONRPCException
from test_framework.messages import COIN, COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut
from test_framework.script import CScript, OP_TRUE
from test_framework.script_util import output_key_to_p2tr_script, script_to_p2sh_script
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet, MiniWalletMode

NEVER = 9223372036854775807
# ALWAYS_ACTIVE = -1, NEVER_ACTIVE = -2 (consensus/params.h).
TAPROOT_ONLY_FIRST = [f"-vbparams=segwit:0:{NEVER}", f"-vbparams=taproot:-1:{NEVER}"]
SEGWIT_ONLY = [f"-vbparams=segwit:0:{NEVER}", "-vbparams=taproot:-2:-2"]
FEE = 100000  # satoshis, for each transaction
P2TR = output_key_to_p2tr_script(bytes.fromhex("33" * 32))
P2SH = script_to_p2sh_script(CScript([OP_TRUE]))
EMPTY_WITNESS = "Witness program was passed an empty witness"


class TaprootWithoutSegwitTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        # -par=1 checks scripts on the calling thread, so a refused block reports the script error; the
        # parallel checks report only "block-validation-failed".
        self.extra_args = [TAPROOT_ONLY_FIRST + ["-par=1"], SEGWIT_ONLY + ["-par=1"]]

    def setup_network(self):
        # Unconnected: each node keeps its own chain.
        self.setup_nodes()

    @staticmethod
    def deployment(node, name):
        return node.getdeploymentinfo()["deployments"][name]

    def fund(self, node, count):
        """Mine a block holding a non-witness transaction that pays `count` outputs to P2TR.

        Return a list of (outpoint, value)."""
        wallet = MiniWallet(node, mode=MiniWalletMode.RAW_P2PK)
        self.generate(wallet, 101, sync_fun=self.no_op)
        utxo = wallet.get_utxo()
        each = (int(Decimal(str(utxo["value"])) * COIN) - FEE) // count
        tx = CTransaction()
        tx.vin = [CTxIn(COutPoint(int(utxo["txid"], 16), utxo["vout"]))]
        tx.vout = [CTxOut(each, P2TR) for _ in range(count)]
        wallet.sign_tx(tx)
        tx.rehash()
        self.generateblock(node, output=wallet.get_descriptor(), transactions=[tx.serialize().hex()], sync_fun=self.no_op)
        self.wallet = wallet
        return [(COutPoint(tx.sha256, n), each) for n in range(count)]

    @staticmethod
    def spend(funding, witness=None):
        """Spend a P2TR output with an empty scriptSig, and no witness unless one is given."""
        outpoint, value = funding
        tx = CTransaction()
        tx.vin = [CTxIn(outpoint)]
        tx.vout = [CTxOut(value - FEE, P2SH)]
        if witness is not None:
            tx.wit.vtxinwit = [CTxInWitness()]
            tx.wit.vtxinwit[0].scriptWitness.stack = witness
        tx.rehash()
        return tx

    def mine(self, node, tx):
        """Mine tx with generateblock. Return None if the block was accepted, else the error message."""
        tip = node.getbestblockhash()
        try:
            block = self.generateblock(node, output=self.wallet.get_descriptor(), transactions=[tx.serialize_with_witness().hex()], sync_fun=self.no_op)
        except JSONRPCException as e:
            assert_equal(node.getbestblockhash(), tip)
            return e.error["message"]
        assert tx.hash in node.getblock(block["hash"])["tx"]
        return None

    def mine_until_segwit_active(self, node):
        while not self.deployment(node, "segwit")["active"]:
            self.generate(self.wallet, 1, sync_fun=self.no_op)

    def run_test(self):
        node0, node1 = self.nodes

        self.log.info("node0: Taproot active, SegWit not")
        outputs = self.fund(node0, 3)
        assert_equal(self.deployment(node0, "taproot")["active"], True)
        assert_equal(self.deployment(node0, "segwit")["active"], False)

        self.log.info("inert: a P2TR spend with no witness is accepted while SegWit is not active")
        assert_equal(self.mine(node0, self.spend(outputs[0])), None)

        self.log.info("witness: a P2TR spend with a witness is refused while SegWit is not active")
        error = self.mine(node0, self.spend(outputs[1], witness=[b"\x01" * 64]))
        assert error is not None and "unexpected-witness" in error, error

        self.log.info("at_once: once SegWit is active, the same spend is refused by the Taproot rules")
        self.mine_until_segwit_active(node0)
        assert_equal(self.deployment(node0, "taproot")["active"], True)
        error = self.mine(node0, self.spend(outputs[2]))
        assert error is not None and EMPTY_WITNESS in error, error

        self.log.info("control: node1 (SegWit active, Taproot never) accepts the same spend")
        control = self.fund(node1, 1)
        self.mine_until_segwit_active(node1)
        # getdeploymentinfo leaves out a deployment that is never active.
        assert "taproot" not in node1.getdeploymentinfo()["deployments"]
        assert_equal(self.mine(node1, self.spend(control[0])), None)


if __name__ == '__main__':
    TaprootWithoutSegwitTest().main()
