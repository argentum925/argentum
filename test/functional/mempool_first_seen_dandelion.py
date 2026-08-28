#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that first-seen holds on the Dandelion++ stem path.

mempool_first_seen.py covers the direct paths with -dandelion=0, but Dandelion is
ON by default, so the stem path is how transactions actually arrive in production.
A stem transaction is validated against the STEMPOOL, which is a separate mempool,
so a transaction conflicting with one already in the main mempool is not seen as a
conflict there. Such a transaction can never be relayed: when its embargo expires it
is submitted to the main mempool, which rejects it as txn-mempool-conflict. Accepting
it into the stempool therefore buys nothing and costs a full validation (including
script checks) plus stempool memory for the length of the embargo, for a transaction
an unlimited number of which a peer can supply.

Coverage:
1. The main mempool keeps the first-seen transaction and never adopts the conflict
   (first-seen is not weakened by the stem path).
2. The stem layer does not accept a transaction that conflicts with the main mempool.
"""

from decimal import Decimal

from test_framework.messages import msg_dandeliontx, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet


class MempoolFirstSeenDandelionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        # Dandelion ON: regtest defaults it off (init.cpp InitParameterInteraction), so it is set
        # explicitly; it is the configuration the stem path needs.
        # arg: a short embargo because the first-seen transaction below is originated locally, so
        # it now waits out its embargo in the stempool before it reaches the mempool this test
        # needs it in. The conflict's own embargo is waited on explicitly further down.
        self.extra_args = [["-dandelion=1", "-dandelionembargo=2",
                            "-debug=mempool", "-debug=dandelion"]]

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 105)  # mature some coins

        self.log.info("Put a first-seen transaction in the main mempool")
        fee = Decimal("0.00070000")
        coin = self.wallet.get_utxo()
        tx_first = self.wallet.create_self_transfer(utxo_to_spend=coin, fee=fee)
        node.sendrawtransaction(tx_first["hex"])
        # It is embargoed first: with no stem destination the node holds it rather than announcing
        # it, and it enters the mempool when its timer expires. That is the behaviour under test
        # elsewhere; here it is only the setup, so wait for it.
        self.wait_until(lambda: tx_first["txid"] in node.getrawmempool(), timeout=60)

        # Same input, higher fee: on the direct paths this is txn-mempool-conflict.
        tx_conflict = self.wallet.create_self_transfer(utxo_to_spend=coin, fee=2 * fee)

        self.log.info("Send the conflict over the Dandelion stem path")
        # Every inbound connection is registered as a Dandelion inbound while
        # -dandelion=1, which is what the DANDELIONTX handler requires.
        peer = node.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_dandeliontx(tx_conflict["tx"]))

        def log_has(needle):
            with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
                return needle in dl.read()

        stem_accepted = log_has("AcceptToStemPool: peer=0: accepted {}".format(tx_conflict["txid"]))

        if stem_accepted:
            self.log.info("Wait out the embargo so the stem transaction is fluffed")
            # The fixed -dandelionembargo=2 set above (DandelionEmbargoDeadline, src/dandelion.cpp).
            self.wait_until(lambda: log_has("{} embargo expired".format(tx_conflict["txid"])),
                            timeout=90)

        self.log.info("First-seen holds: the conflict never reaches the main mempool")
        assert tx_first["txid"] in node.getrawmempool()
        assert tx_conflict["txid"] not in node.getrawmempool()
        assert_equal(len(node.getrawmempool()), 1)

        # The stem layer should not have taken the transaction at all: it conflicts with
        # the main mempool, so the fluff above could only ever fail. Accepting it costs a
        # full validation and stempool memory for the whole embargo, per transaction, and
        # a peer can supply an unlimited number of them.
        assert not stem_accepted, (
            "stempool accepted a transaction conflicting with the main mempool; "
            "first-seen is not enforced on the stem path")

        self.mempool_only_conflict(node, log_has)

    def mempool_only_conflict(self, node, log_has):
        """A conflict with a main-mempool transaction that is NOT in the stempool.

        Above, the first-seen transaction was originated here, so it is still in the
        stempool when the conflict arrives and the stempool's own conflict check
        refuses it. A transaction a peer relays to us as a plain transaction never
        enters the stempool, so that check sees nothing to conflict with, and the
        up-front check against the main mempool is the only thing that refuses the
        stem. Without it the double spend is accepted, held for a full embargo, and
        stemmed onward, for a transaction that can never enter the mempool.
        """
        self.log.info("Mempool-only conflict: the first-seen transaction arrives by plain relay")
        coin = self.wallet.get_utxo()
        fee = Decimal("0.00070000")
        tx_first = self.wallet.create_self_transfer(utxo_to_spend=coin, fee=fee)
        tx_conflict = self.wallet.create_self_transfer(utxo_to_spend=coin, fee=2 * fee)

        peer = node.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_tx(tx_first["tx"]))
        self.wait_until(lambda: tx_first["txid"] in node.getrawmempool(), timeout=30)

        peer.send_and_ping(msg_dandeliontx(tx_conflict["tx"]))

        # The peer number is not part of the needle: which peer carried it does not
        # change what is being asserted, and pinning it makes the oracle silently
        # stop matching if the connection order ever changes.
        assert not log_has("accepted {}".format(tx_conflict["txid"])), (
            "stempool accepted a transaction conflicting with the main mempool, which "
            "the stempool's own conflict check cannot see: the conflicting transaction "
            "is not in the stempool")
        assert log_has("{} from peer=".format(tx_conflict["txid"])) and log_has(
            "was not accepted: txn-mempool-conflict"), "the stem was not refused as a mempool conflict"
        mempool = node.getrawmempool()
        assert tx_first["txid"] in mempool
        assert tx_conflict["txid"] not in mempool


if __name__ == '__main__':
    MempoolFirstSeenDandelionTest().main()
