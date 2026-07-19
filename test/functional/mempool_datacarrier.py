#!/usr/bin/env python3
# Copyright (c) 2020-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test datacarrier functionality"""
from test_framework.messages import (
    CTxOut,
)
from test_framework.script import (
    CScript,
    OP_RETURN,
)
from test_framework.test_framework import DigiByteTestFramework
from test_framework.test_node import TestNode
from test_framework.util import (
    assert_raises_rpc_error,
    random_bytes,
)
from test_framework.wallet import MiniWallet


# arg: an explicit, small -datacarriersize used on node2 to exercise the boundary logic (the
# default is now effectively uncapped, so a node relying on the default accepts essentially any
# single data output; the knob is proven with an explicit cap instead).
EXPLICIT_CAP = 83


class DataCarrierTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 4
        self.extra_args = [
            ["-dandelion=0"],
            ["-datacarrier=0", "-dandelion=0"],
            ["-datacarrier=1", f"-datacarriersize={EXPLICIT_CAP}", "-dandelion=0"],
            ["-datacarrier=1", f"-datacarriersize=2", "-dandelion=0"],
        ]

    def test_null_data_transaction(self, node: TestNode, data, success: bool) -> None:
        tx = self.wallet.create_self_transfer(fee_rate=0)["tx"]
        data = [] if data is None else [data]
        tx.vout.append(CTxOut(nValue=0, scriptPubKey=CScript([OP_RETURN] + data)))
        tx.vout[0].nValue -= tx.get_vsize() * 400  # argentum: 400 sat/vB, 2x the 200 sat/vB launch floor

        tx_hex = tx.serialize().hex()

        if success:
            self.wallet.sendrawtransaction(from_node=node, tx_hex=tx_hex)
            assert tx.rehash() in node.getrawmempool(True), f'{tx_hex} not in mempool'
        else:
            assert_raises_rpc_error(-26, "scriptpubkey", self.wallet.sendrawtransaction, from_node=node, tx_hex=tx_hex)

    def test_multiple_data_outputs(self, node: TestNode, count: int, success: bool) -> None:
        # arg: multiple OP_RETURN outputs in one tx (no longer restricted to a single data output).
        tx = self.wallet.create_self_transfer(fee_rate=0)["tx"]
        for _ in range(count):
            tx.vout.append(CTxOut(nValue=0, scriptPubKey=CScript([OP_RETURN, random_bytes(20)])))
        tx.vout[0].nValue -= tx.get_vsize() * 400
        tx_hex = tx.serialize().hex()
        if success:
            self.wallet.sendrawtransaction(from_node=node, tx_hex=tx_hex)
            assert tx.rehash() in node.getrawmempool(True), f'{tx_hex} not in mempool'
        else:
            assert_raises_rpc_error(-26, "scriptpubkey", self.wallet.sendrawtransaction, from_node=node, tx_hex=tx_hex)

    def run_test(self):
        self.wallet = MiniWallet(self.nodes[0])

        # Boundary data sized against node2's EXPLICIT cap (node0's default is uncapped).
        at_cap_data = random_bytes(EXPLICIT_CAP - 3)     # OP_RETURN + pushdata(2) + data == EXPLICIT_CAP
        over_cap_data = random_bytes(EXPLICIT_CAP - 2)    # one byte over the cap
        under_cap_data = random_bytes(EXPLICIT_CAP - 4)
        large_data = random_bytes(20000)                  # far beyond the old 80-byte cap
        one_byte = random_bytes(1)
        zero_bytes = random_bytes(0)

        self.log.info("Default node relays large data output (data carrier effectively uncapped).")
        self.test_null_data_transaction(node=self.nodes[0], data=large_data, success=True)
        self.test_null_data_transaction(node=self.nodes[0], data=at_cap_data, success=True)

        self.log.info("Default node relays multiple OP_RETURN outputs in one transaction.")
        self.test_multiple_data_outputs(node=self.nodes[0], count=2, success=True)
        self.test_multiple_data_outputs(node=self.nodes[0], count=5, success=True)

        self.log.info("Node with -datacarrier=0 rejects any data output; and rejects multiple.")
        self.test_null_data_transaction(node=self.nodes[1], data=at_cap_data, success=False)
        self.test_multiple_data_outputs(node=self.nodes[1], count=2, success=False)

        self.log.info("Explicit-cap node accepts at the cap and rejects one byte over it.")
        self.test_null_data_transaction(node=self.nodes[2], data=at_cap_data, success=True)
        self.test_null_data_transaction(node=self.nodes[2], data=over_cap_data, success=False)
        self.test_null_data_transaction(node=self.nodes[2], data=under_cap_data, success=True)
        self.test_null_data_transaction(node=self.nodes[2], data=large_data, success=False)

        self.log.info("Testing a null data transaction with no data.")
        self.test_null_data_transaction(node=self.nodes[0], data=None, success=True)
        self.test_null_data_transaction(node=self.nodes[1], data=None, success=False)
        self.test_null_data_transaction(node=self.nodes[2], data=None, success=True)
        self.test_null_data_transaction(node=self.nodes[3], data=None, success=True)

        self.log.info("Testing a null data transaction with zero bytes of data.")
        self.test_null_data_transaction(node=self.nodes[0], data=zero_bytes, success=True)
        self.test_null_data_transaction(node=self.nodes[1], data=zero_bytes, success=False)
        self.test_null_data_transaction(node=self.nodes[2], data=zero_bytes, success=True)
        self.test_null_data_transaction(node=self.nodes[3], data=zero_bytes, success=True)

        self.log.info("Testing a null data transaction with one byte of data.")
        self.test_null_data_transaction(node=self.nodes[0], data=one_byte, success=True)
        self.test_null_data_transaction(node=self.nodes[1], data=one_byte, success=False)
        self.test_null_data_transaction(node=self.nodes[2], data=one_byte, success=True)
        self.test_null_data_transaction(node=self.nodes[3], data=one_byte, success=False)


if __name__ == '__main__':
    DataCarrierTest().main()
