#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A payment to a Taproot output, relayed between two nodes before and after Taproot activates.

A Taproot (v1) output is anyone-can-spend until both SegWit and Taproot are active, so until then the mempool
treats a payment to one as nonstandard (scriptpubkey). Two connected nodes stage both deployments by BIP9; with
every block signalling, both are active from block 432. node0 runs with -acceptnonstdtxn, so it takes such a
payment into its mempool and relays it, as a peer with another policy could. node1 runs the default policy.
node0 opens the connection, so node1 sees it as an inbound peer, which a punishment would disconnect. node1
never punishes a peer it added itself, as the framework's default wiring (addnode from node1) would have it.

  refuse  before activation: node1 refuses node0's relayed P2TR payment (scriptpubkey), node0 stays connected,
          and the refusal does not count against it. node0 then mines a block and node1 takes it; node1 handles
          node0's messages one at a time, in order, so by then any punishment for the payment is in its log.
  accept  after activation: node1 accepts a P2TR payment that node0 relays, and accepts the block node0 mines
          with it.

The arms record their results, a failed wait or sync included, and are asserted together at the end, so one
run reports all of them.
"""
from decimal import Decimal

from test_framework.authproxy import JSONRPCException
from test_framework.messages import COIN, COutPoint, CTransaction, CTxIn, CTxOut
from test_framework.script import CScript, OP_TRUE
from test_framework.script_util import output_key_to_p2tr_script, script_to_p2sh_script
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet, MiniWalletMode

NEVER = 9223372036854775807
STAGED = [f"-vbparams=segwit:0:{NEVER}", f"-vbparams=taproot:0:{NEVER}"]
FEE = 100000  # satoshis, for each transaction
OP_TRUE_SCRIPT = CScript([OP_TRUE])
P2SH = script_to_p2sh_script(OP_TRUE_SCRIPT)
P2TR = output_key_to_p2tr_script(bytes.fromhex("33" * 32))
# BIP9 on regtest with every block signalling: ACTIVE from block 432; at tip 431 the next block's rules apply.
ACTIVATION_HEIGHT = 432


class TaprootOutputRelayTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [STAGED + ["-acceptnonstdtxn=1"], STAGED]

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(0, 1)  # node0 -> node1: node0 is an inbound peer of node1

    def deployments(self, node):
        deps = node.getdeploymentinfo()["deployments"]
        return deps["segwit"]["active"], deps["taproot"]["active"]

    def fund(self, node, count):
        """Mine a block holding a non-witness transaction that pays `count` P2SH outputs. Return (outpoint, value)s."""
        wallet = MiniWallet(node, mode=MiniWalletMode.RAW_P2PK)
        self.generate(wallet, 101)
        utxo = wallet.get_utxo()
        each = (int(Decimal(str(utxo["value"])) * COIN) - FEE) // count
        tx = CTransaction()
        tx.vin = [CTxIn(COutPoint(int(utxo["txid"], 16), utxo["vout"]))]
        tx.vout = [CTxOut(each, P2SH) for _ in range(count)]
        wallet.sign_tx(tx)
        tx.rehash()
        self.generateblock(node, output=wallet.get_descriptor(), transactions=[tx.serialize().hex()])
        return [(COutPoint(tx.sha256, n), each) for n in range(count)]

    @staticmethod
    def pay_to_p2tr(funding):
        outpoint, value = funding
        tx = CTransaction()
        tx.vin = [CTxIn(outpoint, CScript([bytes(OP_TRUE_SCRIPT)]))]
        tx.vout = [CTxOut(value - FEE, P2TR)]
        tx.rehash()
        return tx

    def run_test(self):
        relayer, receiver = self.nodes
        results = {}
        f = self.fund(relayer, 2)  # 0 refuse, 1 accept
        assert_equal(self.deployments(receiver), (False, False))

        self.log.info("refuse: before activation the receiver refuses the relayed P2TR payment and keeps the relayer")
        refuse = {"error": None}
        tx = self.pay_to_p2tr(f[0])
        relayer_id = receiver.getpeerinfo()[0]["id"]
        try:
            # The outer check reads node1's log once the block below has reached node1. node1 handles that block
            # after it has finished with the payment, so any punishment for the payment is in the log by then.
            with receiver.assert_debug_log(expected_msgs=[], unexpected_msgs=["Misbehaving"]):
                with receiver.assert_debug_log(expected_msgs=[f"{tx.hash} (wtxid={tx.getwtxid()}) from peer={relayer_id} was not accepted: scriptpubkey"],
                                               timeout=60):
                    relayer.sendrawtransaction(tx.serialize().hex())
                refuse["relayer_has_it"] = tx.hash in relayer.getrawmempool()
                refuse["receiver_has_it"] = tx.hash in receiver.getrawmempool()
                self.generate(relayer, 1)
        except (AssertionError, JSONRPCException) as e:
            refuse["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        refuse["connected"] = len(receiver.getpeerinfo()) == 1 and len(relayer.getpeerinfo()) == 1
        results["refuse"] = refuse

        self.log.info("accept: after activation the receiver accepts a relayed P2TR payment and the block that mines it")
        accept = {"error": None}
        try:
            self.generate(relayer, ACTIVATION_HEIGHT - 1 - relayer.getblockcount())  # tip 431: both active for the next block
            accept["active"] = self.deployments(receiver) == (True, True)
            tx2 = self.pay_to_p2tr(f[1])
            relayer.sendrawtransaction(tx2.serialize().hex())
            self.wait_until(lambda: tx2.hash in receiver.getrawmempool(), timeout=60)
            block = self.generate(relayer, 1)[0]  # block 432; generate fails unless node1 takes it
            accept["mined"] = tx2.hash in relayer.getblock(block)["tx"]
        except (AssertionError, JSONRPCException) as e:
            accept["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        results["accept"] = accept

        expected = {
            "refuse": {"error": None, "relayer_has_it": True, "receiver_has_it": False, "connected": True},
            "accept": {"error": None, "active": True, "mined": True},
        }
        for arm, r in results.items():
            self.log.info(f"{arm}: {r}")
        failures = [f"{arm}: got {results[arm]}, expected {want}" for arm, want in expected.items() if results.get(arm) != want]
        assert not failures, "arms failed -- " + "; ".join(failures)


if __name__ == '__main__':
    TaprootOutputRelayTest().main()
