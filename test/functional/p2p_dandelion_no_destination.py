#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that having no stem destination does not forfeit the embargo.

A node with Dandelion enabled and no stem destination -- no manual or full-relay outbound connection
to send through -- still must not announce the transaction it just created. BIP 156 says what
happens instead, in its embargo rule: "If the timer expires before the Dandelion transaction is
observed as a typical Bitcoin transaction, then the node MUST fluff the Dandelion transaction."
Delivery runs THROUGH the embargo -- the transaction waits, then fluffs on its timer and spreads by
ordinary diffusion. Having nowhere to stem to is not a licence to broadcast immediately.

Announcing at once is the one outcome the stem phase exists to prevent, and it is worst in exactly
this situation: an observer watching a poorly-connected node sees the transaction appear with no
plausible upstream sender, so the node is unambiguously its source.

A node that has a destination hands the transaction on even when that destination does not support
Dandelion, as an ordinary transaction (p2p_dandelion_plain_destination.py). This pins the case with
no destination at all, for the origination path.
"""

import time

from test_framework.messages import CInv, msg_getdata
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

# protocol.h: MSG_DANDELION_TX
MSG_DANDELION_TX = 6
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
EMBARGO_SECONDS = 15
# How long the node is given to break its required silence before it counts as kept.
QUIET_SECONDS = 5


class InvWatcher(P2PInterface):
    """Records plain transaction announcements, i.e. announcements that are not embargoed."""

    def __init__(self):
        super().__init__()
        self.tx_invs = []

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_inv(self, message):
        for inv in message.inv:
            # MSG_TX / MSG_WTX
            if inv.type in (1, 5):
                self.tx_invs.append(inv.hash)


class DandelionNoDestinationTest(DigiByteTestFramework):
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

        # An inbound peer can never be a stem destination, so the node has nowhere to stem to. It
        # still relays ordinary transactions to this peer, which is what makes it a valid observer:
        # anything it sees announced was announced in the clear.
        watcher = node.add_p2p_connection(InvWatcher())
        watcher.request_dandelion_discovery()
        watcher.sync_with_ping()
        assert_equal(node.getnetworkinfo()["dandelion"]["stemming"], False)

        self.log.info("With no stem destination the transaction must stay embargoed, not be "
                      "broadcast in the clear")
        tx = self.wallet.create_self_transfer()["tx"]
        txid = node.sendrawtransaction(tx.serialize().hex(), 0)
        watcher.sync_with_ping()
        # Give the node a real window in which it could break its silence.
        time.sleep(QUIET_SECONDS)
        watcher.sync_with_ping()
        assert txid not in node.getrawmempool(), "transaction reached the mempool while embargoed"
        assert_equal(watcher.tx_invs, [])

        self.log.info("When the embargo expires it fluffs on its own and is announced")
        self.wait_until(lambda: txid in node.getrawmempool(), timeout=EMBARGO_SECONDS + 60)
        watcher.wait_until(lambda: len(watcher.tx_invs) > 0, timeout=30)
        # A wtxid-relay peer is announced the witness hash, a legacy peer the txid; either proves
        # the transaction went out, and which one is not what this test is about.
        assert watcher.tx_invs[0] in (int(txid, 16), tx.calc_sha256(with_witness=True)), \
            "announced hash matches neither the txid nor the wtxid"


if __name__ == '__main__':
    DandelionNoDestinationTest().main()
