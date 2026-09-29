#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A witness transaction in the mempool before SegWit activates must not stop block creation.

argentum activates SegWit by BIP9 miner signalling, so it is a pending deployment until miners
lock it in. Until it is ACTIVE, a block that carries witness data is invalid (CheckWitnessMalleation,
"unexpected-witness"). The mempool refuses a witness spend before activation (no-witness-yet, see
feature_argentum_segwit_premature_reject.py), but one can still be there: on a node started with
-prematurewitness, or a spend accepted while SegWit was active for the next block, when a reorg
takes the tip back below the activation height. The block assembler must therefore leave such transactions out
until the block it builds is under active rules; otherwise CreateNewBlock's TestBlockValidity check
fails and no block template can be built while the transaction stays in the mempool.

The test checks the behaviour that must hold: after a witness spend is submitted before
activation, every block-building path still succeeds and leaves the spend out, and the spend is
mined in the first block under active rules.

  control   node2, SegWit ALWAYS_ACTIVE (the regtest default): the same witness spend is accepted
            and mined, so the transaction construction and the mining calls are known to work.
  rpc       node0, SegWit and Taproot staged with -vbparams and still DEFINED: the spend is sent
            with sendrawtransaction; getblocktemplate and generate must succeed without it.
  boundary  node0 continues: the spend stays out of every block up to height 431 (the last block
            before activation) and is mined in block 432, the first block under active rules.
  p2p       node1, staged: a peer pushes the spend in a tx message; the same checks as rpc.
  auxpow    node1 continues with the spend still in its mempool: createauxblock must succeed.
  package   node3, staged: submitpackage with a non-witness parent and a witness child; the parent
            must still be mined and only the child left out.
  observers node4 and node5, staged, never mining: node4 is connected to node0 from the start (live
            relay), node5 only at the end (headers-first sync from genesis). Both must reach node0's tip,
            see SegWit active since block 432 under the staged BIP9 rules, and hold the witness spend in
            block 432, so a peer accepts the blocks the fixed assembler builds on both sides of activation.

The funding transaction of every arm is a signed P2PK spend without witness data, so only the
spends under test carry a witness. The staged arm nodes (0, 1, 3) run with -prematurewitness, so the
spend reaches the mempool, and -acceptnonstdtxn, so the P2WSH outputs of the funding transaction and
of the spend do too (both are refused by default before activation). Each staged arm confirms the deployment is still DEFINED before
it mines. The staged arms record their results and are asserted together at the end, so one run
reports all of them.
"""
from decimal import Decimal

from test_framework.authproxy import JSONRPCException
from test_framework.messages import COIN, COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.script import CScript, OP_TRUE
from test_framework.script_util import script_to_p2wsh_script
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet, MiniWalletMode

NEVER = 9223372036854775807
STAGED = [f"-vbparams=segwit:0:{NEVER}", f"-vbparams=taproot:0:{NEVER}"]
# The arm nodes take the witness spend and its funding transaction, which pays to P2WSH, into the mempool
# before activation.
ARM = STAGED + ["-prematurewitness", "-acceptnonstdtxn=1"]
FEE = 100000  # satoshis, for each transaction
WITNESS_SCRIPT = CScript([OP_TRUE])
# BIP9 on regtest with every block signalling: DEFINED [0,144) -> STARTED [144,288) -> LOCKED_IN
# [288,432) -> ACTIVE from block 432. The test reads the state from getdeploymentinfo rather than
# trusting these numbers.
ACTIVATION_HEIGHT = 432


class PrematureWitnessTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 6
        self.setup_clean_chain = True
        self.extra_args = [ARM, ARM, [], ARM, STAGED, STAGED]

    def setup_network(self):
        # The arm nodes 0-3 stay unconnected: each keeps its own chain and its own mempool. The observers never mine:
        # node4 is connected to node0 from the start (live relay), node5 only at the end (headers-first sync).
        self.setup_nodes()
        self.connect_nodes(4, 0)

    def segwit(self, node):
        return node.getdeploymentinfo()["deployments"]["segwit"]

    def assert_still_defined(self, node):
        dep = self.segwit(node)
        assert_equal(dep["active"], False)
        assert_equal(dep["bip9"]["status"], "defined")

    def p2wsh_funding_tx(self, wallet, utxo):
        """A signed P2PK spend (no witness data) paying a P2WSH(OP_TRUE) output."""
        tx = CTransaction()
        tx.vin = [CTxIn(COutPoint(int(utxo["txid"], 16), utxo["vout"]))]
        tx.vout = [CTxOut(int(Decimal(str(utxo["value"])) * COIN) - FEE, script_to_p2wsh_script(WITNESS_SCRIPT))]
        wallet.sign_tx(tx)
        tx.rehash()
        assert tx.wit.is_null()
        return tx

    def mature_wallet(self, node):
        wallet = MiniWallet(node, mode=MiniWalletMode.RAW_P2PK)
        self.generate(wallet, 101, sync_fun=self.no_op)
        return wallet

    def fund_p2wsh(self, node):
        """Confirm a P2WSH(OP_TRUE) output using non-witness transactions only. Return (outpoint, value)."""
        wallet = self.mature_wallet(node)
        tx = self.p2wsh_funding_tx(wallet, wallet.get_utxo())
        txid = node.sendrawtransaction(tx.serialize().hex())
        self.generate(node, 1, sync_fun=self.no_op)
        assert txid in node.getblock(node.getbestblockhash())["tx"]
        return COutPoint(int(txid, 16), 0), tx.vout[0].nValue

    def witness_spend(self, outpoint, value):
        tx = CTransaction()
        tx.vin = [CTxIn(outpoint)]
        tx.vout = [CTxOut(value - FEE, script_to_p2wsh_script(WITNESS_SCRIPT))]
        tx.wit.vtxinwit = [CTxInWitness()]
        tx.wit.vtxinwit[0].scriptWitness.stack = [bytes(WITNESS_SCRIPT)]
        tx.rehash()
        assert not tx.wit.is_null()
        return tx

    def try_mine(self, node, txid):
        """Ask for a template, then mine one block. Return what happened."""
        result = {"in_mempool": txid in node.getrawmempool(), "template_error": None, "generate_error": None, "mined": False, "in_block": False}
        try:
            node.getblocktemplate({"rules": ["segwit"]})
        except JSONRPCException as e:
            result["template_error"] = e.error["message"]
        height = node.getblockcount()
        try:
            self.generate(node, 1, sync_fun=self.no_op)
        except JSONRPCException as e:
            result["generate_error"] = e.error["message"]
        result["mined"] = node.getblockcount() == height + 1
        if result["mined"]:
            result["in_block"] = txid in node.getblock(node.getbestblockhash())["tx"]
        return result

    @staticmethod
    def failed(r):
        # A spend that never reached the mempool never reached the block assembler, and an arm that mined no block
        # cannot show that a block left the spend out; either way that arm proves nothing.
        if r.get("in_mempool") is False or r.get("parent_in_mempool") is False or r.get("child_in_mempool") is False:
            return True
        if r.get("mined") is False:
            return True
        return bool(r.get("submit_error") or r.get("template_error") or r.get("generate_error") or r.get("in_block") or r.get("error"))

    def run_test(self):
        self.log.info("control: SegWit active; a witness spend is accepted and mined")
        node = self.nodes[2]
        assert_equal(self.segwit(node)["active"], True)
        outpoint, value = self.fund_p2wsh(node)
        tx = self.witness_spend(outpoint, value)
        node.sendrawtransaction(tx.serialize_with_witness().hex())
        control = self.try_mine(node, tx.hash)
        self.log.info(f"control: {control}")
        assert_equal(control, {"in_mempool": True, "template_error": None, "generate_error": None, "mined": True, "in_block": True})

        results = {}

        self.log.info("rpc: SegWit DEFINED; the witness spend is sent with sendrawtransaction")
        node = self.nodes[0]
        self.assert_still_defined(node)
        outpoint, value = self.fund_p2wsh(node)
        rpc_tx = self.witness_spend(outpoint, value)
        self.assert_still_defined(node)
        submit_error = None
        try:
            node.sendrawtransaction(rpc_tx.serialize_with_witness().hex())
        except JSONRPCException as e:
            submit_error = e.error["message"]
        results["rpc"] = dict(submit_error=submit_error, **self.try_mine(node, rpc_tx.hash))

        self.log.info("boundary: the spend stays out until the first block under active rules, then is mined")
        if self.failed(results["rpc"]) or not results["rpc"]["in_mempool"]:
            results["boundary"] = {"error": "not reached: the rpc arm failed"}
        else:
            boundary = {"error": None}
            try:
                self.generate(node, ACTIVATION_HEIGHT - 2 - node.getblockcount(), sync_fun=self.no_op)  # tip 430
                assert_equal(self.segwit(node)["active"], False)
                self.generate(node, 1, sync_fun=self.no_op)  # block 431, still pre-activation
                assert_equal(self.segwit(node)["active"], True)
                assert rpc_tx.hash in node.getrawmempool(), "witness spend left the mempool before activation"
                assert rpc_tx.hash not in node.getblock(node.getbestblockhash())["tx"]
                self.generate(node, 1, sync_fun=self.no_op)  # block 432, the first under active rules
                assert_equal(node.getblockcount(), ACTIVATION_HEIGHT)
                boundary["mined_at_activation"] = rpc_tx.hash in node.getblock(node.getbestblockhash())["tx"]
                if not boundary["mined_at_activation"]:
                    boundary["error"] = "witness spend not mined in the first active block"
            except (JSONRPCException, AssertionError) as e:
                boundary["error"] = f"{type(e).__name__}: {e}"
            results["boundary"] = boundary

        self.log.info("p2p: SegWit DEFINED; a peer pushes the witness spend in a tx message")
        node = self.nodes[1]
        self.assert_still_defined(node)
        outpoint, value = self.fund_p2wsh(node)
        p2p_tx = self.witness_spend(outpoint, value)
        self.assert_still_defined(node)
        peer = node.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_tx(p2p_tx))
        results["p2p"] = dict(submit_error=None, **self.try_mine(node, p2p_tx.hash))

        self.log.info("auxpow: with the witness spend still in the mempool, createauxblock must succeed")
        self.assert_still_defined(node)
        auxpow = {"in_mempool": p2p_tx.hash in node.getrawmempool(), "error": None}
        try:
            node.createauxblock(node.get_deterministic_priv_key().address)
        except JSONRPCException as e:
            auxpow["error"] = e.error["message"]
        results["auxpow"] = auxpow

        self.log.info("package: a non-witness parent and a witness child sent with submitpackage")
        node = self.nodes[3]
        wallet = self.mature_wallet(node)
        self.assert_still_defined(node)
        parent = self.p2wsh_funding_tx(wallet, wallet.get_utxo())
        child = self.witness_spend(COutPoint(int(parent.hash, 16), 0), parent.vout[0].nValue)
        package = {"error": None}
        try:
            node.submitpackage([parent.serialize().hex(), child.serialize_with_witness().hex()])
        except JSONRPCException as e:
            package["error"] = e.error["message"]
        mempool = node.getrawmempool()
        package["parent_in_mempool"] = parent.hash in mempool
        package["child_in_mempool"] = child.hash in mempool
        mined = self.try_mine(node, child.hash)
        package.update(template_error=mined["template_error"], generate_error=mined["generate_error"], mined=mined["mined"], in_block=mined["in_block"])
        package["parent_in_block"] = parent.hash in node.getblock(node.getbestblockhash())["tx"] if mined["mined"] else False
        if package["parent_in_mempool"] and not package["parent_in_block"] and not self.failed(package):
            package["error"] = "the non-witness parent was not mined"
        results["package"] = package

        self.log.info("observers: peers accept node0's blocks by live relay (node4) and headers-first sync (node5)")
        observers = {"error": None}
        try:
            self.assert_still_defined(self.nodes[5])
            self.connect_nodes(5, 0)
            self.sync_blocks([self.nodes[0], self.nodes[4], self.nodes[5]])
            for i in (4, 5):
                observer = self.nodes[i]
                assert_equal(observer.getbestblockhash(), self.nodes[0].getbestblockhash())
                # since == ACTIVATION_HEIGHT shows the observer applied the staged BIP9 rules, not ALWAYS_ACTIVE
                assert_equal(self.segwit(observer)["bip9"]["since"], ACTIVATION_HEIGHT)
                assert rpc_tx.hash in observer.getblock(observer.getblockhash(ACTIVATION_HEIGHT))["tx"], \
                    f"node{i}: the block at the activation height does not carry the witness spend"
            observers["synced_height"] = self.nodes[5].getblockcount()
        except (AssertionError, JSONRPCException) as e:
            observers["error"] = f"{type(e).__name__}: {e}"
        results["observers"] = observers

        for arm, r in results.items():
            self.log.info(f"{arm}: {r}")
        failures = [f"{arm}: {r}" for arm, r in results.items() if self.failed(r)]
        assert not failures, "staged arms failed (block creation broken, or the spend never reached the mempool) -- " + "; ".join(failures)


if __name__ == '__main__':
    PrematureWitnessTest().main()
