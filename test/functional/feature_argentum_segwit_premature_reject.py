#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Before activation, the mempool refuses witness transactions and payments to witness outputs.

argentum activates SegWit by BIP9 miner signalling. Until the deployment is ACTIVE no block may carry
witness data, so a witness transaction cannot be mined with its witness, and the block rules let anyone
spend a v0 witness output. The mempool therefore refuses both, as Bitcoin Core did before its own
activation: a transaction with witness data fails with no-witness-yet, and a transaction that pays to
P2WPKH or P2WSH fails with scriptpubkey. -prematurewitness lifts the first refusal. A Taproot (v1) output is
anyone-can-spend until both SegWit and Taproot are active, so until then a payment to one, or to a later witness
version, fails with scriptpubkey.

  rpc       node0 (SegWit staged, default policy): testmempoolaccept and sendrawtransaction refuse a P2WSH
            spend and a P2SH-P2WSH spend.
  outputs   node0: payments to P2WPKH, P2WSH, P2TR and a witness v2 program are refused, also when a peer
            sends one (the peer stays connected); the same payment to P2SH is accepted.
  p2p       node0: a peer sends the P2WSH spend in a tx message; it is refused and the peer stays connected.
  blinding  node0: a P2SH spend with an unnecessary witness is refused; the same transaction without the
            witness is then accepted from the same peer, so the refusal did not blind the node to it.
  package   node0: submitpackage refuses a witness child of a non-witness parent and keeps the parent.
  stem      node1 (staged, -dandelion=1): the Dandelion path refuses the P2WSH spend, from sendrawtransaction
            and from a peer's dandeliontx message; the peer stays connected.
  stem_out  node1: the Dandelion path also refuses a payment to P2WSH or P2TR (scriptpubkey), from
            sendrawtransaction and from the peer; the peer stays connected.
  stem_ovr  node1, restarted with -prematurewitness: the Dandelion path accepts the P2WSH spend.
  override  node2 (staged), restarted with -prematurewitness: the P2WSH spend is accepted.
  active    node0, mined to the last block before activation: the refused spends and payments to P2WPKH, P2TR
            and a witness v2 program are accepted, one of them from the peer, and all are mined in the first
            block under active rules.
  segwit_only  node3 (SegWit staged, Taproot never active), at the last block before SegWit activation: a
            payment to P2WPKH is accepted, and payments to P2TR and a witness v2 program are still refused.
  segwit_versions  node3 and node4 (both Taproot never active), once SegWit is active: Bitcoin Core's own test of its
            rule, test_segwit_versions in p2p_segwit.py as it stood until 0.19.0 (c634b1e207), when Core refused
            payments to witness versions 1-16 at all times: "Future segwit version transactions are non-standard, but
            valid in blocks." node3 has the default policy (Core's node1); node4 accepts nonstandard transactions (Core's
            node0). A payment to each version 0-16 is refused by node3 and accepted by node4, and node3 takes the block
            node4 mines with them. node3 would refuse those payments even without the output rule, because each
            spends a bare OP_TRUE output (bad-txns-nonstandard-inputs), as in Core; with the rule, versions 1-16 are
            refused one check earlier (scriptpubkey). The step the output rule decides is the version 0 -> version 1
            payment, which spends a P2WSH output: node3 refuses it and node4 accepts it. Spending those outputs is
            refused even by node4, but a block holding that spend is valid. Changed for argentum: node3 and node4 take
            the fee floors of argentum's p2p_segwit.py; Core built the split block and the block holding the spend and
            sent them from its test peer, while here fund() mines the split on node3 and generateblock mines the
            spend's block on node4, and each block reaches the other node over P2P; node3 runs without Core's
            -whitelist=127.0.0.1 (it only meets policy refusals, which never score); the asserts on accepted= became
            recorded results; and the reason node4 gives for the spend (see the arm).

The funding transactions are mined with generateblock, so their outputs do not pass through the mempool
rules under test. The arms record their results and are asserted together at the end, so one run reports
all of them.
"""
from decimal import Decimal

from test_framework.authproxy import JSONRPCException
from test_framework.messages import COIN, COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut, msg_dandeliontx, msg_no_witness_tx, msg_tx, sha256
from test_framework.p2p import P2PInterface
from test_framework.script import CScript, CScriptOp, OP_0, OP_1, OP_16, OP_TRUE
from test_framework.script_util import key_to_p2wpkh_script, output_key_to_p2tr_script, program_to_witness_script, script_to_p2sh_script, script_to_p2wsh_script
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet, MiniWalletMode

NEVER = 9223372036854775807
STAGED = [f"-vbparams=segwit:0:{NEVER}", f"-vbparams=taproot:0:{NEVER}"]
# SegWit staged as above; Taproot never active (NEVER_ACTIVE = -2).
SEGWIT_ONLY = [f"-vbparams=segwit:0:{NEVER}", "-vbparams=taproot:-2:-2"]
# The fee floors argentum's p2p_segwit.py sets, so that Bitcoin Core's 1000-satoshi fees relay (segwit_versions).
FEE_OVERRIDES = ["-minrelaytxfee=0.00001", "-incrementalrelayfee=0.00001", "-dustrelayfee=0.00001", "-blockmintxfee=0.00001"]
FEE = 100000  # satoshis, for each transaction
OP_TRUE_SCRIPT = CScript([OP_TRUE])
P2WSH = script_to_p2wsh_script(OP_TRUE_SCRIPT)
P2SH_P2WSH = script_to_p2sh_script(P2WSH)
P2SH = script_to_p2sh_script(OP_TRUE_SCRIPT)
P2WPKH = key_to_p2wpkh_script(bytes.fromhex("02" + "11" * 32))
P2TR = output_key_to_p2tr_script(bytes.fromhex("33" * 32))
WITNESS_V2 = program_to_witness_script(2, bytes.fromhex("44" * 32))
# BIP9 on regtest with every block signalling: DEFINED [0,144) -> STARTED [144,288) -> LOCKED_IN
# [288,432) -> ACTIVE from block 432. The test reads the state from getdeploymentinfo.
ACTIVATION_HEIGHT = 432
REFUSED = {"test_accept": "no-witness-yet", "error": "no-witness-yet", "in_mempool": False}


class PrematureWitnessRejectTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 5
        self.setup_clean_chain = True
        # node4 is Bitcoin Core's node0 in test_segwit_versions: it accepts nonstandard transactions and does not
        # punish its test peer.
        self.extra_args = [STAGED, STAGED + ["-dandelion=1"], STAGED, SEGWIT_ONLY + FEE_OVERRIDES,
                           SEGWIT_ONLY + FEE_OVERRIDES + ["-acceptnonstdtxn=1", "-whitelist=noban@127.0.0.1"]]

    def setup_network(self):
        # Unconnected: each node keeps its own chain and mempool. The segwit_versions arm connects node4 to node3.
        self.setup_nodes()

    def segwit(self, node):
        return node.getdeploymentinfo()["deployments"]["segwit"]

    def assert_still_defined(self, node):
        dep = self.segwit(node)
        assert_equal(dep["active"], False)
        assert_equal(dep["bip9"]["status"], "defined")

    def fund(self, node, scripts):
        """Mine a block holding a non-witness transaction that pays one output to each script.

        Return a list of (outpoint, value)."""
        wallet = MiniWallet(node, mode=MiniWalletMode.RAW_P2PK)
        self.generate(wallet, 101, sync_fun=self.no_op)
        utxo = wallet.get_utxo()
        each = (int(Decimal(str(utxo["value"])) * COIN) - FEE) // len(scripts)
        tx = CTransaction()
        tx.vin = [CTxIn(COutPoint(int(utxo["txid"], 16), utxo["vout"]))]
        tx.vout = [CTxOut(each, script) for script in scripts]
        wallet.sign_tx(tx)
        tx.rehash()
        assert tx.wit.is_null()
        block = self.generateblock(node, output=wallet.get_descriptor(), transactions=[tx.serialize().hex()], sync_fun=self.no_op)
        assert tx.hash in node.getblock(block["hash"])["tx"]
        return [(COutPoint(tx.sha256, n), each) for n in range(len(scripts))]

    @staticmethod
    def p2wsh_spend(funding, pay_to=P2SH):
        outpoint, value = funding
        tx = CTransaction()
        tx.vin = [CTxIn(outpoint)]
        tx.vout = [CTxOut(value - FEE, pay_to)]
        tx.wit.vtxinwit = [CTxInWitness()]
        tx.wit.vtxinwit[0].scriptWitness.stack = [bytes(OP_TRUE_SCRIPT)]
        tx.rehash()
        return tx

    @classmethod
    def p2sh_p2wsh_spend(cls, funding):
        tx = cls.p2wsh_spend(funding)
        tx.vin[0].scriptSig = CScript([bytes(P2WSH)])
        tx.rehash()
        return tx

    @staticmethod
    def p2sh_spend(funding, pay_to=P2SH, witness=None):
        outpoint, value = funding
        tx = CTransaction()
        tx.vin = [CTxIn(outpoint, CScript([bytes(OP_TRUE_SCRIPT)]))]
        tx.vout = [CTxOut(value - FEE, pay_to)]
        if witness is not None:
            tx.wit.vtxinwit = [CTxInWitness()]
            tx.wit.vtxinwit[0].scriptWitness.stack = witness
        tx.rehash()
        return tx

    @staticmethod
    def submit(node, tx):
        """testmempoolaccept first (it changes nothing), then sendrawtransaction."""
        raw = tx.serialize_with_witness().hex()
        tma = node.testmempoolaccept([raw])[0]
        result = {"test_accept": tma.get("reject-reason", "allowed" if tma["allowed"] else None), "error": None}
        try:
            node.sendrawtransaction(raw)
        except JSONRPCException as e:
            result["error"] = e.error["message"]
        result["in_mempool"] = tx.hash in node.getrawmempool()
        return result

    @staticmethod
    def took(node, peer, tx):
        """Bitcoin Core's test_transaction_acceptance: send tx with its witness from peer; return whether the node took it."""
        peer.send_and_ping(msg_tx(tx))
        return tx.hash in node.getrawmempool()

    def logged_refusal(self, node, peer, msg, reason="no-witness-yet"):
        """Send msg from peer; return whether the node logged a refusal with this reason."""
        try:
            with node.assert_debug_log(expected_msgs=[f"was not accepted: {reason}"], timeout=10):
                peer.send_and_ping(msg)
            return True
        except AssertionError:
            return False

    def restart_with(self, i, extra_args):
        """Restart node i with extra_args. Return None, or the error if it refuses to start."""
        try:
            self.restart_node(i, extra_args=extra_args)
            return None
        except Exception as e:  # a node that does not know an option refuses to start
            n = self.nodes[i]
            if n.process is not None:
                n.process.wait(timeout=60)
            n.running = False
            n.process = None
            return f"{type(e).__name__}: {str(e)[:200]}"

    def run_test(self):
        results = {}
        node = self.nodes[0]
        self.assert_still_defined(node)
        # 0 rpc native, 1 rpc wrapped, 2 outputs, 3 blinding, 4 p2p, 5 package parent, 6 active payment, 7 outputs from a peer,
        # 8 active P2TR payment, 9 active witness v2 payment
        f = self.fund(node, [P2WSH, P2SH_P2WSH, P2SH, P2SH, P2WSH, P2SH, P2SH, P2SH, P2SH, P2SH])
        self.assert_still_defined(node)

        self.log.info("rpc: a P2WSH spend and a P2SH-P2WSH spend are refused before activation")
        rpc_native = self.p2wsh_spend(f[0])
        rpc_wrapped = self.p2sh_p2wsh_spend(f[1])
        results["rpc_native"] = self.submit(node, rpc_native)
        results["rpc_wrapped"] = self.submit(node, rpc_wrapped)

        self.log.info("outputs: payments to P2WPKH, P2WSH, P2TR and witness v2 are refused, the same payment to P2SH is accepted")
        outputs = {}
        for name, script in (("p2wpkh", P2WPKH), ("p2wsh", P2WSH), ("p2tr", P2TR), ("v2", WITNESS_V2)):
            r = self.submit(node, self.p2sh_spend(f[2], pay_to=script))
            outputs[name] = r["error"] if r["test_accept"] == r["error"] and not r["in_mempool"] else r
        outputs["p2sh"] = self.submit(node, self.p2sh_spend(f[2], pay_to=P2SH))["in_mempool"]
        results["outputs"] = outputs

        self.log.info("p2p: a peer's P2WSH spend is refused and the peer stays connected")
        peer = node.add_p2p_connection(P2PInterface())
        p2p_tx = self.p2wsh_spend(f[4])
        logged = self.logged_refusal(node, peer, msg_tx(p2p_tx))
        results["p2p"] = {"logged": logged, "in_mempool": p2p_tx.hash in node.getrawmempool(),
                          "connected": peer.is_connected and len(node.getpeerinfo()) == 1}

        self.log.info("outputs_p2p: a peer's payment to P2WSH is refused and the peer stays connected")
        pay_tx = self.p2sh_spend(f[7], pay_to=P2WSH)
        logged = self.logged_refusal(node, peer, msg_tx(pay_tx), reason="scriptpubkey")
        results["outputs_p2p"] = {"logged": logged, "in_mempool": pay_tx.hash in node.getrawmempool(),
                                  "connected": peer.is_connected and len(node.getpeerinfo()) == 1}

        self.log.info("outputs_p2p_tr: a peer's payment to P2TR is refused and the peer stays connected")
        tr_tx = self.p2sh_spend(f[7], pay_to=P2TR)
        logged = self.logged_refusal(node, peer, msg_tx(tr_tx), reason="scriptpubkey")
        results["outputs_p2p_tr"] = {"logged": logged, "in_mempool": tr_tx.hash in node.getrawmempool(),
                                     "connected": peer.is_connected and len(node.getpeerinfo()) == 1}

        self.log.info("blinding: an unnecessary witness is refused; the same transaction without it is accepted")
        blind_tx = self.p2sh_spend(f[3], witness=[b"a" * 400])
        logged = self.logged_refusal(node, peer, msg_tx(blind_tx))
        refused = blind_tx.hash not in node.getrawmempool()
        peer.send_and_ping(msg_no_witness_tx(blind_tx))
        results["blinding"] = {"logged": logged, "refused": refused, "accepted_without_witness": blind_tx.hash in node.getrawmempool()}

        self.log.info("package: a witness child of a non-witness parent is refused")
        parent = self.p2sh_spend(f[5], pay_to=P2SH_P2WSH)
        child = self.p2sh_p2wsh_spend((COutPoint(parent.sha256, 0), parent.vout[0].nValue))
        package = {"error": None}
        try:
            node.submitpackage([parent.serialize().hex(), child.serialize_with_witness().hex()])
        except JSONRPCException as e:
            package["error"] = e.error["message"]
        mempool = node.getrawmempool()
        package.update(parent_in_mempool=parent.hash in mempool, child_in_mempool=child.hash in mempool)
        results["package"] = package

        self.log.info("stem: the Dandelion path refuses the P2WSH spend, from RPC and from a peer")
        stem_node = self.nodes[1]
        self.assert_still_defined(stem_node)
        # 0 stem rpc, 1 stem p2p, 2 stem_out rpc, 3 stem_out p2p, 4 stem_ovr
        sf = self.fund(stem_node, [P2WSH, P2WSH, P2SH, P2SH, P2WSH])
        results["stem"] = self.submit(stem_node, self.p2wsh_spend(sf[0]))
        stem_peer = stem_node.add_p2p_connection(P2PInterface())
        logged = self.logged_refusal(stem_node, stem_peer, msg_dandeliontx(self.p2wsh_spend(sf[1])))
        results["stem_p2p"] = {"logged": logged, "connected": stem_peer.is_connected and len(stem_node.getpeerinfo()) == 1}

        self.log.info("stem_out: the Dandelion path refuses a payment to P2WSH or P2TR, from RPC and from a peer")
        r = self.submit(stem_node, self.p2sh_spend(sf[2], pay_to=P2WSH))
        stem_out = {"rpc": r["error"] if r["test_accept"] == r["error"] and not r["in_mempool"] else r}
        stem_out["p2p_logged"] = self.logged_refusal(stem_node, stem_peer, msg_dandeliontx(self.p2sh_spend(sf[3], pay_to=P2WSH)),
                                                     reason="scriptpubkey")
        r = self.submit(stem_node, self.p2sh_spend(sf[2], pay_to=P2TR))
        stem_out["rpc_tr"] = r["error"] if r["test_accept"] == r["error"] and not r["in_mempool"] else r
        stem_out["p2p_tr_logged"] = self.logged_refusal(stem_node, stem_peer, msg_dandeliontx(self.p2sh_spend(sf[3], pay_to=P2TR)),
                                                        reason="scriptpubkey")
        stem_out["connected"] = stem_peer.is_connected and len(stem_node.getpeerinfo()) == 1
        results["stem_out"] = stem_out

        self.log.info("stem_ovr: with -prematurewitness the Dandelion path accepts the P2WSH spend")
        stem_ovr = {"started": False}
        error = self.restart_with(1, STAGED + ["-dandelion=1", "-prematurewitness"])
        if error is not None:
            stem_ovr["error"] = error
        else:
            stem_ovr["started"] = True
            self.assert_still_defined(self.nodes[1])
            r = self.submit(self.nodes[1], self.p2wsh_spend(sf[4]))
            stem_ovr.update(test_accept=r["test_accept"], error=r["error"])
        results["stem_ovr"] = stem_ovr

        self.log.info("override: with -prematurewitness the P2WSH spend is accepted")
        override = {"started": False}
        error = self.restart_with(2, STAGED + ["-prematurewitness"])
        if error is not None:
            override["error"] = error
        else:
            override["started"] = True
            override_node = self.nodes[2]
            self.assert_still_defined(override_node)
            r = self.submit(override_node, self.p2wsh_spend(self.fund(override_node, [P2WSH])[0]))
            override.update(test_accept=r["test_accept"], error=r["error"], in_mempool=r["in_mempool"])
        results["override"] = override

        self.log.info("active: at the last block before activation the same spends are accepted and then mined")
        active = {"error": None}
        try:
            self.generate(node, ACTIVATION_HEIGHT - 2 - node.getblockcount(), sync_fun=self.no_op)  # tip 430
            assert_equal(self.segwit(node)["active"], False)
            self.generate(node, 1, sync_fun=self.no_op)  # tip 431: mempool acceptance uses the next block's rules
            assert_equal(self.segwit(node)["active"], True)
            payment = self.p2sh_spend(f[6], pay_to=P2WPKH)
            payment_tr = self.p2sh_spend(f[8], pay_to=P2TR)
            payment_v2 = self.p2sh_spend(f[9], pay_to=WITNESS_V2)
            for tx in (rpc_native, rpc_wrapped, payment, payment_tr, payment_v2):
                node.sendrawtransaction(tx.serialize_with_witness().hex())
            peer.send_and_ping(msg_tx(p2p_tx))
            txids = [tx.hash for tx in (rpc_native, rpc_wrapped, payment, payment_tr, payment_v2, p2p_tx)]
            active["accepted"] = all(txid in node.getrawmempool() for txid in txids)
            block = self.generate(node, 1, sync_fun=self.no_op)[0]  # block 432, the first under active rules
            assert_equal(node.getblockcount(), ACTIVATION_HEIGHT)
            active["mined"] = all(txid in node.getblock(block)["tx"] for txid in txids)
        except (AssertionError, JSONRPCException) as e:
            active["error"] = f"{type(e).__name__}: {e}"
        results["active"] = active

        self.log.info("segwit_only: with SegWit active for the next block and Taproot never active, P2TR and v2 payments stay refused")
        so_node = self.nodes[3]
        segwit_only = {"error": None}
        try:
            # 0 P2WPKH payment, 1 P2TR payment, 2 witness v2 payment
            sof = self.fund(so_node, [P2SH, P2SH, P2SH])
            self.generate(so_node, ACTIVATION_HEIGHT - 1 - so_node.getblockcount(), sync_fun=self.no_op)  # tip 431
            deps = so_node.getdeploymentinfo()["deployments"]
            # getdeploymentinfo leaves out a deployment that can never activate
            segwit_only.update(segwit_active=deps["segwit"]["active"], taproot_active=deps.get("taproot", {}).get("active", False))
            r = self.submit(so_node, self.p2sh_spend(sof[0], pay_to=P2WPKH))
            segwit_only["p2wpkh_in_mempool"] = r["in_mempool"]
            for name, i, script in (("p2tr", 1, P2TR), ("v2", 2, WITNESS_V2)):
                r = self.submit(so_node, self.p2sh_spend(sof[i], pay_to=script))
                segwit_only[name] = r["error"] if r["test_accept"] == r["error"] and not r["in_mempool"] else r
        except (AssertionError, JSONRPCException) as e:
            segwit_only["error"] = f"{type(e).__name__}: {e}"
        results["segwit_only"] = segwit_only

        self.log.info("segwit_versions: Bitcoin Core's test_segwit_versions from before 0.19, with SegWit active and Taproot never active")
        # Copied from Bitcoin Core's p2p_segwit.py as of c634b1e207^. node3 plays Core's node1 (std_node), node4 its
        # node0 (test_node). The asserts that took a node and an accepted= value now record what each node took.
        versions = {"error": None}
        try:
            node4 = self.nodes[4]
            self.generate(so_node, 1, sync_fun=self.no_op)  # mines the P2WPKH payment above; SegWit is now active
            self.connect_nodes(4, 3)
            self.sync_blocks([so_node, node4])
            std_node = so_node.add_p2p_connection(P2PInterface())
            test_node = node4.add_p2p_connection(P2PInterface())

            NUM_SEGWIT_VERSIONS = 17  # will test OP_0, OP1, ..., OP_16
            # Core split one UTXO into 17 OP_TRUE outputs with a block; fund() does the same.
            utxo = self.fund(so_node, [CScript([OP_TRUE])] * NUM_SEGWIT_VERSIONS)
            self.sync_blocks([so_node, node4])
            temp_utxo = []
            tx = CTransaction()
            witness_program = CScript([OP_TRUE])
            witness_hash = sha256(witness_program)
            assert_equal(len(so_node.getrawmempool()), 0)
            node3_took, node4_refused = [], []
            for version in list(range(OP_1, OP_16 + 1)) + [OP_0]:
                # First try to spend to a future version segwit script_pubkey.
                script_pubkey = CScript([CScriptOp(version), witness_hash])
                tx.vin = [CTxIn(utxo[0][0], b"")]
                tx.vout = [CTxOut(utxo[0][1] - 1000, script_pubkey)]
                tx.rehash()
                number = 0 if version == OP_0 else version - OP_1 + 1
                if self.took(so_node, std_node, tx):
                    node3_took.append(number)
                if not self.took(node4, test_node, tx):
                    node4_refused.append(number)
                utxo.pop(0)
                temp_utxo.append((COutPoint(tx.sha256, 0), tx.vout[0].nValue))
            versions.update(node3_took=node3_took, node4_refused=node4_refused)

            self.generate(node4, 1, sync_fun=lambda: self.sync_blocks([so_node, node4]))  # Mine all the transactions
            assert len(node4.getrawmempool()) == 0

            # Finally, verify that version 0 -> version 1 transactions
            # are non-standard
            script_pubkey = CScript([CScriptOp(OP_1), witness_hash])
            tx2 = CTransaction()
            tx2.vin = [CTxIn(COutPoint(tx.sha256, 0), b"")]
            tx2.vout = [CTxOut(tx.vout[0].nValue - 1000, script_pubkey)]
            tx2.wit.vtxinwit.append(CTxInWitness())
            tx2.wit.vtxinwit[0].scriptWitness.stack = [witness_program]
            tx2.rehash()
            # Gets accepted to node4, because standardness of outputs isn't
            # checked with -acceptnonstdtxn
            versions["v0_to_v1"] = {"node4": self.took(node4, test_node, tx2), "node3": self.took(so_node, std_node, tx2)}
            temp_utxo.pop()  # last entry in temp_utxo was the output we just spent
            temp_utxo.append((COutPoint(tx2.sha256, 0), tx2.vout[0].nValue))

            # Spend everything in temp_utxo back to an OP_TRUE output.
            tx3 = CTransaction()
            total_value = 0
            for outpoint, value in temp_utxo:
                tx3.vin.append(CTxIn(outpoint, b""))
                tx3.wit.vtxinwit.append(CTxInWitness())
                total_value += value
            tx3.wit.vtxinwit[-1].scriptWitness.stack = [witness_program]
            tx3.vout.append(CTxOut(total_value - 1000, CScript([OP_TRUE])))
            tx3.rehash()
            # Spending a higher version witness output is not allowed by policy,
            # even with -acceptnonstdtxn. Core expected "reserved for soft-fork upgrades": before 0.21 it had no
            # Taproot rules, so the first input, a 32-byte v1 program, was just a future version. argentum's mempool
            # checks the Taproot rules before activation too, and that input, with no witness, fails them first.
            # SCRIPT_VERIFY_TAPROOT is a mandatory flag, so that failure scores its sender 100; node4's noban
            # whitelist, Core's setting for its node0, keeps test_node connected.
            with node4.assert_debug_log(expected_msgs=["Witness program was passed an empty witness"]):
                versions["spend_node4"] = self.took(node4, test_node, tx3)

            # Building a block with the transaction must be valid, however.
            self.generateblock(node4, output=MiniWallet(node4, mode=MiniWalletMode.RAW_P2PK).get_descriptor(),
                               transactions=[tx2.serialize_with_witness().hex(), tx3.serialize_with_witness().hex()],
                               sync_fun=lambda: self.sync_blocks([so_node, node4]))
        except (AssertionError, JSONRPCException) as e:
            versions["error"] = f"{type(e).__name__}: {e}"
        results["segwit_versions"] = versions

        expected = {
            "rpc_native": REFUSED,
            "rpc_wrapped": REFUSED,
            "outputs": {"p2wpkh": "scriptpubkey", "p2wsh": "scriptpubkey", "p2tr": "scriptpubkey", "v2": "scriptpubkey", "p2sh": True},
            "p2p": {"logged": True, "in_mempool": False, "connected": True},
            "outputs_p2p": {"logged": True, "in_mempool": False, "connected": True},
            "outputs_p2p_tr": {"logged": True, "in_mempool": False, "connected": True},
            "blinding": {"logged": True, "refused": True, "accepted_without_witness": True},
            "package": {"error": f"{child.hash} failed: no-witness-yet", "parent_in_mempool": True, "child_in_mempool": False},
            "stem": REFUSED,
            "stem_p2p": {"logged": True, "connected": True},
            "stem_out": {"rpc": "scriptpubkey", "p2p_logged": True, "rpc_tr": "scriptpubkey", "p2p_tr_logged": True, "connected": True},
            "stem_ovr": {"started": True, "test_accept": "allowed", "error": None},
            "override": {"started": True, "test_accept": "allowed", "error": None, "in_mempool": True},
            "active": {"error": None, "accepted": True, "mined": True},
            "segwit_only": {"error": None, "segwit_active": True, "taproot_active": False, "p2wpkh_in_mempool": True,
                            "p2tr": "scriptpubkey", "v2": "scriptpubkey"},
            "segwit_versions": {"error": None, "node3_took": [], "node4_refused": [], "v0_to_v1": {"node4": True, "node3": False},
                                "spend_node4": False},
        }
        for arm, r in results.items():
            self.log.info(f"{arm}: {r}")
        failures = [f"{arm}: got {results[arm]}, expected {want}" for arm, want in expected.items() if results.get(arm) != want]
        assert not failures, "arms failed -- " + "; ".join(failures)


if __name__ == '__main__':
    PrematureWitnessRejectTest().main()
