#!/usr/bin/env python3
# Copyright (c) 2019-2026 Daniel Kraft
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The auxpow's legacy hashBlock and nIndex slots are ignored on read and served as zero.

Both fields are leftovers of the parent coinbase's old CMerkleTx layout. src/auxpow.h
declares them INSIDE SERIALIZE_METHODS as locals, not as members: whatever a peer sends
is read into a local and dropped, and every write emits zero. auxpow.cpp:60 says the same
in words -- the coinbase is "always at index 0 (the legacy nIndex field is discarded on
read)". So a block carrying junk in either slot must still be accepted, and the copy this
node hands back must carry zeros.

Neither field is covered by the block hash, which is taken over the 80-byte header alone,
so rewriting them cannot change the block's identity. The test asserts that too: the hash
is read before and after the slots are filled with junk.

Adapted from Namecoin's auxpow_zerohash.py (the auxpow reference implementation). The
expected values here were re-derived from our own auxpow.h rather than inherited -- see
the vetting note on each arm.
"""
from io import BytesIO

from test_framework.blocktools import (
    create_block,
    create_coinbase,
)
from test_framework.messages import (
    CAuxPow,
    CBlock,
    uint256_from_compact,
)
from test_framework.p2p import P2PDataStore
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow
# Reuse rather than restate: the regtest merge-mined nVersion (BIP9 top bit, chain ID
# 0x5A, auxpow flag, sha256d algo) and the peer that pulls a full block back out of the
# node over getdata(MSG_BLOCK). Sibling imports resolve because the runner executes each
# test as a script from test/functional/.
from p2p_auxpow_invalidpow import AUXPOW_BLOCK_VERSION
from p2p_auxpow_serve import AuxpowServeP2P

# Junk values for the two ignored slots. Any non-zero pair works; these match the
# reference test so a reader comparing the two sees the same numbers.
JUNK_HASH_BLOCK = 12345678
JUNK_NINDEX = 42


class AuxpowZeroHashTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [["-whitelist=127.0.0.1"]]

    def create_auxpow_block(self, node, *, hash_block=0, n_index=0):
        """A block valid for the current tip, with a solved auxpow already attached.

        hash_block/n_index fill the two ignored slots. SHA256D is used so build_auxpow
        can solve the parent in pure Python.
        """
        best_hash = node.getbestblockhash()
        best = node.getblock(best_hash)
        block = create_block(int(best_hash, 16),
                             create_coinbase(best["height"] + 1),
                             ntime=best["time"] + 1,
                             version=AUXPOW_BLOCK_VERSION)
        block.rehash()

        # build_auxpow wants the target in the RPC's internal little-endian layout
        # (rpc/auxpow_miner.cpp), not display order -- a display-order string makes its
        # solve loop never return. Same trap documented in p2p_auxpow_invalidpow.
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target))))

        hash_before = block.hash
        block.auxpow.hashBlock = hash_block
        block.auxpow.nIndex = n_index
        block.rehash()
        assert_equal(block.hash, hash_before)   # the slots are outside the hashed header
        return block

    def assert_slots_zeroed(self, auxpow, source):
        assert_equal(auxpow.hashBlock, 0)
        assert_equal(auxpow.nIndex, 0)
        self.log.info(f"  {source}: hashBlock and nIndex both served as zero")

    def run_test(self):
        node = self.nodes[0]
        store = node.add_p2p_connection(P2PDataStore())
        getter = node.add_p2p_connection(AuxpowServeP2P())
        self.generate(node, 1)  # move off genesis so the tip is an ordinary block

        # Vetted against src/auxpow.h:94-108: both slots are read into locals and
        # discarded, so junk in either one cannot make the block invalid.
        self.log.info("A block whose auxpow carries junk in both slots is accepted")
        block = self.create_auxpow_block(node, hash_block=JUNK_HASH_BLOCK, n_index=JUNK_NINDEX)
        submitted_hex = block.serialize().hex()
        assert_equal(node.submitblock(submitted_hex), None)
        assert_equal(node.getbestblockhash(), block.hash)

        # ...and the node does not hand the junk back. It re-serialises from its own
        # CAuxPow, which has no member to hold either value.
        self.log.info("The node serves that block back with both slots zeroed")
        served_hex = node.getblock(block.hash, 0)
        assert served_hex != submitted_hex, \
            "the node echoed the submitted bytes verbatim -- it stored the ignored slots"
        served = CBlock()
        served.deserialize(BytesIO(bytes.fromhex(served_hex)))
        self.assert_slots_zeroed(served.auxpow, "RPC getblock")
        self.assert_slots_zeroed(getter.get_block(block.hash).auxpow, "P2P getdata")

        self.log.info("A zero-slot auxpow is accepted by submitblock")
        block = self.create_auxpow_block(node)
        assert_equal(node.submitblock(block.serialize().hex()), None)
        assert_equal(node.getbestblockhash(), block.hash)

        self.log.info("A zero-slot auxpow is accepted over P2P")
        block = self.create_auxpow_block(node)
        store.send_blocks_and_test([block], node, success=True)
        assert_equal(node.getbestblockhash(), block.hash)

        # nIndex alone, kept as its own arm: a node that started checking the index
        # would reject only this one, and the combined arm above would not say which
        # slot broke it.
        self.log.info("A non-zero nIndex alone is accepted by submitblock")
        block = self.create_auxpow_block(node, n_index=JUNK_NINDEX)
        assert_equal(node.submitblock(block.serialize().hex()), None)
        assert_equal(node.getbestblockhash(), block.hash)

        self.log.info("A non-zero nIndex alone is accepted over P2P")
        block = self.create_auxpow_block(node, n_index=JUNK_NINDEX)
        store.send_blocks_and_test([block], node, success=True)
        assert_equal(node.getbestblockhash(), block.hash)


if __name__ == '__main__':
    AuxpowZeroHashTest().main()
