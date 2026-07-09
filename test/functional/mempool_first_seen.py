#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test argentum's first-seen-final mempool (replace-by-fee is removed).

Coverage:
1. RPC REJECT — a transaction conflicting with an in-mempool transaction is
   rejected with txn-mempool-conflict regardless of fee or nSequence
   ("signaling" sequences mean nothing; there is no RBF).
2. P2P REJECT (adversarial) — a peer sending the conflicting transaction over
   the wire does not get it accepted or relayed, and is NOT punished
   (policy rejection, not invalidity).
3. CONSENSUS ACCEPT — a BLOCK containing the conflicting transaction is still
   valid (first-seen is mempool policy, not consensus), and connecting it
   evicts the first-seen transaction as a block-conflict.
4. Chained unconfirmed spends (the CPFP shape) still work.
"""

from decimal import Decimal

from test_framework.blocktools import (
    add_witness_commitment,
    create_block,
    create_coinbase,
)
from test_framework.messages import COIN, tx_from_hex
from test_framework.p2p import P2PDataStore
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_raises_rpc_error,
)
from test_framework.wallet import MiniWallet


class MempoolFirstSeenTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        # dandelion off so tx propagation/logging is direct
        self.extra_args = [["-dandelion=0"]]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 105)  # mature some coins

        self.log.info("Put a first-seen transaction in the mempool")
        fee = Decimal("0.00070000")
        coin = self.wallet.get_utxo()
        # a "signaling" (sub-final) sequence — must make NO difference
        tx_first = self.wallet.create_self_transfer(
            utxo_to_spend=coin, sequence=0xfffffffd, fee=fee)
        node.sendrawtransaction(tx_first["hex"])
        assert tx_first["txid"] in node.getrawmempool()

        self.log.info("1) RPC: conflicting double-fee tx is rejected (txn-mempool-conflict)")
        tx_conflict = self.wallet.create_self_transfer(
            utxo_to_spend=coin, sequence=0xfffffffd, fee=2 * fee)
        assert_raises_rpc_error(-26, "txn-mempool-conflict",
                                node.sendrawtransaction, tx_conflict["hex"])
        testres = node.testmempoolaccept([tx_conflict["hex"]])[0]
        assert_equal(testres["allowed"], False)
        assert_equal(testres["reject-reason"], "txn-mempool-conflict")
        # the first-seen tx is untouched
        assert tx_first["txid"] in node.getrawmempool()

        self.log.info("2) P2P: a peer sending the conflict is refused but NOT punished")
        peer = node.add_p2p_connection(P2PDataStore())
        peer.send_txs_and_test([tx_conflict["tx"]], node, success=False,
                               reject_reason="txn-mempool-conflict")
        assert tx_first["txid"] in node.getrawmempool()
        assert tx_conflict["txid"] not in node.getrawmempool()
        # policy rejection is not misbehavior: the peer stays connected
        peer.sync_with_ping()
        assert_equal(len(node.getpeerinfo()), 1)
        node.disconnect_p2ps()

        self.log.info("3) Consensus: a BLOCK with the conflicting tx is valid and evicts the original")
        tip = int(node.getbestblockhash(), 16)
        height = node.getblockcount() + 1
        block = create_block(tip, create_coinbase(height), txlist=[tx_conflict["hex"]])
        add_witness_commitment(block)
        block.solve()
        assert_equal(node.submitblock(block.serialize().hex()), None)
        assert_equal(node.getbestblockhash(), block.hash)
        # first-seen tx evicted as a block-conflict; the mined conflict's output exists
        assert tx_first["txid"] not in node.getrawmempool()
        assert node.gettxout(tx_conflict["txid"], 0) is not None

        self.log.info("4) Chained unconfirmed spends (CPFP shape) still work")
        parent = self.wallet.send_self_transfer(from_node=node)
        child = self.wallet.send_self_transfer(
            from_node=node, utxo_to_spend=parent["new_utxo"])
        raw_pool = node.getrawmempool()
        assert parent["txid"] in raw_pool
        assert child["txid"] in raw_pool


if __name__ == '__main__':
    MempoolFirstSeenTest().main()
