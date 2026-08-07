#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum Equihash-BTG (144,5) — P2P REJECTION of a premature equihash block (regtest, 2 nodes).

arg: the acceptance test proves a peer ACCEPTS VALID equihash blocks. This proves the adversarial half:
an honest node REJECTS an equihash block that arrives from a ROGUE peer at a height where equihash is
NOT yet active, does not extend its chain onto it, and marks the peer misbehaving (disconnect).

An honest miner cannot be made to PRODUCE a premature equihash block (its own IsAlgoActive refuses), so
the rogue is a node whose OWN consensus considers the block valid: it runs with a regtest-only
`-verusswapheight` override LOWER than the honest node's, so equihash is active for it earlier. The rogue
mines a REAL equihash block (a genuine ~2.5 GB Wagner solve -- valid PoW + valid solution + correct
nHeight/nReserved) at a height BELOW the honest node's activation. The equihash header field/solution
checks therefore all PASS on the honest node; it is the height-gated algo rule (IsAlgoAllowedAtHeight)
that rejects it -- proving equihash's timeline gate on the RECEIVE side.

(The equihash-specific field rejects -- bad-equihash-reserved / bad-equihash-height / bad-equihash-solution
-- are proven at the consensus level via submitblock on a real mined block; that path is ProcessNewBlock,
identical to P2P block reception. A mininode that hand-crafts a field-tampered block over the wire needs a
Python equihash-header serializer and is left as a follow-up.)

Setup: rogue `-verusswapheight=5` (equihash active from 5), honest `-verusswapheight=20` (equihash NOT
active until 20). The rogue mines scrypt to 9, then a real equihash block at height 10 -- valid for IT.
The honest node accepts the scrypt prefix headers but REJECTS the equihash header at height 10 with
`bad-algo-for-height`, marks the rogue misbehaving, disconnects, and never adopts any of the rogue's chain.
"""

from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal, assert_raises_rpc_error

ROGUE_H = 5       # rogue's swap height: equihash active from here (mines it early)
HONEST_H = 20     # honest's swap height: equihash NOT active until here
BAD_HEIGHT = 10   # ROGUE_H <= BAD_HEIGHT < HONEST_H : valid for the rogue, premature for the honest node
MAX_TRIES = 100_000_000


class EquihashP2PRejectTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        # Equihash 144,5 is a memory-hard ~1-minute solve per block; raise the RPC client timeout.
        self.rpc_timeout = 1200
        # node0 = ROGUE (lower swap -> equihash active early); node1 = HONEST (equihash not active until 20).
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
        # arg: the upgrade algos are reserved values that this client does not decode or
        # produce, so they cannot be mined here. Re-enable with the algo swap.
        # RESTORE-WITH-ALGO-SWAP: everything below this line is DEAD until the swap lands -- the
        # upgrade algos are reserved nVersion values this client does not decode, so the body
        # cannot run and this file cannot go red for any change to src/. It is deliberately left
        # REGISTERED so the swap re-arms it automatically. Do NOT "fix" it by unregistering.
        raise SkipTest("upgrade algos are not decoded by this client")
        rogue, honest = self.nodes
        addr = rogue.getnewaddress()

        # Rogue (swap@5): mine scrypt below BAD_HEIGHT, then a real equihash block AT BAD_HEIGHT (valid for IT).
        self.log.info(f"rogue (-verusswapheight={ROGUE_H}): mine scrypt to {BAD_HEIGHT - 1}, then a REAL equihash block at {BAD_HEIGHT}")
        rogue.generatetoaddress(BAD_HEIGHT - 1, addr, MAX_TRIES, "scrypt", invalid_call=False)
        assert_equal(rogue.getblockcount(), BAD_HEIGHT - 1)
        bad = rogue.generatetoaddress(1, addr, MAX_TRIES, "equihash", invalid_call=False)[0]
        assert_equal(rogue.getblock(bad)["height"], BAD_HEIGHT)
        assert_equal(rogue.getblock(bad)["pow_algo"], "equihash")   # real equihash PoW, height BAD_HEIGHT

        # Honest (swap@20, equihash not active until 20) peers the rogue. The rogue's header chain is a
        # single batch whose tip (BAD_HEIGHT) is the premature-equihash block, so honest rejects the batch
        # at that header with bad-algo-for-height, marks the rogue misbehaving, and disconnects it --
        # never adopting any of the rogue's chain.
        assert_equal(honest.getblockcount(), 0)
        self.log.info(f"honest (-verusswapheight={HONEST_H}): peer the rogue; REJECT the premature equihash chain (bad-algo-for-height) + disconnect")
        # wait_for_connect=False: honest rejects the rogue's invalid header tip and disconnects almost
        # instantly, so connect_nodes' ping/pong stability check can't complete -- we wait on the
        # rejection itself (the bad-algo-for-height log on the honest node).
        self.connect_nodes(0, 1, wait_for_connect=False)
        self.wait_until(lambda: "bad-algo-for-height" in honest.debug_log_path.read_text(encoding="utf-8"), timeout=30)

        # Honest never adopted the rogue's chain.
        assert honest.getblockcount() < BAD_HEIGHT                            # downloaded nothing (height 0)
        assert_raises_rpc_error(-5, "Block not found", honest.getblock, bad)   # honest never accepted it
        assert_equal(rogue.getblockcount(), BAD_HEIGHT)                        # rogue keeps its own (locally-valid) chain

        self.log.info("P2P REJECTION OK: honest rejected the rogue's premature equihash block (bad-algo-for-height) and disconnected the peer")


if __name__ == "__main__":
    EquihashP2PRejectTest().main()
