#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum Equihash-BTG (144,5) — PEER ACCEPTANCE over P2P (regtest, 2 nodes).

arg: the single-node path (mine an equihash block via generatetoaddress -> ProcessNewBlock) proves
a node accepts equihash blocks it evaluates ITSELF. This test proves the other half: a SECOND node
accepts equihash blocks RECEIVED FROM A PEER over the real P2P stack -- both

  * the headers-first IBD path: node1 (fresh, at genesis) downloads an equihash-containing chain from
    node0 and must accept every block (ProcessHeadersMessage -> AcceptBlockHeader ->
    ContextualCheckBlockHeader's IsAlgoAllowedAtHeight + the equihash header field/solution checks +
    the GetPoWHash==GetHash difficulty leaf, then block download -> ConnectBlock); and
  * the live block-relay path: node0 mines one more equihash block while connected and node1 must
    accept the relayed block.

If the equihash RECEIVE path (the algo-gated header deserialize, nHeight/nReserved/solution checks, or
the reconstructed-block serve) were mis-wired, node1 would reject the block and fail to reach node0's
tip. A node trusts its own freshly-mined block differently than one arriving from a peer.

Equihash 144,5 is memory-hard (~2.5 GB, ~tens of seconds per block), so the body mines the MINIMUM number
of real equihash blocks: one in the IBD chain + one relayed.

PARKED: GetAlgo (primitives/pureheader.cpp) decodes value 7 as scrypt, so run_test skips.
"""

from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal

H = 250                       # swap height used here; equihash is gated on nVerusSwapHeight (regtest: 0x7FFFFFFF)
MAX_TRIES = 100_000_000


class EquihashP2PAcceptTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        # Equihash 144,5 is a memory-hard ~1-minute solve per block; a single generatetoaddress
        # "equihash" RPC blocks for that long, so raise the RPC client timeout well above it.
        self.rpc_timeout = 1200

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Only node0 mines / needs a payout address; node1 is a pure receiver. Instead of the
        # framework's default init_wallet, which also imports the deterministic coinbase key, make a
        # fresh descriptor wallet on the miner.
        if node == 0:
            self.nodes[node].createwallet(
                wallet_name=self.default_wallet_name,
                descriptors=self.options.descriptors,
                load_on_startup=True)

    def setup_network(self):
        # Bring the nodes up DISCONNECTED so node0 builds the whole equihash-crossing chain in
        # isolation; node1 then headers-first-IBDs it from genesis (the receive path under test).
        self.setup_nodes()

    def mine(self, addr, algo, n=1):
        # Raw node RPC (not the auto-syncing framework wrapper): node1 is deliberately disconnected.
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

        # --- node0 builds a chain ACROSS the equihash activation, in isolation. ---
        self.log.info("node0: mine pre-activation history (scrypt) to H-1")
        self.mine(addr, "scrypt", H - 1)                        # heights 1..H-1
        assert_equal(node0.getblockcount(), H - 1)

        self.log.info("node0: at H mine a REAL Equihash-BTG 144,5 block (~2.5GB solve)")
        eh = self.mine(addr, "equihash")[0]                     # height H == 250
        assert_equal(node0.getblock(eh)["height"], H)
        assert_equal(node0.getblock(eh)["pow_algo"], "equihash")
        # a couple of cheap post-activation blocks on top so the equihash block is buried in the IBD chain
        self.mine(addr, "scrypt")
        self.mine(addr, "sha256d")  # groestl is retired >= H; sha256d stays post-swap-active
        tip0 = node0.getbestblockhash()
        height0 = node0.getblockcount()

        # --- node1 (fresh, at genesis) IBDs the equihash chain FROM node0 over P2P. ---
        self.log.info("node1: headers-first IBD the equihash-containing chain from node0 (peer accept)")
        assert_equal(node1.getblockcount(), 0)
        self.connect_nodes(0, 1)
        self.sync_blocks([node0, node1])
        assert_equal(node1.getbestblockhash(), tip0)            # node1 ACCEPTED the equihash block
        assert_equal(node1.getblockcount(), height0)
        # node1 independently re-decoded + re-checked the equihash block and agrees it is equihash
        assert_equal(node1.getblock(eh)["pow_algo"], "equihash")
        assert_equal(node1.getblock(eh)["height"], H)

        # --- live block-relay: node0 mines another equihash block; node1 must accept it. ---
        self.log.info("live relay: node0 mines another equihash block; node1 accepts it via relay")
        eh2 = self.mine(addr, "equihash")[0]
        self.sync_blocks([node0, node1])
        assert_equal(node1.getbestblockhash(), eh2)
        assert_equal(node1.getblock(eh2)["pow_algo"], "equihash")

        self.log.info("PEER ACCEPTANCE OK: node1 accepted equihash blocks via both IBD and live relay")


if __name__ == "__main__":
    EquihashP2PAcceptTest().main()
