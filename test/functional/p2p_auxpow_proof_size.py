#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A header whose merge-mining proof is over 10,000,000 bytes is refused, from any peer.

A proof weighs four times against the block weight limit, so no valid block carries one over MAX_BLOCK_WEIGHT /
WITNESS_SCALE_FACTOR bytes. A block's hash does not cover its proof, so the refusal must leave the hash alone: the same
header is taken afterwards with another proof.

For a headers message from a peer the node chose (new and legacy version), a headers message from a peer that
connected to the node, a cmpctblock and a block:

- One byte over the limit: the message is refused, the header stays unknown and the peer is disconnected.
- The same header with a small proof, from another peer: accepted.

For headers messages also:

- A proof of exactly the limit: accepted.
- From a chosen peer, a proof larger than any other peer's message may be: refused.
"""
from io import BytesIO

from test_framework.authproxy import JSONRPCException
from test_framework.messages import (
    CAuxPow,
    CBlockHeader,
    HeaderAndShortIDs,
    msg_block,
    msg_cmpctblock,
    msg_headers,
    uint256_from_compact,
)
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AuxpowInvalidPowTest
from p2p_headers_size_limit import LEGACY_PROTO_VERSION, SIZE_HEADERS_LIMIT_VERSION, SizeLimitPeer

MAX_PROOF_SIZE = 40_000_000 // 4   # MAX_BLOCK_WEIGHT / WITNESS_SCALE_FACTOR
MAX_UNASKED_MESSAGE_LENGTH = 10 << 20
PROBE = 1 << 16                    # a padding long enough for the script's length to take its longest form


class ProofSizeTest(DigiByteTestFramework):
    create_auxpow_block = AuxpowInvalidPowTest.create_auxpow_block

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [["-debug=net"]]

    def new_block(self):
        """A block on the tip that the node has not seen: each call gives another hash."""
        block = self.create_auxpow_block(self.nodes[0])
        self.blocks_made += 1
        block.nNonce = self.blocks_made
        block.rehash()
        return block

    def build_proof(self, block, padding):
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        proof = CAuxPow()
        proof.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, padding=padding))))
        return proof

    def attach_proof(self, block, size=None):
        """Attach a valid proof of exactly this many bytes, or the smallest one."""
        if size is None:
            block.auxpow = self.build_proof(block, 0)
            return
        rest = len(self.build_proof(block, PROBE).serialize()) - PROBE
        block.auxpow = self.build_proof(block, size - rest)
        assert_equal(len(block.auxpow.serialize()), size)

    def known(self, block):
        try:
            self.nodes[0].getblockheader(block.hash)
            return True
        except JSONRPCException as e:
            assert_equal(e.error["message"], "Block not found")
            return False

    def chosen_peer(self, version):
        self.outbound += 1
        return self.nodes[0].add_outbound_p2p_connection(SizeLimitPeer(version), p2p_idx=self.outbound)

    def inbound_peer(self):
        return self.nodes[0].add_p2p_connection(P2PInterface())

    def check_refused(self, peer, message, block):
        size = len(block.auxpow.serialize())
        assert size > MAX_PROOF_SIZE
        peer.send_message(message)
        self.wait_until(lambda: not peer.is_connected or self.known(block), timeout=120)
        assert not self.known(block), f"a header with a proof of {size} bytes was accepted"
        peer.wait_for_disconnect()
        assert not self.known(block)

    def check_accepted(self, peer, message, block):
        peer.send_and_ping(message, timeout=120)
        assert self.known(block), f"a header with a proof of {len(block.auxpow.serialize())} bytes was refused"
        assert peer.is_connected

    def headers(self, block):
        return msg_headers([CBlockHeader(block)])

    def compact(self, block):
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, prefill_list=[0], use_witness=True)
        return msg_cmpctblock(compact.to_p2p())

    def check_path(self, name, make_peer, make_message, *, exact_limit):
        self.log.info(f"{name}: one byte over the limit is refused, then the same header is taken with a small proof")
        block = self.new_block()
        self.attach_proof(block, MAX_PROOF_SIZE + 1)
        message = make_message(block)
        assert len(message.serialize()) < MAX_UNASKED_MESSAGE_LENGTH  # the limit refuses it, not the message's size
        self.check_refused(make_peer(), message, block)
        self.attach_proof(block)
        self.check_accepted(make_peer(), make_message(block), block)

        if exact_limit:
            self.log.info(f"{name}: a proof of exactly the limit is accepted")
            at_limit = self.new_block()
            self.attach_proof(at_limit, MAX_PROOF_SIZE)
            self.check_accepted(make_peer(), make_message(at_limit), at_limit)
        return block

    def run_test(self):
        node = self.nodes[0]
        self.blocks_made = 0
        self.outbound = 0
        self.generate(node, 1)  # move off genesis and out of the initial download

        for name, version in [("headers from a chosen new peer", SIZE_HEADERS_LIMIT_VERSION),
                              ("headers from a chosen legacy peer", LEGACY_PROTO_VERSION)]:
            self.check_path(name, lambda: self.chosen_peer(version), self.headers, exact_limit=True)

            self.log.info(f"{name}: a proof larger than another peer's message may be is refused")
            block = self.new_block()
            self.attach_proof(block, MAX_UNASKED_MESSAGE_LENGTH + (1 << 20))
            self.check_refused(self.chosen_peer(version), self.headers(block), block)

        self.check_path("headers from a peer that connected", self.inbound_peer, self.headers, exact_limit=True)
        # A block cannot hold a proof of exactly the limit: its other bytes weigh too.
        self.check_path("cmpctblock", self.inbound_peer, self.compact, exact_limit=False)
        # A block message is refused by the block size limit, which is older than the proof limit and covers this case
        # alone: the header must stay unknown here too.
        block = self.check_path("block", self.inbound_peer, msg_block, exact_limit=False)
        # That path ends with a whole valid block: the hash refused before is now the tip.
        assert_equal(node.getbestblockhash(), block.hash)


if __name__ == '__main__':
    ProofSizeTest().main()
