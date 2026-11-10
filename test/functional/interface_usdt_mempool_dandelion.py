#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that mempool:added and mempool:removed fire for the mempool and never for the stempool.

Every transaction the mempool accepts is also added to the stempool (BIP 156), and a transaction in
the stem phase is held in the stempool alone. mempool:added and mempool:removed describe the
mempool, so:

Control: a typical transaction arriving from a peer fires mempool:added exactly once.

Added side: an embargoed transaction fires no mempool:added while only the stempool holds it, and
fires it exactly once when the embargo expires and it enters the mempool.

Removal side: a stempool-only transaction that loses to a conflict confirmed in a block fires no
mempool:removed. The same conflict against a mempool transaction is the control: it fires exactly
once, although both pools drop the transaction.

mempool:rejected is not covered here.

See doc/tracing.md#context-mempool
"""

import time
from decimal import Decimal

# Test will be skipped if we don't have bcc installed
try:
    from bcc import BPF, USDT  # type: ignore[import]
except ImportError:
    pass

from test_framework.address import ADDRESS_BCRT1_UNSPENDABLE
from test_framework.blocktools import COINBASE_MATURITY
from test_framework.messages import CInv, MSG_DANDELION, msg_getdata, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

EMBARGO_SECONDS = 30
# How long the tracepoints are given to break their required silence before it counts as kept.
QUIET_SECONDS = 5
RIVAL_FEE_RATE = Decimal("0.06")  # double MiniWallet's default, so a conflict pair differs
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1

MEMPOOL_TRACEPOINTS_PROGRAM = """
# include <uapi/linux/ptrace.h>

// The longest string returned by RemovalReasonToString() is 'sizelimit'
#define MAX_REMOVAL_REASON_LENGTH       9
#define HASH_LENGTH                     32

struct added_event
{
  u8    hash[HASH_LENGTH];
};

struct removed_event
{
  u8    hash[HASH_LENGTH];
  char  reason[MAX_REMOVAL_REASON_LENGTH];
};

BPF_PERF_OUTPUT(added_events);
BPF_PERF_OUTPUT(removed_events);

int trace_added(struct pt_regs *ctx) {
  struct added_event added = {};
  bpf_usdt_readarg_p(1, ctx, &added.hash, HASH_LENGTH);
  added_events.perf_submit(ctx, &added, sizeof(added));
  return 0;
}

int trace_removed(struct pt_regs *ctx) {
  struct removed_event removed = {};
  bpf_usdt_readarg_p(1, ctx, &removed.hash, HASH_LENGTH);
  bpf_usdt_readarg_p(2, ctx, &removed.reason, MAX_REMOVAL_REASON_LENGTH);
  removed_events.perf_submit(ctx, &removed, sizeof(removed));
  return 0;
}
"""


class DandelionPeer(P2PInterface):
    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_inv(self, message):
        pass


class MempoolTracepointDandelionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=dandelion",
        ]]

    def skip_test_if_missing_module(self):
        self.skip_if_platform_not_linux()
        self.skip_if_no_digibyted_tracepoints()
        self.skip_if_no_python_bcc()
        self.skip_if_no_bpf_permissions()

    def poll(self, seconds):
        """Read tracepoint events for the whole window; it only ends on timeout, so a late event
        cannot slip past a premature return."""
        end = time.time() + seconds
        while time.time() < end:
            self.bpf.perf_buffer_poll(timeout=200)

    def count(self, events, txid):
        return sum(1 for hash_hex in events if hash_hex == txid)

    def run_test(self):
        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 4)
        self.generate(node, COINBASE_MATURITY)

        self.log.info("Attach a stem destination, so an originated transaction is stemmed rather "
                      "than broadcast in the clear")
        dest = node.add_outbound_p2p_connection(DandelionPeer(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)

        self.log.info("Hooking into the mempool:added and mempool:removed tracepoints...")
        added = []    # txids, in RPC byte order
        removed = []  # (txid, reason)
        ctx = USDT(pid=node.process.pid)
        ctx.enable_probe(probe="mempool:added", fn_name="trace_added")
        ctx.enable_probe(probe="mempool:removed", fn_name="trace_removed")
        self.bpf = BPF(text=MEMPOOL_TRACEPOINTS_PROGRAM, usdt_contexts=[ctx], debug=0,
                       cflags=["-Wno-error=implicit-function-declaration"])

        def handle_added_event(_, data, __):
            added.append(bytes(self.bpf["added_events"].event(data).hash)[::-1].hex())

        def handle_removed_event(_, data, __):
            event = self.bpf["removed_events"].event(data)
            removed.append((bytes(event.hash)[::-1].hex(), event.reason.decode("UTF-8")))

        self.bpf["added_events"].open_perf_buffer(handle_added_event)
        self.bpf["removed_events"].open_perf_buffer(handle_removed_event)

        self.log.info("Control: a typical transaction, which both pools take, fires mempool:added "
                      "exactly once")
        plain_tx = self.wallet.create_self_transfer()["tx"]
        plain_txid = plain_tx.hash
        node.add_p2p_connection(P2PInterface()).send_and_ping(msg_tx(plain_tx))
        assert plain_txid in node.getrawmempool()
        self.poll(QUIET_SECONDS)
        assert_equal(self.count(added, plain_txid), 1)

        self.log.info("Added: an embargoed transaction must not fire mempool:added")
        stem_utxo = self.wallet.get_utxo()
        stem_tx = self.wallet.create_self_transfer(utxo_to_spend=stem_utxo)["tx"]
        stem_txid = node.sendrawtransaction(stem_tx.serialize().hex(), 0)
        assert stem_txid not in node.getrawmempool(), "transaction reached the mempool; not embargoed"
        self.poll(QUIET_SECONDS)
        assert_equal(self.count(added, stem_txid), 0)

        self.log.info("Added: after the fluff it must fire exactly once")
        self.wait_until(lambda: stem_txid in node.getrawmempool(), timeout=EMBARGO_SECONDS + 60)
        self.poll(QUIET_SECONDS)
        assert_equal(self.count(added, stem_txid), 1)

        self.log.info("Removal: a conflict confirmed while embargoed must not fire mempool:removed")
        utxo = self.wallet.get_utxo()
        stem_conflicted = self.wallet.create_self_transfer(utxo_to_spend=utxo)["tx"]
        confirmed_rival = self.wallet.create_self_transfer(
            utxo_to_spend=utxo, fee_rate=RIVAL_FEE_RATE)["tx"]
        stem_conflicted_txid = node.sendrawtransaction(stem_conflicted.serialize().hex(), 0)
        assert stem_conflicted_txid not in node.getrawmempool(), "conflict-arm transaction not embargoed"
        self.generateblock(node, output=ADDRESS_BCRT1_UNSPENDABLE,
                           transactions=[confirmed_rival.serialize().hex()])
        self.poll(QUIET_SECONDS)
        assert_equal(self.count(added, stem_conflicted_txid), 0)
        assert_equal([r for r in removed if r[0] == stem_conflicted_txid], [])

        self.log.info("Removal control: the same conflict against a mempool transaction must fire "
                      "mempool:removed exactly once")
        assert stem_txid in node.getrawmempool()
        mempool_rival = self.wallet.create_self_transfer(
            utxo_to_spend=stem_utxo, fee_rate=RIVAL_FEE_RATE)["tx"]
        self.generateblock(node, output=ADDRESS_BCRT1_UNSPENDABLE,
                           transactions=[mempool_rival.serialize().hex()])
        self.wait_until(lambda: stem_txid not in node.getrawmempool())
        self.poll(QUIET_SECONDS)
        assert_equal([r for r in removed if r[0] == stem_txid], [(stem_txid, "conflict")])

        self.bpf.cleanup()


if __name__ == '__main__':
    MempoolTracepointDandelionTest().main()
