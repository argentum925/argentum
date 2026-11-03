#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test a transaction that spends a witness program without its witness.

Such a transaction is not punished and stays out of the reject filter, since the same txid with its
witness may be fine. The node finds this out from the coins spent, without running the scripts again,
so a transaction with another fault as well is treated the same way.
"""
from test_framework.blocktools import COINBASE_MATURITY
from test_framework.key import ECKey
from test_framework.messages import (
    COutPoint,
    CTransaction,
    CTxIn,
    CTxInWitness,
    CTxOut,
    msg_no_witness_tx,
    msg_tx,
)
from test_framework.p2p import P2PInterface
from test_framework.script import (
    CScript,
    OP_1,
    SIGHASH_ALL,
    hash160,
    sign_input_segwitv0,
)
from test_framework.script_util import (
    key_to_p2pkh_script,
    key_to_p2wpkh_script,
    keyhash_to_p2pkh_script,
)
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# Above the minimum relay fee for these transactions.
FEE = 10_000_000
NO_WITNESS = "was not accepted: mandatory-script-verify-flag-failed (Witness program hash mismatch)"
EMPTY_WITNESS = "was not accepted: mandatory-script-verify-flag-failed (Witness program was passed an empty witness)"
BAD_SIGNATURE = "was not accepted: mandatory-script-verify-flag-failed (Signature must be zero for failed CHECK(MULTI)SIG operation)"


class WitnessStrippedTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def spend(self, coins, *, script_sigs=None):
        tx = CTransaction()
        tx.vin = [CTxIn(COutPoint(txid, n)) for txid, n in coins]
        if script_sigs:
            for tx_in, script_sig in zip(tx.vin, script_sigs):
                tx_in.scriptSig = script_sig
        tx.vout = [CTxOut(self.value - FEE, self.p2wpkh)]
        tx.rehash()
        return tx

    def send_refused(self, peer, tx, reason):
        # send_and_ping fails on a disconnect, but a score below the disconnect threshold leaves the peer
        # connected, so the log must show no score at all.
        with self.nodes[0].assert_debug_log([tx.hash, reason], unexpected_msgs=["Misbehaving"]):
            peer.send_and_ping(msg_no_witness_tx(tx))
        assert tx.hash not in self.nodes[0].getrawmempool()

    def run_test(self):
        node = self.nodes[0]
        wallet = MiniWallet(node)
        self.generate(wallet, COINBASE_MATURITY + 2)

        key = ECKey()
        key.generate()
        pubkey = key.get_pubkey().get_bytes()
        self.p2wpkh = key_to_p2wpkh_script(pubkey)
        p2pkh = key_to_p2pkh_script(pubkey)

        funding = wallet.create_self_transfer()["tx"]
        self.value = (funding.vout[0].nValue - FEE) // 4
        p2tr = CScript([OP_1, bytes(range(32))])
        funding.vout = [CTxOut(self.value, self.p2wpkh), CTxOut(self.value, p2pkh), CTxOut(self.value, self.p2wpkh), CTxOut(self.value, p2tr)]
        wallet.sendrawtransaction(from_node=node, tx_hex=funding.serialize().hex())
        self.generate(node, 1)
        funding.rehash()
        witness_coin = (funding.sha256, 0)
        legacy_coin = (funding.sha256, 1)
        other_witness_coin = (funding.sha256, 2)
        taproot_coin = (funding.sha256, 3)

        peer = node.add_p2p_connection(P2PInterface())

        self.log.info("With nothing else wrong, a stripped transaction can be sent again, and is fine with its witness")
        tx = self.spend([witness_coin])
        for _ in range(2):
            self.send_refused(peer, tx, NO_WITNESS)
        tx.wit.vtxinwit = [CTxInWitness()]
        tx.wit.vtxinwit[0].scriptWitness.stack = [pubkey]
        sign_input_segwitv0(tx, 0, keyhash_to_p2pkh_script(hash160(pubkey)), self.value, key)
        peer.send_and_ping(msg_tx(tx))
        assert_equal(node.getrawmempool(), [tx.hash])

        self.log.info("The same for a version 1 witness program")
        tx = self.spend([taproot_coin])
        for _ in range(2):
            self.send_refused(peer, tx, EMPTY_WITNESS)

        self.log.info("With a bad signature on another input as well, it is treated the same")
        bad_signature = key.sign_ecdsa(b"\x01" * 32) + bytes([SIGHASH_ALL])
        tx = self.spend([legacy_coin, other_witness_coin], script_sigs=[CScript([bad_signature, pubkey]), CScript()])
        for _ in range(2):
            self.send_refused(peer, tx, BAD_SIGNATURE)


if __name__ == '__main__':
    WitnessStrippedTest().main()
