#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Memory pressure must not cost the stempool a transaction the mempool holds.

The stempool holds everything the mempool holds plus the transactions still
being stemmed, and both pools are given the same size limit. The stempool is
therefore the larger of the two and reaches its limit first. Eviction there is
confined to the stem-only set: an entry the mempool still holds survives the
trim, so the stempool remains a superset of the mempool under pressure.

Without that protection the sequence below is fatal: the stempool trims the
cheap mempool-held parent, a stem child of it still validates -- the input
resolves from the mempool -- and the pool is left holding a child with no
parent, which is exactly what the pool consistency check asserts on. The node
dies at the next block connect.

This floods the stempool past its limit, then requires all of: the cheap parent
survives in the mempool, a stem child of it is accepted, eviction actually
happened, the stempool never counts fewer transactions than the mempool, and
the node survives the consistency check that runs on block connect. It is a
memory pressure test, so it runs with a small -maxmempool and padded
transactions.
"""

import re
from decimal import Decimal
from test_framework.messages import msg_dandeliontx, msg_tx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

EMBARGO_SECONDS = 600
MAX_MEMPOOL_MB = 5
# Just under the standard transaction weight limit, so few transactions are
# needed to reach the cap.
# The padding helper measures the transaction with a placeholder script and then
# swaps in the real one, so above a certain size the push-length prefix grows
# past its tolerance. This is the size the existing pool-limit tests use.
BIG_WEIGHT = 200000
# Both are far above the relay minimum; the victim is simply the cheapest entry
# in the pool, so a trim takes it first.
FILLER_FEE = Decimal("0.50")
VICTIM_FEE = Decimal("0.15")
# Well above the raised floor a trim leaves behind.
CHILD_FEE = Decimal("2.00")

EMBARGO_LINE = re.compile(
    r"Checking (\d+) embargoed transactions \(stempool=(\d+), mempool=(\d+)\)")


class QuietPeer(P2PInterface):
    def on_inv(self, message):
        pass


class P2PDandelionStempoolEvictParentTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-maxmempool={}".format(MAX_MEMPOOL_MB),
            "-checkmempool=1",
            "-debug=dandelion",
            "-debug=mempool",
            "-persistmempool=0",
        ]]

    def padded_tx(self, fee):
        return self.wallet.create_self_transfer(
            fee=fee, target_weight=BIG_WEIGHT, confirmed_only=True)

    def log_has(self, node, needle):
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
            return needle in dl.read()

    def log_size(self, node):
        with open(node.debug_log_path, "rb") as dl:
            dl.seek(0, 2)
            return dl.tell()

    def embargo_ticks(self, node, offset):
        with open(node.debug_log_path, "rb") as dl:
            dl.seek(offset)
            text = dl.read().decode("utf-8", errors="replace")
        return [tuple(int(v) for v in m) for m in EMBARGO_LINE.findall(text)]

    def next_embargo_tick(self, node, offset, timeout=60):
        self.wait_until(lambda: len(self.embargo_ticks(node, offset)) > 0, timeout=timeout)
        return self.embargo_ticks(node, offset)[0]

    def run_test(self):
        from test_framework.wallet import MiniWallet

        node = self.nodes[0]
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 200)
        peer = node.add_p2p_connection(QuietPeer())

        info = node.getmempoolinfo()
        self.log.info("maxmempool=%d bytes", info["maxmempool"])

        # One cheap transaction is the whole mempool, so the mempool never comes
        # near its own limit and never trims. It is also the cheapest thing in
        # either pool, so when the stempool goes over, this is what it drops.
        self.log.info("Put one cheap transaction in the mempool")
        victim = self.padded_tx(VICTIM_FEE)
        peer.send_and_ping(msg_tx(victim["tx"]))
        assert victim["txid"] in node.getrawmempool()

        # Now flood the stempool alone. These never enter the mempool, so only
        # the stempool approaches its limit.
        self.log.info("Flood the stempool past its limit with stem transactions")
        offset = self.log_size(node)
        stems = 0
        while stems < 140:
            stem = self.padded_tx(FILLER_FEE)
            peer.send_and_ping(msg_dandeliontx(stem["tx"]))
            stems += 1
            if stems % 20 == 0:
                ticks = self.embargo_ticks(node, offset)
                if ticks:
                    self.log.info("  %d sent, last tick stempool=%d mempool=%d",
                                  stems, ticks[-1][1], ticks[-1][2])
        self.log.info("%d stem transactions sent", stems)
        assert victim["txid"] in node.getrawmempool(), "victim left the mempool"

        embargoed, stempool, mempool = self.next_embargo_tick(node, offset)
        self.log.info("after pressure: embargoed=%d stempool=%d mempool=%d",
                      embargoed, stempool, mempool)
        # Every stem transaction was accepted at some point, so a final count
        # below the number sent means eviction really ran -- the pass cannot
        # come from a pool that never reached its limit.
        assert stempool < stems, (
            "no eviction observed (stempool=%d after %d stems) -- the pool "
            "never came under pressure and this test proved nothing"
            % (stempool, stems))
        # The superset must hold at every observation, pressure or not.
        for tick in self.embargo_ticks(node, offset):
            assert tick[1] >= tick[2], (
                "stempool=%d fell below mempool=%d -- a mempool transaction "
                "was evicted from the stempool" % (tick[1], tick[2]))

        # The victim is still in the mempool, so this child validates and is
        # accepted even if the stempool no longer has its parent.
        self.log.info("Send a stem child of the trimmed-but-still-in-mempool parent")
        assert victim["txid"] in node.getrawmempool()
        # Trimming raises the pool's minimum fee, so a cheap child is simply
        # refused and never reaches the pool. This one pays well above that floor,
        # which is the case the floor does not cover.
        child = self.wallet.create_self_transfer(
            utxo_to_spend=victim["new_utxo"], fee=CHILD_FEE, target_weight=BIG_WEIGHT)
        peer.send_and_ping(msg_dandeliontx(child["tx"]))
        accepted = self.log_has(node, "accepted {}".format(child["txid"]))
        self.log.info("child accepted into the stempool: %s", accepted)
        # The parent is protected from eviction, so the child must go in. This
        # assertion pairs with the survival check below: a child accepted while
        # its parent HAD been trimmed is exactly the state the consistency
        # check dies on, so accepted-and-survived proves the parent stayed.
        assert accepted, "stem child of a mempool-held parent was refused"

        # The check must run while the parent is still unconfirmed. Mining
        # normally would confirm it -- putting its output in the UTXO set and
        # resolving the very input under test -- so mine a block that takes no
        # transactions from the pool at all.
        self.log.info("Mine an empty block to run the pool consistency check")
        try:
            self.generateblock(node, output=self.wallet.get_address(), transactions=[])
            assert victim["txid"] in node.getrawmempool(), "victim confirmed -- check is void"
            node.getmempoolinfo()
            peer.sync_with_ping()
        except AssertionError:
            raise
        except Exception:
            returncode = node.process.poll()
            if returncode is not None:
                node.running = False
                raise AssertionError(
                    "node died during the pool consistency check while the stempool "
                    "held a stem transaction whose parent it had trimmed: returncode {}"
                    .format(returncode))
            # The process is alive. A healthy daemon never exits on its own, so
            # that alone says nothing -- ask it something to tell healthy from hung.
            try:
                height = node.getblockcount()
            except Exception:
                node.running = False
                raise AssertionError(
                    "node is alive but no longer answers RPC after the pool "
                    "consistency check")
            raise AssertionError(
                "generateblock raised but the node is alive and answering RPC "
                "(height={}) -- the failure is in the call, not the node".format(height))

        self.log.info("Node survived, height=%d", node.getblockcount())


if __name__ == "__main__":
    P2PDandelionStempoolEvictParentTest().main()
