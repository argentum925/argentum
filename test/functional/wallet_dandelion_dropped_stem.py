#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the wallet's view of its own stem transaction after the node drops it at fluff.

The wallet submits C on the stem path; C is embargoed in the stempool. During the embargo a public
sibling fills the descendant limit of one of C's parents, so at expiry this node's own mempool
refuses C (too-long-mempool-chain) and the node drops C from the stempool.

The wallet must then stop treating C as pending: gettransaction reports it untrusted, its outputs
count as neither trusted nor untrusted-pending balance, and its change is not offered for spending
-- what a Bitcoin wallet shows for a transaction evicted from the mempool.

Correcting that state must reveal nothing: no -walletnotify call, no default-level log line naming
C, and nothing sent to a peer at the drop. The ZMQ side of the same rule is covered by
interface_zmq_dandelion.py.

Delivery is the wallet's existing resend: once a block has cleared the jam and the resend timer is
due, the wallet submits C again, C fluffs, and the wallet shows it pending again.
"""
import time
from decimal import Decimal

from test_framework.address import address_to_scriptpubkey
from test_framework.messages import (
    COIN,
    COutPoint,
    CTransaction,
    CTxIn,
    CTxOut,
    msg_tx,
    tx_from_hex,
)
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 20
KID_VALUE = Decimal("0.05")
PARENT_FEE = Decimal("0.01")
# P1 carries 24 MiniWallet outputs: 23 public children spend 23 of them before C is sent, and the
# public sibling D spends the last one during C's embargo, which puts P1 at the default descendant
# limit (25) with C outside it.
NUM_MW_OUTPUTS = 24


class Observer(P2PInterface):
    """An inbound peer that records every transaction announcement and transaction it is sent."""

    def __init__(self):
        super().__init__()
        self.inv_hashes = []
        self.tx_hashes = []

    def on_inv(self, message):
        self.inv_hashes.extend(i.hash for i in message.inv)

    def on_tx(self, message):
        self.tx_hashes.append(message.tx.rehash())

    def on_dandeliontx(self, message):
        self.tx_hashes.append(message.tx.rehash())

    def saw(self, txid):
        with p2p_lock:
            return int(txid, 16) in self.inv_hashes or txid in self.tx_hashes


def mw_utxo(txid, vout, value):
    return {"txid": txid, "vout": vout, "value": value, "height": 0, "coinbase": False, "confirmations": 0}


class WalletDandelionDroppedStemTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
            # The resend step moves mocktime by 36 hours; keep the observer connected through it.
            "-peertimeout=999999999",
        ]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def setup_network(self):
        self.notify_file = "{}/walletnotify.txt".format(self.options.tmpdir)
        self.extra_args[0] = self.extra_args[0] + ["-walletnotify=echo %s >> {}".format(self.notify_file)]
        self.setup_nodes()

    def notify_lines(self):
        try:
            with open(self.notify_file, encoding="utf-8") as f:
                return [line.strip() for line in f if line.strip()]
        except FileNotFoundError:
            return []

    def log_since(self, offset):
        with open(self.nodes[0].debug_log_path, encoding="utf-8", errors="replace") as f:
            f.seek(offset)
            return f.read()

    def log_size(self):
        with open(self.nodes[0].debug_log_path, "rb") as f:
            return f.seek(0, 2)

    def build_jam(self, peer):
        """P1 and P2 are wallet transactions relayed by a peer; 23 public children fill P1."""
        node = self.nodes[0]
        mw = MiniWallet(node)
        u1, u2 = [u for u in node.listunspent(1) if u["spendable"]][:2]

        p1 = CTransaction()
        p1.vin = [CTxIn(COutPoint(int(u1["txid"], 16), u1["vout"]))]
        p1.vout = [CTxOut(int(KID_VALUE * COIN), mw.get_scriptPubKey()) for _ in range(NUM_MW_OUTPUTS)]
        self.p1_wallet_value = Decimal(u1["amount"]) - NUM_MW_OUTPUTS * KID_VALUE - PARENT_FEE
        p1.vout.append(CTxOut(int(self.p1_wallet_value * COIN), address_to_scriptpubkey(node.getnewaddress())))
        p1tx = tx_from_hex(node.signrawtransactionwithwallet(p1.serialize().hex())["hex"])

        p2 = CTransaction()
        p2.vin = [CTxIn(COutPoint(int(u2["txid"], 16), u2["vout"]))]
        self.p2_value = Decimal(u2["amount"]) - PARENT_FEE
        p2.vout = [CTxOut(int(self.p2_value * COIN), address_to_scriptpubkey(node.getnewaddress()))]
        p2tx = tx_from_hex(node.signrawtransactionwithwallet(p2.serialize().hex())["hex"])

        peer.send_and_ping(msg_tx(p1tx))
        peer.send_and_ping(msg_tx(p2tx))
        p1id, p2id = p1tx.rehash(), p2tx.rehash()
        for i in range(NUM_MW_OUTPUTS - 1):
            peer.send_and_ping(msg_tx(mw.create_self_transfer(utxo_to_spend=mw_utxo(p1id, i, KID_VALUE))["tx"]))
        assert_equal(node.getmempoolentry(p1id)["descendantcount"], NUM_MW_OUTPUTS)
        return mw, p1id, p2id

    def c_outputs(self, cid, include_unsafe=True):
        return [u for u in self.nodes[0].listunspent(0, 999999999, [], include_unsafe) if u["txid"] == cid]

    def run_test(self):
        node = self.nodes[0]
        self.generate(node, 110, sync_fun=self.no_op)
        peer = node.add_p2p_connection(Observer())

        self.log.info("Build the jam: P1 with 23 public children, and P2")
        mw, p1id, p2id = self.build_jam(peer)
        node.syncwithvalidationinterfacequeue()
        trusted_before_c = node.getbalances()["mine"]["trusted"]

        self.log.info("The wallet sends C spending P1 and P2; C is embargoed in the stempool")
        cid = node.send(outputs=[{node.getnewaddress(): Decimal("0.5")}],
                        inputs=[{"txid": p1id, "vout": NUM_MW_OUTPUTS}, {"txid": p2id, "vout": 0}],
                        add_inputs=False, include_unsafe=True, fee_rate=300)["txid"]
        assert cid not in node.getrawmempool()
        assert_equal(node.gettransaction(cid)["trusted"], True)

        self.log.info("A public sibling D fills P1's descendant limit during C's embargo")
        d = mw.create_self_transfer(utxo_to_spend=mw_utxo(p1id, NUM_MW_OUTPUTS - 1, KID_VALUE))
        peer.send_and_ping(msg_tx(d["tx"]))
        assert d["txid"] in node.getrawmempool()

        notify_before = self.notify_lines()
        log_offset = self.log_size()
        self.log.info("At expiry the mempool refuses C and the node drops it from the stempool")
        drop_line = "Failed to move tx {} to mempool".format(cid)
        self.wait_until(lambda: drop_line in self.log_since(log_offset), timeout=EMBARGO_SECONDS * 3)
        node.syncwithvalidationinterfacequeue()
        peer.sync_with_ping()
        assert "too-long-mempool-chain" in self.log_since(log_offset)
        assert cid not in node.getrawmempool()

        self.log.info("The wallet no longer treats C as pending")
        assert_equal(node.gettransaction(cid)["trusted"], False)
        assert_equal(self.c_outputs(cid), [])
        assert_equal(self.c_outputs(cid, include_unsafe=False), [])
        balances = node.getbalances()["mine"]
        # C's inputs stay spent (C is not abandoned); C's outputs count nowhere.
        assert_equal(balances["trusted"], trusted_before_c - self.p1_wallet_value - self.p2_value)
        assert_equal(balances["untrusted_pending"], 0)

        self.log.info("Correcting the wallet state revealed nothing")
        assert_equal(self.notify_lines(), notify_before)
        assert not peer.saw(cid)
        categories = ["[{}]".format(c) for c in node.logging()]
        default_level = [line for line in self.log_since(log_offset).splitlines()
                         if cid in line and not any(tag in line for tag in categories)]
        assert_equal(default_level, [])

        self.log.info("A block clears the jam; C stays not pending until the wallet resends it")
        t1 = int(time.time()) + 6 * 60
        node.setmocktime(t1)
        peer.sync_with_ping()
        block = node.getblock(self.generate(node, 1, sync_fun=self.no_op)[0])
        assert p1id in block["tx"] and cid not in block["tx"]
        node.syncwithvalidationinterfacequeue()
        assert_equal(node.gettransaction(cid)["trusted"], False)

        self.log.info("The resend delivers C and the wallet shows it pending again")
        submit_line = "Submitting wtx {} to mempool for relay".format(cid)
        submits = self.log_since(0).count(submit_line)
        t2 = t1 + 36 * 3600
        node.setmocktime(t2)
        peer.sync_with_ping()
        node.mockscheduler(60)
        self.wait_until(lambda: self.log_since(0).count(submit_line) == submits + 1, timeout=10)
        node.setmocktime(t2 + EMBARGO_SECONDS + 5)
        self.wait_until(lambda: cid in node.getrawmempool(), timeout=15)
        node.syncwithvalidationinterfacequeue()
        assert_equal(node.gettransaction(cid)["trusted"], True)
        assert_equal(len(self.c_outputs(cid)), 2)

        block = node.getblock(self.generate(node, 1, sync_fun=self.no_op)[0])
        assert cid in block["tx"]
        assert_equal(node.gettransaction(cid)["confirmations"], 1)


if __name__ == '__main__':
    WalletDandelionDroppedStemTest().main()
