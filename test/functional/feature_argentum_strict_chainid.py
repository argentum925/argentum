#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""From nStrictChainIdHeight every block carries our chain ID, and a merge-mining proof header may not.

GetChainId() reads nVersion bits 16-31. Our blocks carry nAuxpowChainId there with the versionbits top bits folded in
(regtest 0x205A). From the height a block with any other value is refused (bad-chain-id; version 1 is exempt), and so is
a merge-mined block whose proof header carries 0x205A (bad-parent-chain-id). Below the height every value passes, as on
the v14 reference tree.

Node 0 has the rule parked. Node 1 has it at STRICT_HEIGHT and connects out to node 0, so the link survives its
refusals. Node 2 has the rule and syncs late, from nothing.

- Below the height: blocks with chain ID 0x23DF and with the bare 0x005A, and a proof header carrying 0x205A, are
  accepted, on the wire and by submitblock. The block one below the height has both: chain ID 0x23DF and a proof header
  carrying 0x205A.
- At the height each is refused, the block one below it is not, and the nodes' own blocks pass.
- A refused block from node 0 does not stop node 1: its longer chain wins and node 0 reorganizes onto it. A fresh node
  syncing from node 0 stops below the refused block, then follows.
- A block that arrives with a proof carrying 0x205A after its header came with another proof is refused, at the height
  and above it, the block is not marked invalid, and the same hash with a good proof is accepted. This part sends from
  a Python peer, so it runs over V1 even with --v2transport; the node-to-node parts use the transport the run asks for.
- A node that sends such a block is punished. -reindex keeps the chain, including the blocks below the height.
"""
from io import BytesIO

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import CAuxPow, CBlockHeader, msg_block, msg_headers, uint256_from_compact
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AuxpowInvalidPowTest

STRICT_HEIGHT = 40
OURS = 0x205A      # regtest nAuxpowChainId 0x005A with the versionbits top bits folded in
BARE = 0x005A
OTHER = 0x23DF     # the value a mining stack stamps on part of mainnet
SHA256D = 0x0204   # the low bits of a native sha256d block: algo field 1, bit 2
OWN_ID = "bad-chain-id"
PROOF_ID = "bad-parent-chain-id"
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"


class StrictChainIdTest(DigiByteTestFramework):
    create_auxpow_block = AuxpowInvalidPowTest.create_auxpow_block

    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True
        strict = [f"-strictchainidheight={STRICT_HEIGHT}"]
        self.extra_args = [[], strict, strict]

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(1, 0)

    @staticmethod
    def target(block):
        return bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()

    def native(self, node, field):
        """A coinbase-only sha256d block at the node's tip whose chain ID field is `field`."""
        tip = node.getbestblockhash()
        hdr = node.getblockheader(tip)
        block = create_block(int(tip, 16), create_coinbase(hdr["height"] + 1), hdr["mediantime"] + 1,
                             version=(field << 16) | SHA256D)
        block.solve()
        return block

    def merge_mined(self, node, parent_version, own_id=None):
        """A merge-mined block at the node's tip whose proof header has nVersion parent_version, and whose own chain
        ID field is own_id when given."""
        block = self.create_auxpow_block(node)
        if own_id is not None:
            block.nVersion = (own_id << 16) | (block.nVersion & 0xFFFF)
            block.rehash()
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(
            build_auxpow(block.hash, self.target(block), parent_version=parent_version))))
        return block

    def submit(self, node, block, result):
        assert_equal(node.submitblock(block.serialize().hex()), result)

    def announce(self, node, block, proof):
        """A new peer sends the header with this proof. The node asks that peer for the block."""
        peer = node.add_p2p_connection(P2PInterface())
        peer.sync_with_ping()
        header = CBlockHeader(block)
        header.auxpow = proof
        peer.send_message(msg_headers([header]))
        peer.wait_for_getdata([block.sha256], timeout=30)
        return peer

    def swap_proof(self, node, sync):
        """A merge-mined block at the node's tip: its header arrives with a good proof, then the block with a proof
        carrying our chain ID. That is refused, the peer punished and the block not marked; the good proof then wins."""
        tip = node.getbestblockhash()
        block = self.merge_mined(node, 1)
        good = block.auxpow
        bad = self.merge_mined(node, OURS << 16).auxpow  # the same block, so this proof commits to its hash too
        peer = self.announce(node, block, good)
        block.auxpow = bad
        with node.assert_debug_log([PROOF_ID, PUNISHED]):
            peer.send_message(msg_block(block))
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), tip)
        status = {t["hash"]: t["status"] for t in node.getchaintips()}
        assert_equal(status.get(block.hash), "headers-only")
        block.auxpow = good
        peer = self.announce(node, block, good)
        peer.send_message(msg_block(block))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()
        sync()

    def run_test(self):
        permissive, strict, fresh = self.nodes
        pair = [permissive, strict]
        self.generate(permissive, STRICT_HEIGHT - 8, sync_fun=lambda: self.sync_blocks(pair))

        self.log.info("Below the height: other chain IDs and a proof carrying ours pass")
        below = []
        for make in [lambda: self.native(permissive, OTHER), lambda: self.native(permissive, BARE),
                     lambda: self.merge_mined(permissive, (OURS << 16) | 0x2000)]:
            block = make()  # each at the tip the one before it made
            self.submit(permissive, block, None)
            self.sync_blocks(pair)
            below.append(block.hash)
        self.generate(strict, 2, sync_fun=lambda: self.sync_blocks(pair))
        block = self.native(strict, OTHER)
        self.submit(strict, block, None)
        self.sync_blocks(pair)
        below.append(block.hash)
        # The last height before the rule: from node 0 over the wire, a merge-mined block with chain ID 0x23DF whose
        # proof header carries ours. It reaches both halves of the rule at both places that call it.
        block = self.merge_mined(permissive, (OURS << 16) | 0x2000, own_id=OTHER)
        self.submit(permissive, block, None)
        self.sync_blocks(pair)
        below.append(block.hash)
        assert_equal(strict.getblockcount(), STRICT_HEIGHT - 1)
        assert_equal(strict.getbestblockhash(), block.hash)
        assert_equal(strict.getblockheader(block.hash)["version"] >> 16, OTHER)
        assert_equal(strict.getblockheader(below[0])["version"] >> 16, OTHER)

        self.log.info("At the height: each of them is refused")
        tip = strict.getbestblockhash()
        self.submit(strict, self.native(strict, OTHER), OWN_ID)
        self.submit(strict, self.native(strict, BARE), OWN_ID)
        self.submit(strict, self.merge_mined(strict, (OURS << 16) | 0x2000), PROOF_ID)
        self.submit(strict, self.merge_mined(strict, OURS << 16), PROOF_ID)
        assert_equal(strict.getbestblockhash(), tip)

        self.log.info("At the height, a proof changed after the header: refused, not marked, and the good proof wins")
        self.swap_proof(strict, lambda: self.sync_blocks(pair))
        assert_equal(strict.getblockcount(), STRICT_HEIGHT)

        self.log.info("At and above the height: the nodes' own blocks and a foreign proof pass, both ways")
        self.generate(strict, 1, sync_fun=lambda: self.sync_blocks(pair))
        assert_equal(strict.getblockheader(strict.getbestblockhash())["version"] >> 16, OURS)
        self.generate(permissive, 1, sync_fun=lambda: self.sync_blocks(pair))
        self.submit(strict, self.merge_mined(strict, 0x20000000), None)  # a Bitcoin-style proof header
        self.sync_blocks(pair)
        assert_equal(strict.getblockcount(), STRICT_HEIGHT + 3)

        for kind, make, reason in [("chain ID", lambda: self.native(permissive, OTHER), OWN_ID),
                                   ("proof", lambda: self.merge_mined(permissive, OURS << 16), PROOF_ID)]:
            self.log.info(f"A refused {kind} from a peer: the node's own longer chain wins")
            tip = strict.getbestblockhash()
            height = strict.getblockcount()
            refused = make()
            with strict.assert_debug_log([reason], timeout=30):
                self.submit(permissive, refused, None)
            assert_equal(permissive.getbestblockhash(), refused.hash)
            assert_equal(strict.getbestblockhash(), tip)
            assert_equal(len(strict.getpeerinfo()), 1)
            if reason == OWN_ID:
                self.log.info("A fresh node syncing from the peer holding it stops below it")
                with fresh.assert_debug_log([reason], timeout=60):
                    self.connect_nodes(2, 0)
                    self.wait_until(lambda: fresh.getblockchaininfo()["headers"] == height, timeout=60)
                assert_equal(fresh.getblockchaininfo()["headers"], height)
            winner = self.generate(strict, 2, sync_fun=self.no_op)[-1]
            self.sync_blocks(pair)
            assert_equal(permissive.getbestblockhash(), winner)
            assert_equal(permissive.getblockheader(refused.hash)["confirmations"], -1)
            self.sync_blocks([permissive, fresh])
            assert_equal(fresh.getbestblockhash(), winner)

        self.log.info("Above the height, the same: refused, not marked, and the good proof wins")
        self.swap_proof(strict, lambda: self.sync_blocks(self.nodes))

        self.log.info("A node that sends such a block is punished")
        self.disconnect_nodes(1, 0)
        self.connect_nodes(0, 1)  # node 0 connects in, so node 1 may punish it
        tip = strict.getbestblockhash()
        with strict.assert_debug_log([OWN_ID, PUNISHED], timeout=30):
            self.submit(permissive, self.native(permissive, OTHER), None)
            self.wait_until(lambda: len(strict.getpeerinfo()) == 0, timeout=30)
        assert_equal(strict.getbestblockhash(), tip)

        self.log.info("-reindex keeps the chain, including the blocks below the height")
        self.restart_node(1, extra_args=[f"-strictchainidheight={STRICT_HEIGHT}", "-reindex"])
        self.wait_until(lambda: strict.getbestblockhash() == tip, timeout=60)
        for block_hash in below:
            assert_equal(strict.getblockheader(block_hash)["confirmations"] > 0, True)


if __name__ == '__main__':
    StrictChainIdTest().main()
