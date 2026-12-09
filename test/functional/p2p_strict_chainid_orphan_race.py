#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The strict chain ID rule holds when blocks around its height arrive child first.

arg: from nStrictChainIdHeight a block must carry our chain ID (regtest 0x205A; bad-chain-id otherwise), and a
merge-mining proof header may not carry it (bad-parent-chain-id). Below the height any chain ID passes. A node can get a
child before its parent in two ways: a header whose parent header it has not seen, and, during a download, a block body
before its parent's body. In both, the node must end on the right tip and refuse the bad block.

Node 0 has the rule. Node 1 has it too, follows node 0, and must end on the same tip. Before each part both restart with
the height two above the tip, so every part straddles it: a parent at height H-1, a child at H. A Python peer delivers.

1. Bodies child first, all valid: the parent at H-1 carries chain ID 0x23DF, the child at H ours. The headers come in
   order, the child's body first, then the parent's. Both connect.
2. A bad child's header first: the child at H carries 0x23DF and its header arrives before its parent's. The node asks
   for headers and keeps nothing. With its parent's header after it, the child is refused and the peer cut off. The
   parent at H-1 (also 0x23DF) and a good child at H, bodies child first, then connect.
3. Control, one below: a merge-mined parent at H-1 whose header came with a good proof, and a child at H whose body
   is stored first and waits. The parent's body comes with a proof carrying our chain ID: taken, and both connect.
4. The same at the height: the parent at H, the child at H+1. The parent with that proof is refused, the peer cut off,
   the parent not marked, and the child left waiting. The same parent with its good proof connects both.
"""
from io import BytesIO

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import CAuxPow, CBlockHeader, msg_block, msg_headers, uint256_from_compact
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AUXPOW_BLOCK_VERSION

OURS = 0x205A      # regtest nAuxpowChainId 0x005A with the versionbits top bits folded in
OTHER = 0x23DF     # the value a mining stack stamps on part of mainnet
SHA256D = 0x0204   # the low bits of a native sha256d block: algo field 1, bit 2
GOOD_PARENT = 1
BAD_PARENT = OURS << 16
OWN_ID = "bad-chain-id"
PROOF_ID = "bad-parent-chain-id"
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"


class StrictChainIdOrphanRaceTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(1, 0)

    def straddle(self):
        """Restart both nodes with the rule two above the tip: the next block is at H-1, the one after at H."""
        height = self.nodes[0].getblockcount() + 2
        for i in range(2):
            self.restart_node(i, extra_args=[f"-strictchainidheight={height}"])
        self.connect_nodes(1, 0)
        return height

    @staticmethod
    def native(prev, height, ntime, field):
        block = create_block(prev, create_coinbase(height), ntime=ntime, version=(field << 16) | SHA256D)
        block.solve()
        return block

    @staticmethod
    def merge_mined(prev, height, ntime):
        """A merge-mined sha256d block with our chain ID, and its good and bad proofs (the bad one's parent header
        carries our chain ID). Both commit to the block's hash and meet the target."""
        block = create_block(prev, create_coinbase(height), ntime=ntime, version=AUXPOW_BLOCK_VERSION)
        block.rehash()
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        proofs = []
        for parent_version in [GOOD_PARENT, BAD_PARENT]:
            proof = CAuxPow()
            proof.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, parent_version=parent_version))))
            proofs.append(proof)
        block.auxpow = proofs[0]
        return block, proofs[0], proofs[1]

    def tip(self):
        node = self.nodes[0]
        best = node.getblock(node.getbestblockhash())
        return int(best["hash"], 16), best["height"], best["time"]

    def peer(self):
        peer = self.nodes[0].add_p2p_connection(P2PInterface())
        peer.sync_with_ping()
        return peer

    @staticmethod
    def headers(blocks):
        return msg_headers([CBlockHeader(b) for b in blocks])

    def bodies_child_first(self, peer, parent, child):
        """The node asks for both bodies; the child's comes first and waits, then the parent's connects both."""
        node = self.nodes[0]
        tip = node.getbestblockhash()
        peer.send_message(self.headers([parent, child]))
        peer.wait_for_getdata([parent.sha256, child.sha256], timeout=30)
        peer.send_message(msg_block(child))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), tip)
        peer.send_message(msg_block(parent))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), child.hash)

    def check_follower(self, block_hash):
        self.sync_blocks()
        assert_equal(self.nodes[1].getbestblockhash(), block_hash)

    def run_test(self):
        node = self.nodes[0]
        self.generate(node, 10)

        h = self.straddle()
        self.log.info(f"1. Bodies child first around the height {h}: a 0x23DF parent at H-1, a good child at H, both taken")
        prev, height, ntime = self.tip()
        parent = self.native(prev, height + 1, ntime + 1, OTHER)
        child = self.native(parent.sha256, height + 2, ntime + 2, OURS)
        assert_equal(height + 2, h)
        peer = self.peer()
        with node.assert_debug_log([], unexpected_msgs=[OWN_ID, PUNISHED]):
            self.bodies_child_first(peer, parent, child)
        node.disconnect_p2ps()
        self.check_follower(child.hash)

        h = self.straddle()
        self.log.info(f"2. A 0x23DF child at the height {h}, its header before its parent's: refused either way round")
        prev, height, ntime = self.tip()
        parent = self.native(prev, height + 1, ntime + 1, OTHER)
        bad = self.native(parent.sha256, height + 2, ntime + 2, OTHER)
        good = self.native(parent.sha256, height + 2, ntime + 3, OURS)
        assert_equal(height + 2, h)
        tip = node.getbestblockhash()
        peer = self.peer()
        peer.last_message.pop("getheaders", None)
        with node.assert_debug_log([f"received header {bad.hash}: missing prev block {parent.hash}"],
                                   unexpected_msgs=[OWN_ID, PUNISHED]):
            peer.send_message(self.headers([bad]))
            peer.wait_for_getheaders(timeout=30)
        assert bad.hash not in {t["hash"] for t in node.getchaintips()}
        with node.assert_debug_log([OWN_ID, PUNISHED]):
            peer.send_message(self.headers([parent, bad]))
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), tip)
        assert bad.hash not in {t["hash"] for t in node.getchaintips()}
        self.log.info("   The 0x23DF parent and a good child, bodies child first, from another peer: taken")
        peer = self.peer()
        with node.assert_debug_log([], unexpected_msgs=[OWN_ID, PUNISHED]):
            self.bodies_child_first(peer, parent, good)
        node.disconnect_p2ps()
        self.check_follower(good.hash)

        for label, below in [("3. Control, one below the height", True), ("4. At the height", False)]:
            h = self.straddle()
            prev, height, ntime = self.tip()
            if not below:  # the parent at H: one more block first, so the parent sits on the height itself
                self.generate(node, 1)
                prev, height, ntime = self.tip()
            parent, good_proof, bad_proof = self.merge_mined(prev, height + 1, ntime + 1)
            child = self.native(parent.sha256, height + 2, ntime + 2, OURS)
            assert_equal(height + 1, h - 1 if below else h)
            self.log.info(f"{label} {h}: the child's body waits, then the parent comes with a proof carrying our chain ID")
            tip = node.getbestblockhash()
            peer = self.peer()
            peer.send_message(self.headers([parent, child]))
            peer.wait_for_getdata([parent.sha256, child.sha256], timeout=30)
            peer.send_message(msg_block(child))
            peer.sync_with_ping()
            assert_equal(node.getbestblockhash(), tip)
            parent.auxpow = bad_proof
            if below:
                with node.assert_debug_log([], unexpected_msgs=[PROOF_ID, PUNISHED]):
                    peer.send_message(msg_block(parent))
                    peer.sync_with_ping()
                assert peer.is_connected
                assert_equal(node.getbestblockhash(), child.hash)
                assert_equal(node.getblock(parent.hash, 0), parent.serialize().hex())
            else:
                with node.assert_debug_log([PROOF_ID, PUNISHED]):
                    peer.send_message(msg_block(parent))
                    peer.wait_for_disconnect()
                assert_equal(node.getbestblockhash(), tip)
                status = {t["hash"]: t["status"] for t in node.getchaintips()}
                assert_equal(status.get(child.hash), "headers-only")
                assert_equal(node.getblockheader(parent.hash)["height"], h)
                self.log.info("   The same parent with its good proof, from another peer, connects both")
                parent.auxpow = good_proof
                peer = self.peer()
                peer.send_message(self.headers([parent, child]))
                peer.wait_for_getdata([parent.sha256], timeout=30)
                with node.assert_debug_log([], unexpected_msgs=[PROOF_ID, PUNISHED]):
                    peer.send_message(msg_block(parent))
                    peer.sync_with_ping()
                assert_equal(node.getbestblockhash(), child.hash)
                assert_equal(node.getblock(parent.hash, 0), parent.serialize().hex())
            node.disconnect_p2ps()
            self.check_follower(child.hash)


if __name__ == '__main__':
    StrictChainIdOrphanRaceTest().main()
