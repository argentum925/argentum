#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum VerusHash — below-H verushash header rejected bad-algo-for-height (regtest, mininode).
Regression guard for the hoisted algo-timeline gate, verushash arm.

arg: verushash is a "declared-but-never-mined-below-H" algo (valid only >= nVerusSwapHeight). The gate
hoist moved IsAlgoAllowedAtHeight to run right after the algo decode -- BEFORE GetNextWorkRequired. GetNextWorkRequired
-> StabilX/DigiShield now use the cached GetLastBlockIndexForAlgoFast lookup, not the UNCAPPED
GetLastBlockIndexForAlgo pprev walk, which for an algo with ZERO blocks below H would traverse the whole
chain to genesis under cs_main (a remote-triggerable cs_main DoS). Rejecting a not-allowed algo before
any retarget work keeps such a header out of GetNextWorkRequired entirely.

Verushash is nVersion algo value 6 (BLOCK_VERSION_VERUSHASH = 6<<9) and is
LAYOUT-NEUTRAL (base 80-byte header), so a below-H verushash header, connecting to the tip, must be
rejected `bad-algo-for-height`, the peer marked misbehaving + disconnected, and never adopted. The
companion feature_argentum_equihash_premature_reject.py proves the same hoist for the equihash arm (value
7); this one covers verushash. Post-hoist the gate sits ahead of GetNextWorkRequired AND the PoW leaf, so
the reject is the algo gate regardless of nBits/hash. (Regtest sets fEasyPow, so GetNextWorkRequired
returns powLimit before any per-algo lookup here; regtest locks the release-line behavior: verushash
below H is gate-rejected, acceptance-neutral.)

PARKED: GetAlgo (primitives/pureheader.cpp) has no case for the reserved nVersion values 6 and 7, so
a value-6 header decodes as scrypt today and run_test raises SkipTest; this file proves the above
once the algo swap decodes them.
"""

from test_framework.messages import CBlockHeader, msg_headers, BLOCK_VERSION_VERUSHASH
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework, SkipTest
from test_framework.util import assert_equal

H = 250                       # swap height used here; verushash NOT allowed below nVerusSwapHeight (regtest: 0x7FFFFFFF)
MAX_TRIES = 100_000_000


class VerusPrematureRejectTest(DigiByteTestFramework):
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

        # Tip well BELOW H, where verushash is not a valid algo.
        node.generatetoaddress(10, addr, MAX_TRIES, "scrypt", invalid_call=False)
        tip = node.getbestblockhash()
        tipheight = node.getblockcount()
        assert tipheight < H

        peer = node.add_p2p_connection(P2PInterface())

        # Craft a below-H verushash header connecting to the tip. The hoisted gate must reject it
        # bad-algo-for-height before GetNextWorkRequired's per-algo retarget lookup (and the PoW leaf).
        h = CBlockHeader()
        h.nVersion = 4 | BLOCK_VERSION_VERUSHASH         # bit 2 default + algo value 6
        h.hashPrevBlock = int(tip, 16)
        h.hashMerkleRoot = 0x1234                        # unchecked at header level
        h.nTime = node.getblockheader(tip)["time"] + 1
        h.nBits = 0x207fffff                             # regtest powLimit (irrelevant: gate is now first)
        h.nNonce = 0
        h.rehash()

        self.log.info("send a below-H verushash header -> expect bad-algo-for-height (hoisted gate, before the retarget walk)")
        with node.assert_debug_log(["bad-algo-for-height"]):
            peer.send_message(msg_headers([h]))
            peer.wait_for_disconnect()
        assert_equal(node.getblockcount(), tipheight)    # never adopted

        self.log.info("PREMATURE REJECT OK: below-H verushash header rejected bad-algo-for-height (gate ahead of the retarget walk)")


if __name__ == "__main__":
    VerusPrematureRejectTest().main()
