#!/usr/bin/env python3
# Copyright (c) 2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the wallet does not re-evaluate the finality of CONFIRMED
transactions against the current clock.

A transaction is sent with an nLockTime of (median-time-past of the tip - 1)
and then confirmed. The node clock is afterwards moved back to exactly that
nLockTime, at which point IsFinalTx() (`nLockTime < nBlockTime`, strict) would
consider the transaction NON-final if the wallet ever re-checked it. Every
wallet view of that output must nevertheless keep reporting it, because
finality is settled by the block that confirmed it, not by the wall clock.

Both the before and the after state are pinned to absolute, derived values, so
neither half can pass by agreeing with a wrong other half.
"""

from decimal import Decimal

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_greater_than,
)

# Amount sent to the timelocked address; the oracle for every "received" view.
SEND_AMOUNT = Decimal("5")


class WalletLocktimeTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def check_wallet_views(self, address, label, txid, when):
        """Assert the absolute state every wallet view must report.

        Values are derived, not sampled: exactly SEND_AMOUNT was paid to a
        freshly created address that is the only address carrying `label`, and
        it was confirmed by exactly one block, so depth is exactly 1.
        """
        node = self.nodes[0]
        self.log.info(f"Check wallet views {when} the clock moves back")

        assert_equal(node.getreceivedbyaddress(address), SEND_AMOUNT)
        assert_equal(node.getreceivedbylabel(label), SEND_AMOUNT)

        by_address = node.listreceivedbyaddress(address_filter=address)
        assert_equal(len(by_address), 1)
        assert_equal(by_address[0]["address"], address)
        assert_equal(by_address[0]["amount"], SEND_AMOUNT)
        assert_equal(by_address[0]["confirmations"], 1)
        assert_equal(by_address[0]["label"], label)
        assert_equal(by_address[0]["txids"], [txid])

        by_label = [e for e in node.listreceivedbylabel(include_empty=False) if e["label"] == label]
        assert_equal(len(by_label), 1)
        assert_equal(by_label[0]["amount"], SEND_AMOUNT)
        assert_equal(by_label[0]["confirmations"], 1)

        # The only wallet outputs at depth 1 are the ones our transaction
        # created (the block's own coinbase is immature, so it is not listed).
        recent = node.listunspent(maxconf=1)
        assert_equal(sorted({utxo["txid"] for utxo in recent}), [txid])
        ours = [utxo for utxo in recent if utxo["address"] == address]
        assert_equal(len(ours), 1)
        assert_equal(ours[0]["amount"], SEND_AMOUNT)
        assert_equal(ours[0]["confirmations"], 1)
        assert_equal(ours[0]["spendable"], True)

        # Cross-check two independent balance paths (GetBalance vs
        # AvailableCoins): with no unconfirmed wallet transactions the trusted
        # balance is exactly the sum of the spendable confirmed coins, and it
        # must be larger than the payment it contains (change plus the
        # pre-mined coinbases are also spendable).
        trusted = node.getbalances()["mine"]["trusted"]
        assert_equal(trusted, sum(utxo["amount"] for utxo in node.listunspent()))
        assert_greater_than(trusted, SEND_AMOUNT)

        return (
            node.getreceivedbyaddress(address),
            node.getreceivedbylabel(label),
            by_address,
            node.listreceivedbylabel(include_empty=False),
            trusted,
            recent,
        )

    def run_test(self):
        node = self.nodes[0]

        mtp_tip = node.getblockheader(node.getbestblockhash())["mediantime"]

        self.log.info("Get new address with label")
        label = "timelock⌛🔓"
        address = node.getnewaddress(label=label)
        assert_equal(node.getreceivedbyaddress(address), Decimal("0"))

        self.log.info("Send to new address with locktime")
        txid = node.send(
            outputs={address: SEND_AMOUNT},
            locktime=mtp_tip - 1,
        )["txid"]
        # The premise of the test: the transaction really does carry a time
        # based nLockTime that the mocked clock will sit exactly on.
        assert_equal(node.decoderawtransaction(node.gettransaction(txid)["hex"])["locktime"], mtp_tip - 1)
        self.generate(node, 1)
        assert_equal(node.gettransaction(txid)["confirmations"], 1)

        self.log.info("Check that clock cannot change finality of confirmed txs")
        before = self.check_wallet_views(address, label, txid, "before")

        uptime_before = node.uptime()
        node.setmocktime(mtp_tip - 1)
        # Prove the clock actually moved back, otherwise the checks below would
        # be pinning nothing at all.
        assert_greater_than(uptime_before, node.uptime())

        after = self.check_wallet_views(address, label, txid, "after")
        assert_equal(after, before)


if __name__ == "__main__":
    WalletLocktimeTest().main()
