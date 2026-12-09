#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The sequential-algo rule refuses a block that makes too many blocks in a row with the same algorithm.

The other networks always enforce the rule. Regtest mines on demand, so by default it only logs a violation and
accepts the block, as v14 did. The regtest switch -enforcesequentialalgo makes it refuse the block instead.
Regtest's rule: from height 201 at most 3 blocks in a row of one algorithm, from height 251 at most 6. The run is
counted back through the blocks below the start height too.

Node 0 has the switch. Node 1 has today's default (log and accept): it is the control and the producer of the
blocks node 0 must refuse. Node 0 connects out to node 1, so the link survives its refusals. Node 2 has the switch
and syncs from nothing, late, to cover the first download.

- Up to height 200 the rule is off: 200 scrypt blocks in a row are accepted.
- Height 201: a 201st scrypt block is refused, by the miner, by submitblock and from a peer; a sha256d block is
  accepted.
- From 201 to 250: 3 scrypt blocks in a row are accepted, the 4th is refused (local miner, submitblock, live relay
  from node 1, a block and a header from a test peer). Node 1 accepts it and logs the warning. A peer that sends
  it scores 100; an inbound one is disconnected.
- From 251: 6 in a row are accepted (the 4th now too), the 7th is refused.
- A fresh node syncing from a peer whose best chain breaks the rule stops below the block that breaks it.
- The switch is refused at startup on main, test and signet.
"""

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import CBlockHeader, msg_headers
from test_framework.p2p import P2PDataStore, P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error, write_config

SWITCH = "-enforcesequentialalgo"
REASON = "algo-toomany"
WARNING = "WARNING: REGTEST/no-retarget ONLY: max sequential-algo count reached, allowed via MineBlocksOnDemand()"
RULE1_START = 200  # regtest nBlockSequentialAlgoRuleStart1: the rule applies from height 201
RULE2_START = 250  # regtest nBlockSequentialAlgoRuleStart2: the larger limit applies from height 251
MAX1 = 3
MAX2 = 6
VERSION_SCRYPT = 0x20000004  # as on real blocks: the versionbits top bits and bit 2; algo value 0 is scrypt


class SequentialAlgoTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True
        self.extra_args = [[SWITCH], [], [SWITCH]]

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(0, 1)

    def mine(self, node, algo, n=1):
        address = node.get_deterministic_priv_key().address
        return self.generatetoaddress(node, n, address, 1000000, algo, sync_fun=self.no_op)

    def craft(self, node, ntime_offset=1):
        """One coinbase-only scrypt block at the node's tip, solved."""
        tip = node.getbestblockhash()
        hdr = node.getblockheader(tip)
        block = create_block(int(tip, 16), create_coinbase(hdr["height"] + 1), hdr["mediantime"] + ntime_offset, version=VERSION_SCRYPT)
        block.solve()
        return block

    def assert_refused_locally(self, node):
        """The node's own miner and submitblock both refuse the next scrypt block."""
        tip = node.getbestblockhash()
        address = node.get_deterministic_priv_key().address
        assert_raises_rpc_error(None, REASON, node.generatetoaddress, 1, address, 1000000, "scrypt", invalid_call=False)
        block = self.craft(node)
        assert_equal(node.submitblock(block.serialize().hex()), REASON)
        assert_equal(node.getbestblockhash(), tip)

    def run_test(self):
        honest, bypass, fresh = self.nodes
        pair = [honest, bypass]

        self.log.info("Up to the start height the rule is off: 200 scrypt blocks in a row are accepted")
        self.mine(honest, "scrypt", RULE1_START)
        self.sync_blocks(pair)
        assert_equal(honest.getblockcount(), RULE1_START)

        self.log.info("Height 201: a 201st scrypt block is refused, the run counts the blocks below the start height")
        self.assert_refused_locally(honest)

        self.log.info("A different algorithm is accepted, and resets the run")
        self.mine(honest, "sha256d")
        self.sync_blocks(pair)

        self.log.info(f"{MAX1} scrypt blocks in a row are accepted")
        self.mine(honest, "scrypt", MAX1)
        self.sync_blocks(pair)
        assert_equal(honest.getblockcount(), RULE1_START + 1 + MAX1)
        tip = honest.getbestblockhash()

        self.log.info(f"The {MAX1 + 1}th is refused by the node's own miner and by submitblock")
        self.assert_refused_locally(honest)

        self.log.info("Control: the node without the switch accepts it and logs the warning; the node with it refuses it from that peer")
        with honest.assert_debug_log([REASON, "(0 -> 100) DISCOURAGE THRESHOLD EXCEEDED", "not punishing manually connected peer"], timeout=30), bypass.assert_debug_log([WARNING]):
            rogue = self.mine(bypass, "scrypt")[0]
        assert_equal(bypass.getbestblockhash(), rogue)
        assert_equal(honest.getbestblockhash(), tip)
        assert_equal(len(honest.getpeerinfo()), 1)  # an outbound manual peer is scored, not cut

        self.log.info("A test peer that sends such a block, or its header, is disconnected")
        peer = honest.add_p2p_connection(P2PDataStore())
        block = self.craft(honest, ntime_offset=2)
        peer.send_blocks_and_test([block], honest, success=False, force_send=True, reject_reason=REASON, expect_disconnect=True)
        assert_equal(honest.getbestblockhash(), tip)
        peer = honest.add_p2p_connection(P2PInterface())
        with honest.assert_debug_log([REASON]):
            peer.send_message(msg_headers([CBlockHeader(self.craft(honest, ntime_offset=3))]))
            peer.wait_for_disconnect()
        assert_equal(honest.getbestblockhash(), tip)

        self.log.info("The honest chain grows on another algorithm, and the node without the switch reorganizes onto it")
        self.mine(honest, "sha256d", 2)
        self.sync_blocks(pair)
        assert_equal(bypass.getblockheader(rogue)["confirmations"], -1)

        self.log.info("Up to height 250 no run passes 3")
        algos = ["scrypt", "sha256d"]
        while honest.getblockcount() < RULE2_START:
            self.mine(honest, algos[honest.getblockcount() % 2])
        assert_equal(honest.getblock(honest.getbestblockhash())["pow_algo"], "sha256d")
        self.sync_blocks(pair)

        self.log.info(f"From height 251, {MAX2} scrypt blocks in a row are accepted, the {MAX1 + 1}th among them")
        self.mine(honest, "scrypt", MAX2)
        self.sync_blocks(pair)
        assert_equal(honest.getblockcount(), RULE2_START + MAX2)
        tip = honest.getbestblockhash()

        self.log.info(f"The {MAX2 + 1}th is refused")
        self.assert_refused_locally(honest)

        self.log.info("A fresh node syncing from a peer whose best chain breaks the rule stops below it")
        self.disconnect_nodes(0, 1)
        with bypass.assert_debug_log([WARNING]):
            rogue = self.mine(bypass, "scrypt")[0]
        self.mine(bypass, "sha256d", 2)
        assert_equal(bypass.getblockcount(), RULE2_START + MAX2 + 3)
        with fresh.assert_debug_log([REASON], timeout=60):
            self.connect_nodes(2, 1)
            self.wait_until(lambda: fresh.getblockchaininfo()["headers"] == RULE2_START + MAX2, timeout=60)
        assert_equal(fresh.getblockchaininfo()["headers"], RULE2_START + MAX2)
        assert_equal(fresh.getblockheader(tip)["height"], RULE2_START + MAX2)
        assert_raises_rpc_error(-5, "Block not found", fresh.getblockheader, rogue)
        # An invalid header in a batch leaves it asking this peer for no blocks; it downloads them from node 0 below.

        self.log.info("The honest chain grows past it, and the others follow")
        self.connect_nodes(0, 1)
        self.connect_nodes(2, 0)
        winner = self.mine(honest, "sha256d", 4)[-1]
        self.sync_blocks(self.nodes)
        for node in self.nodes:
            assert_equal(node.getbestblockhash(), winner)

        self.log.info("The switch is refused off regtest")
        self.stop_nodes()
        conf_file = honest.datadir_path / "argentum.conf"
        for chain, chain_name in (("main", ""), ("test", "testnet3"), ("signet", "signet")):
            write_config(conf_file, n=0, chain=chain_name, extra_config="enforcesequentialalgo=1\n")
            honest.assert_start_raises_init_error(extra_args=[], expected_msg=f"Error: enforcesequentialalgo is not supported on {chain} chain.")
        write_config(conf_file, n=0, chain="regtest")


if __name__ == '__main__':
    SequentialAlgoTest().main()
