#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The regtest height switches refuse a value that is not a height, at startup.

Each switch takes a whole number from 0 up to, not including, 2147483647, as -testactivationheight does. Text, a
negative number, an empty value, a number too large for a height and the -no form stop the node with an error. A
valid height starts the node and reaches the consensus parameters (checked on -startauxpowheight through the reward:
from height 2 up to the merge-mining start height a block pays 0, after the premine at height 1; the same node
without the switch pays 3 from height 2 on).
"""
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

SWITCHES = [
    "-verusswapheight",
    "-digitalsilverheight",
    "-strictalgofieldheight",
    "-strictchainidheight",
    "-startauxpowheight",
    "-consensuscleanupheight",
    "-bip146height",
    "-powwindowstart",
    "-powwindowend",
]
BAD = ["abc", "12abc", "", "-1", "2147483647"]


class HeightSwitchesTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def run_test(self):
        node = self.nodes[0]
        self.stop_node(0)
        for name in SWITCHES:
            for value in BAD:
                given = f"{name}={value}"
                self.log.info(f"Refused at startup: {given}")
                node.assert_start_raises_init_error(
                    extra_args=[given],
                    expected_msg=f"Error: Invalid height value ({value}) for {name}=height.",
                )
            negated = f"-no{name[1:]}"
            self.log.info(f"Refused at startup: {negated}")
            node.assert_start_raises_init_error(
                extra_args=[negated],
                expected_msg=f"Error: Invalid height value ({negated}) for {name}=height.",
            )

        self.log.info("A valid height starts the node and reaches the consensus parameters")
        self.start_node(0, extra_args=["-startauxpowheight=30"])
        assert_equal(self.mine_one_reward(node), 200000)  # height 1, the premine
        assert_equal(self.mine_one_reward(node), 0)       # height 2, below the start height
        self.log.info("Control: the same node without the switch pays a reward")
        self.restart_node(0, extra_args=[])
        assert_equal(self.mine_one_reward(node), 3)       # height 3, above the default start height 1

    def mine_one_reward(self, node):
        block_hash = self.generatetoaddress(node, 1, node.get_deterministic_priv_key().address)[0]
        return sum(out["value"] for out in node.getblock(block_hash, 2)["tx"][0]["vout"])


if __name__ == '__main__':
    HeightSwitchesTest().main()
