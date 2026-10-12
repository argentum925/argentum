#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the log does not name the transactions this node originated.

Dandelion hides which node a transaction came from. A log line that names an originated
transaction defeats that for anyone who can read the log -- an operator's support bundle, a shared
host, a backup -- and the origination path is the one place the distinction is unambiguous, because
only transactions this node created reach it.

The lines are therefore emitted under the dandelion logging category rather than unconditionally.
The control is the second phase: with that category enabled the same line must appear, so the first
phase is proof of a suppressed line rather than of a test looking for the wrong string. The last two
phases hold the same oracle for the send to a destination that has not answered the discovery probe,
which is sent the transaction as an ordinary one.
"""
import re
import time

from test_framework.messages import CInv, MSG_DANDELION, msg_getdata
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 8
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1

BASE_ARGS = [
    "-dandelion=1",
    "-dandelionfluff=0",
    "-dandelionembargo={}".format(EMBARGO_SECONDS),
]


def dandelion_getdata(txid):
    msg = msg_getdata()
    msg.inv.append(CInv(MSG_DANDELION, int(txid, 16)))
    return msg


class DandelionPeer(P2PInterface):
    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_inv(self, message):
        pass


class PlainPeer(P2PInterface):
    """An outbound peer that never answers the discovery probe, so it is sent ordinary
    transactions. got() takes p2p_lock, so wait on it with the test's wait_until."""

    def __init__(self):
        super().__init__()
        self.txids = set()

    def on_inv(self, message):
        pass

    def on_tx(self, message):
        # on_message already holds p2p_lock; taking it here deadlocks the net thread.
        self.txids.add(message.tx.rehash())

    def got(self, txid):
        with p2p_lock:
            return txid in self.txids


class DandelionOriginationLoggingTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # -nodebug overrides the -debug the test framework injects, so the node logs what a real
        # node logs by default. Without it this test cannot observe default behaviour at all.
        self.extra_args = [BASE_ARGS + ["-nodebug"]]

    def attach_stem_destination(self, node):
        dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)

    def originate(self, node):
        txid = node.sendrawtransaction(self.wallet.create_self_transfer()["hex"], 0)
        assert txid not in node.getrawmempool(), "transaction was not stemmed"
        return txid

    def log_contains(self, node, needle):
        with open(node.debug_log_path, encoding='utf-8', errors='replace') as f:
            return needle in f.read()

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)
        self.attach_stem_destination(node)

        self.log.info("At default logging the log must not name the originated transaction")
        quiet_txid = self.originate(node)
        assert not self.log_contains(node, quiet_txid), \
            "debug.log names an originated transaction at default logging"

        # The claim is the transaction's whole lifetime, not the moment of origination: the
        # embargo-refused request, the fluff out of this node's own embargo, and the serve of
        # the (by then public) stempool copy each have their own log line. Walk the
        # transaction through all three and hold the same oracle the whole way.
        self.log.info("The name stays out of the default log through refusal, fluff and serve")
        dest = self.nodes[0].p2ps[0]
        dest.send_message(dandelion_getdata(quiet_txid))
        dest.sync_with_ping()
        assert not self.log_contains(node, quiet_txid), \
            "debug.log names an originated transaction when refusing its embargoed request"
        self.wait_until(lambda: quiet_txid in node.getrawmempool(),
                        timeout=EMBARGO_SECONDS + 60)
        assert not self.log_contains(node, quiet_txid), \
            "debug.log names an originated transaction at its fluff at default logging"
        dest.send_message(dandelion_getdata(quiet_txid))
        dest.sync_with_ping()
        assert not self.log_contains(node, quiet_txid), \
            "debug.log names an originated transaction when serving its stempool copy"

        # The class-wide invariant, not just this transaction's: at default logging,
        # dandelion ACTIVITY is invisible -- no destination choices, shuffle timing,
        # stempool accepts, or any other dandelion-vocabulary line. Allowed are only the
        # boot banner, the generic thread start/exit lines, and startup config echoes,
        # none of which describe activity.
        self.log.info("At default logging the log carries no dandelion activity vocabulary at all")
        allowed = ("Dandelion privacy protocol enabled", "thread start", "thread exit",
                   "Command-line arg", "parameter interaction")
        vocab = re.compile(r"[Dd]andelion|[Ss]tempool|shuffle|embargo", re.IGNORECASE)
        # The tmpdir path itself contains this test's name (and so the word "dandelion");
        # scrub paths before matching so only ACTIVITY vocabulary counts, not path echoes.
        noise = str(self.options.tmpdir)
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as f:
            offenders = [line.strip() for line in f
                         if vocab.search(line.replace(noise, ""))
                         and not any(a in line for a in allowed)]
        assert not offenders, \
            f"dandelion activity leaked into the default-level log: {offenders[:5]}"

        self.log.info("Control: with the dandelion category enabled the same line must appear, so "
                      "the check above is a suppressed line and not a missing one")
        self.restart_node(0, extra_args=BASE_ARGS + ["-debug=dandelion"])
        self.wallet.rescan_utxos()
        self.attach_stem_destination(node)
        loud_txid = self.originate(node)
        self.wait_until(lambda: self.log_contains(node, loud_txid), timeout=20)
        # The fluff line specifically must also still exist under the category, so the
        # lifecycle phase above proved a suppressed line and not a deleted one.
        self.wait_until(lambda: loud_txid in node.getrawmempool(),
                        timeout=EMBARGO_SECONDS + 60)
        self.wait_until(lambda: self.log_contains(
            node, "Successfully moved tx {} to mempool".format(loud_txid)), timeout=20)

        # A deferred child is the one transaction whose embargo EXPIRES while it is still hidden:
        # its fluff waits for its parent, so an expiry line at default level would name a
        # transaction the stem phase is still protecting. Everywhere else expiry and publicity
        # coincide, which is why this state needs its own phase. Reached the same way the
        # behavioural test reaches it: resubmitting the parent re-arms the parent's embargo past
        # the child's.
        self.log.info("A deferred child is not named at default logging while it is still hidden")
        self.restart_node(0, extra_args=["-dandelion=1", "-dandelionfluff=0",
                                         "-dandelionembargo=6", "-nodebug"])
        self.wallet.rescan_utxos()
        parent = self.wallet.create_self_transfer()
        parent_txid = node.sendrawtransaction(parent["hex"], 0)
        child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxo"])
        child_txid = node.sendrawtransaction(child["hex"], 0)
        time.sleep(2)
        assert_equal(node.sendrawtransaction(parent["hex"], 0), parent_txid)
        # Past the child's expiry (deferred by now), before the parent's (nothing public yet).
        time.sleep(5)
        assert parent_txid not in node.getrawmempool(), "parent fluffed early; window not reached"
        assert child_txid not in node.getrawmempool(), "child fluffed before its parent"
        assert not self.log_contains(node, child_txid), \
            "debug.log names a still-hidden deferred child at default logging"
        # Delivery is not forfeited: both arrive, parent first.
        self.wait_until(lambda: parent_txid in node.getrawmempool(), timeout=90)
        self.wait_until(lambda: child_txid in node.getrawmempool(), timeout=90)
        # Their fluff is the last chance for a default-level line to name them.
        assert not self.log_contains(node, parent_txid), \
            "debug.log names the parent at its fluff at default logging"
        assert not self.log_contains(node, child_txid), \
            "debug.log names the deferred child at its fluff at default logging"

        # A destination that has not answered the discovery probe is sent the transaction as an
        # ordinary one, and that send has its own line naming the transaction. It carries the same
        # oracle: absent at default logging, present under the category.
        self.log.info("A transaction sent to a destination without Dandelion is not named at "
                      "default logging")
        self.restart_node(0, extra_args=BASE_ARGS + ["-nodebug"])
        self.wallet.rescan_utxos()
        plain_dest = node.add_outbound_p2p_connection(PlainPeer(), p2p_idx=1)
        quiet_plain = self.originate(node)
        self.wait_until(lambda: plain_dest.got(quiet_plain), timeout=20)
        assert not self.log_contains(node, quiet_plain), \
            "debug.log names a transaction sent to a destination without Dandelion at default " \
            "logging"
        self.wait_until(lambda: quiet_plain in node.getrawmempool(),
                        timeout=EMBARGO_SECONDS + 60)
        assert not self.log_contains(node, quiet_plain), \
            "debug.log names that transaction at its fluff at default logging"

        self.log.info("Control: under the dandelion category that send names the transaction")
        self.restart_node(0, extra_args=BASE_ARGS + ["-debug=dandelion"])
        self.wallet.rescan_utxos()
        plain_dest = node.add_outbound_p2p_connection(PlainPeer(), p2p_idx=2)
        loud_plain = self.originate(node)
        self.wait_until(lambda: plain_dest.got(loud_plain), timeout=20)
        self.wait_until(lambda: self.log_contains(
            node, "sent {} as an ordinary transaction".format(loud_plain)), timeout=20)


if __name__ == '__main__':
    DandelionOriginationLoggingTest().main()
