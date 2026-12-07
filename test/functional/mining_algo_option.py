#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The generate RPCs mine with the algorithm set by -algo unless the call names one.

The node starts with -algo=sha256d (regtest's default is scrypt). generatetoaddress and generatetodescriptor both
mine sha256d when the call names no algorithm, and when it names one this client does not know; an algorithm named in
the call is used. The help of both names sha256d as the default. The 4.14.x client's short names, lyra2 and argon,
select Lyra2RE2 and Argon2d, both as -algo and as getblocktemplate's algorithm argument. The node refuses to start
with an -algo it does not know.
"""
from test_framework.descriptors import descsum_create
from test_framework.messages import (
    BLOCK_VERSION_ALGO,
    BLOCK_VERSION_ARGON2D,
    BLOCK_VERSION_LYRA2RE2,
)
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal


class MiningAlgoOptionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [["-algo=sha256d"]]

    def algo_of(self, block_hash):
        return self.nodes[0].getblock(block_hash)["pow_algo"]

    def run_test(self):
        node = self.nodes[0]
        addr = node.get_deterministic_priv_key().address
        desc = descsum_create(f"addr({addr})")

        self.log.info("The help of both RPCs names -algo's algorithm as the default")
        for rpc in ("generatetoaddress", "generatetodescriptor"):
            assert 'optional, default="sha256d"' in node.help(rpc), rpc

        self.log.info("generatetoaddress follows -algo")
        assert_equal(self.algo_of(self.generatetoaddress(node, 1, addr)[0]), "sha256d")

        self.log.info("generatetodescriptor follows -algo")
        assert_equal(self.algo_of(self.generatetodescriptor(node, 1, desc)[0]), "sha256d")

        self.log.info("An algorithm named in the call is used")
        assert_equal(self.algo_of(self.generatetoaddress(node, 1, addr, 1000000, "scrypt")[0]), "scrypt")
        assert_equal(self.algo_of(self.generatetodescriptor(node, 1, desc, 1000000, "scrypt")[0]), "scrypt")

        self.log.info("An unknown name falls back to -algo")
        assert_equal(self.algo_of(self.generatetoaddress(node, 1, addr, 1000000, "nosuchalgo")[0]), "sha256d")
        assert_equal(self.algo_of(self.generatetodescriptor(node, 1, desc, 1000000, "nosuchalgo")[0]), "sha256d")

        self.log.info("getblocktemplate takes the 4.14.x short names lyra2 and argon")
        assert_equal(node.getmininginfo()["pow_algo"], "sha256d")  # an unknown name would give sha256d
        for name, bits in (("lyra2", BLOCK_VERSION_LYRA2RE2), ("argon", BLOCK_VERSION_ARGON2D)):
            assert_equal(node.getblocktemplate({"rules": ["segwit"]}, name)["version"] & BLOCK_VERSION_ALGO, bits)

        self.log.info("-algo takes the 4.14.x short names lyra2 and argon")
        for name, algo in (("lyra2", "lyra2re2"), ("argon", "argon2d")):
            # arg: the startup log names the algorithm the node mines, not the name as typed
            with node.assert_debug_log([f"Selected Algo: {algo}\n"]):
                self.restart_node(0, extra_args=[f"-algo={name}"])
            assert_equal(node.getmininginfo()["pow_algo"], algo)
            assert_equal(self.algo_of(self.generatetoaddress(node, 1, addr)[0]), algo)

        self.log.info("an -algo this client does not know stops the node at startup")
        self.stop_node(0)
        for name in ("scrpyt", "lyra3", ""):
            node.assert_start_raises_init_error(
                extra_args=[f"-algo={name}"],
                expected_msg=f"Error: Unknown mining algorithm in -algo: '{name}'")
        # a known name in any case still starts, and logs the official name (not scrypt, the old fallback)
        with node.assert_debug_log(["Selected Algo: sha256d\n"]):
            self.start_node(0, extra_args=["-algo=SHA256"])
        assert_equal(node.getmininginfo()["pow_algo"], "sha256d")


if __name__ == '__main__':
    MiningAlgoOptionTest().main()
