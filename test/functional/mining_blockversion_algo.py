#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""-blockversion=N on regtest changes the block's base version but never its algorithm.

The algorithm sits in bits 9-11 of the version, inside the base that -blockversion replaces. The node puts the
requested algorithm back after the override, so a stamp whose own algo bits name another algorithm cannot change
which algorithm a block is mined with. N = 1337 carries algo value 2 (lyra2re2).

Checked for every algorithm active on regtest, through each way the node makes a block:

- getblocktemplate (the template's version),
- generatetoaddress (the mined block's version),

and for SHA256D also through generatetodescriptor, generateblock and createauxblock + submitauxblock (merge mining).
"""
from test_framework.authproxy import JSONRPCException
from test_framework.descriptors import descsum_create
from test_framework.messages import (
    BLOCK_VERSION_ALGO,
    BLOCK_VERSION_ARGON2D,
    BLOCK_VERSION_GROESTL,
    BLOCK_VERSION_LYRA2RE2,
    BLOCK_VERSION_SCRYPT,
    BLOCK_VERSION_SHA256D,
    BLOCK_VERSION_YESCRYPT,
)
from test_framework.blocktools import NORMAL_GBT_REQUEST_PARAMS
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow

STAMP = 1337
REGTEST_AUXPOW_CHAINID = 0x5A
VERSION_AUXPOW_FLAG = 1 << 8
STAMPED_BASE = STAMP & ~VERSION_AUXPOW_FLAG & ~BLOCK_VERSION_ALGO  # 0x39
ALGOS = {
    "sha256d": BLOCK_VERSION_SHA256D,
    "scrypt": BLOCK_VERSION_SCRYPT,
    "lyra2re2": BLOCK_VERSION_LYRA2RE2,
    "groestl": BLOCK_VERSION_GROESTL,
    "argon2d": BLOCK_VERSION_ARGON2D,
    "yescrypt": BLOCK_VERSION_YESCRYPT,
}


class MiningBlockVersionAlgoTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [[f"-blockversion={STAMP}"]]

    def assert_stamped(self, version, algo_bits, *, auxpow=False, where=""):
        version &= 0xffffffff
        assert_equal((version & BLOCK_VERSION_ALGO, where), (algo_bits, where))
        assert_equal((version & 0xffff & ~BLOCK_VERSION_ALGO & ~VERSION_AUXPOW_FLAG, where), (STAMPED_BASE, where))
        assert_equal(((version >> 16) & 0xff, where), (REGTEST_AUXPOW_CHAINID, where))
        assert_equal((bool(version & VERSION_AUXPOW_FLAG), where), (auxpow, where))

    def run_test(self):
        node = self.nodes[0]
        addr = node.get_deterministic_priv_key().address
        assert_equal((STAMP & BLOCK_VERSION_ALGO) >> 9, 2)  # the stamp names lyra2re2 itself

        self.log.info("Every active algorithm keeps its algo field in the template and in the mined block")
        active = []
        for name, bits in ALGOS.items():
            try:
                tmpl = node.getblocktemplate(NORMAL_GBT_REQUEST_PARAMS, name)
            except JSONRPCException as e:
                assert "not currently active" in e.error["message"], e.error
                continue
            active.append(name)
            self.assert_stamped(tmpl["version"], bits, where=f"getblocktemplate {name}")
            block_hash = self.generatetoaddress(node, 1, addr, 1000000, name)[0]
            self.assert_stamped(node.getblock(block_hash)["version"], bits, where=f"generatetoaddress {name}")
        self.log.info(f"active on regtest here: {active}")
        assert "sha256d" in active and "scrypt" in active and "groestl" in active, active

        self.log.info("generatetodescriptor and generateblock keep the requested algorithm")
        block_hash = self.generatetodescriptor(node, 1, descsum_create(f"addr({addr})"), 1000000, "sha256d")[0]
        self.assert_stamped(node.getblock(block_hash)["version"], BLOCK_VERSION_SHA256D, where="generatetodescriptor")
        block_hash = self.generateblock(node, addr, [], True, "sha256d")["hash"]
        self.assert_stamped(node.getblock(block_hash)["version"], BLOCK_VERSION_SHA256D, where="generateblock")

        self.log.info("A merge-mined block keeps the requested algorithm")
        aux = node.createauxblock(addr, "sha256d")
        assert_equal(node.submitauxblock(aux["hash"], build_auxpow(aux["hash"], aux["target"])), True)
        assert_equal(node.getbestblockhash(), aux["hash"])
        self.assert_stamped(node.getblock(aux["hash"])["version"], BLOCK_VERSION_SHA256D, auxpow=True,
                            where="createauxblock")


if __name__ == '__main__':
    MiningBlockVersionAlgoTest().main()
