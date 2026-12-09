#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The strict chain ID rule on scrypt merge-mined blocks, node to node.

arg: merge mining is allowed on sha256d and scrypt. feature_argentum_strict_chainid.py builds its merge-mined blocks
on sha256d; this test builds them on scrypt. Each proof here has a parent header that meets the target under scrypt
and misses it under sha256d, so a node that takes the block has judged the proof as scrypt.

Node 0 has the rule parked and plays the peer that relays what the others refuse. Nodes 1, 2 and 3 have it at
STRICT_HEIGHT. Node 1 mines; node 2 gets its blocks by live relay; node 3 starts last and syncs from nothing, headers
first. Node 0 connects in to node 2, so node 2 may punish it.

- One below the height, a scrypt merge-mined block with chain ID 0x23DF whose proof header carries ours: taken by all.
- At the height, from node 0 over the wire: a scrypt merge-mined block with chain ID 0x23DF (bad-chain-id), and one
  whose proof header carries our chain ID (bad-parent-chain-id). Node 2 refuses each and cuts node 0 off.
- At the height and one above, scrypt merge-mined blocks with our chain ID and a good proof: node 2 takes them by live
  relay, and node 3 by a headers-first sync from nothing. Both store the same bytes, proof included.
"""
from io import BytesIO

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import CAuxPow, uint256_from_compact
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow, parent_pow_hash
from p2p_auxpow_known_header import SCRYPT_AUXPOW_VERSION

STRICT_HEIGHT = 30
OURS = 0x205A      # regtest nAuxpowChainId 0x005A with the versionbits top bits folded in
OTHER = 0x23DF     # the value a mining stack stamps on part of mainnet
GOOD_PARENT = 1
BAD_PARENT = (OURS << 16) | 0x2000
OWN_ID = "bad-chain-id"
PROOF_ID = "bad-parent-chain-id"
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"


class StrictChainIdScryptTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 4
        self.setup_clean_chain = True
        self.extra_args = [[]] + [[f"-strictchainidheight={STRICT_HEIGHT}"] for _ in range(3)]

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(1, 2)
        self.connect_nodes(0, 2)  # node 0 connects in to node 2

    def scrypt_merge_mined(self, node, parent_version, own_id=OURS, later=0):
        """A scrypt merge-mined block at the node's tip. Its proof's parent header meets the target under scrypt only.
        `later` moves its time on, so a refused block does not share its hash with a good one built at the same tip."""
        tip = node.getbestblockhash()
        best = node.getblock(tip)
        block = create_block(int(tip, 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1 + later,
                             version=(own_id << 16) | (SCRYPT_AUXPOW_VERSION & 0xFFFF))
        block.rehash()
        assert_equal(block.nVersion & 0x0E00, 0)      # algo field 0: scrypt
        assert_equal(block.nVersion & 0x0100, 0x0100)  # the merge-mining flag
        target_int = uint256_from_compact(block.nBits)
        target = bytes.fromhex("%064x" % target_int)[::-1].hex()

        def scrypt_only(header):
            return parent_pow_hash(header, "scrypt") <= target_int < parent_pow_hash(header, "sha256d")

        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(
            build_auxpow(block.hash, target, parent_version=parent_version, pow_ok=scrypt_only))))
        assert scrypt_only(block.auxpow.parentBlock.serialize()[:80])
        return block

    def run_test(self):
        rogue, miner, receiver, fresh = self.nodes
        linked = [rogue, miner, receiver]
        self.generate(miner, STRICT_HEIGHT - 2, sync_fun=lambda: self.sync_blocks(linked))

        self.log.info("One below the height: chain ID 0x23DF and a proof header carrying ours pass, from node 0")
        below = self.scrypt_merge_mined(rogue, BAD_PARENT, own_id=OTHER)
        assert_equal(rogue.submitblock(below.serialize().hex()), None)
        self.sync_blocks(linked)
        assert_equal(miner.getblockcount(), STRICT_HEIGHT - 1)
        assert_equal(receiver.getbestblockhash(), below.hash)

        for kind, make, reason in [
            ("chain ID 0x23DF", lambda: self.scrypt_merge_mined(rogue, GOOD_PARENT, own_id=OTHER, later=5), OWN_ID),
            ("proof header carrying our chain ID", lambda: self.scrypt_merge_mined(rogue, BAD_PARENT, later=5), PROOF_ID),
        ]:
            self.log.info(f"At the height, from node 0 over the wire, a scrypt merge-mined block with {kind}: refused, node 0 cut off")
            tip = receiver.getbestblockhash()
            refused = make()
            with receiver.assert_debug_log([reason, PUNISHED], timeout=30):
                assert_equal(rogue.submitblock(refused.serialize().hex()), None)
                self.wait_until(lambda: len(receiver.getpeerinfo()) == 1, timeout=30)
            assert_equal(rogue.getbestblockhash(), refused.hash)
            assert_equal(receiver.getbestblockhash(), tip)
            assert_equal(miner.getbestblockhash(), tip)
            rogue.invalidateblock(refused.hash)
            self.connect_nodes(0, 2)

        self.log.info("At the height and one above: good scrypt merge-mined blocks reach node 2 by live relay")
        kept = [below]
        for height in [STRICT_HEIGHT, STRICT_HEIGHT + 1]:
            block = self.scrypt_merge_mined(miner, GOOD_PARENT)
            with receiver.assert_debug_log([], unexpected_msgs=[OWN_ID, PROOF_ID, "high-hash"]):
                assert_equal(miner.submitblock(block.serialize().hex()), None)
                self.sync_blocks(linked)
            assert_equal(receiver.getblockcount(), height)
            assert_equal(receiver.getbestblockhash(), block.hash)
            kept.append(block)

        self.log.info("Node 3 syncs from nothing, headers first, and takes them too")
        tip = receiver.getbestblockhash()
        # Headers first: the whole header chain to the tip is taken before the blocks are asked for.
        with fresh.assert_debug_log([f"Synchronizing blockheaders, height: {STRICT_HEIGHT + 1} "],
                                    unexpected_msgs=[OWN_ID, PROOF_ID, "high-hash"]):
            self.connect_nodes(3, 2)
            self.sync_blocks(self.nodes)
        assert_equal(fresh.getbestblockhash(), tip)
        for block in kept:
            raw = block.serialize().hex()
            assert_equal(receiver.getblock(block.hash, 0), raw)
            assert_equal(fresh.getblock(block.hash, 0), raw)


if __name__ == '__main__':
    StrictChainIdScryptTest().main()
