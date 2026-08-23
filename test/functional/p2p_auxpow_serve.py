#!/usr/bin/env python3
# Copyright (c) 2018-2026 Daniel Kraft
# Copyright (c) 2014-2026 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Null-auxpow serialize regression: SERVING a merge-mined (auxpow) block's header/block over EVERY serve path.

Background (the null-auxpow bug)
--------------------------------
CBlockIndex::GetBlockHeader() was DigiByte-stock: it rebuilt an 80-byte header from
the block index with NO auxpow attached. For a merge-mined block that header has
nVersion bit 8 (VERSION_AUXPOW) set but auxpow == nullptr, so the bit-8-keyed
CBlockHeader serializer (src/primitives/block.h) dereferenced a null auxpow -> assert
/ crash whenever the node SERVED such a header. The fix adds GetPureHeader()
(in-memory, never served) + a disk-backed GetBlockHeader(blockman) that re-reads the
auxpow, and a getheaders IsNull guard (net_processing.cpp).

What this test proves -- every serve path that emits a header, exercised directly:
  (1) P2P getheaders reply        (net_processing.cpp ProcessMessage)
  (2) P2P getdata(MSG_BLOCK)      (full block serve)
  (3) RPC getblockheader hex      (rpc/blockchain.cpp)
  (4) REST /rest/headers .bin     (rest.cpp serve loops)
  (5) P2P header ANNOUNCE         (net_processing.cpp SendMessages -- a freshly mined
                                   auxpow block announced to a sendheaders peer)
In each case the served header must carry the auxpow (> 80 bytes, is_auxpow, populated,
round-trips) and the node must NOT crash. Against the pre-fix binary the node asserts on
the first of these (this is the negative control, run separately against a pre-fix build).

Notes
-----
* Argentum ships Dandelion++ ENABLED, but regtest defaults it off (init.cpp parameter
  interaction): the stem embargo delays a submitted transaction's arrival in its own node's
  mempool by design, and regtest exists for tests that submit and immediately observe;
  the tests that need the stem phase turn it on with -dandelion=1. -dandelion=0 here
  restates the default. -rest enables the REST interface for path (4).
* Regtest auxpow (kernel/chainparams.cpp REGTEST): nStartAuxPow=1, nAuxpowChainId=0x005A,
  fStrictChainId=false -- auxpow legal from height 1.
* SHA256D is used so build_auxpow() solves the parent in pure Python AND rehash() of the
  served header hashes via hash256 (no scrypt extension required).
"""

from io import BytesIO
import http.client
import urllib.parse

from test_framework.test_framework import DigiByteTestFramework
from test_framework.messages import (
    CBlockHeader,
    CBlockLocator,
    CInv,
    MSG_BLOCK,
    from_hex,
    hash256,
    msg_getdata,
    msg_getheaders,
    msg_sendheaders,
)
from test_framework.p2p import P2PInterface
from test_framework.util import (
    assert_equal,
    assert_greater_than,
)

# Reuse the tree-resident auxpow builder. The functional runner executes each test
# as a script, so test/functional/ is on sys.path and this sibling import resolves.
from mining_auxpow import build_auxpow

# Regtest nVersion encoding (kernel/chainparams.cpp REGTEST). The registered auxpow
# chain ID 0x5A lives in bits 16-23 and ComputeBlockVersion sets the BIP9 top bit
# (0x20000000). Used by the version-encoding regression guard below.
REGTEST_AUXPOW_CHAINID = 0x5A
VERSIONBITS_TOP_BIT = 0x20000000
VERSION_AUXPOW_FLAG = 1 << 8


class AuxpowServeP2P(P2PInterface):
    """A peer that captures headers (getheaders reply AND block announcements) and
    full blocks served by the node."""

    def __init__(self):
        super().__init__()
        self.last_headers = None
        self.last_block = None

    def on_headers(self, message):
        if message.headers:
            self.last_headers = message.headers

    def on_block(self, message):
        self.last_block = message.block

    def get_headers(self, locator_hashes, hashstop=0):
        self.last_headers = None
        msg = msg_getheaders()
        msg.locator = CBlockLocator()
        msg.locator.vHave = [int(h, 16) for h in locator_hashes]
        msg.hashstop = hashstop
        self.send_message(msg)
        self.wait_until(lambda: self.last_headers is not None, timeout=30)
        return self.last_headers

    def get_block(self, blkhash_hex):
        self.last_block = None
        self.send_message(msg_getdata(inv=[CInv(t=MSG_BLOCK, h=int(blkhash_hex, 16))]))
        self.wait_until(lambda: self.last_block is not None, timeout=30)
        return self.last_block


class AuxpowServeTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # -dandelion=0: restates the regtest default. Regtest turns dandelion off because
        # the stem embargo delays a transaction reaching its own node's mempool, and this
        # test submits and immediately observes; the tests that need the stem phase turn
        # it on with -dandelion=1. -whitelist: don't throttle the peer;
        # -rest: enable the REST interface for the /headers serve-path check.
        self.extra_args = [["-dandelion=0", "-whitelist=127.0.0.1", "-rest"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # The inherited deterministic coinbase WIF carries DigiByte's key prefix,
        # which Argentum rejects; we only need a payout address, so make a fresh wallet.
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    # ---- helpers -----------------------------------------------------------------

    def mine_sha256d_auxpow_block(self, node, addr):
        """Mine ONE SHA256D merge-mined block on top of the tip; return its hash."""
        aux = node.createauxblock(addr, "sha256d")
        assert_equal(node.submitauxblock(aux["hash"], build_auxpow(aux["hash"], aux["target"])), True)
        assert_equal(node.getbestblockhash(), aux["hash"])
        assert (node.getblock(aux["hash"])["version"] & (1 << 8)) != 0  # bit-8 auxpow flag
        return aux["hash"]

    def assert_block_version_wellformed(self, node, blockhash, *, expect_auxpow):
        """Version-encoding regression guard. A mined regtest block's nVersion must keep BOTH the
        BIP9 top bit (0x20000000) AND the registered auxpow chain ID (0x5A in bits
        16-23). The -blockversion override change regressed this: its override branch ran
        UNCONDITIONALLY, and GetBaseVersion()'s 16-bit mask dropped the top bits on
        every regtest block (0x205A.... -> 0x005A....), silently breaking versionbits.
        The fix guards the branch on IsArgSet("-blockversion"). Bit 8 (the auxpow
        flag) must be set iff this is a merge-mined block."""
        version = node.getblock(blockhash)["version"] & 0xffffffff
        assert version & VERSIONBITS_TOP_BIT, f"BIP9 top bit dropped from nVersion 0x{version:08x}"
        assert ((version >> 16) & 0xff) == REGTEST_AUXPOW_CHAINID, \
            f"regtest auxpow chain ID missing from nVersion 0x{version:08x}"
        assert bool(version & VERSION_AUXPOW_FLAG) == expect_auxpow, \
            f"auxpow flag wrong in nVersion 0x{version:08x} (expected auxpow={expect_auxpow})"

    def assert_served_header_is_auxpow(self, served, expect_hash):
        """The decisive invariant: a served wire header for a merge-mined block
        carries the auxpow -- it is > 80 bytes, is_auxpow, has a populated CAuxPow,
        round-trips through the auxpow-aware (de)serializer, and hashes to expect_hash."""
        served.rehash()
        assert_equal(served.hash, expect_hash)
        assert served.is_auxpow(), "served header is missing the auxpow version flag"
        assert served.auxpow is not None, "served header has the flag but no auxpow payload"
        assert_greater_than(len(served.serialize()), 80)
        reparsed = from_hex(CBlockHeader(), served.serialize().hex())
        assert reparsed.is_auxpow(), "round-tripped served header lost the auxpow flag"
        assert reparsed.auxpow is not None, "round-tripped served header lost the auxpow payload"

    def rest_get_header_bin(self, node, blockhash):
        """GET /rest/headers/<hash>.bin?count=1 -> (parsed CBlockHeader, raw byte length)."""
        url = urllib.parse.urlparse(node.url)
        conn = http.client.HTTPConnection(url.hostname, url.port)
        try:
            conn.request("GET", f"/rest/headers/{blockhash}.bin?count=1")
            resp = conn.getresponse()
            assert_equal(resp.status, 200)
            raw = resp.read()
        finally:
            conn.close()
        hdr = CBlockHeader()
        hdr.deserialize(BytesIO(raw))
        return hdr, len(raw)

    # ---- test --------------------------------------------------------------------

    def run_test(self):
        node = self.nodes[0]
        addr = node.getnewaddress()

        # A short native SHA256D chain, then the merge-mined block we will serve.
        self.generatetoaddress(node, 5, addr, 1000000, "sha256d")
        assert_equal(node.getblockcount(), 5)

        # Version-encoding regression guard: a default-mined (no -blockversion) native block keeps
        # the BIP9 top bit + chain ID and does NOT set the auxpow flag.
        self.log.info("mined block nVersion keeps top bit + chain ID (versionbits intact)")
        self.assert_block_version_wellformed(node, node.getbestblockhash(), expect_auxpow=False)

        self.log.info("Mining a SHA256D auxpow block to serve")
        aux_hash = self.mine_sha256d_auxpow_block(node, addr)
        assert_equal(node.getblockcount(), 6)
        # ...and the merge-mined block keeps the same encoding WITH the auxpow flag.
        self.assert_block_version_wellformed(node, aux_hash, expect_auxpow=True)

        peer = node.add_p2p_connection(AuxpowServeP2P())

        # ---- (1) P2P getheaders reply must serve the auxpow header, no crash ----
        self.log.info("(1) P2P getheaders: serves the auxpow header")
        parent_hash = node.getblockhash(5)   # locator at the parent -> auxpow block served
        headers = peer.get_headers([parent_hash])
        served = next((h for h in headers if (h.rehash(), h.hash)[1] == aux_hash), None)
        assert served is not None, "auxpow block header was not served via getheaders"
        self.assert_served_header_is_auxpow(served, aux_hash)

        # ---- (2) P2P getdata(MSG_BLOCK) must serve the full auxpow block ----
        self.log.info("(2) P2P getdata(MSG_BLOCK): serves the full auxpow block")
        blk = peer.get_block(aux_hash)
        blk.rehash()
        assert_equal(blk.hash, aux_hash)
        assert blk.is_auxpow(), "served block is missing the auxpow version flag"
        assert blk.auxpow is not None, "served block has the flag but no auxpow payload"
        assert_greater_than(len(blk.vtx), 0)

        # ---- getblock pow_hash for an auxpow block is the PARENT's PoW hash ----
        # (not the aux header's own hash, which can't meet target). The aux algo is
        # SHA256D, so the parent PoW hash is hash256(parent 80-byte header).
        self.log.info("getblock pow_hash == served parent block's PoW hash")
        parent_powhash = hash256(blk.auxpow.parentBlock.serialize())[::-1].hex()
        assert_equal(node.getblock(aux_hash, 2)["pow_hash"], parent_powhash)

        # ---- (3) RPC getblockheader(verbose=False) hex must serve the auxpow header ----
        self.log.info("(3) RPC getblockheader hex: serves the auxpow header (>160 hex chars)")
        raw_hdr_hex = node.getblockheader(aux_hash, False)
        assert_greater_than(len(raw_hdr_hex), 160)   # 80-byte plain header = 160 hex
        self.assert_served_header_is_auxpow(from_hex(CBlockHeader(), raw_hdr_hex), aux_hash)

        # ---- (4) REST /rest/headers .bin must serve the auxpow header ----
        self.log.info("(4) REST /headers .bin: serves the auxpow header (>80 bytes)")
        rest_hdr, rest_len = self.rest_get_header_bin(node, aux_hash)
        assert_greater_than(rest_len, 80)
        self.assert_served_header_is_auxpow(rest_hdr, aux_hash)

        # ---- (5) ANNOUNCE path: node announces a NEWLY-mined auxpow header to a
        #          sendheaders peer (net_processing.cpp SendMessages, the two
        #          GetBlockHeader/IsNull guards) ----
        self.log.info("(5) P2P announce: node announces a freshly-mined auxpow header")
        peer.send_and_ping(msg_sendheaders())   # become a headers-announcement peer
        peer.last_headers = None
        aux_hash2 = self.mine_sha256d_auxpow_block(node, addr)   # height 7
        peer.wait_until(lambda: peer.last_headers is not None, timeout=30)
        announced = next((h for h in peer.last_headers if (h.rehash(), h.hash)[1] == aux_hash2), None)
        assert announced is not None, "node did not ANNOUNCE the new auxpow block's header"
        self.assert_served_header_is_auxpow(announced, aux_hash2)

        # ---- node survived every serve path ----
        self.log.info("serving node survived all serve paths (no assert/crash)")
        assert_equal(node.getblockcount(), 7)
        assert_equal(node.getbestblockhash(), aux_hash2)


if __name__ == "__main__":
    AuxpowServeTest().main()
