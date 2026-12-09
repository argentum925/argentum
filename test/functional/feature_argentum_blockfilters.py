#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Block filters (BIP 157/158) on argentum's own blocks: merge-mined blocks and every mining algorithm.

A block's hash covers its header only, not its merge-mining proof, and BIP 158 keys a filter on the block hash. This
test builds the expected basic filter in Python from the block's own transactions (outputs, and the scripts the inputs
spend) and the block hash, encodes it as BIP 158 says, and compares it with what the node serves:

- For a merge-mined block of each merge-mining algorithm (sha256d, scrypt): the filter and its header from RPC
  getblockfilter, REST /blockfilter and /blockfilterheaders, and P2P getcfilters / getcfheaders. The scrypt block is
  at height 1000, so getcfcheckpt returns its filter header as the first checkpoint.
- Controls: the same elements keyed on another hash, or with one element left out, give another filter.
- A wallet restored from a backup finds, by the fast rescan through the filters, a payment in a block of each
  algorithm this chain allows at these heights (sha256d, scrypt, lyra2re2, groestl, argon2d, yescrypt) and in both
  merge-mined blocks, and inspects no block that pays it nothing.
"""
from io import BytesIO
import http.client
import urllib.parse

from test_framework.blockfilter import bip158_basic_element_hash
from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import (
    BLOCK_VERSION_AUXPOW,
    CAuxPow,
    CTxOut,
    FILTER_TYPE_BASIC,
    hash256,
    msg_block,
    msg_cfilter,
    msg_getcfcheckpt,
    msg_getcfheaders,
    msg_getcfilters,
    ser_compact_size,
    uint256_from_compact,
    uint256_from_str,
)
from test_framework.p2p import P2PInterface
from test_framework.script import CScript, hash160, OP_CHECKSIG, OP_DUP, OP_EQUALVERIFY, OP_HASH160, OP_RETURN
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet, MiniWalletMode

from mining_auxpow import build_auxpow

BASIC_FILTER_P = 19
# Regtest nVersion of a hand-built merge-mined block: BIP9 top bits, the auxpow chain ID 0x5A in bits 16-23, the
# auxpow flag, and the algorithm value in bits 9-11 (src/primitives/pureheader.h: scrypt 0, sha256d 1).
VERSION_BASE = 0x20000000 | (0x5A << 16) | BLOCK_VERSION_AUXPOW
MERGE_MINED_VERSION = {"sha256d": VERSION_BASE | (1 << 9), "scrypt": VERSION_BASE}
# IsAlgoAllowedAtHeight (src/validation.cpp) below regtest's nVerusSwapHeight, with nMultiAlgoFork = nBIP146Height = 0.
ALGOS = ["sha256d", "scrypt", "lyra2re2", "groestl", "argon2d", "yescrypt"]
MAX_TRIES = 100_000_000
CFCHECKPT_INTERVAL = 1000
KEYPOOL_SIZE = 100


def gcs_basic_filter(elements, block_hash):
    """BIP 158 basic filter: N as CompactSize, then the sorted hashed values' deltas Golomb-Rice coded with P = 19."""
    n = len(elements)
    out = ser_compact_size(n)
    if n == 0:
        return out
    bits = []
    last = 0
    for value in sorted(bip158_basic_element_hash(e, n, block_hash) for e in elements):
        delta = value - last
        last = value
        bits += [1] * (delta >> BASIC_FILTER_P) + [0]
        bits += [(delta >> (BASIC_FILTER_P - 1 - i)) & 1 for i in range(BASIC_FILTER_P)]
    bits += [0] * (-len(bits) % 8)
    return out + bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def filter_header(filter_bytes, prev_header_hex):
    """BIP 157: double-SHA256 of the filter's hash and the previous filter header, in RPC byte order."""
    return hash256(hash256(filter_bytes) + bytes.fromhex(prev_header_hex)[::-1])[::-1].hex()


def p2pkh_script(tag):
    return CScript([OP_DUP, OP_HASH160, hash160(tag), OP_EQUALVERIFY, OP_CHECKSIG])


class FiltersClient(P2PInterface):
    def __init__(self):
        super().__init__()
        self.cfilters = []

    def on_cfilter(self, message):
        self.cfilters.append(message)


class ArgentumBlockFiltersTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser, legacy=False)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [["-blockfilterindex=1", "-peerblockfilters=1", "-rest", "-dandelion=0",
                            f"-keypool={KEYPOOL_SIZE}",
                            # arg: fee floors the MiniWallet sends below are written for (as wallet_fast_rescan.py)
                            "-minrelaytxfee=0.00001", "-incrementalrelayfee=0.00001", "-dustrelayfee=0.00001",
                            "-blockmintxfee=0.00001", "-mintxfee=0.00001"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()
        self.skip_if_no_sqlite()

    def rest(self, uri):
        url = urllib.parse.urlparse(self.nodes[0].url)
        conn = http.client.HTTPConnection(url.hostname, url.port)
        conn.request("GET", "/rest" + uri)
        resp = conn.getresponse()
        assert_equal(resp.status, 200)
        return resp.read()

    def merge_mined_block(self, algo, payee_spk):
        """A merge-mined block on the tip with a coinbase and one spend: its block, and the filter's expected elements."""
        node = self.nodes[0]
        tip = node.getblock(node.getbestblockhash())
        utxo = self.raw_wallet.get_utxo()
        tx = self.raw_wallet.create_self_transfer(utxo_to_spend=utxo)["tx"]
        tx.vout[0].scriptPubKey = payee_spk
        tx.vout.append(CTxOut(0, CScript([OP_RETURN, b"not in a filter"])))
        tx.rehash()
        coinbase_spk = p2pkh_script(f"coinbase {algo}".encode())
        block = create_block(int(tip["hash"], 16), create_coinbase(tip["height"] + 1, script_pubkey=coinbase_spk, nValue=1),
                             tip["time"] + 1, version=MERGE_MINED_VERSION[algo], txlist=[tx])
        block.rehash()
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, algo=algo))))
        # Outputs that are not OP_RETURN, and the script the spend's input spends (the raw wallet's).
        elements = {bytes(coinbase_spk), bytes(payee_spk), self.raw_wallet.get_scriptPubKey()}
        return block, elements

    def check_served_filter(self, block, height, elements, peer):
        node = self.nodes[0]
        expected = gcs_basic_filter(elements, block.hash)
        prev_header = node.getblockfilter(node.getblockheader(block.hash)["previousblockhash"])["header"]
        expected_header = filter_header(expected, prev_header)

        rpc = node.getblockfilter(block.hash, "basic")
        assert_equal(rpc["filter"], expected.hex())
        assert_equal(rpc["header"], expected_header)

        served = msg_cfilter()
        served.deserialize(BytesIO(self.rest(f"/blockfilter/basic/{block.hash}.bin")))
        assert_equal(served.block_hash, block.sha256)
        assert_equal(served.filter_data, expected)
        rest_headers = self.rest(f"/blockfilterheaders/basic/{block.hash}.hex?count=1").decode().strip()
        assert_equal(rest_headers, bytes.fromhex(expected_header)[::-1].hex())

        peer.send_and_ping(msg_getcfilters(filter_type=FILTER_TYPE_BASIC, start_height=height, stop_hash=block.sha256))
        assert_equal(len(peer.cfilters), 1)
        wire = peer.cfilters.pop()
        assert_equal(wire.block_hash, block.sha256)
        assert_equal(wire.filter_data, expected)

        peer.send_and_ping(msg_getcfheaders(filter_type=FILTER_TYPE_BASIC, start_height=height, stop_hash=block.sha256))
        cfheaders = peer.last_message["cfheaders"]
        assert_equal(cfheaders.stop_hash, block.sha256)
        assert_equal(cfheaders.prev_header, int(prev_header, 16))
        assert_equal(cfheaders.hashes, [uint256_from_str(hash256(expected))])

        # Controls: the encoder tells keys and element sets apart, so the matches above are not by chance.
        assert gcs_basic_filter(elements, "%064x" % block.hashPrevBlock) != expected
        assert gcs_basic_filter(elements - {self.raw_wallet.get_scriptPubKey()}, block.hash) != expected
        return expected_header

    def run_test(self):
        node = self.nodes[0]
        self.raw_wallet = MiniWallet(node, mode=MiniWalletMode.RAW_OP_TRUE)
        wallet = MiniWallet(node)
        # Mature coins for both: the MiniWallet's from heights 1-60, the raw wallet's from 61-120 (maturity 100).
        self.generate(wallet, 60)
        self.generate(self.raw_wallet, 60)
        self.generate(wallet, 100)
        peer = node.add_p2p_connection(FiltersClient())

        self.log.info("Create a descriptor wallet and back it up before it is paid")
        node.createwallet(wallet_name="filters", descriptors=True)
        w = node.get_wallet_rpc("filters")
        backup = node.datadir_path / "filters.bak"
        w.backupwallet(backup)
        paid = {}   # block hash -> txid paying the wallet

        self.log.info("A wallet payment in a block of each algorithm")
        payer = p2pkh_script(b"no wallet")
        for algo in ALGOS:
            txid = wallet.send_to(from_node=node, scriptPubKey=bytes.fromhex(w.getaddressinfo(w.getnewaddress())["scriptPubKey"]),
                                  amount=10000, fee=15000)["txid"]
            h = node.generatetodescriptor(1, f"raw({payer.hex()})", MAX_TRIES, algo, invalid_call=False)[0]
            assert_equal(node.getblock(h)["pow_algo"], algo)
            assert txid in node.getblock(h)["tx"]
            paid[h] = txid
        unpaid = self.generate(wallet, 1)[0]   # a block that pays the wallet nothing
        wallet.rescan_utxos()

        for algo, height in (("sha256d", None), ("scrypt", CFCHECKPT_INTERVAL)):
            if height is not None:
                self.generate(self.raw_wallet, height - 1 - node.getblockcount())
            payee = bytes.fromhex(w.getaddressinfo(w.getnewaddress())["scriptPubKey"])
            block, elements = self.merge_mined_block(algo, CScript(payee))
            self.log.info(f"A merge-mined {algo} block at height {node.getblockcount() + 1}, sent over P2P")
            peer.send_and_ping(msg_block(block))
            assert_equal(node.getbestblockhash(), block.hash)
            assert_equal(node.getblock(block.hash)["pow_algo"], algo)
            assert "auxpow" in node.getblock(block.hash)
            paid[block.hash] = block.vtx[1].hash
            self.wait_until(lambda: node.getindexinfo()["basic block filter index"]["synced"])
            height_now = node.getblockcount()
            self.log.info("Its filter from RPC, REST and P2P equals the filter built here")
            header = self.check_served_filter(block, height_now, elements, peer)
            if height is not None:
                assert_equal(height_now, CFCHECKPT_INTERVAL)
                self.log.info("getcfcheckpt: the first checkpoint is that block's filter header")
                peer.send_and_ping(msg_getcfcheckpt(filter_type=FILTER_TYPE_BASIC, stop_hash=block.sha256))
                checkpoints = peer.last_message["cfcheckpt"]
                assert_equal(checkpoints.stop_hash, block.sha256)
                assert_equal(checkpoints.headers, [int(header, 16)])

        self.log.info("Restore the backup: the fast rescan finds every payment, and inspects no unpaid block")
        expected_msgs = ["fast variant using block filters"]
        for h in paid:
            expected_msgs.append(f"Fast rescan: inspect block {node.getblockheader(h)['height']} [{h}] (filter matched)")
        unexpected = [f"[{unpaid}] (filter matched)"]
        with node.assert_debug_log(expected_msgs, unexpected_msgs=unexpected, timeout=60):
            node.restorewallet("restored", backup)
        found = {t["txid"] for t in node.get_wallet_rpc("restored").listtransactions("*", 1000)}
        assert_equal(found, set(paid.values()))
        assert_equal(len(paid), len(ALGOS) + 2)


if __name__ == '__main__':
    ArgentumBlockFiltersTest().main()
