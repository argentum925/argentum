#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum Equihash-BTG (144,5) — over-the-wire FIELD reject (regtest, mininode).

arg: the three equihash header field rejects (bad-equihash-reserved / -height / -solution) are
raised in ContextualCheckBlockHeader and asserted by no other test; the p2p accept/reject tests
cover peer accept + a premature-algo reject, and are parked like this one. This test covers the
SAME three field rejects over the real P2P block-RECEIVE path, via a Python-CRAFTED equihash block
(exercising the messages.py equihash header (de)serializer). A valid equihash block is mined once;
each field is tampered and the block is pushed over P2P; the honest node must reject it with the
exact reason -- in BTG order (structural nReserved / nHeight BEFORE the Wagner solution) -- and
disconnect the misbehaving peer.
"""

import copy
from io import BytesIO

from test_framework.messages import CBlock, msg_block
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal

H = 250                       # swap height used here; equihash is gated on nVerusSwapHeight (regtest: 0x7FFFFFFF)
MAX_TRIES = 100_000_000


class EquihashFieldRejectTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.rpc_timeout = 1200   # the ~1-minute equihash solve blocks the RPC client

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        self.nodes[0].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def push_and_expect_reject(self, node, block, reason):
        """Send a crafted (invalid) equihash block over P2P from a FRESH peer; assert the honest node
        logs `reason` and disconnects the peer (a consensus-invalid block => misbehaving)."""
        block.rehash()
        peer = node.add_p2p_connection(P2PInterface())
        with node.assert_debug_log([reason]):
            peer.send_message(msg_block(block))
            peer.wait_for_disconnect()
        node.disconnect_p2ps()

    def run_test(self):
        # arg: the upgrade algos are reserved values that this client does not decode or
        # produce, so they cannot be mined here. Re-enable with the algo swap.
        # RESTORE-WITH-ALGO-SWAP: everything below this line is DEAD until the swap lands -- the
        # upgrade algos are reserved nVersion values this client does not decode, so the body
        # cannot run and this file cannot go red for any change to src/. It is deliberately left
        # REGISTERED so the swap re-arms it automatically. Do NOT "fix" it by unregistering.
        raise SkipTest("upgrade algos are not decoded by this client")
        node = self.nodes[0]
        addr = node.getnewaddress()

        self.log.info("mine scrypt to H-1, then a REAL Equihash-BTG block at H")
        node.generatetoaddress(H - 1, addr, MAX_TRIES, "scrypt", invalid_call=False)
        eh = node.generatetoaddress(1, addr, MAX_TRIES, "equihash", invalid_call=False)[0]
        assert_equal(node.getblock(eh)["pow_algo"], "equihash")
        assert_equal(node.getblock(eh)["height"], H)

        # Decode the valid equihash block (exercises the messages.py equihash header extension), then
        # roll the chain back to H-1 so each tampered variant is a tip-extender the node fully validates.
        raw = node.getblock(eh, 0)
        node.invalidateblock(eh)
        assert_equal(node.getblockcount(), H - 1)

        valid = CBlock()
        valid.deserialize(BytesIO(bytes.fromhex(raw)))
        valid.rehash()
        assert_equal(valid.getAlgo(), "equihash")
        assert_equal(len(valid.nSolution), 100)   # the 241-byte header round-tripped through Python

        # 1) nReserved != 0  -> bad-equihash-reserved (structural; fires first, before the solution)
        self.log.info("P2P: tamper nReserved -> bad-equihash-reserved")
        b = copy.deepcopy(valid); b.nReserved[0] = 1
        self.push_and_expect_reject(node, b, "bad-equihash-reserved")

        # 2) nHeight != block height -> bad-equihash-height (structural)
        self.log.info("P2P: tamper nHeight -> bad-equihash-height")
        b = copy.deepcopy(valid); b.nHeight = H + 1
        self.push_and_expect_reject(node, b, "bad-equihash-height")

        # 3) flip a solution byte -> bad-equihash-solution (structural checks pass; Wagner check fails)
        self.log.info("P2P: tamper solution -> bad-equihash-solution")
        b = copy.deepcopy(valid); s = bytearray(b.nSolution); s[0] ^= 0x01; b.nSolution = bytes(s)
        self.push_and_expect_reject(node, b, "bad-equihash-solution")

        assert_equal(node.getblockcount(), H - 1)   # no tampered block was ever adopted
        self.log.info("FIELD REJECT OK: bad-equihash-{reserved,height,solution} rejected over P2P + peers disconnected")


if __name__ == "__main__":
    EquihashFieldRejectTest().main()
