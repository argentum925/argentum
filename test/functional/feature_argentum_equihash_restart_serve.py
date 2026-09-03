#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum Equihash-BTG (144,5) — RESTART-then-serve (regtest, 2 nodes). Index-reload regression.

arg: a node that ACCEPTS an equihash block, then RESTARTS, must still serve that block's header correctly
over P2P. Regression for the LoadBlockIndexGuts bug (the index-reload path dropped the equihash
nNonce256/nSolution, so a restarted node served an EMPTY-solution header that mis-hashed its own index key
-> receiving peers threw `bad equihash solution size`, rejected the HEADERS message -> headers-first
IBD/relay FROM the restarted node broke). node0 mines an equihash-crossing chain, is RESTARTED (which
exercises LoadBlockIndexGuts), then node1 (fresh) headers-first-IBDs it and must reach node0's tip; a live
relay from the restarted node0 must also be accepted. Without the fix, node1 never reaches the tip.

PARKED: GetAlgo (primitives/pureheader.cpp) decodes value 7 as scrypt, so run_test skips.
"""

from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal

H = 250                       # swap height used here; regtest nVerusSwapHeight is 0x7FFFFFFF (not scheduled)
MAX_TRIES = 100_000_000


class EquihashRestartServeTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.rpc_timeout = 1200

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        if node == 0:
            self.nodes[node].createwallet(
                wallet_name=self.default_wallet_name,
                descriptors=self.options.descriptors,
                load_on_startup=True)

    def setup_network(self):
        self.setup_nodes()   # disconnected: node0 builds the chain in isolation

    def mine(self, addr, algo, n=1):
        return self.nodes[0].generatetoaddress(n, addr, MAX_TRIES, algo, invalid_call=False)

    def run_test(self):
        # arg: the upgrade algos are reserved values that this client does not decode or
        # produce, so they cannot be mined here. Re-enable with the algo swap.
        # RESTORE-WITH-ALGO-SWAP: everything below this line is DEAD until the swap lands -- the
        # upgrade algos are reserved nVersion values this client does not decode, so the body
        # cannot run and this file cannot go red for any change to src/. It is deliberately left
        # REGISTERED so the swap re-arms it automatically. Do NOT "fix" it by unregistering.
        raise SkipTest("upgrade algos are not decoded by this client")
        node0, node1 = self.nodes
        addr = node0.getnewaddress()

        self.log.info("node0: mine scrypt to H-1, a real equihash block at H, then a couple on top")
        self.mine(addr, "scrypt", H - 1)
        eh = self.mine(addr, "equihash")[0]
        assert_equal(node0.getblock(eh)["pow_algo"], "equihash")
        self.mine(addr, "scrypt")
        self.mine(addr, "sha256d")  # groestl is retired >= H; sha256d stays post-swap-active
        tip0 = node0.getbestblockhash()
        height0 = node0.getblockcount()

        # --- RESTART node0 -> LoadBlockIndexGuts rebuilds the in-memory index from disk (the equihash-field reload path). ---
        self.log.info("RESTART node0 (exercises LoadBlockIndexGuts -- the equihash reload path)")
        self.restart_node(0)
        assert_equal(node0.getbestblockhash(), tip0)

        # --- node1 (fresh) headers-first IBDs from the RESTARTED node0 and must reach its tip. ---
        self.log.info("node1: IBD the equihash chain from the RESTARTED node0")
        assert_equal(node1.getblockcount(), 0)
        self.connect_nodes(0, 1)
        self.sync_blocks([node0, node1])
        assert_equal(node1.getbestblockhash(), tip0)          # node1 accepted the restarted node's equihash header
        assert_equal(node1.getblockcount(), height0)
        assert_equal(node1.getblock(eh)["pow_algo"], "equihash")

        # --- live relay FROM the restarted node0 too. ---
        self.log.info("live relay from the restarted node0: mine another equihash block; node1 accepts it")
        eh2 = self.mine(addr, "equihash")[0]
        self.sync_blocks([node0, node1])
        assert_equal(node1.getbestblockhash(), eh2)

        self.log.info("RESTART-SERVE OK: restarted node0 served valid equihash headers; node1 accepted via IBD + relay")


if __name__ == "__main__":
    EquihashRestartServeTest().main()
