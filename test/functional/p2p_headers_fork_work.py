#!/usr/bin/env python3
# Copyright (c) 2026 The DigiByte Core developers
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Adopt a heavier fork that starts inside the chain, in one headers message and through both header-sync phases.

Adapted from DigiByte's p2p_headers_chainwork.py. The blocks rotate through the six mining algorithms, so the
count of the incoming headers' work starts from a fork point whose recent blocks, and whose last block of each
algorithm, the counter must copy. On regtest every algorithm stays at the minimum difficulty, so every block
carries the same work and this test cannot see a wrong count; mainnet-tier unit tests in
headers_sync_chainwork_tests.cpp do that. This test checks that the fork is adopted on both routes.
"""
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_greater_than

ALGOS = ["sha256d", "scrypt", "lyra2re2", "groestl", "argon2d", "yescrypt"]
MAX_TRIES = 100_000_000
# Batches of 2,000 headers, as in DigiByte's test, so a fork of 2,600 headers needs the two-phase sync.
HEADERS_BATCH = 2000


class HeadersForkWorkTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.rpc_timeout *= 4
        # No block-index self-check: it walks the whole index after each header, which makes thousands of headers
        # very slow (p2p_headers_sync_with_minchainwork.py does the same).
        self.extra_args = [["-dandelion=0", "-checkblockindex=0", f"-maxheadersresults={HEADERS_BATCH}"]] * 2

    def mine(self, node, count):
        """Mine count blocks, two of each algorithm in turn (the sequence rule allows three)."""
        addr = node.get_deterministic_priv_key().address
        hashes = []
        while len(hashes) < count:
            algo = ALGOS[(node.getblockcount() // 2) % len(ALGOS)]
            hashes += node.generatetoaddress(min(2, count - len(hashes)), addr, MAX_TRIES, algo, invalid_call=False)
        return hashes

    def replace_chain(self, fork_height, count):
        miner, peer = self.nodes
        old_work = int(peer.getblockchaininfo()["chainwork"], 16)
        fork_time = miner.getblock(miner.getbestblockhash())["time"] + 1000
        self.disconnect_nodes(0, 1)
        miner.invalidateblock(miner.getblockhash(fork_height + 1))
        for node in self.nodes:
            node.setmocktime(fork_time)
        fork = self.mine(miner, count)
        assert_greater_than(int(miner.getblockchaininfo()["chainwork"], 16), old_work)
        self.connect_nodes(0, 1)
        self.sync_blocks(timeout=300)
        assert_equal(peer.getbestblockhash(), fork[-1])

    def run_test(self):
        self.mine(self.nodes[0], 1000)
        self.sync_blocks(timeout=300)

        self.log.info("Adopt a heavier fork from height 750 in one headers message")
        with self.nodes[1].assert_debug_log(expected_msgs=[], unexpected_msgs=["Initial headers sync started"]):
            self.replace_chain(750, 301)

        self.mine(self.nodes[0], 2249)
        self.sync_blocks(timeout=300)

        self.log.info("Adopt a heavier fork from height 750 through both header-sync phases")
        with self.nodes[1].assert_debug_log(expected_msgs=["Initial headers sync started", "Initial headers sync complete"]):
            self.replace_chain(750, 2600)


if __name__ == "__main__":
    HeadersForkWorkTest().main()
