#!/usr/bin/env python3
# Copyright (c) 2015-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test transaction signing using the signrawtransactionwithkey RPC."""

from test_framework.blocktools import (
    COINBASE_MATURITY,
)
from test_framework.address import (
    address_to_scriptpubkey,
    script_to_p2sh,
)
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_raises_rpc_error,
    find_vout_for_address,
)
from test_framework.messages import (
    tx_from_hex,
)
from test_framework.script import (
    SIGHASH_ALL,
    SIGHASH_ANYONECANPAY,
    SIGHASH_NONE,
    SIGHASH_SINGLE,
    CScript,
)
from test_framework.script_util import (
    key_to_p2pk_script,
    key_to_p2pkh_script,
    script_to_p2sh_p2wsh_script,
    script_to_p2wsh_script,
)
from test_framework.wallet import (
    getnewdestination,
)
from test_framework.wallet_util import (
    generate_keypair,
)

from decimal import (
    Decimal,
)

INPUTS = [
    # Valid pay-to-pubkey scripts for Argentum private keys
    {'txid': '9b907ef1e3c26fc71fe4a4b3580bc75264112f95050014157059c736f0202e71', 'vout': 0,
     'scriptPubKey': '76a9149e0fba4896c9771390bf1c931e368cf3494a24da88ac'},  # muvhu98Fut7AtvAEH5w6xKsuF7gAAPU3be
    {'txid': '83a4f6a6b73660e13ee6cb3c6063fa3759c50c9b7521d0536022961898f4fb02', 'vout': 0,
     'scriptPubKey': '76a9142ebba095e53b855b6ccb9ee969769eca5a90cd4f88ac'},  # mjn49T6MLAB55hWD9yuDVzDyawpqB2Ejzx
]
OUTPUTS = {'muvhu98Fut7AtvAEH5w6xKsuF7gAAPU3be': 0.1}

class SignRawTransactionWithKeyTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 2
        self.extra_args = [["-dandelion=0"], ["-dandelion=0"]]

    def send_to_address(self, addr, amount):
        input = {"txid": self.nodes[0].getblock(self.block_hash[self.blk_idx])["tx"][0], "vout": 0}
        output = {addr: amount}
        self.blk_idx += 1
        rawtx = self.nodes[0].createrawtransaction([input], output)
        txid = self.nodes[0].sendrawtransaction(self.nodes[0].signrawtransactionwithkey(rawtx, [self.nodes[0].get_deterministic_priv_key().key])["hex"], 0)
        return txid

    def assert_signing_completed_successfully(self, signed_tx):
        assert 'errors' not in signed_tx
        assert 'complete' in signed_tx
        assert_equal(signed_tx['complete'], True)

    def successful_signing_test(self):
        """Create and sign a valid raw transaction with one input.

        Expected results:

        1) The transaction has a complete set of signatures
        2) No script verification error occurred"""
        self.log.info("Test valid raw transaction with one input")
        privKeys = ['cNbYx7rivCbqNfixTPcQYdnJwMfskoNKXpfdKA6zDhLZtgQBQwHb', 'cUGbuu8BFYY7MJAejQJPiZoot9w7tqm1XjTFAneHASVm75eqcEv3']
        rawTx = self.nodes[0].createrawtransaction(INPUTS, OUTPUTS)
        rawTxSigned = self.nodes[0].signrawtransactionwithkey(rawTx, privKeys, INPUTS)

        self.assert_signing_completed_successfully(rawTxSigned)

    def witness_script_test(self):
        self.log.info("Test signing transaction to P2SH-P2WSH addresses without wallet")
        # Create a new P2SH-P2WSH 1-of-1 multisig address:
        embedded_privkey, embedded_pubkey = generate_keypair(wif=True)
        p2sh_p2wsh_address = self.nodes[1].createmultisig(1, [embedded_pubkey.hex()], "p2sh-segwit")
        # send transaction to P2SH-P2WSH 1-of-1 multisig address
        self.block_hash = self.generate(self.nodes[0], COINBASE_MATURITY + 1)
        self.blk_idx = 0
        self.send_to_address(p2sh_p2wsh_address["address"], 49.999)
        self.generate(self.nodes[0], 1)
        # Get the UTXO info from scantxoutset
        unspent_output = self.nodes[1].scantxoutset('start', [p2sh_p2wsh_address['descriptor']])['unspents'][0]
        spk = script_to_p2sh_p2wsh_script(p2sh_p2wsh_address['redeemScript']).hex()
        unspent_output['witnessScript'] = p2sh_p2wsh_address['redeemScript']
        unspent_output['redeemScript'] = script_to_p2wsh_script(unspent_output['witnessScript']).hex()
        assert_equal(spk, unspent_output['scriptPubKey'])
        # Now create and sign a transaction spending that output on node[0], which doesn't know the scripts or keys
        spending_tx = self.nodes[0].createrawtransaction([unspent_output], {getnewdestination()[2]: Decimal("49.998")})
        spending_tx_signed = self.nodes[0].signrawtransactionwithkey(spending_tx, [embedded_privkey], [unspent_output])
        self.assert_signing_completed_successfully(spending_tx_signed)

        # Now test with P2PKH and P2PK scripts as the witnessScript
        for tx_type in ['P2PKH', 'P2PK']:  # these tests are order-independent
            self.verify_txn_with_witness_script(tx_type)

    def verify_txn_with_witness_script(self, tx_type):
        self.log.info("Test with a {} script as the witnessScript".format(tx_type))
        embedded_privkey, embedded_pubkey = generate_keypair(wif=True)
        witness_script = {
            'P2PKH': key_to_p2pkh_script(embedded_pubkey).hex(),
            'P2PK': key_to_p2pk_script(embedded_pubkey).hex()
        }.get(tx_type, "Invalid tx_type")
        redeem_script = script_to_p2wsh_script(witness_script).hex()
        addr = script_to_p2sh(redeem_script)
        script_pub_key = address_to_scriptpubkey(addr).hex()
        # Fund that address (Argentum regtest flat coinbase reward is 3 ARG)
        txid = self.send_to_address(addr, 2)
        vout = find_vout_for_address(self.nodes[0], txid, addr)
        self.generate(self.nodes[0], 1)
        # Now create and sign a transaction spending that output on node[0], which doesn't know the scripts or keys
        spending_tx = self.nodes[0].createrawtransaction([{'txid': txid, 'vout': vout}], {getnewdestination()[2]: Decimal("1.999")})
        spending_tx_signed = self.nodes[0].signrawtransactionwithkey(spending_tx, [embedded_privkey], [{'txid': txid, 'vout': vout, 'scriptPubKey': script_pub_key, 'redeemScript': redeem_script, 'witnessScript': witness_script, 'amount': 2}])
        self.assert_signing_completed_successfully(spending_tx_signed)
        self.nodes[0].sendrawtransaction(spending_tx_signed['hex'])

    def invalid_sighashtype_test(self):
        self.log.info("Test signing transaction with invalid sighashtype")
        tx = self.nodes[0].createrawtransaction(INPUTS, OUTPUTS)
        privkeys = [self.nodes[0].get_deterministic_priv_key().key]
        assert_raises_rpc_error(-8, "'all' is not a valid sighash parameter.", self.nodes[0].signrawtransactionwithkey, tx, privkeys, sighashtype="all")

    def signature_sighash_bytes(self, signed_hex):
        """The sighash byte actually encoded in each input's signature.

        The DER signature is the first push of a P2PKH scriptSig and its final
        byte is the type the signer committed to. Reading it back from the
        produced transaction keeps this oracle independent of the signing code.
        """
        tx = tx_from_hex(signed_hex)
        sighash_bytes = []
        for txin in tx.vin:
            pushes = [el for el in CScript(txin.scriptSig) if isinstance(el, bytes)]
            sighash_bytes.append(pushes[0][-1])
        return sighash_bytes

    def sighash_type_encoding_test(self):
        """The type requested via sighashtype must be the type in the signature.

        'complete: true' alone cannot see this: a signature made with the wrong
        type is still internally consistent, so it verifies and relays. Each
        accepted type is requested and its byte asserted verbatim, so any two
        types are proven distinguishable by this oracle.
        """
        self.log.info("Test that the requested sighash type is the one encoded in the signatures")
        privkeys = ['cNbYx7rivCbqNfixTPcQYdnJwMfskoNKXpfdKA6zDhLZtgQBQwHb', 'cUGbuu8BFYY7MJAejQJPiZoot9w7tqm1XjTFAneHASVm75eqcEv3']
        # Every input needs a corresponding output: under SINGLE, SignTransaction
        # deliberately skips signing input i when i >= vout.size() ("Only sign
        # SIGHASH_SINGLE if there's a corresponding output", script/sign.cpp), and
        # the unsigned input surfaces as an error. Two inputs, so two outputs.
        sighash_outputs = {
            'muvhu98Fut7AtvAEH5w6xKsuF7gAAPU3be': 0.05,
            'mjn49T6MLAB55hWD9yuDVzDyawpqB2Ejzx': 0.05,
        }
        raw_tx = self.nodes[0].createrawtransaction(INPUTS, sighash_outputs)

        # Omitted sighashtype and explicit DEFAULT both coerce to ALL on the
        # BASE/WITNESS_V0 path (script/sign.cpp CreateSig).
        for request in (None, "DEFAULT"):
            signed = (self.nodes[0].signrawtransactionwithkey(raw_tx, privkeys, INPUTS) if request is None
                      else self.nodes[0].signrawtransactionwithkey(raw_tx, privkeys, INPUTS, request))
            self.assert_signing_completed_successfully(signed)
            assert_equal(self.signature_sighash_bytes(signed['hex']), [SIGHASH_ALL] * len(INPUTS))

        # Every explicit type accepted by SighashFromStr (core_read.cpp).
        for request, expected in (
            ("ALL", SIGHASH_ALL),
            ("NONE", SIGHASH_NONE),
            ("SINGLE", SIGHASH_SINGLE),
            ("ALL|ANYONECANPAY", SIGHASH_ALL | SIGHASH_ANYONECANPAY),
            ("NONE|ANYONECANPAY", SIGHASH_NONE | SIGHASH_ANYONECANPAY),
            ("SINGLE|ANYONECANPAY", SIGHASH_SINGLE | SIGHASH_ANYONECANPAY),
        ):
            signed = self.nodes[0].signrawtransactionwithkey(raw_tx, privkeys, INPUTS, request)
            self.assert_signing_completed_successfully(signed)
            assert_equal(self.signature_sighash_bytes(signed['hex']), [expected] * len(INPUTS))

    def run_test(self):
        self.successful_signing_test()
        self.witness_script_test()
        self.invalid_sighashtype_test()
        self.sighash_type_encoding_test()


if __name__ == '__main__':
    SignRawTransactionWithKeyTest().main()
