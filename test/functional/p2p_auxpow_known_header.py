#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A merge-mined block's proof is checked for work when the block arrives, even if its header is known.

A block's hash does not commit to its merge-mining proof, so a block can arrive with a different proof
from the one its header came with. Such a block must be refused, the peer punished, and the block not
marked invalid: the same hash with a good proof is still the real block.

- Over P2P, as a full block, as a compact block, and as a compact block whose missing transaction comes by blocktxn,
  and by submitblock: refused, then accepted with the good proof.
- What the node stores and serves is the good proof: a fresh node syncs from it, and -reindex keeps the chain.
- A witness in a proof's coinbase is covered by nothing, so it is dropped on reading: the block is taken and
  stored without it, whatever its size, and it cannot make the block too heavy.
- A block over the weight limit only because of its proof is refused without marking its hash: the same hash
  with a lighter proof is still the real block. One over the limit by its own transactions is marked.
- Inside the historical PoW window, at its first and last heights, a proof valid only under sha256d passes,
  as the header check allows, and one valid under neither algorithm does not. One height above it, a proof valid
  only under sha256d does not pass. These need the digibyte_scrypt extension; the rest does not.
"""
from io import BytesIO

from test_framework.blocktools import add_witness_commitment, create_block, create_coinbase
from test_framework.messages import (
    BLOCK_VERSION_AUXPOW,
    BlockTransactions,
    CAuxPow,
    CBlockHeader,
    COutPoint,
    CTransaction,
    CTxIn,
    CTxInWitness,
    CTxOut,
    HeaderAndShortIDs,
    digibyte_scrypt,
    hash256,
    msg_block,
    msg_blocktxn,
    msg_cmpctblock,
    msg_headers,
    uint256_from_compact,
    uint256_from_str,
)
from test_framework.p2p import P2PInterface
from test_framework.script import CScript, OP_2, OP_RETURN, OP_TRUE
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AUXPOW_BLOCK_VERSION, AuxpowInvalidPowTest, REGTEST_AUXPOW_CHAINID, VERSIONBITS_TOP_BIT

WINDOW_END = 12
SCRYPT_AUXPOW_VERSION = VERSIONBITS_TOP_BIT | (REGTEST_AUXPOW_CHAINID << 16) | BLOCK_VERSION_AUXPOW
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"  # a slow disconnect is not enough: a peer left unpunished is asked again and times out


class RawBlock:
    msgtype = b"block"

    def __init__(self, data):
        self.data = data

    def serialize(self):
        return self.data


def with_witness_in_proof(block, witness_len):
    """The block's bytes, with a witness of that many bytes added to its proof's coinbase."""
    proof = block.auxpow.serialize()
    whole = block.serialize()
    assert_equal(whole[80:80 + len(proof)], proof)
    coinbase = block.auxpow.coinbaseTx
    plain = coinbase.serialize_without_witness()
    assert proof.startswith(plain)
    coinbase.wit.vtxinwit = [CTxInWitness()]
    coinbase.wit.vtxinwit[0].scriptWitness.stack = [bytes(witness_len)]
    fat = coinbase.serialize_with_witness()
    coinbase.wit.vtxinwit = []
    return whole[:80] + fat + proof[len(plain):] + whole[80 + len(proof):]


class AuxpowKnownHeaderTest(DigiByteTestFramework):
    create_auxpow_block = AuxpowInvalidPowTest.create_auxpow_block
    attach_auxpow = AuxpowInvalidPowTest.attach_auxpow

    def set_test_params(self):
        self.num_nodes = 3
        self.setup_clean_chain = True
        self.extra_args = [[], [], ["-powwindowstart=1", f"-powwindowend={WINDOW_END}"]]

    def setup_network(self):
        self.setup_nodes()

    def announce(self, node, block, proof, supports_v2_p2p=None):
        """A new peer sends the header with this proof. The node asks that peer for the block."""
        peer = node.add_p2p_connection(P2PInterface(), supports_v2_p2p=supports_v2_p2p)
        peer.sync_with_ping()
        header = CBlockHeader(block)
        header.auxpow = proof
        peer.send_message(msg_headers([header]))
        peer.wait_for_getdata([block.sha256], timeout=30)
        return peer

    def good_and_bad(self, node):
        block = self.create_auxpow_block(node)
        self.attach_auxpow(block, ok=False)
        bad = block.auxpow
        self.attach_auxpow(block, ok=True)
        return block, block.auxpow, bad

    def full_block_arm(self, node):
        self.log.info("Control: header and block with the same good proof")
        block, good, _ = self.good_and_bad(node)
        peer = self.announce(node, block, good)
        peer.send_message(msg_block(block))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

        self.log.info("Header with a good proof, block with a bad one: refused, and the peer is cut off")
        tip = node.getbestblockhash()
        block, good, bad = self.good_and_bad(node)
        peer = self.announce(node, block, good)
        block.auxpow = bad
        with node.assert_debug_log(["high-hash", PUNISHED]):
            peer.send_message(msg_block(block))
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), tip)
        self.check_not_marked_invalid(node, block.hash)

        self.log.info("The same hash with the good proof, from another peer, is the real block")
        block.auxpow = good
        peer = self.announce(node, block, good)
        peer.send_message(msg_block(block))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        assert_equal(node.getblock(block.hash, 0), block.serialize().hex())
        node.disconnect_p2ps()

    def compact_block_arm(self, node):
        self.log.info("Header with a good proof, compact block with a bad one: refused, and the peer is cut off")
        tip = node.getbestblockhash()
        block, good, bad = self.good_and_bad(node)
        peer = self.announce(node, block, good)
        block.auxpow = bad
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=False)
        compact.header.auxpow = bad
        with node.assert_debug_log(["high-hash", PUNISHED]):
            peer.send_message(msg_cmpctblock(compact.to_p2p()))
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), tip)
        self.check_not_marked_invalid(node, block.hash)

        block.auxpow = good
        peer = self.announce(node, block, good)
        peer.send_message(msg_block(block))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

    def submitblock_arm(self, node):
        self.log.info("Header known, submitblock with a bad proof: refused; with the good proof: accepted")
        tip = node.getbestblockhash()
        block, good, bad = self.good_and_bad(node)
        self.announce(node, block, good)
        node.disconnect_p2ps()
        block.auxpow = bad
        assert_equal(node.submitblock(block.serialize().hex()), "high-hash")
        assert_equal(node.getbestblockhash(), tip)
        block.auxpow = good
        assert_equal(node.submitblock(block.serialize().hex()), None)
        assert_equal(node.getbestblockhash(), block.hash)

    def witness_in_proof_arm(self, node):
        # The first is over the weight limit if its witness counts: 1 MB of proof weighs 4 MB. Neither is over the message limit.
        for padding, witness_len in [(1_000_000, 38_900_000), (0, 30_000_000)]:
            self.log.info(f"The same valid proof with a {witness_len} byte witness in its coinbase: dropped on reading, the block is taken, and the peer stays")
            block, _, _ = self.good_and_bad(node)
            self.attach_padded_proof(block, padding)
            good = block.auxpow
            plain = block.serialize().hex()
            # arg: v1, as Core does for its large sends: the Python ChaCha20 is too slow for these blocks.
            peer = self.announce(node, block, good, supports_v2_p2p=False)
            with node.assert_debug_log(["received: block"], unexpected_msgs=[PUNISHED], timeout=120):
                peer.send_message(RawBlock(with_witness_in_proof(block, witness_len)))
                peer.sync_with_ping(timeout=120)
            assert peer.is_connected
            assert_equal(node.getbestblockhash(), block.hash)
            assert_equal(node.getblock(block.hash, 0), plain)
            node.disconnect_p2ps()

    def heavy_block(self, node, witness_len, *, spend_utxo=True, filler=0):
        """A merge-mined block with a transaction carrying that much witness and filler outside it, and no proof attached yet."""
        funding = self.wallet.create_self_transfer(utxo_to_spend=self.wallet.get_utxo(mark_as_spent=spend_utxo))["tx"]
        funding.vout[0].scriptPubKey = CScript([OP_2, b"\x01" * 32])  # a witness version with no rules yet: any witness spends it
        funding.rehash()
        spend = CTransaction()
        spend.vin = [CTxIn(COutPoint(funding.sha256, 0))]
        spend.vout = [CTxOut(funding.vout[0].nValue, CScript([OP_TRUE]))]
        if filler:
            spend.vout.append(CTxOut(0, CScript([OP_RETURN, bytes(filler)])))
        spend.wit.vtxinwit = [CTxInWitness()]
        spend.wit.vtxinwit[0].scriptWitness.stack = [bytes(witness_len)]
        spend.rehash()
        best = node.getblock(node.getbestblockhash())
        block = create_block(int(best["hash"], 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1,
                             version=AUXPOW_BLOCK_VERSION, txlist=[funding, spend])
        add_witness_commitment(block)
        block.hashMerkleRoot = block.calc_merkle_root()
        block.rehash()
        return block

    def own_and_proof_witness_arm(self, node):
        self.log.info("A block with a witness of its own and one in its proof's coinbase: only the proof's is dropped")
        block = self.heavy_block(node, 1000)
        self.attach_padded_proof(block, 0)
        plain = block.serialize().hex()
        peer = self.announce(node, block, block.auxpow)
        with node.assert_debug_log(["received: block"], unexpected_msgs=[PUNISHED], timeout=120):
            peer.send_message(RawBlock(with_witness_in_proof(block, 100_000)))
            peer.sync_with_ping(timeout=120)
        assert peer.is_connected
        # Taken, so its witness commitment matched: the block's own witness was kept.
        assert_equal(node.getbestblockhash(), block.hash)
        # Stored: the block with its own witness, the proof without its witness.
        assert_equal(node.getblock(block.hash, 0), plain)
        assert_equal(node.getblock(block.hash, 2)["tx"][2]["vin"][0]["txinwitness"], [bytes(1000).hex()])
        node.disconnect_p2ps()

    def attach_padded_proof(self, block, padding):
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, padding=padding))))

    def weight_arm(self, node):
        self.wallet = MiniWallet(node)
        self.generate(self.wallet, 101, sync_fun=self.no_op)
        self.log.info("Over the weight limit only because of its proof: refused, not marked, and the lighter proof is the real block")
        tip = node.getbestblockhash()
        block = self.heavy_block(node, 39_700_000)
        self.attach_padded_proof(block, 0)
        light = block.auxpow
        # arg: v1 for these blocks of about 40 MB too, as for the witness ones above.
        peer = self.announce(node, block, light, supports_v2_p2p=False)
        self.attach_padded_proof(block, 100_000)
        with node.assert_debug_log(["bad-blk-weight", PUNISHED], timeout=120):
            peer.send_message(msg_block(block))
            peer.wait_for_disconnect(timeout=120)
        assert_equal(node.getbestblockhash(), tip)
        self.check_not_marked_invalid(node, block.hash)
        block.auxpow = light
        peer = self.announce(node, block, light, supports_v2_p2p=False)
        peer.send_message(msg_block(block))
        peer.sync_with_ping(timeout=120)
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

        self.log.info("Over the weight limit by its own transactions: refused and marked")
        tip = node.getbestblockhash()
        # Just over without its proof, and with a proof whose bytes must not be what saves it or what decides it. Filler
        # outside the witness, which weighs four times, keeps the message under the limit a block is read to.
        filler = 1_100_000
        utxo_block = self.heavy_block(node, 37_000_000, spend_utxo=False, filler=filler)
        self.attach_padded_proof(utxo_block, 50_000)
        no_witness, full = len(utxo_block.serialize(with_witness=False)), len(utxo_block.serialize())
        without_proof = no_witness * 3 + full - 4 * len(utxo_block.auxpow.serialize())
        block = self.heavy_block(node, 37_000_000 - (without_proof - 40_000_100), filler=filler)
        self.attach_padded_proof(block, 50_000)
        peer = self.announce(node, block, block.auxpow, supports_v2_p2p=False)
        with node.assert_debug_log(["bad-blk-weight", PUNISHED], timeout=120):
            peer.send_message(msg_block(block))
            peer.wait_for_disconnect(timeout=120)
        assert_equal(node.getbestblockhash(), tip)
        assert_equal({t["hash"]: t["status"] for t in node.getchaintips()}.get(block.hash), "invalid")
        node.disconnect_p2ps()

    def blocktxn_arm(self, node):
        self.log.info("Header with a good proof, compact block with a bad one, its missing transaction by blocktxn: refused, and the peer is cut off")
        tip = node.getbestblockhash()
        best = node.getblock(tip)
        tx = self.wallet.create_self_transfer()["tx"]  # not in the node's mempool, so the node has to ask for it
        block = create_block(int(tip, 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1,
                             version=AUXPOW_BLOCK_VERSION, txlist=[tx])
        add_witness_commitment(block)
        block.hashMerkleRoot = block.calc_merkle_root()
        block.rehash()
        self.attach_auxpow(block, ok=False)
        bad = block.auxpow
        self.attach_auxpow(block, ok=True)
        good = block.auxpow
        compact = HeaderAndShortIDs()
        compact.initialize_from_block(block, use_witness=True)
        answer = msg_blocktxn()
        answer.block_transactions = BlockTransactions(block.sha256, [tx])

        peer = self.announce(node, block, good)
        compact.header.auxpow = bad
        peer.send_message(msg_cmpctblock(compact.to_p2p()))
        peer.wait_until(lambda: "getblocktxn" in peer.last_message, timeout=30)
        with node.assert_debug_log(["high-hash", PUNISHED]):
            peer.send_message(answer)
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), tip)
        self.check_not_marked_invalid(node, block.hash)

        self.log.info("The same route with the good proof is the real block")
        peer = self.announce(node, block, good)
        compact.header.auxpow = good
        peer.send_message(msg_cmpctblock(compact.to_p2p()))
        peer.wait_until(lambda: "getblocktxn" in peer.last_message, timeout=30)
        peer.send_message(answer)
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

    def check_not_marked_invalid(self, node, block_hash):
        status = {tip["hash"]: tip["status"] for tip in node.getchaintips()}
        assert_equal(status.get(block_hash), "headers-only")

    def window_proof(self, block, *, under_sha256d, under_scrypt):
        """Grind a parent that meets the target, or not, under each of the two algorithms."""
        target_int = uint256_from_compact(block.nBits)
        target = bytes.fromhex("%064x" % target_int)[::-1].hex()
        nonce = 0
        while True:
            proof = CAuxPow()
            proof.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target, parent_nonce=nonce))))
            parent = proof.parentBlock.serialize()[:80]
            if (uint256_from_str(hash256(parent)) <= target_int) == under_sha256d and (uint256_from_str(digibyte_scrypt.calcPoW(parent)) <= target_int) == under_scrypt:
                return proof
            nonce += 1

    def window_arm(self, node, height):
        self.log.info(f"At the window's height {height}: a proof valid under neither algorithm is refused, one valid only under sha256d passes")
        best = node.getblock(node.getbestblockhash())
        block = create_block(int(best["hash"], 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1, version=SCRYPT_AUXPOW_VERSION)
        block.rehash()
        assert_equal(best["height"] + 1, height)
        sha256d_only = self.window_proof(block, under_sha256d=True, under_scrypt=False)
        neither = self.window_proof(block, under_sha256d=False, under_scrypt=False)
        peer = self.announce(node, block, sha256d_only)
        block.auxpow = neither
        with node.assert_debug_log(["high-hash", PUNISHED]):
            peer.send_message(msg_block(block))
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), best["hash"])
        block.auxpow = sha256d_only
        peer = self.announce(node, block, sha256d_only)
        peer.send_message(msg_block(block))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

    def above_window_arm(self, node):
        self.log.info("One height above the window: a header with a good proof, then a block whose proof is valid only under sha256d: refused")
        best = node.getblock(node.getbestblockhash())
        assert_equal(best["height"], WINDOW_END)
        block = create_block(int(best["hash"], 16), create_coinbase(best["height"] + 1), ntime=best["time"] + 1, version=SCRYPT_AUXPOW_VERSION)
        block.rehash()
        scrypt_good = self.window_proof(block, under_sha256d=False, under_scrypt=True)
        sha256d_only = self.window_proof(block, under_sha256d=True, under_scrypt=False)
        peer = self.announce(node, block, scrypt_good)
        block.auxpow = sha256d_only
        with node.assert_debug_log(["high-hash", PUNISHED]):
            peer.send_message(msg_block(block))
            peer.wait_for_disconnect()
        assert_equal(node.getbestblockhash(), best["hash"])
        self.check_not_marked_invalid(node, block.hash)
        block.auxpow = scrypt_good
        peer = self.announce(node, block, scrypt_good)
        peer.send_message(msg_block(block))
        peer.sync_with_ping()
        assert_equal(node.getbestblockhash(), block.hash)
        node.disconnect_p2ps()

    def run_test(self):
        node, fresh, window = self.nodes
        self.generate(node, 3, sync_fun=self.no_op)
        self.full_block_arm(node)
        self.compact_block_arm(node)
        self.submitblock_arm(node)
        self.witness_in_proof_arm(node)
        self.weight_arm(node)
        self.own_and_proof_witness_arm(node)
        self.blocktxn_arm(node)

        self.log.info("A fresh node syncs from it, with no complaint: what it stored is the good proof")
        tip = node.getbestblockhash()
        with fresh.assert_debug_log([], unexpected_msgs=["high-hash", "Misbehaving"]):
            self.connect_nodes(1, 0)
            self.sync_blocks([node, fresh])
        assert_equal(fresh.getbestblockhash(), tip)

        self.log.info("-reindex keeps the chain")
        self.restart_node(0, extra_args=["-reindex"])
        self.wait_until(lambda: node.getbestblockhash() == tip, timeout=60)

        if digibyte_scrypt is None:
            self.log.warning("The digibyte_scrypt extension is not available: not testing the historical PoW window")
            return
        self.window_arm(window, 1)
        self.generate(window, WINDOW_END - 2, sync_fun=self.no_op)
        self.window_arm(window, WINDOW_END)
        self.above_window_arm(window)


if __name__ == '__main__':
    AuxpowKnownHeaderTest().main()
