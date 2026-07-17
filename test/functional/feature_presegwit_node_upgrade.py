#!/usr/bin/env python3
# Copyright (c) 2017-2021 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test a pre-segwit node upgrading to segwit consensus"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    softfork_active,
)
import os


class SegwitUpgradeTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 1
        # arg: SegWit is a BIP9 deployment; defer its signalling start to 2100
        # (state DEFINED = inactive, but still listed by getdeploymentinfo --
        # NEVER_ACTIVE would drop it from the RPC and break softfork_active) to
        # model a node that mined without witness validation, then restart under
        # the regtest default (always active) to model the upgrade.
        self.extra_args = [["-vbparams=segwit:4102444800:9223372036854775807"]]

    def run_test(self):
        """A pre-segwit node with insufficiently validated blocks needs to redownload blocks"""

        self.log.info("Testing upgrade behaviour for pre-segwit node to segwit rules")
        node = self.nodes[0]

        # Node hasn't been used or connected yet
        assert_equal(node.getblockcount(), 0)

        assert not softfork_active(node, "segwit")

        # Generate 8 blocks without witness data
        self.generate(node, 8)
        assert_equal(node.getblockcount(), 8)

        self.stop_node(0)
        # Restarting the node under the regtest default (SegWit always active)
        # should result in a shutdown because the blockchain consists of 8
        # insufficiently validated blocks per segwit consensus rules.
        node.assert_start_raises_init_error(
            extra_args=[],
            expected_msg=": Witness data for blocks after SegWit activation "
            f"requires validation. Please restart with -reindex..{os.linesep}"
            "Please restart with -reindex or -reindex-chainstate to recover.",
        )

        # As directed, the user restarts the node with -reindex
        self.start_node(0, extra_args=["-reindex"])

        # arg: the miner emits the witness commitment unconditionally, but
        # blocks stored pre-activation lack the coinbase witness (the nonce),
        # so under always-active rules every one of the 8 blocks now fails
        # re-validation (bad-witness-nonce-size) -- only genesis survives.
        assert_equal(node.getblockcount(), 0)

        # The upgraded node should now have segwit activated
        assert softfork_active(node, "segwit")


if __name__ == '__main__':
    SegwitUpgradeTest().main()
