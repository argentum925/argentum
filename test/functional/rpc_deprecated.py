#!/usr/bin/env python3
# Copyright (c) 2017-2021 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test deprecation of RPC calls.

argentum has exactly two live -deprecatedrpc gates. Both are exercised here in
both directions -- blocked without the flag, allowed with it:

  * create_bdb   -- createwallet(descriptors=false); the only caller of
                    Chain::rpcEnableDeprecated(), see src/wallet/rpc/wallet.cpp.
  * serialversion -- -rpcserialversion=0; refused at init unless the
                    deprecation is enabled, see src/init.cpp.

Note that test_framework/util.py writes "deprecatedrpc=create_bdb" into every
node's config file, so the *negative* direction has to negate the whole setting
on the command line with -nodeprecatedrpc.
"""
from test_framework.test_framework import DigiByteTestFramework
from test_framework.test_node import ErrorMatch
from test_framework.util import assert_equal, assert_raises_rpc_error

# src/wallet/rpc/wallet.cpp, createwallet(); RPC_WALLET_ERROR == -4.
CREATE_BDB_BLOCKED = (
    "BDB wallet creation is deprecated and will be removed in a future release."
    " In this release it can be re-enabled temporarily with the -deprecatedrpc=create_bdb setting."
)
# src/init.cpp, AppInitParameterInteraction().
SERIALVERSION_BLOCKED = (
    "-rpcserialversion=0 is deprecated and will be removed in the future."
    " Specify -deprecatedrpc=serialversion to allow anyway."
)


class DeprecatedRpcTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [[], []]

    def test_create_bdb(self):
        self.log.info("Test the create_bdb deprecation gate")

        # Enabled (the framework's config file sets deprecatedrpc=create_bdb):
        # a legacy BDB wallet can still be created.
        self.nodes[1].createwallet(wallet_name="legacy_allowed", descriptors=False)
        info = self.nodes[1].get_wallet_rpc("legacy_allowed").getwalletinfo()
        assert_equal(info["format"], "bdb")
        assert_equal(info["descriptors"], False)

        # Disabled: negate every -deprecatedrpc setting on node 0's command
        # line, which also kills the config-file value.
        self.restart_node(0, extra_args=["-nodeprecatedrpc"])
        assert_raises_rpc_error(-4, CREATE_BDB_BLOCKED,
                                self.nodes[0].createwallet, wallet_name="legacy_blocked", descriptors=False)
        assert "legacy_blocked" not in self.nodes[0].listwallets()

        # The gate is specific to the deprecated form: the non-deprecated
        # descriptor wallet is still created on the very same node.
        self.nodes[0].createwallet(wallet_name="descriptor_allowed", descriptors=True)
        info = self.nodes[0].get_wallet_rpc("descriptor_allowed").getwalletinfo()
        assert_equal(info["format"], "sqlite")
        assert_equal(info["descriptors"], True)

    def test_serialversion(self):
        self.log.info("Test the serialversion deprecation gate")

        # Node 1 has deprecatedrpc=create_bdb from the config file, which must
        # NOT also unlock serialversion: the gate is per method.
        self.stop_node(1)
        self.nodes[1].assert_start_raises_init_error(
            extra_args=["-rpcserialversion=0"],
            expected_msg=SERIALVERSION_BLOCKED,
            match=ErrorMatch.PARTIAL_REGEX)

        # With the deprecation enabled the same node starts and serves RPC.
        self.start_node(1, extra_args=["-rpcserialversion=0", "-deprecatedrpc=serialversion"])
        assert_equal(self.nodes[1].getblockcount(), 0)

    def run_test(self):
        # arg: only create_bdb needs a wallet with both backends; serialversion runs in every build
        if self.is_wallet_compiled() and self.is_bdb_compiled() and self.is_sqlite_compiled():
            self.test_create_bdb()
        self.test_serialversion()


if __name__ == '__main__':
    DeprecatedRpcTest().main()
