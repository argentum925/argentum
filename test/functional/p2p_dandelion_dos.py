#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Wire-level tests for the Dandelion++ stem path.

Stem transactions arrive unsolicited and are fully validated, including script
checks, so the handler needs the DoS protections the ordinary transaction path
already has. This exercises the receive path in both directions:

1. ACCEPTANCE -- a valid stem transaction sent to node0 over the wire is
   embargoed, fluffed into node0's mempool, and relayed on to node1.
2. REJECTION (policy) -- a stem transaction conflicting with node0's mempool is
   refused by the stem layer and never relayed. Conflicting is not invalid, so
   the sender is not punished, but a resend is served from the reject cache
   instead of being validated again.
3. REJECTION (consensus) -- a consensus-invalid stem transaction is refused and
   the sending peer is discouraged.
"""

from decimal import Decimal

from test_framework.messages import COIN, msg_dandeliontx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

FEE = Decimal("0.00070000")


class P2PDandelionDoSTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        # Dandelion is on by default; the stem path is how transactions really arrive.
        self.extra_args = [[
            "-dandelion=1",
            "-debug=mempool",
            "-debug=mempoolrej",
            "-debug=dandelion",
            "-debug=net",
        ]] * 2

    def run_test(self):
        node0, node1 = self.nodes
        self.wallet = MiniWallet(node0)
        self.generate(self.wallet, 120)

        self.test_wire_acceptance(node0, node1)
        self.test_conflict_refused(node0)
        self.test_consensus_invalid_discouraged(node0)

    def log_has(self, node, needle):
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
            return needle in dl.read()

    def test_wire_acceptance(self, node0, node1):
        self.log.info("A valid stem transaction is fluffed and relayed to the second node")
        peer = node0.add_p2p_connection(P2PInterface())
        tx = self.wallet.create_self_transfer(fee=FEE)

        peer.send_and_ping(msg_dandeliontx(tx["tx"]))
        self.wait_until(lambda: self.log_has(node0, "accepted {}".format(tx["txid"])), timeout=30)

        # The embargo is DANDELION_EMBARGO_MINIMUM plus a Poisson delay, so allow
        # generous headroom before the transaction is fluffed into the mempool.
        self.wait_until(lambda: tx["txid"] in node0.getrawmempool(), timeout=120)
        # ...and from there it must reach the second node over the wire.
        self.wait_until(lambda: tx["txid"] in node1.getrawmempool(), timeout=60)

        node0.disconnect_p2ps()
        # Confirm it so the next case starts from an empty mempool.
        self.generate(self.wallet, 1)
        assert_equal(node0.getrawmempool(), [])

    def test_conflict_refused(self, node0):
        self.log.info("A stem transaction conflicting with the mempool is refused, not relayed, and not revalidated on resend")
        coin = self.wallet.get_utxo()
        tx_first = self.wallet.create_self_transfer(utxo_to_spend=coin, fee=FEE)
        # A locally submitted transaction is stemmed too while a Dandelion destination
        # exists, so it reaches the mempool only once its own embargo expires. The
        # conflict below has to be raced against the mempool, not the stempool.
        node0.sendrawtransaction(tx_first["hex"])
        self.wait_until(lambda: tx_first["txid"] in node0.getrawmempool(), timeout=180)

        # Same input, higher fee. On the direct path this is txn-mempool-conflict;
        # first-seen has no replacement.
        tx_conflict = self.wallet.create_self_transfer(utxo_to_spend=coin, fee=2 * FEE)
        peer = node0.add_p2p_connection(P2PInterface())

        with node0.assert_debug_log(expected_msgs=["txn-mempool-conflict"],
                                    unexpected_msgs=["accepted {}".format(tx_conflict["txid"])],
                                    timeout=10):
            peer.send_and_ping(msg_dandeliontx(tx_conflict["tx"]))

        # The reject cache must serve the resend; revalidating is the DoS.
        with node0.assert_debug_log(expected_msgs=["already rejected; not revalidating"], timeout=10):
            peer.send_and_ping(msg_dandeliontx(tx_conflict["tx"]))

        # Conflicting is not invalid, so the sender keeps its connection.
        assert peer.is_connected

        assert tx_first["txid"] in node0.getrawmempool()
        assert tx_conflict["txid"] not in node0.getrawmempool()
        assert_equal(len(node0.getrawmempool()), 1)

        node0.disconnect_p2ps()
        self.generate(self.wallet, 1)
        assert_equal(node0.getrawmempool(), [])

    def test_consensus_invalid_discouraged(self, node0):
        self.log.info("A consensus-invalid stem transaction gets the sender discouraged")
        utxo = self.wallet.get_utxo()
        bad = self.wallet.create_self_transfer(utxo_to_spend=utxo)
        # Spend more than the input holds: bad-txns-in-belowout, a consensus failure.
        # MiniWallet's outputs are anyone-can-spend, so no signature is invalidated.
        bad["tx"].vout[0].nValue = int(utxo["value"] * COIN) + COIN
        bad_txid = bad["tx"].rehash()

        peer = node0.add_p2p_connection(P2PInterface())
        with node0.assert_debug_log(expected_msgs=["bad-txns-in-belowout", "Misbehaving"], timeout=10):
            peer.send_message(msg_dandeliontx(bad["tx"]))
            peer.wait_for_disconnect()

        assert bad_txid not in node0.getrawmempool()


if __name__ == '__main__':
    P2PDandelionDoSTest().main()
