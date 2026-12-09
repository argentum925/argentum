#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The strict chain ID rule on blocks that arrive as compact blocks with a header the node has not seen.

arg: from nStrictChainIdHeight a block must carry our chain ID (regtest 0x205A; bad-chain-id otherwise), and a
merge-mining proof header may not carry it (bad-parent-chain-id). A compact block brings its header with it, and the
node checks that header before it rebuilds the block. Each refusal below is checked by the line the compact block path
alone writes ("invalid header via cmpctblock"), so a compact block that was dropped unread cannot pass for a refused one.

Node 0 has the rule at STRICT_HEIGHT. Node 1 has it parked: it plays a real peer that mines and relays what node 0
refuses. Node 0 connects out to node 1 and picks it as a high-bandwidth compact block peer, so node 1 announces each
new block to it as a compact block. That link is a manual one, which node 0 scores but does not cut.

- One below the height, from a Python peer: a compact block with chain ID 0x23DF is taken.
- At the height, from a Python peer: compact blocks with chain ID 0x23DF (native, and merge-mined) and a merge-mined
  one whose proof header carries our chain ID are refused, and the peer is punished and cut off. A native and a
  merge-mined compact block with our chain ID are taken.
- Above the height, from node 1: a compact block with chain ID 0x23DF is refused and node 1 is scored. Node 1's next
  block, with our chain ID, comes as a compact block and is taken.
The Python peer runs over V1 even with --v2transport; the link between the two nodes uses the transport the run asks for.
"""
from io import BytesIO

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import CAuxPow, HeaderAndShortIDs, msg_cmpctblock, uint256_from_compact
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AUXPOW_BLOCK_VERSION

STRICT_HEIGHT = 40
OURS = 0x205A      # regtest nAuxpowChainId 0x005A with the versionbits top bits folded in
OTHER = 0x23DF     # the value a mining stack stamps on part of mainnet
SHA256D = 0x0204   # the low bits of a native sha256d block: algo field 1, bit 2
GOOD_PARENT = 1
BAD_PARENT = OURS << 16
OWN_ID = "bad-chain-id"
PROOF_ID = "bad-parent-chain-id"
VIA_COMPACT = "invalid header via cmpctblock"
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"


class StrictChainIdCompactTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [[f"-strictchainidheight={STRICT_HEIGHT}"], []]

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(0, 1)  # node 0 connects out to node 1

    def native(self, node, field):
        """A coinbase-only native sha256d block at the node's tip whose chain ID field is `field`."""
        tip = node.getbestblockhash()
        best = node.getblock(tip)
        block = create_block(int(tip, 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1,
                             version=(field << 16) | SHA256D)
        block.solve()
        return block

    def merge_mined(self, node, parent_version, own_id=OURS):
        """A merge-mined sha256d block at the node's tip, with chain ID own_id and a proof whose parent header has
        nVersion parent_version."""
        tip = node.getbestblockhash()
        best = node.getblock(tip)
        block = create_block(int(tip, 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1,
                             version=(own_id << 16) | (AUXPOW_BLOCK_VERSION & 0xFFFF))
        block.rehash()
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, parent_version=parent_version))))
        return block

    @staticmethod
    def compact(block):
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=False)
        return msg_cmpctblock(compact.to_p2p())

    def send_compact(self, node, block, *, reason=None):
        """A new Python peer sends the block as a compact block, its header unseen. Refused for `reason` with the
        peer punished and cut off, or, without a reason, taken with the peer kept."""
        tip = node.getbestblockhash()
        peer = node.add_p2p_connection(P2PInterface())
        peer.sync_with_ping()
        if reason:
            with node.assert_debug_log(["received: cmpctblock", VIA_COMPACT, reason, PUNISHED]):
                peer.send_message(self.compact(block))
                peer.wait_for_disconnect()
            assert_equal(node.getbestblockhash(), tip)
            assert block.hash not in {t["hash"] for t in node.getchaintips()}
        else:
            with node.assert_debug_log(["received: cmpctblock"], unexpected_msgs=[VIA_COMPACT, PUNISHED]):
                peer.send_message(self.compact(block))
                peer.sync_with_ping()
            assert peer.is_connected
            assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

    def run_test(self):
        node, rogue = self.nodes
        self.generate(rogue, STRICT_HEIGHT - 2)
        self.log.info("Node 0 picks node 1 as a high-bandwidth compact block peer")
        self.wait_until(lambda: node.getpeerinfo()[0]["bip152_hb_to"], timeout=30)

        self.log.info("One below the height: a compact block with chain ID 0x23DF is taken")
        self.send_compact(node, self.native(node, OTHER))
        assert_equal(node.getblockcount(), STRICT_HEIGHT - 1)
        self.sync_blocks()

        for kind, make, reason in [
            ("native, chain ID 0x23DF", lambda: self.native(node, OTHER), OWN_ID),
            ("merge-mined, chain ID 0x23DF", lambda: self.merge_mined(node, GOOD_PARENT, own_id=OTHER), OWN_ID),
            ("merge-mined, proof header carrying our chain ID", lambda: self.merge_mined(node, BAD_PARENT), PROOF_ID),
        ]:
            self.log.info(f"At the height, a compact block ({kind}): refused, the peer cut off")
            self.send_compact(node, make(), reason=reason)

        self.log.info("At the height and one above: native and merge-mined compact blocks with our chain ID are taken")
        self.send_compact(node, self.native(node, OURS))
        self.send_compact(node, self.merge_mined(node, GOOD_PARENT))
        assert_equal(node.getblockcount(), STRICT_HEIGHT + 1)
        self.sync_blocks()

        self.log.info("Above the height, node 1 relays a block with chain ID 0x23DF as a compact block: refused, node 1 scored")
        tip = node.getbestblockhash()
        refused = self.native(rogue, OTHER)
        with node.assert_debug_log(["received: cmpctblock", VIA_COMPACT, OWN_ID, PUNISHED,
                                    "not punishing manually connected peer"], timeout=30):
            assert_equal(rogue.submitblock(refused.serialize().hex()), None)
        assert_equal(rogue.getbestblockhash(), refused.hash)
        assert_equal(node.getbestblockhash(), tip)

        self.log.info("Node 1's next block, with our chain ID, comes as a compact block and is taken")
        rogue.invalidateblock(refused.hash)
        with node.assert_debug_log(["received: cmpctblock"], unexpected_msgs=[VIA_COMPACT], timeout=30):
            good = self.generate(rogue, 1)[0]
        assert_equal(node.getbestblockhash(), good)
        assert_equal(node.getblockheader(good)["version"] >> 16, OURS)


if __name__ == '__main__':
    StrictChainIdCompactTest().main()
