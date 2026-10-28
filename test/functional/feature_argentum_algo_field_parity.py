#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The algo field is bits 9-11: every pattern outside it is inert (regtest).

`BLOCK_VERSION_ALGO` is `7<<9`, so only bits 9-11 select the algorithm, and only values 0-5 have a
case in `GetAlgo`. Bits 12-15 sit outside the field and values 6-7 are unassigned, so no such
pattern can change the algo a block is validated under. Bit 13 in particular falls inside the
BIP320 rolling mask (`0x1fffe000` = bits 13-28), so ordinary version-rolling sets it with no
intent -- this is live behaviour, not a future concern.

This proves it end-to-end on the wire rather than at the unit level: such a block is not merely
*decoded* as scrypt, it is ACCEPTED, extends the chain, and the RPC reports it as scrypt. Regtest parks
nStrictAlgoFieldHeight; feature_argentum_algo_field_strict.py covers the rule at and above it.

Each block is crafted deterministically (submitblock, coinbase-only, solved as scrypt through the
framework's digibyte_scrypt PoW binding) so the nVersion under test is exact.

Non-vacuity: a negative control first submits a block that is definitely invalid and asserts the
node REJECTS it. Without that, "accepted" below could mean the node waves everything through.

The control does NOT declare a mismatched algo, which is the obvious thing to reach for and does
not work here. Regtest powLimit is 0x7fff..ff, so a hash clears the target roughly half the time
and any rejection based on the PoW comparison is a coin flip -- an earlier version of this control
declared lyra2re2 on a block not solved for it and passed or failed at random. Nor is there an
algo gate to lean on: regtest sets nMultiAlgoFork and nBIP146Height to 0, which makes the
restricted window empty, so all six algos are legal at every regtest height. The control therefore
corrupts the merkle root, which no target makes acceptable.
"""

from test_framework.blocktools import create_block, create_coinbase
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

VB_TOP_BITS = 0x20000000
ALGO_SCRYPT_FIELD = 0          # scrypt = value 0, no algo bits set
LEGBIT = 0x4                   # bit 2, set on real argentum blocks
VERSION_SCRYPT = VB_TOP_BITS | ALGO_SCRYPT_FIELD | LEGBIT   # 0x20000004

BIT12 = 1 << 12
BIT13 = 1 << 13
BIT14 = 1 << 14
BIT15 = 1 << 15
VALUE6 = 6 << 9                # unassigned algo field values
VALUE7 = 7 << 9


class AlgoFieldParityTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def _craft(self, node, version):
        """One coinbase-only block at the current tip with an exact nVersion, solved as scrypt."""
        tip = node.getbestblockhash()
        hdr = node.getblockheader(tip)
        block = create_block(int(tip, 16), create_coinbase(hdr["height"] + 1),
                             hdr["mediantime"] + 1, version=version)
        block.solve()
        return block

    def run_test(self):
        node = self.nodes[0]
        self.generate(node, 20)

        self.log.info("negative control: an invalid block must be REJECTED")
        before = node.getblockcount()
        bad = self._craft(node, VERSION_SCRYPT)
        bad.hashMerkleRoot ^= 1     # no longer commits to the coinbase it carries
        res = node.submitblock(bad.serialize().hex())
        assert res is not None, "an invalid block was accepted -- every assertion below is vacuous"
        assert_equal(node.getblockcount(), before)
        self.log.info(f"  rejected with: {res}")

        self.log.info("bits outside the algo field: decode AND accept as scrypt")
        cases = [
            ("bit 12", BIT12),
            ("bit 13", BIT13),
            ("bits 12+13", BIT12 | BIT13),
            ("bits 14+15", BIT14 | BIT15),
            ("bits 12-15", BIT12 | BIT13 | BIT14 | BIT15),
        ]
        for label, stray in cases:
            height_before = node.getblockcount()
            block = self._craft(node, VERSION_SCRYPT | stray)
            assert_equal(node.submitblock(block.serialize().hex()), None)
            assert_equal(node.getblockcount(), height_before + 1)
            assert_equal(node.getbestblockhash(), block.hash)
            info = node.getblock(block.hash)
            assert_equal(info["pow_algo"], "scrypt")
            # the stray bits survive verbatim in the stored header -- the node masks them for the
            # algo decision, it does not rewrite or reject them.
            assert_equal(info["version"] & stray, stray)
            self.log.info(f"  {label:12} nVersion=0x{block.nVersion:08x} -> accepted, pow_algo=scrypt")

        self.log.info("unassigned algo field values: decode AND accept as scrypt")
        for label, value in [("value 6", VALUE6), ("value 7", VALUE7)]:
            height_before = node.getblockcount()
            block = self._craft(node, VB_TOP_BITS | LEGBIT | value)
            assert_equal(node.submitblock(block.serialize().hex()), None)
            assert_equal(node.getblockcount(), height_before + 1)
            info = node.getblock(block.hash)
            assert_equal(info["pow_algo"], "scrypt")
            assert_equal(info["version"] & (7 << 9), value)
            self.log.info(f"  {label:12} nVersion=0x{block.nVersion:08x} -> accepted, pow_algo=scrypt")

        self.log.info("PASS: only bits 9-11 select the algo; outside bits and unassigned values "
                      "decode and are accepted as scrypt")


if __name__ == "__main__":
    AlgoFieldParityTest().main()
