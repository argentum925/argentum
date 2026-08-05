#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the stempool applies the relay policy the operator configured.

While Dandelion is enabled a locally submitted transaction is validated against the stempool
before it reaches the mempool, and a rejection there is returned to the caller as an outright RPC
failure. If the stempool does not carry the operator's policy settings it refuses transactions
under a policy the operator never chose, and the setting they did choose has no effect.

-dustrelayfee is the lever: node0's operator relaxes it to zero, so an output of any positive
value is acceptable and the node must accept its own transaction. node1 keeps the default and is
the control -- it must still reject the very same transaction as dust, which is what makes node0's
acceptance evidence of policy inheritance rather than of a trivially valid transaction.

The stempool has no RPC view, so the submission verdict is the oracle.
"""
from test_framework.blocktools import COINBASE_MATURITY
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_raises_rpc_error
from test_framework.wallet import MiniWallet

# Well below the dust threshold of any output type at the default dust feerate, and positive, so
# it is acceptable once the operator sets that feerate to zero.
TINY_OUTPUT = 10_000


class DandelionStempoolPolicyTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [
            ["-dandelion=1", "-dandelionfluff=0", "-dustrelayfee=0"],  # operator relaxed the policy
            ["-dandelion=1", "-dandelionfluff=0"],                     # control: default policy
        ]

    def run_test(self):
        relaxed, default_policy = self.nodes
        self.wallet = MiniWallet(relaxed)
        self.generate(self.wallet, COINBASE_MATURITY + 10)

        tx = self.wallet.create_self_transfer_multi(
            utxos_to_spend=[self.wallet.get_utxo()], num_outputs=1, amount_per_output=TINY_OUTPUT)

        self.log.info("Control: a node on the default dust policy rejects the transaction")
        assert_raises_rpc_error(-26, "dust", default_policy.sendrawtransaction, tx["hex"], 0)

        self.log.info("A node whose operator set -dustrelayfee=0 must accept the same transaction")
        txid = relaxed.sendrawtransaction(tx["hex"], 0)
        assert txid == tx["txid"], "accepted a different transaction than the one submitted"


if __name__ == '__main__':
    DandelionStempoolPolicyTest().main()
