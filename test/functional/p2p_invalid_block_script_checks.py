#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test a block that fails while its script checks are still running.

The block's first transaction after the coinbase queues signature checks, and the next one spends
a missing input and fails at once. The queued checks read data that ConnectBlock owns, so it must
not free that data until they are done.

On a normal build this test cannot show the bug: it passes whether or not ConnectBlock frees the
data too early, because the block has already failed and the results of the checks are thrown
away. A build with AddressSanitizer shows it. There, if the data is freed too early, the node is
expected to stop with a heap-use-after-free report for a read in SignatureHash by one of the queued
checks, so the test fails; if the data outlives the checks, the test passes and nothing is reported.

The same block without the failing transaction is accepted, which shows that the signatures are
good and the missing input is the block's only fault.
"""
import re

from test_framework.blocktools import (
    COINBASE_MATURITY,
    add_witness_commitment,
    create_block,
    create_coinbase,
)
from test_framework.key import ECKey
from test_framework.messages import (
    COutPoint,
    CTransaction,
    CTxIn,
    CTxInWitness,
    CTxOut,
    msg_block,
)
from test_framework.p2p import P2PDataStore
from test_framework.script import (
    hash160,
    sign_input_segwitv0,
)
from test_framework.script_util import (
    key_to_p2wpkh_script,
    keyhash_to_p2pkh_script,
)
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_greater_than,
)
from test_framework.wallet import MiniWallet

# Many checks, so that some are expected to be still queued when the node reaches the second transaction.
NUM_INPUTS = 300
# Above the minimum relay fee for a transaction with that many outputs.
FUNDING_FEE = 10_000_000


class InvalidBlockScriptChecksTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # Script checks go to worker threads only when there are some.
        self.extra_args = [["-par=4"]]

    def make_block(self, node, txs):
        block = create_block(int(node.getbestblockhash(), 16), create_coinbase(node.getblockcount() + 1), txlist=txs)
        add_witness_commitment(block)
        block.solve()
        return block

    def run_test(self):
        node = self.nodes[0]
        # The checks are queued only when the node has worker threads. It logs their number at startup.
        with open(node.debug_log_path, encoding="utf-8") as debug_log:
            workers = re.search(r"Script verification uses (\d+) additional threads", debug_log.read())
        assert workers is not None
        assert_greater_than(int(workers.group(1)), 0)

        wallet = MiniWallet(node)
        self.generate(wallet, COINBASE_MATURITY + 1)

        # Signature checks of version 0 witness inputs read the data under test. Inputs of the wallet's
        # own kind have no signature, and legacy inputs do not use it.
        key = ECKey()
        key.generate()
        pubkey = key.get_pubkey().get_bytes()
        script_pubkey = key_to_p2wpkh_script(pubkey)
        funding = wallet.create_self_transfer()["tx"]
        value = (funding.vout[0].nValue - FUNDING_FEE) // NUM_INPUTS
        funding.vout = [CTxOut(value, script_pubkey) for _ in range(NUM_INPUTS)]
        wallet.sendrawtransaction(from_node=node, tx_hex=funding.serialize().hex())
        self.generate(node, 1)
        funding.rehash()

        self.log.info(f"Spend {NUM_INPUTS} signed inputs in one transaction")
        spend = CTransaction()
        spend.vin = [CTxIn(COutPoint(funding.sha256, i)) for i in range(NUM_INPUTS)]
        spend.vout = [CTxOut(value * NUM_INPUTS - 100000, script_pubkey)]
        script_code = keyhash_to_p2pkh_script(hash160(pubkey))
        for i in range(NUM_INPUTS):
            spend.wit.vtxinwit.append(CTxInWitness())
            spend.wit.vtxinwit[i].scriptWitness.stack = [pubkey]
            sign_input_segwitv0(spend, i, script_code, value, key)

        missing = CTransaction()
        missing.vin = [CTxIn(COutPoint(0xdead, 0))]
        missing.vout = [CTxOut(1000, script_pubkey)]
        missing.rehash()

        self.log.info("A block whose second transaction fails while the first one's checks run is refused")
        tip = node.getbestblockhash()
        peer = node.add_p2p_connection(P2PDataStore())
        # The log line names the failing transaction, which must be the second one, not the signed one.
        with node.assert_debug_log([f"Consensus::CheckTxInputs: {missing.hash}, bad-txns-inputs-missingorspent"]):
            peer.send_message(msg_block(self.make_block(node, [spend, missing])))
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), tip)

        self.log.info("The same block without that transaction is accepted")
        peer = node.add_p2p_connection(P2PDataStore())
        good = self.make_block(node, [spend])
        peer.send_message(msg_block(good))
        peer.wait_until(lambda: node.getbestblockhash() == good.hash)
        assert_equal(node.getblockcount(), COINBASE_MATURITY + 3)


if __name__ == '__main__':
    InvalidBlockScriptChecksTest().main()
