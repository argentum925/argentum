#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum VerusHash algo-swap — P2P REJECTION of a rogue block, for each retired algo (regtest).

arg: the acceptance test (feature_argentum_verus_swap_p2p.py) proves a peer ACCEPTS VALID blocks. This
proves the adversarial half: an honest node REJECTS an INVALID block received from a ROGUE peer over P2P
and does not extend its chain onto it (marking the peer misbehaving).

The swap retires four algos at once -- lyra2re2, groestl, argon2d and yescrypt (IsAlgoAllowedAtHeight) --
and each has its own PoW hash and algo value in the block version, so each gets its own arm: an isolated
rogue/honest pair per algo.

An honest miner cannot be made to PRODUCE a wrong-for-height block (its own IsAlgoActive refuses), and the
Python framework has no PoW port for these algos (test_framework/messages.py calcPowHash), so a hand-crafted
block would carry a placeholder hash instead of real work. The rogue is therefore a node whose OWN
consensus considers the block valid: it runs with a regtest-only `-verusswapheight` override that is HIGHER
than the honest node's, so it still mines a now-retired algo past the height the honest node retired it.

Setup per arm: rogue `-verusswapheight=20` (the algo still active to 20), honest `-verusswapheight=5` (the
algo RETIRED from 5). The rogue mines scrypt to 9, then a real block of the retired algo at height 10 --
valid for IT. Peered with the rogue, the honest node rejects that header with `bad-algo-for-height`
(BLOCK_INVALID_HEADER, validation.cpp), disconnects the rogue, and adopts none of its blocks: it stays at
height 0.

This path is DETERMINISTIC: each of the four algos (values 2-5) decodes the same at every height (GetAlgo
takes no height), the rogue's PoW is valid, and the height-gated algo rule rejects the header before the
PoW hash check runs -- no dependence on the easy regtest target. (Verushash, value 6, is reserved: GetAlgo
has no case for it and decodes it as scrypt, so there is no premature-verushash decode path to assert here.)

The arms record their results and are asserted together at the end, so one run reports all of them.
"""

from test_framework.authproxy import JSONRPCException
from test_framework.test_framework import DigiByteTestFramework

HONEST_H = 5      # honest node's swap height: the retired algos are refused from here
ROGUE_H = 20      # rogue node's (stale) swap height: still mines them up to here
BAD_HEIGHT = 10   # HONEST_H <= BAD_HEIGHT < ROGUE_H : valid for the rogue, retired for the honest node
MAX_TRIES = 100_000_000
RETIRED = ["lyra2re2", "groestl", "argon2d", "yescrypt"]  # every algo the swap retires (IsAlgoAllowedAtHeight)


class VerusSwapP2PRejectTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2 * len(RETIRED)
        self.setup_clean_chain = True
        # One isolated pair per retired algo: node 2i = ROGUE (stale, higher swap -> still mines it);
        # node 2i+1 = HONEST (retired it earlier).
        self.extra_args = [[f"-verusswapheight={ROGUE_H}"], [f"-verusswapheight={HONEST_H}"]] * len(RETIRED)

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Only the rogues mine / need an address; the honest nodes are pure receivers.
        if node % 2 == 0:
            self.nodes[node].createwallet(
                wallet_name=self.default_wallet_name,
                descriptors=self.options.descriptors,
                load_on_startup=True)

    def setup_network(self):
        # Start DISCONNECTED so each rogue builds its (locally-valid) chain alone; then peer each pair.
        self.setup_nodes()

    def reject_arm(self, i, algo):
        """Rogue node 2i mines a real block of `algo` at BAD_HEIGHT; honest node 2i+1 must reject it on the wire."""
        rogue, honest = self.nodes[2 * i], self.nodes[2 * i + 1]
        addr = rogue.getnewaddress()
        self.log.info(f"{algo}: rogue (-verusswapheight={ROGUE_H}) mines scrypt to {BAD_HEIGHT - 1}, then a real {algo} block at {BAD_HEIGHT}")
        rogue.generatetoaddress(BAD_HEIGHT - 1, addr, MAX_TRIES, "scrypt", invalid_call=False)
        r = {"rogue_after_scrypt": rogue.getblockcount()}
        bad = rogue.generatetoaddress(1, addr, MAX_TRIES, algo, invalid_call=False)[0]
        block = rogue.getblock(bad)
        r["mined"] = (block["height"], block["pow_algo"])
        r["honest_start"] = honest.getblockcount()

        # Honest (swap@5, the algo retired) peers the rogue. The rogue's header chain is a single batch
        # whose tip (BAD_HEIGHT) is the retired-algo block, so honest rejects the batch at that header
        # with bad-algo-for-height, marks the rogue misbehaving, and disconnects it -- never adopting any
        # of the rogue's chain.
        # wait_for_connect=False: honest rejects the rogue's invalid header tip and disconnects almost
        # instantly, so connect_nodes' ping/pong stability check can't complete -- we don't need it; we
        # wait on the rejection itself (the bad-algo-for-height log on the honest node).
        self.log.info(f"{algo}: honest (-verusswapheight={HONEST_H}) peers the rogue; it must reject the block (bad-algo-for-height)")
        self.connect_nodes(2 * i, 2 * i + 1, wait_for_connect=False)
        try:
            self.wait_until(lambda: "bad-algo-for-height" in honest.debug_log_path.read_text(encoding="utf-8"), timeout=30)
            r["rejected"] = True
        except AssertionError:
            r["rejected"] = False

        # Honest never adopted the rogue's chain.
        r["honest_height"] = honest.getblockcount()                    # downloaded nothing (height 0)
        try:
            honest.getblock(bad)
            r["block_not_found"] = False
        except JSONRPCException as e:
            r["block_not_found"] = (e.error["code"], e.error["message"]) == (-5, "Block not found")
        r["rogue_height"] = rogue.getblockcount()                      # rogue keeps its own (locally-valid) chain
        return r

    def run_test(self):
        results = {algo: self.reject_arm(i, algo) for i, algo in enumerate(RETIRED)}
        for algo, r in results.items():
            self.log.info(f"{algo}: {r}")
        failures = [f"{algo}: got {r}" for algo, r in results.items()
                    if r != {"rogue_after_scrypt": BAD_HEIGHT - 1, "mined": (BAD_HEIGHT, algo), "honest_start": 0,
                             "rejected": True, "honest_height": 0, "block_not_found": True,
                             "rogue_height": BAD_HEIGHT}]
        assert not failures, "arms failed -- " + "; ".join(failures)
        self.log.info("P2P REJECTION OK: each honest node rejected its rogue's retired-algo block (bad-algo-for-height) and disconnected the peer")


if __name__ == "__main__":
    VerusSwapP2PRejectTest().main()
