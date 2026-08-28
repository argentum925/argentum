#!/usr/bin/env python3
# Copyright (c) 2018-2021 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the getblockfilter RPC.

The inherited version of this test only asserted that the returned filter was *some* hex
string. That passes for a filter built over the wrong block, over the wrong element set, or
with the wrong GCS parameters -- i.e. for every way the filter index can actually be wrong.

Here every filter the RPC returns is rebuilt independently from block data, following BIP158
and the parameters the node compiles in (src/blockfilter.h: BASIC_FILTER_P = 19,
BASIC_FILTER_M = 784931; src/util/golombrice.h for the coding), and compared byte for byte.
The filter header is likewise recomputed from the filter bytes and the parent's header
(src/index/blockfilterindex.cpp CustomAppend: prev_header is null for height 0), which pins
the chaining the BIP157 cfheaders/cfcheckpt messages depend on.

The stale-chain half of the test is what makes the block lookup load-bearing: each node mines
to its own deterministic address, so a stale block and the active block at the same height
differ in their coinbase output script as well as in the block hash -- the SipHash key. A node
that answered with the active chain's filter for a stale hash would still return valid hex.
"""

from test_framework.blockfilter import (
    bip158_basic_element_hash,
    bip158_relevant_scriptpubkeys,
)
from test_framework.blocktools import COINBASE_MATURITY
from test_framework.messages import (
    CTxOut,
    hash256,
    ser_compact_size,
)
from test_framework.script import CScript, OP_RETURN
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal, assert_greater_than, assert_is_hex_string, assert_raises_rpc_error,
    )
from test_framework.wallet import MiniWallet

FILTER_TYPES = ["basic"]

# src/blockfilter.h
BASIC_FILTER_P = 19
BASIC_FILTER_M = 784931
# src/index/blockfilterindex.cpp: the filter header of height 0 chains onto a null uint256.
NULL_HEADER = "00" * 32


class BitWriter:
    """Most-significant-bit-first bit writer, matching BitStreamWriter in src/streams.h."""
    def __init__(self):
        self.out = bytearray()
        self.buffer = 0
        self.offset = 0

    def write(self, data, nbits):
        # Only the low nbits of data are written, as in BitStreamWriter::Write().
        for i in range(nbits - 1, -1, -1):
            self.buffer |= ((data >> i) & 1) << (7 - self.offset)
            self.offset += 1
            if self.offset == 8:
                self.out.append(self.buffer)
                self.buffer = 0
                self.offset = 0

    def flush(self):
        """Emit the partial byte, zero-padded on the right, as BitStreamWriter::Flush() does."""
        if self.offset > 0:
            self.out.append(self.buffer)
            self.buffer = 0
            self.offset = 0
        return bytes(self.out)


def golomb_rice_encode(writer, P, x):
    """src/util/golombrice.h: q ones, a zero, then the low P bits of x."""
    writer.write((1 << (x >> P)) - 1, x >> P)
    writer.write(0, 1)
    writer.write(x, P)


def bip158_basic_filter(node, block_hash):
    """Rebuild a block's basic filter from block data alone.

    Element selection is BasicFilterElements() in src/blockfilter.cpp: every output script in
    the block except OP_RETURN ones, plus every spent prevout script from the undo data. The
    shared helper drops outputs typed 'nulldata', which is the same set as long as the
    OP_RETURN scripts in the block are push-only -- the ones this test creates are.
    """
    spks = bip158_relevant_scriptpubkeys(node, block_hash)
    n = len(spks)
    writer = BitWriter()
    last = 0
    for value in sorted(bip158_basic_element_hash(spk, n, block_hash) for spk in spks):
        assert 0 <= value < n * BASIC_FILTER_M  # F = N * M
        golomb_rice_encode(writer, BASIC_FILTER_P, value - last)
        last = value
    return (ser_compact_size(n) + writer.flush()).hex(), n


class GetBlockFilterTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 2
        self.extra_args = [["-blockfilterindex"], []]

    def check_filter(self, block_hash, prev_header, min_elements=1):
        """Assert the node's filter and header for block_hash are the derived ones."""
        result = self.nodes[0].getblockfilter(block_hash, "basic")
        assert_is_hex_string(result['filter'])
        assert_is_hex_string(result['header'])

        expected_filter, n = bip158_basic_filter(self.nodes[0], block_hash)
        assert_greater_than(n + 1, min_elements)  # n >= min_elements
        assert_equal(result['filter'], expected_filter)

        # BIP157: header_N = hash256(hash256(filter_N) || header_N-1), all displayed big-endian.
        expected_header = hash256(
            hash256(bytes.fromhex(result['filter'])) + bytes.fromhex(prev_header)[::-1]
        )[::-1].hex()
        assert_equal(result['header'], expected_header)
        return result

    def check_chain(self, hashes, min_elements=1):
        """Walk a chain of blocks from its root, verifying filters and the header chain."""
        prev_header = NULL_HEADER
        for block_hash in hashes:
            prev_header = self.check_filter(block_hash, prev_header, min_elements)['header']
        return prev_header

    def run_test(self):
        node = self.nodes[0]

        # Create two chains by disconnecting nodes 0 & 1, mining, then reconnecting
        self.disconnect_nodes(0, 1)

        self.generate(self.nodes[0], 3, sync_fun=self.no_op)
        self.generate(self.nodes[1], 4, sync_fun=self.no_op)

        assert_equal(node.getblockcount(), 3)
        chain0_hashes = [node.getblockhash(block_height) for block_height in range(4)]

        # Reorg node 0 to a new chain
        self.connect_nodes(0, 1)
        self.sync_blocks()

        assert_equal(node.getblockcount(), 4)
        chain1_hashes = [node.getblockhash(block_height) for block_height in range(4)]

        # The two chains share genesis and diverge after it, so the stale-chain checks below
        # really are checks on different blocks.
        assert_equal(chain0_hashes[0], chain1_hashes[0])
        assert chain0_hashes[1:] != chain1_hashes[1:]

        self.wait_until(lambda: all(i["synced"] for i in node.getindexinfo().values()))

        self.log.info("Filters and filter headers on the active chain are the BIP158 ones")
        self.check_chain(chain1_hashes)

        self.log.info("Filters and filter headers on the stale chain are the stale blocks' own")
        self.check_chain(chain0_hashes)

        # Each node mines to its own address, so the coinbase output script differs between
        # the chains as well as the SipHash key (the block hash). The filters must differ, block
        # by block: that is the property a wrong-block lookup would violate.
        for stale_hash, active_hash in zip(chain0_hashes[1:], chain1_hashes[1:]):
            stale = node.getblockfilter(stale_hash, "basic")
            active = node.getblockfilter(active_hash, "basic")
            assert_equal(len(stale['filter']), len(active['filter']))
            assert stale['filter'] != active['filter'], "stale and active filters collided"
            assert stale['header'] != active['header'], "stale and active headers collided"

        self.log.info("A block with spends, several output types and an OP_RETURN")
        # The coinbase-only blocks above give a single-element filter, which cannot show
        # whether the node picks the right elements. This block carries: spent prevout scripts
        # (from undo data), several distinct output scripts, and an OP_RETURN that BIP158
        # requires be excluded. Any deviation moves the encoded bytes.
        wallet = MiniWallet(node)
        self.generatetodescriptor(node, COINBASE_MATURITY + 1, wallet.get_descriptor())
        wallet.rescan_utxos()

        wallet.send_self_transfer(from_node=node)
        wallet.send_self_transfer(from_node=node)
        # A push-only OP_RETURN output, which must NOT appear in the filter.
        tx = wallet.create_self_transfer(fee_rate=0)["tx"]
        tx.vout[0].nValue -= 1000000
        tx.vout.append(CTxOut(0, CScript([OP_RETURN, b'argentum getblockfilter'])))
        wallet.sendrawtransaction(from_node=node, tx_hex=tx.serialize().hex())

        rich_hash = self.generate(node, 1)[0]
        block = node.getblock(rich_hash, 2)
        assert_equal(len(block['tx']), 4)
        assert any(o['scriptPubKey']['type'] == 'nulldata'
                   for t in block['tx'] for o in t['vout']), "no OP_RETURN output in block"
        self.wait_until(lambda: all(i["synced"] for i in node.getindexinfo().values()))

        # >= 2 elements: the coinbase script plus at least one spent/created script, so the
        # Golomb-Rice delta encoding is genuinely exercised rather than a single value.
        rich = self.check_filter(rich_hash, node.getblockfilter(
            node.getblock(rich_hash)['previousblockhash'], "basic")['header'], min_elements=2)
        assert_greater_than(len(rich['filter']), 2)

        # Test getblockfilter with unknown block
        bad_block_hash = "0123456789abcdef" * 4
        assert_raises_rpc_error(-5, "Block not found", node.getblockfilter, bad_block_hash, "basic")

        # Test getblockfilter with undefined filter type
        genesis_hash = node.getblockhash(0)
        assert_raises_rpc_error(-5, "Unknown filtertype", node.getblockfilter, genesis_hash, "unknown")

        # Test getblockfilter fails on node without compact block filter index
        self.restart_node(0, extra_args=["-blockfilterindex=0"])
        for filter_type in FILTER_TYPES:
            assert_raises_rpc_error(-1, "Index is not enabled for filtertype {}".format(filter_type),
                                    node.getblockfilter, genesis_hash, filter_type)

if __name__ == '__main__':
    GetBlockFilterTest().main()
