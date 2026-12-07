#!/usr/bin/env python3
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum multi-algorithm mining (regtest).

arg: Argentum mines with six interchangeable PoW algorithms. This exercises
the daemon-side multi-algo plumbing end-to-end on regtest:

  * generatetoaddress <algo> mines an accepted block for every algo, and the block
    header carries the right pow_algo / pow_algo_id and version algo bits (9-11).
  * getdifficulty / getmininginfo expose a per-algo view keyed by GetAlgoName,
    covering all six algos active on regtest, and the default mining algo is scrypt.
  * GetAlgoByName aliases (lyra2rev2/lyra, argon2, sha/sha256, and the 4.14.x client's
    lyra2/argon) resolve to the same algo as their canonical name.

Mining is daemon-side (the algo PoW is computed in C++), so the Python framework
never needs the scrypt extension. The sequential-algo limit is NOT tested here: it
is bypassed on regtest (MineBlocksOnDemand) and only active on main/testnet.
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_greater_than,
)
from test_framework.messages import (
    BLOCK_VERSION_ALGO,
    BLOCK_VERSION_SHA256D,
    BLOCK_VERSION_LYRA2RE2,
    BLOCK_VERSION_GROESTL,
    BLOCK_VERSION_ARGON2D,
    BLOCK_VERSION_YESCRYPT,
)

# arg: mining name (GetAlgoByName input) -> (algo id, RPC display name from
# GetAlgoName, version algo bits). Mirrors src/primitives/pureheader.{h,cpp}.
# scrypt has NO algo bits set (value 0).
ALGOS = {
    "sha256d":  (0, "sha256d",  BLOCK_VERSION_SHA256D),
    "scrypt":   (1, "scrypt",   0),
    "lyra2re2": (2, "lyra2re2", BLOCK_VERSION_LYRA2RE2),
    "groestl":  (3, "groestl",  BLOCK_VERSION_GROESTL),
    "argon2d":  (4, "argon2d",  BLOCK_VERSION_ARGON2D),
    "yescrypt": (5, "yescrypt", BLOCK_VERSION_YESCRYPT),
}
DISPLAY_NAMES = sorted(display for (_id, display, _bits) in ALGOS.values())

# Generous grind budget: regtest target is ~2**255 so a block is found almost
# immediately, but the budget covers the slower memory-hard algos.
MAX_TRIES = 100_000_000


class MultiAlgoMiningTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # The inherited framework imports a deterministic coinbase key into the default
        # wallet. We only need a wallet to hold a payout address, so create a fresh
        # wallet instead (it generates its own keys; getnewaddress returns a legacy
        # regtest address by default).
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def test_mine_every_algo(self, node, addr):
        self.log.info("each algo mines an accepted block carrying the right header")
        for name, (algo_id, display, vbits) in ALGOS.items():
            height_before = node.getblockcount()
            blockhash = self.generatetoaddress(node, 1, addr, MAX_TRIES, name)[0]
            assert_equal(node.getblockcount(), height_before + 1)
            assert_equal(node.getbestblockhash(), blockhash)

            blk = node.getblock(blockhash)
            assert_equal(blk["pow_algo_id"], algo_id)
            assert_equal(blk["pow_algo"], display)
            # algo bits 9-11 of nVersion must encode exactly this algo
            assert_equal(blk["version"] & BLOCK_VERSION_ALGO, vbits)

            # getblockheader agrees with getblock
            hdr = node.getblockheader(blockhash)
            assert_equal(hdr["pow_algo"], display)
            assert_equal(hdr["pow_algo_id"], algo_id)

    def test_getdifficulty(self, node):
        self.log.info("getdifficulty reports a positive difficulty for all six algos")
        diffs = node.getdifficulty()["difficulties"]
        assert_equal(sorted(diffs.keys()), DISPLAY_NAMES)
        for display, d in diffs.items():
            assert_greater_than(d, 0)

    def test_getmininginfo(self, node):
        self.log.info("getmininginfo: per-algo maps + scrypt default")
        info = node.getmininginfo()
        for field in ("blocks", "pow_algo", "pow_algo_id", "difficulty",
                      "difficulties", "networkhashesps"):
            assert field in info, f"getmininginfo missing '{field}'"
        # default mining algo on Argentum is scrypt (id 1)
        assert_equal(info["pow_algo"], "scrypt")
        assert_equal(info["pow_algo_id"], 1)
        # the scalar difficulty is the default algo's entry (DGB issue #346 shape)
        assert_equal(info["difficulty"], info["difficulties"][info["pow_algo"]])
        # both per-algo maps cover the same six algos
        assert_equal(sorted(info["difficulties"].keys()), DISPLAY_NAMES)
        assert_equal(sorted(info["networkhashesps"].keys()), DISPLAY_NAMES)

    def test_algo_name_aliases(self, node, addr):
        self.log.info("GetAlgoByName aliases resolve to their canonical algo")
        for alias, expect_id in (("lyra2rev2", 2), ("lyra", 2), ("lyra2", 2),
                                 ("argon2", 4), ("argon", 4), ("sha256", 0)):
            h = self.generatetoaddress(node, 1, addr, MAX_TRIES, alias)[0]
            assert_equal(node.getblock(h)["pow_algo_id"], expect_id)

    def run_test(self):
        node = self.nodes[0]
        addr = node.getnewaddress()

        self.test_mine_every_algo(node, addr)
        self.test_getdifficulty(node)
        self.test_getmininginfo(node)
        self.test_algo_name_aliases(node, addr)
        self.log.info("All Argentum multi-algo mining checks passed")


if __name__ == "__main__":
    MultiAlgoMiningTest().main()
