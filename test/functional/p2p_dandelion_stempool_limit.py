#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the Dandelion++ stempool honours its configured size limit.

The stempool is built with a size limit like the main mempool, and stem
transactions arrive unsolicited from peers. If the limit is not enforced, a peer
can grow the stempool without bound by sending transactions that are valid but
never fluffed within the embargo.

The stempool is not exposed by any RPC, so its size is read from the accept log
line, which reports the pool size after each accept.
"""

import re
from decimal import Decimal

from test_framework.messages import msg_dandeliontx
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_greater_than
from test_framework.wallet import MiniWallet

# -maxmempool is given in MB and may not be set below 5.
MAXMEMPOOL_MB = 5
# The accept log reports DynamicMemoryUsage() / 1000.
CAP_KB = MAXMEMPOOL_MB * 1000

# 50k vbytes each. MiniWallet's padding sizes the OP_RETURN before the script's own
# length prefix grows, so a larger target overshoots its internal tolerance once the
# prefix needs OP_PUSHDATA4. This is the size mempool_limit.py already relies on.
TX_WEIGHT = 200000
# Enough transactions to overrun the cap with headroom.
NUM_TXS = 120

STEM_ACCEPT_RE = re.compile(r"AcceptToStemPool: peer=\d+: accepted \w+ \(poolsz (\d+) txn, (\d+) kB\)")


class P2PDandelionStempoolLimitTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.extra_args = [[
            "-dandelion=1",
            "-maxmempool={}".format(MAXMEMPOOL_MB),
            # The padding used to reach the target weight is an OP_RETURN output.
            "-datacarriersize=100000",
            "-debug=mempool",
        ]]

    def run_test(self):
        node = self.nodes[0]
        wallet = MiniWallet(node)
        # One spendable coin per transaction, plus maturity.
        self.generate(wallet, 100 + NUM_TXS + 5)

        peer = node.add_p2p_connection(P2PInterface())

        self.log.info("Flood the stem path with more transactions than the stempool may hold")
        offered_vbytes = 0
        for i in range(NUM_TXS):
            # Rising fees so later transactions stay above the floor that trimming
            # ratchets upwards; otherwise the flood stalls on rejections instead of
            # exercising eviction.
            fee = Decimal("0.25") + Decimal("0.01") * i
            tx = wallet.create_self_transfer(fee=fee, target_weight=TX_WEIGHT, confirmed_only=True)
            offered_vbytes += TX_WEIGHT // 4
            peer.send_and_ping(msg_dandeliontx(tx["tx"]))

        with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
            sizes_kb = [int(m.group(2)) for m in STEM_ACCEPT_RE.finditer(dl.read())]

        self.log.info("Stempool accepted {} transactions, peak {} kB (cap {} kB)".format(
            len(sizes_kb), max(sizes_kb) if sizes_kb else 0, CAP_KB))

        # The flood has to actually apply pressure, or the cap proves nothing.
        assert_greater_than(offered_vbytes, MAXMEMPOOL_MB * 1000 * 1000)
        assert_greater_than(len(sizes_kb), 0)
        # The configured limit must hold.
        assert max(sizes_kb) <= CAP_KB, (
            "stempool grew to {} kB with a {} kB limit; the size limit is not enforced".format(
                max(sizes_kb), CAP_KB))


if __name__ == '__main__':
    P2PDandelionStempoolLimitTest().main()
