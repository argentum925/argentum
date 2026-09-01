#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum Equihash-BTG — below-H equihash header rejected bad-algo-for-height (regtest, mininode).
Regression guard for the hoisted algo-timeline gate.

arg: after hoisting IsAlgoAllowedAtHeight above GetNextWorkRequired, a header for a never-mined-below-H algo
(equihash below nVerusSwapHeight) is rejected with `bad-algo-for-height` -- proving the algo gate now fires
BEFORE the equihash field/solution checks AND before GetNextWorkRequired's per-algo retarget lookup.
A GARBAGE 100-byte solution suffices: the gate rejects before the solution, nBits,
timestamp or PoW are ever examined. Pre-hoist this same header would have been rejected `bad-equihash-solution`
(only reached AFTER GetNextWorkRequired); the reject-reason flip to `bad-algo-for-height` is exactly
the evidence the gate moved ahead of GetNextWorkRequired.

PARKED: GetAlgo (primitives/pureheader.cpp) has no case for the reserved nVersion values 6 and 7, so
a value-7 header decodes as scrypt today and run_test raises SkipTest; this file proves the above
once the algo swap decodes them.
"""

from test_framework.messages import CBlockHeader, msg_headers, BLOCK_VERSION_EQUIHASH
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal

H = 250                       # swap height used here; equihash NOT allowed below nVerusSwapHeight (regtest: 0x7FFFFFFF)
MAX_TRIES = 100_000_000


class EquihashPrematureRejectTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        self.nodes[0].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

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

        # Tip well BELOW H, where equihash is not a valid algo.
        node.generatetoaddress(10, addr, MAX_TRIES, "scrypt", invalid_call=False)
        tip = node.getbestblockhash()
        tipheight = node.getblockcount()
        assert tipheight < H

        peer = node.add_p2p_connection(P2PInterface())

        # Craft a below-H equihash header (garbage solution) connecting to the tip. The hoisted gate must
        # reject it before any of these fields matter.
        h = CBlockHeader()
        h.nVersion = 4 | BLOCK_VERSION_EQUIHASH          # bit 2 default + algo value 7
        h.hashPrevBlock = int(tip, 16)
        h.hashMerkleRoot = 0x1234                        # unchecked at header level
        h.nHeight = tipheight + 1                        # below H
        h.nReserved = [0] * 7
        h.nTime = node.getblockheader(tip)["time"] + 1
        h.nBits = 0x207fffff                             # regtest powLimit (irrelevant: gate is now first)
        h.nNonce256 = 0
        h.nSolution = bytes(100)                         # garbage, correct 100-byte width
        h.rehash()

        self.log.info("send a below-H equihash header -> expect bad-algo-for-height (hoisted gate, before checks+walk)")
        with node.assert_debug_log(["bad-algo-for-height"]):
            peer.send_message(msg_headers([h]))
            peer.wait_for_disconnect()
        assert_equal(node.getblockcount(), tipheight)    # never adopted

        self.log.info("PREMATURE REJECT OK: below-H equihash header rejected bad-algo-for-height (gate ahead of the retarget walk)")


if __name__ == "__main__":
    EquihashPrematureRejectTest().main()
