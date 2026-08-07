#!/usr/bin/env python3
# Copyright (c) 2023 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test wallet change address selection"""

import re

from test_framework.blocktools import COINBASE_MATURITY, COINBASE_MATURITY_2
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
)


class WalletChangeAddressTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 3
        # discardfee is used to make change outputs less likely in the change_pos test
        self.extra_args = [
            ["-dandelion=0"],
            ["-discardfee=1", "-dandelion=0"],
            ["-avoidpartialspends", "-discardfee=1", "-dandelion=0"]
        ]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def assert_change_index(self, node, tx, expected_index):
        """Every send must produce change at the NEXT internal keypool index, with no gaps.

        The inherited version tolerated any index within +10 of the expected one and treated a
        missing change output as acceptable, which is the same as asserting nothing: the whole
        point of the loop is that the wallet walks its internal chain one index at a time. A
        wallet that burned change indices, reused one, or silently made a changeless tx would
        have passed. Nothing about argentum's fee schedule makes change optional here -- each
        wallet holds 4.5 coin across 6 outputs and sends 0.1, so change is unavoidable.
        """
        change_index = None
        for vout in tx["vout"]:
            info = node.getaddressinfo(vout["scriptPubKey"]["address"])
            if (info["ismine"] and info["ischange"]):
                # e.g. m/44'/1'/0'/1/7 -> 7. The path must be an internal (change) one.
                # arg: a legacy wallet HARDENS the chain component (m/0'/1'/7'), a descriptor
                # wallet does not (.../1/7), so compare with the hardening marker stripped --
                # otherwise this reads '1'' != '1' and fails for --legacy-wallet only. The
                # assertion still discriminates: an external-chain path gives '0'.
                assert_equal(info["hdkeypath"].split('/')[-2].rstrip("'h"), '1')
                change_index = int(re.findall(r'\d+', info["hdkeypath"])[-1])
                break
        assert change_index is not None, f"no change output; expected change index {expected_index}"
        assert_equal(change_index, expected_index)

    def assert_change_pos(self, wallet, tx, pos):
        """The user-configured change_position must be honoured exactly."""
        change_pos = None
        for index, output in enumerate(tx["vout"]):
            info = wallet.getaddressinfo(output["scriptPubKey"]["address"])
            if (info["ismine"] and info["ischange"]):
                change_pos = index
                break
        assert change_pos is not None, f"no change output; expected one at position {pos}"
        assert_equal(change_pos, pos)

    def run_test(self):
        self.log.info("Setting up")
        # Mine some coins
        self.generate(self.nodes[0], COINBASE_MATURITY_2 + 1)

        # Get some addresses from the two nodes
        addr1 = [self.nodes[1].getnewaddress() for _ in range(3)]
        addr2 = [self.nodes[2].getnewaddress() for _ in range(3)]
        addrs = addr1 + addr2

        # arg: upstream funds 1 + 0.5 coin per address and sends 0.2 twenty times. Those amounts
        # do not survive here. Nodes 1 and 2 run with -discardfee=1, and the change output is
        # legacy P2PKH (the permanent default), so a change input costs 148 vB to spend:
        # min_viable_change = m_discard_feerate.GetFee(change_spend_size) + 1 (wallet/spend.cpp)
        # is therefore ~0.148 coin. Once the wallet has whittled its coins down near that, the
        # leftover is burned to fee and the transaction goes changeless -- with 1 + 0.5 funding,
        # measured, that happened at i=18 on node 1. Funding an order of magnitude above the
        # threshold keeps every leftover far from it, so the loop below pins what it is meant to
        # pin: the wallet walking its internal keypool one index per send.
        [self.nodes[0].sendtoaddress(addr, 10.0) for addr in addrs]
        [self.nodes[0].sendtoaddress(addr, 5.0) for addr in addrs]
        self.generate(self.nodes[0], 1)

        for i in range(20):
            for n in [1, 2]:
                self.log.debug(f"Send transaction from node {n}: expected change index {i}")
                txid = self.nodes[n].sendtoaddress(self.nodes[0].getnewaddress(), 0.1)
                tx = self.nodes[n].getrawtransaction(txid, True)
                # find the change output and ensure that expected change index was used
                self.assert_change_index(self.nodes[n], tx, i)

        # Start next test with fresh wallets and new coins
        self.nodes[1].createwallet("w1")
        self.nodes[2].createwallet("w2")
        w1 = self.nodes[1].get_wallet_rpc("w1")
        w2 = self.nodes[2].get_wallet_rpc("w2")
        addr1 = w1.getnewaddress()
        addr2 = w2.getnewaddress()
        # arg: upstream funds each wallet with 3.0 + 0.1 and pays out 2.9999, leaving ~0.1 of
        # change. Under this chain's min_viable_change of ~0.148 coin (see above) that change is
        # burned to fee and BOTH sends below come back with three outputs and no change at all
        # -- measured, and the reason the inherited assert_change_pos had a "no change output is
        # acceptable" escape that made this whole half of the test assert nothing. The payout is
        # lowered to 2.9 and the second funding raised to 1.0 so that:
        #   - one 3.0 input alone covers the payout with ~0.0993 left, which is under
        #     min_viable_change, so the ungrouped candidate is still the changeless one the
        #     comment below describes; and
        #   - the grouped (3.0 + 1.0) candidate leaves ~1.1, comfortably above it, so the change
        #     output the change_position option applies to actually exists.
        self.nodes[0].sendtoaddress(addr1, 3.0)
        self.nodes[0].sendtoaddress(addr1, 1.0)
        self.nodes[0].sendtoaddress(addr2, 3.0)
        self.nodes[0].sendtoaddress(addr2, 1.0)
        self.generate(self.nodes[0], 1)

        sendTo1 = self.nodes[0].getnewaddress()
        sendTo2 = self.nodes[0].getnewaddress()
        sendTo3 = self.nodes[0].getnewaddress()

        # The avoid partial spends wallet will always create a change output
        node = self.nodes[2]
        res = w2.send({sendTo1: "1.0", sendTo2: "1.0", sendTo3: "0.9"}, options={"change_position": 0})
        tx = node.getrawtransaction(res["txid"], True)
        # Three recipients plus the change output the APS wallet always adds, and both funding
        # outputs spent because they share an address.
        assert_equal(len(tx["vout"]), 4)
        assert_equal(len(tx["vin"]), 2)
        self.assert_change_pos(w2, tx, 0)

        # The default wallet will internally create a tx without change first,
        # then create a second candidate using APS that requires a change output.
        # Ensure that the user-configured change position is kept
        node = self.nodes[1]
        res = w1.send({sendTo1: "1.0", sendTo2: "1.0", sendTo3: "0.9"}, options={"change_position": 0})
        tx = node.getrawtransaction(res["txid"], True)
        # If the wallet ignores the user's change_position there is still a 25%
        # that the random change position passes the test
        assert_equal(len(tx["vout"]), 4)
        # Both inputs: the changeless single-input candidate pays its whole ~0.0993 leftover as
        # fee, so the grouped candidate is the cheaper one and must be the one that ships. This
        # is what makes the change_position assertion below a test of the APS path and not of a
        # plain one-input send.
        assert_equal(len(tx["vin"]), 2)
        self.assert_change_pos(w1, tx, 0)

if __name__ == '__main__':
    WalletChangeAddressTest().main()
