#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A headers message of unmined headers must not keep the node busy counting their work.

A header's work is costly to compute on this chain, and one message can hold 20,000 headers. The node
stops adding up claimed work once its anti-DoS threshold is reached.

The test times the node on one message of unmined headers that claim very large work, and on a control
message of the same size with an ordinary target. It asserts on the ratio of the two medians (of 3), so
machine load does not matter. Both messages fork from genesis, under a tip more than 144 blocks high, so
the node's threshold is above the fork point and the headers are counted.

Also checked: mined headers of every active algorithm are accepted through the same path, and a repeat
from a second connection is refused as fast.
"""
import time

from test_framework.messages import (
    CBlockHeader,
    BLOCK_VERSION_SHA256D,
    BLOCK_VERSION_SCRYPT,
    BLOCK_VERSION_LYRA2RE2,
    BLOCK_VERSION_GROESTL,
    BLOCK_VERSION_ARGON2D,
    BLOCK_VERSION_YESCRYPT,
    from_hex,
    msg_headers,
)
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

# A header's nVersion carries the BIP9 top bits 001 plus the algorithm id in bits 9-11.
VERSION_TOP = 0x20000000
ALGO_BITS = [
    BLOCK_VERSION_SHA256D,
    BLOCK_VERSION_SCRYPT,
    BLOCK_VERSION_LYRA2RE2,
    BLOCK_VERSION_GROESTL,
    BLOCK_VERSION_ARGON2D,
    BLOCK_VERSION_YESCRYPT,
]
ALGO_NAMES = ["sha256d", "scrypt", "lyra2re2", "groestl", "argon2d", "yescrypt"]

# One full message. The receive cap for a current-version peer is 20,000 headers.
MESSAGE_HEADERS = 20000
# A very small target: a very large claimed work, costly to compute.
COSTLY_NBITS = 0x01020000
# An ordinary target: cheap to compute. Unmined headers do not meet it either, so the control takes the
# same route.
CONTROL_NBITS = 0x1c00ffff
# More than the 144-block buffer under the tip, so the threshold is above the genesis fork point.
TIP_BLOCKS = 200
MAX_TRIES = 100_000_000
# Costly time / control time. Near 1 when the node stops at the threshold; measured 7.4 when it did not.
MAX_COST_RATIO = 4.0


class HeadersWorkCostTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        # No -minimumchainwork: the only route mainnet has is the 144-block buffer below the tip, so the
        # reproduction uses that route. -checkblockindex=0: the self-check walks the whole index after
        # each header, far too slow for a long fork (as p2p_headers_fork_work.py notes).
        self.extra_args = [["-checkblockindex=0"], ["-checkblockindex=0"]]

    def mine(self, node, count):
        """Mine count blocks, two of each algorithm in turn."""
        addr = node.get_deterministic_priv_key().address
        hashes = []
        while len(hashes) < count:
            algo = ALGO_NAMES[(node.getblockcount() // 2) % len(ALGO_NAMES)]
            hashes += node.generatetoaddress(min(2, count - len(hashes)), addr, MAX_TRIES, algo, invalid_call=False)
        return hashes

    def build_headers(self, prev_hash, count, nbits, start_time):
        """A continuous chain of count headers, rotating through the six algorithms, nonce 0, not mined."""
        headers = []
        prev = int(prev_hash, 16)
        for i in range(count):
            h = CBlockHeader()
            h.nVersion = VERSION_TOP | ALGO_BITS[i % len(ALGO_BITS)]
            h.hashPrevBlock = prev
            h.hashMerkleRoot = (i + 1)  # any fixed value; the hash check fails on the target, not this
            h.nTime = start_time + i
            h.nBits = nbits
            h.nNonce = 0
            h.rehash()
            prev = h.sha256
            headers.append(h)
        return headers

    def stored(self, node, header_hashes):
        count = 0
        for h in header_hashes:
            try:
                node.getblockheader(h)
                count += 1
            except Exception:
                pass
        return count

    def time_one_message(self, node, headers):
        """Seconds the node's message thread is busy with one headers message, to the connection close."""
        peer = node.add_p2p_connection(P2PInterface())
        t0 = time.time()
        peer.send_message(msg_headers(headers))
        peer.wait_for_disconnect(timeout=240)
        return time.time() - t0

    def median3(self, node, headers, label):
        samples = sorted(self.time_one_message(node, headers) for _ in range(3))
        self.log.info("%s: node busy per message = %.3f s (median of 3: %s)",
                      label, samples[1], ", ".join("%.3f" % s for s in samples))
        return samples[1]

    def run_test(self):
        node, miner = self.nodes

        self.log.info("Valid mined headers of every active algorithm are accepted through the same path")
        # The node is at genesis, so its threshold is zero and these valid headers are accepted.
        mined_hashes = self.mine(miner, 2 * len(ALGO_NAMES))  # two blocks per algorithm
        valid_headers = [from_hex(CBlockHeader(), miner.getblockheader(h, False)) for h in mined_hashes]
        assert_equal({hdr.getAlgo() for hdr in valid_headers}, set(ALGO_NAMES))
        peer = node.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_headers(valid_headers))
        assert peer.is_connected
        assert_equal(self.stored(node, mined_hashes), len(mined_hashes))
        node.disconnect_p2ps()

        self.log.info("Mine a tip above the 144-block buffer so the work check walks the headers")
        self.mine(node, TIP_BLOCKS)
        tip_height = node.getblockcount()
        assert tip_height > 144
        genesis = node.getblockhash(0)
        base_time = node.getblock(node.getbestblockhash())["time"] + 1000

        costly = self.build_headers(genesis, MESSAGE_HEADERS, COSTLY_NBITS, base_time)
        control = self.build_headers(genesis, MESSAGE_HEADERS, CONTROL_NBITS, base_time + 10 * MESSAGE_HEADERS)

        self.log.info("The costly message is rejected with a punishment, and the node stays up")
        peer = node.add_p2p_connection(P2PInterface())
        with node.assert_debug_log(["header with invalid proof of work"], timeout=240):
            peer.send_message(msg_headers(costly))
            peer.wait_for_disconnect(timeout=240)
        assert_equal(node.getblockcount(), tip_height)  # nothing stored, tip unchanged

        self.log.info("Measure the node busy time for the costly message and for the cheap control")
        control_s = self.median3(node, control, "control (ordinary target)")
        costly_s = self.median3(node, costly, "costly (target 1)")
        ratio = costly_s / control_s if control_s > 0 else float("inf")
        self.log.info("cost ratio costly/control = %.2f (bound %.1f)", ratio, MAX_COST_RATIO)
        # The costly message must take less than MAX_COST_RATIO times the control.
        assert ratio < MAX_COST_RATIO, \
            "node spent %.3f s on the costly message vs %.3f s on the control (ratio %.2f >= %.1f): " \
            "it added up the work of every header instead of stopping at the threshold" % (costly_s, control_s, ratio, MAX_COST_RATIO)

        self.log.info("A second connection repeats the attack and is rejected just as fast; the node is still up")
        repeat_s = self.time_one_message(node, costly)
        self.log.info("repeat: node busy = %.3f s", repeat_s)
        assert repeat_s < MAX_COST_RATIO * control_s, "a repeat of the attack took %.3f s" % repeat_s
        assert_equal(node.getblockcount(), tip_height)


if __name__ == "__main__":
    HeadersWorkCostTest().main()
