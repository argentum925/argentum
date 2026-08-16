#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a chain of stem transactions survives embargo expiry in any batch order.

CheckDandelionEmbargoes sweeps expired embargoes once per second. A swept transaction
whose input is still under embargo cannot enter the mempool yet; BIP 156's failsafe is
that it is deferred -- its embargo re-arms to just after its parent's -- never dropped.
Deferral must not depend on the order the sweep examines its batch in: re-arming a
parent is exactly what makes its child deferrable, so a child examined earlier in the
same batch must still see its parent's re-arm. The sweep hands the batch over in txid
(internal-byte) order, so this test builds a grandparent -> parent -> child chain whose
child sorts BEFORE its parent, expires parent and child in one sweep while the
grandparent is still embargoed, and requires the whole chain to reach the mempool -- and
be announced -- once every embargo has run out.

The embargo timestamp is drawn from mocktime at submission, so submitting the parent and
child 30 mock-seconds in the past puts their expiry a full 30 seconds before the
grandparent's without touching the embargo machinery itself.
"""

from decimal import Decimal
import time

from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 60


class InvWatcher(P2PInterface):
    """Records plain transaction announcements, i.e. announcements that are not embargoed."""

    def __init__(self):
        super().__init__()
        self.tx_invs = []

    def on_inv(self, message):
        for inv in message.inv:
            # MSG_TX / MSG_WTX
            if inv.type in (1, 5):
                self.tx_invs.append(inv.hash)


class DandelionEmbargoChainTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
        ]]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)

        watcher = node.add_p2p_connection(InvWatcher())
        watcher.sync_with_ping()

        mock_time = int(time.time())
        node.setmocktime(mock_time)

        self.log.info("Create a grandparent -> parent -> child stem chain")
        grandparent = self.wallet.create_self_transfer()
        grandparent_txid = node.sendrawtransaction(grandparent["hex"], 0)

        # 30 mock-seconds in the past: parent and child expire while the grandparent,
        # submitted at mock_time, is still embargoed for another 30 seconds.
        node.setmocktime(mock_time - 30)
        parent = self.wallet.create_self_transfer(utxo_to_spend=grandparent["new_utxo"])
        parent_txid = node.sendrawtransaction(parent["hex"], 0)

        # The sweep examines its batch in internal-byte txid order, and deferral must
        # hold for a child in EITHER position. The harder half is the child sorting
        # below its parent, so regenerate (via locktime, which leaves the economics
        # untouched) until it does.
        parent_key = bytes.fromhex(parent_txid)[::-1]
        child = None
        for attempt in range(128):
            candidate = self.wallet.create_self_transfer(
                utxo_to_spend=parent["new_utxo"], locktime=attempt)
            if bytes.fromhex(candidate["txid"])[::-1] < parent_key:
                child = candidate
                break
        assert child is not None, "no child txid below the parent's in 128 locktime tries"
        child_txid = node.sendrawtransaction(child["hex"], 0)

        # All three are embargoed: nothing public, nothing announced.
        assert_equal(node.getrawmempool(), [])
        watcher.sync_with_ping()
        assert_equal(watcher.tx_invs, [])

        self.log.info("Expire parent and child in one sweep, grandparent still embargoed")
        deferral = "spends a still-embargoed parent; deferring its fluff"
        dropped = "missing inputs and no embargoed parent; dropping it from the stempool"
        with node.assert_debug_log(
                expected_msgs=["{} {}".format(child_txid, deferral),
                               "{} {}".format(parent_txid, deferral)],
                unexpected_msgs=["Failed to move tx {} to mempool: {}".format(child_txid, dropped),
                                 "Failed to move tx {} to mempool: {}".format(parent_txid, dropped)],
                timeout=10):
            node.setmocktime(mock_time + 35)

        # The deferrals re-armed, so nothing is public yet.
        assert_equal(node.getrawmempool(), [])

        self.log.info("Expire the grandparent: the whole chain fluffs")
        node.setmocktime(mock_time + EMBARGO_SECONDS + 10)
        self.wait_until(lambda: node.getrawmempool(), timeout=30)
        for txid in (grandparent_txid, parent_txid, child_txid):
            self.wait_until(lambda: txid in node.getrawmempool(), timeout=30)

        self.log.info("All three are announced in the clear once fluffed")
        # Announcements to inbound peers are trickle-scheduled against mocktime, so a
        # frozen clock would hold them back forever; jump far enough to flush any draw.
        node.setmocktime(mock_time + EMBARGO_SECONDS + 300)
        expected = {}
        for label, entry in (("grandparent", grandparent), ("parent", parent), ("child", child)):
            expected[label] = {int(entry["txid"], 16),
                               entry["tx"].calc_sha256(with_witness=True)}
        for label, hashes in expected.items():
            watcher.wait_until(lambda: hashes & set(watcher.tx_invs), timeout=30)


if __name__ == '__main__':
    DandelionEmbargoChainTest().main()
