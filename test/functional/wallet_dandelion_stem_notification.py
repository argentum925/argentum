#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a transaction in the stem phase is not announced to subscribers.

A Dandelion transaction is embargoed: it has been handed to a single stem destination and to
nobody else, and its whole purpose is that observers cannot tell this node originated it. Accepting
it into the stempool must therefore not raise TransactionAddedToMempool, because every subscriber of
that signal -- the wallet layer here, and ZMQ where it is compiled in -- learns of the transaction
at the moment of origination, which is precisely what the stem phase hides.

The observer is an ordinary wallet that owns the destination address and did not create the
transaction. It must see nothing while the embargo is running, and must see the transaction once it
fluffs, since suppressing the announcement must not lose it.
"""
from test_framework.address import address_to_scriptpubkey
from test_framework.messages import CInv, MSG_DANDELION, msg_getdata
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 30
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1


class DandelionPeer(P2PInterface):
    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_inv(self, message):
        pass


class DandelionStemNotificationTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
        ]]

    def add_options(self, parser):
        self.add_wallet_options(parser)

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)

        self.log.info("Attach a stem destination, so an originated transaction is stemmed rather "
                      "than broadcast in the clear")
        dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)

        node.createwallet(wallet_name="observer")
        observer = node.get_wallet_rpc("observer")
        watched = observer.getnewaddress()
        assert_equal(observer.getbalance(), 0)
        assert_equal(len(observer.listtransactions()), 0)

        # An anyone-can-spend input carries no signature over the outputs, so redirecting the
        # output to the observer's address leaves the transaction valid.
        tx = self.wallet.create_self_transfer()["tx"]
        tx.vout[0].scriptPubKey = address_to_scriptpubkey(watched)
        tx.rehash()
        txid = node.sendrawtransaction(tx.serialize().hex(), 0)

        self.log.info("The transaction is embargoed in the stem phase, so the observer must not "
                      "have been told about it")
        # It really is embargoed: it is not in the mempool, and the node reports it as stemmed.
        assert txid not in node.getrawmempool(), "transaction reached the mempool; not embargoed"
        assert_equal(len(observer.listtransactions()), 0)
        assert_equal(observer.getbalance(), 0)
        assert_equal(observer.getbalances()["mine"]["untrusted_pending"], 0)

        self.log.info("Once the embargo expires the transaction fluffs, and the observer must then "
                      "see it -- suppressing the announcement must not lose it")
        self.wait_until(lambda: txid in node.getrawmempool(), timeout=EMBARGO_SECONDS + 60)
        self.wait_until(lambda: len(observer.listtransactions()) == 1, timeout=30)
        assert_equal(observer.listtransactions()[0]["txid"], txid)


if __name__ == '__main__':
    DandelionStemNotificationTest().main()
