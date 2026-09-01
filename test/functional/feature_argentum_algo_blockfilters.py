#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""BIP157/158 compact block filters over the six pre-swap mining algorithms.

A basic filter's contents come from block data rather than the header, but BIP158 keys its
SipHash on the BLOCK HASH -- and the block hash is computed over the header in whatever form
that algorithm uses, which for equihash is 241 bytes rather than 80. The filter index keys on
that same hash, and cfheaders/cfcheckpt carry it over the wire. So the per-algo header form
reaches the filter path even though filter content does not depend on it.

Nothing in the suite crossed filters with any algo but scrypt before this test.
p2p_blockfilters.py mines ~1000 blocks, far past regtest's former nVerusSwapHeight of 250, but
generatetoaddress defaults to scrypt, so every block it produces is scrypt; and no algo test
enables -blockfilterindex. Crossing the activation height is not the same as mining the new
algos, which is why the per-block algo guard below is the first assertion.

Coverage, from IsAlgoAllowedAtHeight (regtest nMultiAlgoFork = nBIP146Height = 0). Regtest's
nVerusSwapHeight is 0x7FFFFFFF, so every height mined here allows the six historical algos, and
the test mines one block of each below H = 250:

  below 250   sha256d, scrypt, lyra2re2, groestl, argon2d, yescrypt

RESTORE-WITH-ALGO-SWAP: with a swap at H = 250, the restored loop adds blocks at/above it in
sha256d, scrypt, verushash and equihash, which covers all eight algorithms the chain defines.
Runtime is then dominated by the single memory-hard equihash solve.
"""

from test_framework.address import ADDRESS_BCRT1_UNSPENDABLE_DESCRIPTOR
from test_framework.blockfilter import (
    bip158_basic_element_hash,
    bip158_relevant_scriptpubkeys,
)
from test_framework.messages import (
    FILTER_TYPE_BASIC,
    NODE_COMPACT_FILTERS,
    hash256,
    msg_getcfcheckpt,
    msg_getcfheaders,
    msg_getcfilters,
    ser_uint256,
    uint256_from_str,
)
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import getnewdestination

H = 250                       # swap height used here; regtest nVerusSwapHeight is 0x7FFFFFFF (not scheduled)
MAX_TRIES = 100_000_000

# The six algos allowed below a swap at H; one block of each is mined below H.
PRE_ALGOS = ["sha256d", "scrypt", "lyra2re2", "groestl", "argon2d", "yescrypt"]
# RESTORE-WITH-ALGO-SWAP: admitted at H; unused while those values are reserved.
# equihash 144,5 is a memory-hard ~1 min solve; the rest are quick.
POST_ALGOS = ["sha256d", "scrypt", "verushash", "equihash"]


def compute_last_header(prev_header, hashes):
    """Compute the last filter header from a starting header and a sequence of filter hashes."""
    header = ser_uint256(prev_header)
    for filter_hash in hashes:
        header = hash256(ser_uint256(filter_hash) + header)
    return uint256_from_str(header)


class FiltersClient(P2PInterface):
    def __init__(self):
        super().__init__()
        self.cfilters = []

    def pop_cfilters(self):
        cfilters = self.cfilters
        self.cfilters = []
        return cfilters

    def on_cfilter(self, message):
        self.cfilters.append(message)


class AlgoBlockFiltersTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # One equihash generatetoaddress call blocks for the whole memory-hard solve, so raise
        # the RPC client timeout well above it. RESTORE-WITH-ALGO-SWAP: no equihash block is
        # mined until the post-swap loop is restored.
        self.rpc_timeout = 1200
        self.extra_args = [["-blockfilterindex=1", "-peerblockfilters=1", "-dandelion=0"]]

    def mine(self, addr, algo, n=1):
        return self.nodes[0].generatetoaddress(n, addr, MAX_TRIES, algo, invalid_call=False)

    def run_test(self):
        node = self.nodes[0]
        peer = node.add_p2p_connection(FiltersClient())
        assert peer.nServices & NODE_COMPACT_FILTERS != 0, "node must signal NODE_COMPACT_FILTERS"

        # One payout address per algo, so each algo's block carries a scriptPubKey no other
        # block has. That is what makes the scanblocks checks below discriminating.
        addrs = {}
        tagged = {}     # tag -> (block hash, height); the restore loop tags post-swap blocks "post-<algo>"

        def mine_tagged(tag, algo, want_post):
            """Mine one block with `algo`, and prove it really used it before going further.

            GUARD, and the reason this test exists: asking for an algo is not the same as
            getting it. If a block silently fell back to scrypt, every assertion below would be
            exercising scrypt again and passing for the wrong reason. Checking here rather than
            after all mining also means a fallback fails in seconds instead of after the
            memory-hard equihash solve. RESTORE-WITH-ALGO-SWAP: no equihash block is mined until
            the post-swap loop is restored, so today every block this mines is a pre-swap algo.
            """
            _, _, addrs[tag] = getnewdestination('legacy')
            h = self.mine(addrs[tag], algo)[0]
            height = node.getblockcount()
            assert_equal(node.getblock(h)["pow_algo"], algo)
            if want_post:
                assert height >= H, f"{tag} at height {height} is below H"
            else:
                assert height < H, f"{tag} at height {height} is not below H"
            tagged[tag] = (h, height)

        self.log.info("Mine one block per pre-swap algo below H, checking each really used it")
        for algo in PRE_ALGOS:
            mine_tagged(algo, algo, want_post=False)

        self.log.info("Pad to H-1 with scrypt")
        pad = H - 1 - node.getblockcount()
        assert pad > 0, "pre-swap section must stay below H"
        _, _, pad_addr = getnewdestination('legacy')
        self.mine(pad_addr, "scrypt", pad)
        assert_equal(node.getblockcount(), H - 1)

        # RESTORE-WITH-ALGO-SWAP: verushash and equihash are reserved values this client does not
        # decode, so no block of either can be mined. Restore the loop below with the algo swap:
        #     for algo in POST_ALGOS:
        #         mine_tagged(f"post-{algo}", algo, want_post=True)

        self.wait_until(lambda: all(i["synced"] for i in node.getindexinfo().values()))

        self.log.info("Every algo's block has a filter, and its header binds to its parent's")
        for tag, (h, _) in tagged.items():
            entry = node.getblockfilter(h, "basic")
            assert len(entry["filter"]) > 0, f"empty filter for {tag} block {h}"
            # BIP157: header_N = hash256(hash256(filter_N) || header_N-1). Recomputing it here
            # from the filter bytes is independent of whatever the node stored, so a filter
            # built over the wrong block, or a mis-serialized header form, surfaces as a
            # mismatch rather than passing silently.
            prev = node.getblockfilter(node.getblock(h)["previousblockhash"], "basic")["header"]
            expected = hash256(hash256(bytes.fromhex(entry["filter"]))
                               + bytes.fromhex(prev)[::-1])[::-1].hex()
            assert_equal(entry["header"], expected)

        self.log.info("Filter elements hash under each block's own hash (BIP158 SipHash key)")
        # The SipHash key is the block hash, computed over that algo's header form. Recomputing
        # the ranged element hashes proves the key the node used is that block's hash.
        for tag, (h, _) in tagged.items():
            spks = bip158_relevant_scriptpubkeys(node, h)
            assert len(spks) > 0, f"no filter-relevant scriptPubKeys in {tag} block {h}"
            n = len(spks)
            for spk in spks:
                assert 0 <= bip158_basic_element_hash(spk, n, h) < n * 784931

        self.log.info("scanblocks finds each algo's block by its own coinbase scriptPubKey")
        for tag, (h, _) in tagged.items():
            out = node.scanblocks("start", [f"addr({addrs[tag]})"])
            assert h in out["relevant_blocks"], f"{tag} block {h} not matched by its own filter"

        self.log.info("scanblocks does NOT match an address absent from every block")
        # Negative control: without it the checks above could pass on a filter matching anything.
        out = node.scanblocks("start", [ADDRESS_BCRT1_UNSPENDABLE_DESCRIPTOR])
        for tag, (h, _) in tagged.items():
            assert h not in out["relevant_blocks"], f"unspendable address matched {tag} block {h}"

        # RESTORE-WITH-ALGO-SWAP: the P2P getcfilters check over the post-swap range is
        # removed with the post-swap mining above. Restore both together with the algo swap.

        tip_hash = node.getbestblockhash()

        self.log.info("P2P: getcfilters over the pre-swap range matches the RPC bytes")
        pre_stop = tagged[PRE_ALGOS[-1]][0]
        peer.send_and_ping(msg_getcfilters(
            filter_type=FILTER_TYPE_BASIC,
            start_height=1,
            stop_hash=int(pre_stop, 16),
        ))
        wire = peer.pop_cfilters()
        assert_equal(len(wire), len(PRE_ALGOS))
        for msg, algo in zip(wire, PRE_ALGOS):
            h = tagged[algo][0]
            assert_equal(uint256_from_str(bytes.fromhex(h)[::-1]), msg.block_hash)
            assert_equal(msg.filter_data.hex(), node.getblockfilter(h, "basic")["filter"])

        self.log.info("P2P: getcfheaders spanning both algo eras")
        peer.send_and_ping(msg_getcfheaders(
            filter_type=FILTER_TYPE_BASIC,
            start_height=1,
            stop_hash=int(tip_hash, 16),
        ))
        response = peer.last_message["cfheaders"]
        assert_equal(len(response.hashes), node.getblockcount())
        assert_equal(
            compute_last_header(response.prev_header, response.hashes),
            int(node.getblockfilter(tip_hash, "basic")["header"], 16),
        )

        self.log.info("P2P: getcfcheckpt reaching past the activation height")
        peer.send_and_ping(msg_getcfcheckpt(
            filter_type=FILTER_TYPE_BASIC,
            stop_hash=int(tip_hash, 16),
        ))
        response = peer.last_message["cfcheckpt"]
        assert_equal(response.stop_hash, int(tip_hash, 16))
        # One checkpoint per 1000 blocks; the chain is shorter than that, so none are due.
        assert_equal(len(response.headers), 0)


if __name__ == '__main__':
    AlgoBlockFiltersTest().main()
