#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a rejection from the stempool does not blacklist a transaction for relay.

The stempool refuses transactions the mempool would accept: it carries its own rolling
minimum fee, and it holds stem transactions the mempool has never seen, so a transaction
can conflict there and nowhere else. Such a verdict says nothing about the transaction,
only about the stem pool it was offered to, so it must not reach the filter that gates
ordinary relay -- otherwise a transaction is refused from every peer until the next block,
which needs no attacker to happen and censors an ordinary payment when it does.

1. NOT BLACKLISTED -- a transaction rejected by the stempool because it conflicts with a
   stem transaction is still accepted when an ordinary peer sends it. The mempool has no
   conflict: it never saw the stem transaction.
2. STILL DEDUPLICATED -- the stem path must not revalidate what it has already rejected,
   so re-sending the same transaction on the stem path is answered with silence.
3. CLEARED BY A BLOCK -- a stem refusal the next block makes obsolete is revalidated when the
   transaction is stemmed again, even if no ordinary transaction relay happened in between.
   The reject filters are otherwise reset only when ordinary transaction relay next runs.

The control for case 1 is Z, an unrelated transaction sent by the same peer the same way:
it must be accepted, or the peer's relay path is broken and case 1 proves nothing.
"""

from decimal import Decimal

from test_framework.messages import CInv, MSG_WITNESS_TX, msg_inv, msg_tx, msg_dandeliontx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# Long enough that the stem transaction stays in the stempool for the whole test.
EMBARGO_SECONDS = 600


class QuietPeer(P2PInterface):
    def on_inv(self, message):
        pass


class DandelionStemRejectScopeTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=mempoolrej",
        ]]

    def log_size(self):
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(0, 2)
            return dl.tell()

    def log_since(self, offset):
        with open(self.nodes[0].debug_log_path, "rb") as dl:
            dl.seek(offset)
            return dl.read().decode("utf-8", errors="replace")

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 150)

        stem_peer = node.add_p2p_connection(QuietPeer())
        relay_peer = node.add_p2p_connection(QuietPeer())

        # AlreadyHaveTx() clears the reject filters on its first call after a tip change, so
        # draw that call now. Otherwise the check under test performs the reset itself and
        # reads an empty filter, which would pass whatever the code did.
        warmup = msg_inv()
        warmup.inv.append(CInv(MSG_WITNESS_TX, 1))
        relay_peer.send_and_ping(warmup)

        # X and Y spend the same output, so Y conflicts with X wherever X is held.
        utxo = self.wallet.get_utxo()
        x = self.wallet.create_self_transfer(utxo_to_spend=utxo, fee_rate=Decimal("0.003"))
        y = self.wallet.create_self_transfer(utxo_to_spend=utxo, fee_rate=Decimal("0.004"))
        z = self.wallet.create_self_transfer(fee_rate=Decimal("0.004"))

        self.log.info("Put X in the stempool; the mempool never sees it")
        stem_peer.send_and_ping(msg_dandeliontx(x["tx"]))
        assert x["txid"] not in node.getrawmempool(), "an embargoed stem transaction is not in the mempool"

        # Independent of any relay decision: the mempool itself would take Y.
        assert node.testmempoolaccept([y["hex"]], maxfeerate=0)[0]["allowed"], \
            "the mempool must be willing to accept Y, or case 1 proves nothing"

        self.log.info("Y on the stem path is rejected -- it conflicts with X there")
        offset = self.log_size()
        stem_peer.send_and_ping(msg_dandeliontx(y["tx"]))
        assert "txn-mempool-conflict" in self.log_since(offset), "Y must be rejected by the stempool"
        assert y["txid"] not in node.getrawmempool(), "the stem path does not add to the mempool"

        self.log.info("Case 1: an ordinary peer sending Y is still served by the mempool")
        relay_peer.send_and_ping(msg_tx(y["tx"]))
        assert y["txid"] in node.getrawmempool(), \
            "a stempool-only rejection must not blacklist Y for ordinary relay"

        self.log.info("Control: an unrelated transaction from the same peer is accepted")
        relay_peer.send_and_ping(msg_tx(z["tx"]))
        assert_equal(z["txid"] in node.getrawmempool(), True)

        self.log.info("Case 2: the stem path does not revalidate what it already rejected")
        # W conflicts with X too, so the stempool rejects it and records that verdict.
        w = self.wallet.create_self_transfer(utxo_to_spend=utxo, fee_rate=Decimal("0.005"))
        stem_peer.send_and_ping(msg_dandeliontx(w["tx"]))
        offset = self.log_size()
        stem_peer.send_and_ping(msg_dandeliontx(w["tx"]))
        assert "already rejected; not revalidating" in self.log_since(offset), \
            "a repeated stem transaction must not be validated again"

        self.log.info("Case 3: a block clears a stem refusal, with no ordinary relay in between")
        # T's locktime is the next block's height, so the stempool refuses it as non-final now and
        # the verdict is filed. Once that block exists T is final. From here on nothing sends an
        # inv or a tx, so ordinary relay cannot reset the filters for the stem path.
        t = self.wallet.create_self_transfer(locktime=node.getblockcount() + 1)
        offset = self.log_size()
        stem_peer.send_and_ping(msg_dandeliontx(t["tx"]))
        assert "non-final" in self.log_since(offset), "T must be refused as non-final before the block"
        offset = self.log_size()
        stem_peer.send_and_ping(msg_dandeliontx(t["tx"]))
        assert "already rejected; not revalidating" in self.log_since(offset), \
            "control: T's refusal must be on file, or the check below proves nothing"

        self.generate(self.wallet, 1, sync_fun=self.no_op)
        offset = self.log_size()
        stem_peer.send_and_ping(msg_dandeliontx(t["tx"]))
        log = self.log_since(offset)
        assert "already rejected; not revalidating" not in log, \
            "a block must clear a stem refusal even with no ordinary relay since"
        assert "accepted {}".format(t["txid"]) in log, "T is final now and must enter the stempool"


if __name__ == '__main__':
    DandelionStemRejectScopeTest().main()
