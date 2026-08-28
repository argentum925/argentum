#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum DigitalSilver economics — PEER ACCEPTANCE over P2P (regtest, 2 nodes).

arg: feature_argentum_digitalsilver_subsidy.py proves a node mines + re-accepts (on -reindex) the new
subsidy schedule ITSELF. This proves the receive half: a SECOND node accepts blocks carrying the
DigitalSilver subsidy RECEIVED from a peer -- both the headers-first IBD path and live relay. The subsidy
is a BLOCK-acceptance check (ConnectBlock bad-cb-amount), distinct from local production: a node trusts
its own coinbase differently than a peer's. Both nodes run -digitalsilverheight=20 (regtest boot=4,
halving=2), below nVerusSwapHeight (0x7FFFFFFF on regtest) so the algo-swap is inert and every block is scrypt.
"""

from decimal import Decimal

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

H = 20
MAX_TRIES = 100_000_000


class DigitalSilverSubsidyP2PAcceptTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [[f"-digitalsilverheight={H}"], [f"-digitalsilverheight={H}"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Only node0 mines / needs a payout address; node1 is a pure receiver.
        if node == 0:
            self.nodes[node].createwallet(
                wallet_name=self.default_wallet_name,
                descriptors=self.options.descriptors,
                load_on_startup=True)

    def setup_network(self):
        # Bring up DISCONNECTED so node0 builds the across-fork chain in isolation; node1 then IBDs it.
        self.setup_nodes()

    def mine(self, addr, n=1):
        # Raw RPC (not self.generatetoaddress, which auto-syncs all nodes -- node1 is disconnected here).
        return self.nodes[0].generatetoaddress(n, addr, MAX_TRIES, "scrypt", invalid_call=False)

    def run_test(self):
        node0, node1 = self.nodes
        addr = node0.getnewaddress()

        # node0 builds a chain ACROSS the fork in isolation, walking bootstrap + 4 steps + into the floor.
        self.log.info(f"node0: mine across the DigitalSilver fork (H={H}) -> bootstrap, 4 steps, floor")
        self.mine(addr, H + 18)                          # heights 1..H+18 (H+12 = floor start)
        height0 = node0.getblockcount()
        tip0 = node0.getbestblockhash()
        assert_equal(height0, H + 18)
        # sanity: the tip is in the floor regime (subsidy 0.25)
        cb = node0.getblock(tip0, 2)["tx"][0]
        assert_equal(sum(o["value"] for o in cb["vout"]), Decimal("0.25"))

        # node1 (fresh, at genesis) IBDs the whole chain from node0 -- accepts every new-subsidy block.
        self.log.info("node1: headers-first IBD the across-fork chain from node0 (peer accept)")
        assert_equal(node1.getblockcount(), 0)
        self.connect_nodes(0, 1)
        self.sync_blocks([node0, node1])
        assert_equal(node1.getbestblockhash(), tip0)     # accepted every block -> subsidy ok on receive
        assert_equal(node1.getblockcount(), height0)

        # live block-relay: node0 mines another floor block; node1 must accept it.
        self.log.info("live relay: node0 mines another floor block; node1 accepts via relay")
        b = self.mine(addr)[0]
        self.sync_blocks([node0, node1])
        assert_equal(node1.getbestblockhash(), b)

        self.log.info("PEER ACCEPTANCE OK: node1 accepted DigitalSilver-subsidy blocks via IBD + live relay")


if __name__ == "__main__":
    DigitalSilverSubsidyP2PAcceptTest().main()
