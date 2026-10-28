#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""From nStrictAlgoFieldHeight a block's algo field must hold an assigned value.

Bits 9-11 of nVersion select the algorithm, and GetAlgo reads a value with no case as scrypt. Below the
height that stays, as on the v14 reference tree. At and above it such a block is refused.

Node 0 has the rule parked. Node 1 has it at STRICT_HEIGHT and connects out to node 0, so the link survives
its refusals. Node 2 has the rule too and syncs from nothing, late, to cover the first download.

- Below the height, values 6 and 7 are accepted, on the wire and by submitblock, and read as scrypt.
- At the height they are refused, and the block one below it is not: the edge is exact.
- At and above it, all six assigned values are accepted and relayed both ways, as are bits outside the field.
- A refused block does not stop the node: its own longer chain wins, and node 0 reorganizes onto it.
- A fresh node syncing from a peer whose best chain holds such a block stops below it, then follows on.
- A peer that sends one is disconnected.
- -reindex keeps the chain, including the values below the height, and drops a refused block from the files.
"""

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import CBlockHeader, msg_headers
from test_framework.p2p import P2PDataStore, P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

STRICT_HEIGHT = 40
REASON = "bad-algo-value"
VERSION_SCRYPT = 0x20000004  # as on real blocks: the versionbits top bits and bit 2; value 0 is scrypt
VALUE6 = 6 << 9
VALUE7 = 7 << 9
BITS_OUTSIDE_FIELD = [1 << 12, 1 << 13, (1 << 14) | (1 << 15)]
ASSIGNED = ["scrypt", "sha256d", "lyra2re2", "groestl", "argon2d", "yescrypt"]


class AlgoFieldStrictTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True
        strict = [f"-strictalgofieldheight={STRICT_HEIGHT}"]
        self.extra_args = [[], strict, strict]

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(1, 0)

    def craft(self, node, bits):
        """One coinbase-only block at the node's tip with these extra nVersion bits, solved as scrypt."""
        tip = node.getbestblockhash()
        hdr = node.getblockheader(tip)
        block = create_block(int(tip, 16), create_coinbase(hdr["height"] + 1), hdr["mediantime"] + 1, version=VERSION_SCRYPT | bits)
        block.solve()
        return block

    def run_test(self):
        permissive, strict, fresh = self.nodes
        pair = [permissive, strict]
        self.generate(permissive, STRICT_HEIGHT - 3, sync_fun=lambda: self.sync_blocks(pair))
        assert_equal(strict.getblockcount(), STRICT_HEIGHT - 3)

        self.log.info("Below the height: accepted and read as scrypt, on the wire and by submitblock")
        below = []
        block = self.craft(permissive, VALUE6)
        assert_equal(permissive.submitblock(block.serialize().hex()), None)
        self.sync_blocks(pair)
        below.append((block.hash, VALUE6))
        block = self.craft(strict, VALUE7)
        assert_equal(block.nVersion & (7 << 9), VALUE7)
        assert_equal(strict.submitblock(block.serialize().hex()), None)  # the last height before the rule
        self.sync_blocks(pair)
        below.append((block.hash, VALUE7))
        assert_equal(strict.getblockcount(), STRICT_HEIGHT - 1)
        for block_hash, value in below:
            info = strict.getblock(block_hash)
            assert_equal(info["pow_algo"], "scrypt")
            assert_equal(info["version"] & (7 << 9), value)

        self.log.info("At the height: refused by submitblock, on the rule's first height")
        tip = strict.getbestblockhash()
        for bits in [VALUE6, VALUE7]:
            block = self.craft(strict, bits)
            assert_equal(strict.submitblock(block.serialize().hex()), REASON)
            assert_equal(strict.getbestblockhash(), tip)

        self.log.info("At and above the height: every assigned value is accepted and relayed, from both sides")
        address = strict.get_deterministic_priv_key().address
        for miner in pair:
            for algo in ASSIGNED:
                block_hash = miner.generatetoaddress(1, address, 1000000, algo, invalid_call=False)[0]
                self.sync_blocks(pair)
                assert_equal(strict.getbestblockhash(), block_hash)
                assert_equal(strict.getblock(block_hash)["pow_algo"], algo)
        assert_equal(strict.getblock(strict.getblockhash(STRICT_HEIGHT))["pow_algo"], "scrypt")

        self.log.info("Bits outside the field are no part of the rule")
        for bits in BITS_OUTSIDE_FIELD:
            block = self.craft(strict, bits)
            assert_equal(strict.submitblock(block.serialize().hex()), None)
            self.sync_blocks(pair)
            assert_equal(strict.getblock(block.hash)["version"] & bits, bits)
            assert_equal(strict.getblock(block.hash)["pow_algo"], "scrypt")

        for value, name in [(VALUE6, "6"), (VALUE7, "7")]:
            self.log.info(f"Value {name} above the height, from a peer: refused, and the node's own longer chain wins")
            tip = strict.getbestblockhash()
            height = strict.getblockcount()
            refused = self.craft(permissive, value)
            with strict.assert_debug_log([REASON], timeout=30):
                assert_equal(permissive.submitblock(refused.serialize().hex()), None)
            assert_equal(permissive.getbestblockhash(), refused.hash)
            assert_equal(strict.getbestblockhash(), tip)
            assert_equal(len(strict.getpeerinfo()), 1)

            if value == VALUE6:
                self.log.info("A fresh node syncing from the peer holding it stops below it")
                with fresh.assert_debug_log([REASON], timeout=60):
                    self.connect_nodes(2, 0)
                    self.wait_until(lambda: fresh.getblockchaininfo()["headers"] == height, timeout=60)
                assert_equal(fresh.getblockchaininfo()["headers"], height)  # it stops at the header below; any invalid header leaves it asking this peer for no blocks

            winner = self.generate(strict, 2, sync_fun=self.no_op)[-1]
            self.sync_blocks(pair)
            assert_equal(permissive.getbestblockhash(), winner)
            assert_equal(permissive.getblockheader(refused.hash)["confirmations"], -1)
            self.sync_blocks([permissive, fresh])
            assert_equal(fresh.getbestblockhash(), winner)

        self.log.info("A peer that sends such a block is disconnected")
        tip = strict.getbestblockhash()
        peer = strict.add_p2p_connection(P2PDataStore())
        block = self.craft(strict, VALUE6)
        peer.send_blocks_and_test([block], strict, success=False, force_send=True, reject_reason=REASON, expect_disconnect=True)
        assert_equal(strict.getbestblockhash(), tip)
        peer = strict.add_p2p_connection(P2PInterface())
        with strict.assert_debug_log([REASON]):
            peer.send_message(msg_headers([CBlockHeader(self.craft(strict, VALUE7))]))
            peer.wait_for_disconnect()
        assert_equal(strict.getbestblockhash(), tip)

        self.log.info("-reindex keeps the chain and the values below the height")
        self.restart_node(1, extra_args=[f"-strictalgofieldheight={STRICT_HEIGHT}", "-reindex"])
        self.wait_until(lambda: strict.getbestblockhash() == tip, timeout=60)
        for block_hash, value in below:
            assert_equal(strict.getblock(block_hash)["pow_algo"], "scrypt")

        self.log.info("-reindex with the rule on drops a refused block held in the files")
        self.restart_node(0, extra_args=[f"-strictalgofieldheight={STRICT_HEIGHT}", "-reindex"])
        self.wait_until(lambda: permissive.getbestblockhash() == tip, timeout=60)
        assert_equal(permissive.getblockcount(), strict.getblockcount())
        assert_raises_rpc_error(-5, "Block not found", permissive.getblockheader, refused.hash)


if __name__ == '__main__':
    AlgoFieldStrictTest().main()
