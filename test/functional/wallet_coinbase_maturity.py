#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that the wallet withholds a coinbase until the later maturity depth.

The wallet applies COINBASE_MATURITY_2 at every height rather than switching at
nCoinbaseMaturityV2Start, so a coinbase stays unspendable until it is
COINBASE_MATURITY_2 + 1 deep. The interesting depths are the ones BETWEEN the two
maturities: at a depth past COINBASE_MATURITY but short of COINBASE_MATURITY_2 the
coinbase must still be immature. A wallet that used the smaller depth would offer it
for spending here, and no other functional test observes a coinbase in that window.
"""

from test_framework.blocktools import COINBASE_MATURITY
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_greater_than,
    assert_raises_rpc_error,
)

# consensus.h keeps two maturities: COINBASE_MATURITY (10) applies below
# nCoinbaseMaturityV2Start and COINBASE_MATURITY_2 (100) at or above it. The wallet
# uses the larger one everywhere, so a coinbase between the two depths is the case
# that distinguishes the two. The framework's COINBASE_MATURITY is the regtest
# (larger) value, so the smaller one is named here.
CONSENSUS_MATURITY_SMALL = 10
MIDPOINT_DEPTH = (CONSENSUS_MATURITY_SMALL + COINBASE_MATURITY) // 2


class WalletCoinbaseMaturityTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser, descriptors=True, legacy=False)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def run_test(self):
        node = self.nodes[0]
        # The window only exists if the two consensus maturities differ.
        assert_greater_than(COINBASE_MATURITY, CONSENSUS_MATURITY_SMALL)

        addr = node.getnewaddress()
        self.generatetoaddress(node, MIDPOINT_DEPTH, addr)
        assert_equal(node.getblockcount(), MIDPOINT_DEPTH)

        # Every coinbase is now deeper than the smaller maturity but shallower than the
        # larger one, so the wallet must still treat all of them as immature.
        assert_equal(node.getbalance(), 0)
        assert_equal(node.listunspent(query_options={'include_immature_coinbase': False}), [])
        assert_greater_than(len(node.listunspent(query_options={'include_immature_coinbase': True})), 0)
        assert_raises_rpc_error(-6, "Insufficient funds", node.sendtoaddress, addr, 1)

        # Crossing the larger maturity releases the first coinbase.
        self.generatetoaddress(node, COINBASE_MATURITY + 1 - MIDPOINT_DEPTH, addr)
        assert_greater_than(node.getbalance(), 0)
        assert_greater_than(len(node.listunspent(query_options={'include_immature_coinbase': False})), 0)


if __name__ == '__main__':
    WalletCoinbaseMaturityTest().main()
