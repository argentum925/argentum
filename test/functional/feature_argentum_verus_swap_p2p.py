#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum VerusHash algo-swap — PEER ACCEPTANCE over P2P (regtest, 2 nodes).

arg: feature_argentum_verus_swap.py proves a node accepts verushash blocks it mines ITSELF
(local generatetoaddress -> ProcessNewBlock) and re-accepts them on -reindex. This test proves
the other half: a SECOND node accepts verushash blocks RECEIVED FROM A PEER over the real P2P
stack -- both

  * the headers-first IBD path: node1 (fresh, at genesis) downloads a verushash-containing chain
    from node0 and must accept every block (ProcessHeadersMessage -> AcceptBlockHeader ->
    ContextualCheckBlockHeader's IsAlgoAllowedAtHeight + the algo-specific header PoW check, then
    block download -> ConnectBlock); and
  * the live block-relay path: node0 mines one more verushash block while connected and node1
    must accept the relayed block.

If verushash's algo-specific PoW hash (GetPoWHash dispatch) or the height-gated algo decode were
mis-wired on the RECEIVE side, node1 would reject the block and fail to reach node0's tip. The
local-mining test cannot catch that -- a node trusts its own freshly-mined block differently than
one arriving from a peer.

NB: on a short regtest chain the anti-DoS header *presync* optimisation (HeadersSyncState)
generally does not engage; this test exercises the ordinary headers-sync + relay receive
path. A presync-specific exercise across the swap would need a longer chain (a testnet run).

PARKED: GetAlgo (primitives/pureheader.cpp) decodes value 6 as scrypt, so run_test skips.
"""

from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal

H = 250                                  # swap height used here; regtest nVerusSwapHeight is 0x7FFFFFFF (src/kernel/chainparams.cpp)
MAX_TRIES = 100_000_000
POST_SWAP = ("scrypt", "sha256d", "verushash")  # active at/above H (+ equihash, solver-mined)


class VerusSwapP2PAcceptTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Only node0 mines / needs a payout address; node1 is a pure receiver. Instead of the
        # inherited framework's default init_wallet, which also imports a deterministic coinbase
        # key, make a fresh descriptor wallet on the miner.
        if node == 0:
            self.nodes[node].createwallet(
                wallet_name=self.default_wallet_name,
                descriptors=self.options.descriptors,
                load_on_startup=True)

    def setup_network(self):
        # Bring the nodes up DISCONNECTED so node0 can build the whole swap-crossing chain in
        # isolation; node1 then headers-first-IBDs it from genesis (the receive path under test).
        self.setup_nodes()

    def mine(self, addr, algo, n=1):
        # Raw node RPC (not the framework's self.generatetoaddress wrapper): the wrapper
        # auto-syncs ALL nodes, which asserts every node has a peer -- but node1 is deliberately
        # disconnected here so node0 can build the chain in isolation before node1 IBDs it.
        # invalid_call=False: ARG's TestNode wraps generate* with a required invalid_call kwarg;
        # False = an ordinary valid call (forward to the RPC, return the block hashes).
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

        # --- node0 builds a chain ACROSS the swap, in isolation. ---
        self.log.info("node0: mine pre-swap history (scrypt) to H-1")
        self.mine(addr, "scrypt", H - 1)                      # heights 1..H-1
        assert_equal(node0.getblockcount(), H - 1)

        self.log.info("node0: at H mine a REAL verushash block, then a spread of post-swap algos")
        vh = self.mine(addr, "verushash")[0]                  # height H == 250
        assert_equal(node0.getblock(vh)["height"], H)
        assert_equal(node0.getblock(vh)["pow_algo"], "verushash")
        for a in POST_SWAP:                                   # incl. a 2nd, non-bootstrap verushash
            self.mine(addr, a)
        tip0 = node0.getbestblockhash()
        height0 = node0.getblockcount()
        # sanity: the chain genuinely carries verushash blocks at/above H
        vh_heights = [h for h in range(H, height0 + 1)
                      if node0.getblock(node0.getblockhash(h))["pow_algo"] == "verushash"]
        assert len(vh_heights) >= 2, "expected >=2 verushash blocks above H"

        # --- node1 (fresh, at genesis) IBDs the verushash chain FROM node0 over P2P. ---
        self.log.info("node1: headers-first IBD the verushash-containing chain from node0 (peer accept)")
        assert_equal(node1.getblockcount(), 0)
        self.connect_nodes(0, 1)
        self.sync_blocks([node0, node1])
        assert_equal(node1.getbestblockhash(), tip0)          # node1 ACCEPTED every verushash block
        assert_equal(node1.getblockcount(), height0)
        # node1 independently re-decoded + re-checked PoW and agrees the boundary block is verushash
        assert_equal(node1.getblock(vh)["pow_algo"], "verushash")
        for h in vh_heights:
            assert_equal(node1.getblock(node1.getblockhash(h))["pow_algo"], "verushash")

        # --- live block-relay: node0 mines another verushash block; node1 must accept it. ---
        self.log.info("live relay: node0 mines another verushash block; node1 accepts it via relay")
        vh2 = self.mine(addr, "verushash")[0]
        self.sync_blocks([node0, node1])
        assert_equal(node1.getbestblockhash(), vh2)
        assert_equal(node1.getblock(vh2)["pow_algo"], "verushash")

        self.log.info("PEER ACCEPTANCE OK: node1 accepted verushash blocks via both IBD and live relay")


if __name__ == "__main__":
    VerusSwapP2PAcceptTest().main()
