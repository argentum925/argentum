#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The three rules that start together at mainnet block 7,650,000, checked together at one regtest height.

arg: on mainnet three rules start at the same block: the first step down of the block reward (from 3 to 2 ARG, the
end of the DigitalSilver bootstrap), the algo field rule (an unassigned value is refused: bad-algo-value) and the
strict chain ID rule (a block must carry our chain ID, regtest 0x205A: bad-chain-id; a merge-mining proof header may
not: bad-parent-chain-id). Each has its own test; this one puts all three at one height H and checks that each still
holds when the others start with it. On regtest the bootstrap lasts nDsBootstrapBlocks = 4 blocks, so
-digitalsilverheight=H-4 puts the first step down at H.

Node 0 has the three rules at H. Node 1 has none of them: it mines the legacy reward of 3 ARG, as a node that missed
the upgrade would, and connects in to node 0. Node 2 has the rules and syncs from node 0 at the end, headers first.

- One below the height, from a Python peer: one block that has all three marks (chain ID 0x23DF, algo value 6, and a
  3 ARG reward, still right at H-1) is taken.
- At the height, from a Python peer, four blocks that each break one rule and keep the other two: each is refused
  with its own reason, and the peer is punished and cut off.
- At the height, node 1 mines its next block with 3 ARG and relays it: node 0 refuses it (bad-cb-amount).
- At the height, a block that keeps all three (chain ID ours, an assigned algo value, 2 ARG) is taken, and node 0's
  own next block pays 2 ARG. Node 2 syncs to the same tip.
"""
from decimal import Decimal
from io import BytesIO

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import CAuxPow, msg_block, uint256_from_compact
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AUXPOW_BLOCK_VERSION

H = 30
BOOTSTRAP = 4      # regtest nDsBootstrapBlocks (kernel/chainparams.cpp)
OURS = 0x205A      # regtest nAuxpowChainId 0x005A with the versionbits top bits folded in
OTHER = 0x23DF     # the value a mining stack stamps on part of mainnet
SHA256D = 0x0204   # the low bits of a native sha256d block: algo field 1, bit 2
VALUE6 = 0x0C04    # algo field 6, which has no algorithm, and bit 2; read as scrypt below the height
VALUE7 = 0x0E04    # algo field 7, the same
BAD_PARENT = OURS << 16
RULES = [f"-strictchainidheight={H}", f"-strictalgofieldheight={H}", f"-digitalsilverheight={H - BOOTSTRAP}"]
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"


class ForkHeightRulesTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True
        self.extra_args = [RULES, [], RULES]

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(1, 0)  # node 1 connects in to node 0

    def block(self, low_bits, *, chain_id=OURS, reward=2, parent_version=None, later=0):
        """A coinbase-only block at node 0's tip. Native and solved under its algo field, or, with parent_version,
        merge-mined on sha256d with a proof whose parent header has that nVersion."""
        node = self.nodes[0]
        best = node.getblock(node.getbestblockhash())
        coinbase = create_coinbase(best["height"] + 1, nValue=reward)
        block = create_block(int(best["hash"], 16), coinbase, ntime=best["time"] + 1 + later,
                             version=(chain_id << 16) | low_bits)
        if parent_version is None:
            block.solve()
            return block
        block.rehash()
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, parent_version=parent_version))))
        return block

    def send(self, block, reason=None):
        """A Python peer sends the block in full. Refused for `reason`, the peer punished and cut off; or taken."""
        node = self.nodes[0]
        tip = node.getbestblockhash()
        peer = node.add_p2p_connection(P2PInterface())
        peer.sync_with_ping()
        if reason:
            with node.assert_debug_log([reason, PUNISHED]):
                peer.send_message(msg_block(block))
                peer.wait_for_disconnect()
            assert_equal(node.getbestblockhash(), tip)
        else:
            with node.assert_debug_log([], unexpected_msgs=[PUNISHED]):
                peer.send_message(msg_block(block))
                peer.sync_with_ping()
            assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

    @staticmethod
    def reward(node, block_hash):
        return sum(out["value"] for out in node.getblock(block_hash, 2)["tx"][0]["vout"])

    def run_test(self):
        node, legacy, fresh = self.nodes
        self.generate(legacy, H - 2, sync_fun=lambda: self.sync_blocks([node, legacy]))

        self.log.info("One below the height: chain ID 0x23DF, algo value 6 and 3 ARG in one block, taken")
        below = self.block(VALUE6, chain_id=OTHER, reward=3)
        self.send(below)
        assert_equal(node.getblockcount(), H - 1)
        assert_equal(node.getblock(below.hash)["pow_algo"], "scrypt")
        assert_equal(self.reward(node, below.hash), Decimal("3"))
        self.sync_blocks([node, legacy])

        # Node 1 steps away while the Python peer sends, so that it only builds on blocks node 0 has connected: BIP 152
        # lets a node announce a block to a high-bandwidth peer before it has connected that block.
        self.disconnect_nodes(1, 0)
        for kind, block, reason in [
            ("chain ID 0x23DF", self.block(SHA256D, chain_id=OTHER), "bad-chain-id"),
            ("a proof header carrying our chain ID", self.block(AUXPOW_BLOCK_VERSION & 0xFFFF, parent_version=BAD_PARENT), "bad-parent-chain-id"),
            ("algo value 7", self.block(VALUE7), "bad-algo-value"),
            ("a 3 ARG reward", self.block(SHA256D, reward=3), "bad-cb-amount"),
        ]:
            self.log.info(f"At the height {H}, a block with only {kind} wrong: refused with {reason}, the peer cut off")
            self.send(block, reason)

        self.log.info("At the height, node 1 mines a 3 ARG block and relays it: refused")
        self.connect_nodes(1, 0)
        tip = node.getbestblockhash()
        assert_equal(legacy.getbestblockhash(), tip)
        with node.assert_debug_log(["bad-cb-amount"], timeout=30):
            refused = self.generate(legacy, 1, sync_fun=self.no_op)[0]
        assert_equal(self.reward(legacy, refused), Decimal("3"))
        assert_equal(legacy.getblockheader(refused)["version"] >> 16, OURS)
        assert_equal(node.getbestblockhash(), tip)

        self.log.info("At the height, a block that keeps all three rules is taken; node 0's own next block pays 2 ARG")
        good = self.block(SHA256D, later=5)
        self.send(good)
        assert_equal(node.getblockcount(), H)
        assert_equal(self.reward(node, good.hash), Decimal("2"))
        mined = self.generate(node, 1, sync_fun=self.no_op)[0]
        assert_equal(self.reward(node, mined), Decimal("2"))
        assert_equal(node.getblockheader(mined)["version"] >> 16, OURS)

        self.log.info("Node 2 syncs from node 0, headers first, to the same tip")
        with fresh.assert_debug_log([], unexpected_msgs=["bad-chain-id", "bad-parent-chain-id", "bad-algo-value", "bad-cb-amount"]):
            self.connect_nodes(2, 0)
            self.sync_blocks([node, fresh])
        assert_equal(fresh.getbestblockhash(), mined)
        assert_equal(fresh.getblockheader(below.hash)["confirmations"] > 0, True)


if __name__ == '__main__':
    ForkHeightRulesTest().main()
