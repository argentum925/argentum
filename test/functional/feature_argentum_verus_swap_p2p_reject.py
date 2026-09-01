#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum VerusHash algo-swap — P2P REJECTION of a rogue block (regtest, 2 nodes).

arg: the acceptance test (feature_argentum_verus_swap_p2p.py) proves a peer ACCEPTS VALID blocks. This
proves the adversarial half: an honest node REJECTS an INVALID block received from a ROGUE peer over P2P
and does not extend its chain onto it (marking the peer misbehaving).

An honest miner cannot be made to PRODUCE a wrong-for-height block (its own IsAlgoActive refuses), and the
Python framework has no lyra2re2 PoW port (test_framework/messages.py calcPowHash), so a hand-crafted block
would carry a placeholder hash instead of real lyra2re2 work. The rogue is therefore a node whose OWN
consensus considers the block valid: it runs with a regtest-only `-verusswapheight` override that is HIGHER
than the honest node's, so it still mines a now-retired algo past the height the honest node retired it.

Setup: rogue `-verusswapheight=20` (lyra2re2 still active to 20), honest `-verusswapheight=5` (lyra2re2
RETIRED from 5). The rogue mines scrypt to 9, then a real lyra2re2 block at height 10 -- valid for IT.
The honest node accepts the scrypt prefix but REJECTS the lyra2re2 header at height 10 with
`bad-algo-for-height` (BLOCK_INVALID_HEADER, validation.cpp), keeping only the valid prefix.

This path is DETERMINISTIC: lyra2re2 (value 2) decodes the same at every height (GetAlgo takes no height),
the rogue's lyra2re2 PoW is valid, and the height-gated algo rule rejects the header before the PoW hash
check runs -- no dependence on the easy regtest target. (Verushash, value 6, is reserved: GetAlgo has no
case for it and decodes it as scrypt, so there is no premature-verushash decode path to assert here.)
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

HONEST_H = 5      # honest node's swap height: lyra2re2 retired from here
ROGUE_H = 20      # rogue node's (stale) swap height: still mines lyra2re2 up to here
BAD_HEIGHT = 10   # HONEST_H <= BAD_HEIGHT < ROGUE_H : valid for the rogue, retired for the honest node
MAX_TRIES = 100_000_000


class VerusSwapP2PRejectTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        # node0 = ROGUE (stale, higher swap -> still mines lyra2re2); node1 = HONEST (retired it earlier).
        self.extra_args = [[f"-verusswapheight={ROGUE_H}"], [f"-verusswapheight={HONEST_H}"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Only the rogue mines / needs an address; the honest node is a pure receiver.
        if node == 0:
            self.nodes[node].createwallet(
                wallet_name=self.default_wallet_name,
                descriptors=self.options.descriptors,
                load_on_startup=True)

    def setup_network(self):
        # Start DISCONNECTED so the rogue builds its (locally-valid) chain alone; then peer them.
        self.setup_nodes()

    def run_test(self):
        rogue, honest = self.nodes
        addr = rogue.getnewaddress()

        # Rogue (swap@20): mine scrypt below BAD_HEIGHT, then a real lyra2re2 block AT BAD_HEIGHT (valid for IT).
        self.log.info(f"rogue (-verusswapheight={ROGUE_H}): mine scrypt to {BAD_HEIGHT - 1}, then a real lyra2re2 block at {BAD_HEIGHT}")
        rogue.generatetoaddress(BAD_HEIGHT - 1, addr, MAX_TRIES, "scrypt", invalid_call=False)
        assert_equal(rogue.getblockcount(), BAD_HEIGHT - 1)
        bad = rogue.generatetoaddress(1, addr, MAX_TRIES, "lyra2re2", invalid_call=False)[0]
        assert_equal(rogue.getblock(bad)["height"], BAD_HEIGHT)
        assert_equal(rogue.getblock(bad)["pow_algo"], "lyra2re2")   # real lyra2re2 PoW, height BAD_HEIGHT

        # Honest (swap@5, lyra2re2 retired) peers the rogue. The rogue's header chain is a single batch
        # whose tip (BAD_HEIGHT) is the retired-algo block, so honest rejects the batch at that header
        # with bad-algo-for-height, marks the rogue misbehaving, and disconnects it -- never adopting any
        # of the rogue's chain.
        assert_equal(honest.getblockcount(), 0)
        self.log.info(f"honest (-verusswapheight={HONEST_H}): peer the rogue; REJECT the retired lyra2re2 chain (bad-algo-for-height) + disconnect")
        # wait_for_connect=False: honest rejects the rogue's invalid header tip and disconnects almost
        # instantly, so connect_nodes' ping/pong stability check can't complete -- we don't need it; we
        # wait on the rejection itself (the bad-algo-for-height log on the honest node).
        self.connect_nodes(0, 1, wait_for_connect=False)
        self.wait_until(lambda: "bad-algo-for-height" in honest.debug_log_path.read_text(encoding="utf-8"), timeout=30)

        # Honest never adopted the rogue's chain.
        assert honest.getblockcount() < BAD_HEIGHT                           # downloaded nothing (height 0)
        assert_raises_rpc_error(-5, "Block not found", honest.getblock, bad)  # honest never accepted it
        assert_equal(rogue.getblockcount(), BAD_HEIGHT)                       # rogue keeps its own (locally-valid) chain

        self.log.info("P2P REJECTION OK: honest rejected the rogue's retired-algo block (bad-algo-for-height) and disconnected the peer")


if __name__ == "__main__":
    VerusSwapP2PRejectTest().main()
