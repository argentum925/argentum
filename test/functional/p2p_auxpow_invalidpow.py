#!/usr/bin/env python3
# Copyright (c) 2019-2026 Daniel Kraft
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A block with an invalid auxpow is rejected but not marked permanently invalid.

The same block resubmitted with a corrected auxpow must then be accepted -- the
block hash covers only the 80-byte header, not the auxpow, so both submissions
carry the SAME hash and only a node that refrained from caching the failure can
accept the second one. Both directions are driven twice: over P2P and through
submitblock. Adapted from Namecoin's auxpow_invalidpow.py (the auxpow reference
implementation). The property is Argentum-specific because the auxpow PoW check
is deferred to the height-gated contextual path -- a failure there must return
before any index entry exists, or an attacker could poison a block hash with one
cheap bad proof.

The invalid auxpow is structurally sound with an UNSOLVED parent (nonce ground
until its hash is above target), so the only defect is proof of work: the
reject must be high-hash.
"""
from io import BytesIO

from test_framework.blocktools import (
    create_block,
    create_coinbase,
)
from test_framework.messages import (
    BLOCK_VERSION_AUXPOW,
    CAuxPow,
    uint256_from_compact,
)
from test_framework.p2p import P2PDataStore
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow

# Regtest nVersion for a hand-built merge-mined block (kernel/chainparams.cpp REGTEST,
# primitives/pureheader.h): BIP9 top bits, the registered auxpow chain ID 0x5A in bits
# 16-23, the bit-8 auxpow flag, and sha256d in the algo field (bits 9-11). SHA256D so
# build_auxpow can solve the parent in pure Python.
VERSIONBITS_TOP_BIT = 0x20000000
REGTEST_AUXPOW_CHAINID = 0x5A
BLOCK_VERSION_SHA256D = 1 << 9
AUXPOW_BLOCK_VERSION = (VERSIONBITS_TOP_BIT | (REGTEST_AUXPOW_CHAINID << 16)
                        | BLOCK_VERSION_AUXPOW | BLOCK_VERSION_SHA256D)


class AuxpowInvalidPowTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [["-whitelist=127.0.0.1"]]

    def create_auxpow_block(self, node):
        """A block valid for the current tip, flagged auxpow, auxpow not yet attached."""
        best_hash = node.getbestblockhash()
        best = node.getblock(best_hash)
        block = create_block(int(best_hash, 16),
                             create_coinbase(best["height"] + 1),
                             ntime=best["time"] + 1,
                             version=AUXPOW_BLOCK_VERSION)
        block.rehash()
        return block

    def attach_auxpow(self, block, *, ok):
        """Attach a valid (ok=True) or definitively failing (ok=False) auxpow.

        The regtest target (nBits 0x207fffff) is met by roughly half of all
        hashes, so an unsolved parent is NOT reliably invalid -- the failing arm
        must grind the parent for a hash ABOVE the target, exactly as Namecoin's
        computeAuxpow(ok=False) does.
        """
        target_int = uint256_from_compact(block.nBits)
        # build_auxpow takes the target in the RPC's form: the INTERNAL little-endian
        # byte layout (rpc/auxpow_miner.cpp "target", HexStr(BEGIN..END)), which its
        # solve loop reads back with uint256_from_str. A display-order "%064x" string
        # here makes the target astronomically small and the solve loop never returns.
        target = bytes.fromhex("%064x" % target_int)[::-1].hex()
        if ok:
            blob = build_auxpow(block.hash, target)
        else:
            nonce = 0
            while True:
                blob = build_auxpow(block.hash, target, parent_nonce=nonce)
                probe = CAuxPow()
                probe.deserialize(BytesIO(bytes.fromhex(blob)))
                probe.parentBlock.rehash()
                if int(probe.parentBlock.hash, 16) > target_int:
                    break
                nonce += 1
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(blob)))
        return block

    def run_test(self):
        node = self.nodes[0]
        peer = node.add_p2p_connection(P2PDataStore())
        self.generate(node, 1)  # move off genesis so the tip is an ordinary block

        self.log.info("A block with an invalid auxpow is rejected over P2P")
        tip = node.getbestblockhash()
        block = self.create_auxpow_block(node)
        self.attach_auxpow(block, ok=False)
        peer.send_blocks_and_test([block], node, force_send=True,
                                  success=False, reject_reason="high-hash")
        assert_equal(node.getbestblockhash(), tip)

        self.log.info("The SAME block with a corrected auxpow is accepted over P2P")
        self.attach_auxpow(block, ok=True)
        peer.send_blocks_and_test([block], node, success=True)
        assert_equal(node.getbestblockhash(), block.hash)

        self.log.info("A block with an invalid auxpow is rejected by submitblock")
        tip = node.getbestblockhash()
        block = self.create_auxpow_block(node)
        self.attach_auxpow(block, ok=False)
        assert_equal(node.submitblock(block.serialize().hex()), "high-hash")
        assert_equal(node.getbestblockhash(), tip)

        self.log.info("The SAME block with a corrected auxpow is accepted by submitblock")
        self.attach_auxpow(block, ok=True)
        assert_equal(node.submitblock(block.serialize().hex()), None)
        assert_equal(node.getbestblockhash(), block.hash)


if __name__ == '__main__':
    AuxpowInvalidPowTest().main()
