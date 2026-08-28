#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Argentum 64-byte-transaction ban (BIP53) — P2P ACCEPT + REJECT across the upgrade height (regtest, 2 nodes).

arg: from the consensus-cleanup height (nConsensusCleanupHeight), a transaction whose serialized size without
witness data is exactly 64 bytes is consensus-invalid (`bad-txns-size`): it is indistinguishable
from an inner node of the block merkle tree, which enables forged SPV inclusion proofs. This test
proves the rule in BOTH directions over the real P2P stack, plus its height gate and its boundary:

  * INERT BELOW H (wire): a block containing a 64-byte transaction below the honest node's upgrade
    height is accepted from a peer during headers-first IBD;
  * ACTIVE + BOUNDARY (wire): blocks containing 63- and 65-byte transactions AT/ABOVE the honest
    node's upgrade height are accepted from a peer — the rule bans exactly 64, nothing adjacent;
  * REJECT (adversarial, wire, two deliveries): a rogue peer (running with a far-future
    -consensuscleanupheight override, so the rule is inert for IT) mines a block containing a 64-byte
    transaction at a height where the honest node enforces the rule; the honest node must reject the
    relayed block with `bad-txns-size` and refuse to adopt it. Compact-block relay is deliberately
    exempt from peer punishment upstream (a relayer may forward before validating), so the
    punishment half is proven separately: a python peer delivers a fresh 64-byte-tx block as a full
    `block` message, and the honest node must reject it AND disconnect the sender (Misbehaving 100);
  * EXACT HEIGHT BOUNDARY: after rewinding the honest tip to H-1, its own template refuses a 64-byte tx
    at EXACTLY H — the gate is `>=` (active AT H); a `>` off-by-one would build the block at H and
    wrongly accept it (every reject above lands above H and would pass under `>` too);
  * MINER REFUSAL: the honest node's own template path (generateblock -> TestBlockValidity ->
    ContextualCheckBlock) refuses to build a block containing a 64-byte transaction, and then builds
    fine when the same transaction is padded to 65 bytes (proving the refusal was the size).

The 64-byte transactions are built from anyone-can-spend (OP_TRUE) prevouts so the spending input
needs no signature: 4 (version) + 1 (vin count) + 36 (outpoint) + 1 (empty scriptSig len) +
4 (sequence) + 1 (vout count) + 8 (value) + 1 (script len) + 4 (script) + 4 (locktime) = 64.
"""

from decimal import Decimal

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import (
    COIN,
    COutPoint,
    CTransaction,
    CTxIn,
    CTxOut,
    tx_from_hex,
)
from test_framework.p2p import P2PDataStore
from test_framework.script import CScript, OP_RETURN, OP_TRUE
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

VERSION_SHA256D = 0x20000004 | (1 << 9)   # legbit base + algo field SHA256D (framework solve() grinds sha256d)

ROGUE_H = 1000    # rogue's upgrade height: the 64-byte rule is inert for it throughout this test
HONEST_H = 200    # honest's upgrade height: the rule is enforced from here
MAX_TRIES = 100_000_000


def make_tiny_tx(prev_txid, prev_vout, value_sat, script_len):
    """Build an unsigned 1-in/1-out tx spending an OP_TRUE prevout with an empty scriptSig.

    Total non-witness size = 60 + script_len bytes (see module docstring), so script_len
    4 -> 64 bytes (banned), 3 -> 63, 5 -> 65 (boundary controls). The output is an
    OP_RETURN burn of the full input value (zero fee; only consensus applies here)."""
    tx = CTransaction()
    tx.nVersion = 1
    tx.vin = [CTxIn(COutPoint(int(prev_txid, 16), prev_vout), b"", 0xffffffff)]
    tx.vout = [CTxOut(value_sat, CScript([OP_RETURN, b"\x00" * (script_len - 2)]))]
    tx.nLockTime = 0
    assert_equal(len(tx.serialize_without_witness()), 60 + script_len)
    return tx


class Argentum64ByteTxP2PTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        # node0 = ROGUE (upgrade far away -> 64-byte txs stay legal for it);
        # node1 = HONEST (enforces the 64-byte ban from HONEST_H).
        self.extra_args = [[f"-consensuscleanupheight={ROGUE_H}"], [f"-consensuscleanupheight={HONEST_H}"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # Make fresh descriptor wallets instead of the framework default, which also imports the
        # node's deterministic coinbase key (test_framework.py init_wallet): the rogue mines, the
        # honest node needs a payout address for its own generateblock probe.
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def setup_network(self):
        # Start DISCONNECTED: the rogue builds the whole cross-upgrade chain alone, the honest
        # node then headers-first-IBDs it (the receive path under test).
        self.setup_nodes()

    def mine(self, n=1):
        return self.nodes[0].generatetoaddress(n, self.addr, MAX_TRIES, "scrypt", invalid_call=False)

    def mine_with_txs(self, raw_txs):
        return self.nodes[0].generateblock(output=self.addr, transactions=raw_txs, invalid_call=False)["hash"]

    def run_test(self):
        rogue, honest = self.nodes
        self.addr = rogue.getnewaddress()

        # --- Rogue builds the chain: funding -> OP_TRUE fan-out -> tiny txs at engineered heights. ---
        self.log.info(f"rogue (-consensuscleanupheight={ROGUE_H}): mine funding chain to 149")
        self.mine(149)

        # Block 150: tx1 fans a wallet coin out into 7 x 1-ARG anyone-can-spend (OP_TRUE) outputs
        # (nonstandard for relay, so it is mined directly via generateblock; the remainder is fee).
        utxo = max(rogue.listunspent(), key=lambda u: u["amount"])   # the height-1 premine coinbase
        addrs = {rogue.getnewaddress(): Decimal("1") for _ in range(7)}
        raw = rogue.createrawtransaction([{"txid": utxo["txid"], "vout": utxo["vout"]}], addrs)
        tx1 = tx_from_hex(raw)
        for out in tx1.vout:
            out.scriptPubKey = CScript([OP_TRUE])
        signed = rogue.signrawtransactionwithwallet(tx1.serialize().hex())
        assert signed["complete"]
        tx1 = tx_from_hex(signed["hex"])
        tx1_id = tx1.rehash()
        self.mine_with_txs([signed["hex"]])
        assert_equal(rogue.getblockcount(), 150)

        one_arg = int(1 * COIN)

        # Block 151 (< HONEST_H): a 64-byte tx while the rule is INERT for both nodes.
        tx64_below = make_tiny_tx(tx1_id, 0, one_arg, 4)
        blk151 = self.mine_with_txs([tx64_below.serialize().hex()])
        assert_equal(rogue.getblockcount(), 151)

        # Blocks 152..209 plain, then 63- and 65-byte boundary txs AT/ABOVE the honest node's H.
        self.mine(58)
        tx63 = make_tiny_tx(tx1_id, 1, one_arg, 3)
        blk210 = self.mine_with_txs([tx63.serialize().hex()])
        tx65 = make_tiny_tx(tx1_id, 2, one_arg, 5)
        blk211 = self.mine_with_txs([tx65.serialize().hex()])
        self.mine(8)
        assert_equal(rogue.getblockcount(), 219)

        # --- ACCEPT half: honest IBDs the whole chain with its rule ACTIVE from 200. ---
        self.log.info(f"honest (-consensuscleanupheight={HONEST_H}): headers-first IBD of the rogue chain "
                      "(64-byte@151 inert-below-H, 63-byte@210 + 65-byte@211 boundary, rule active >= 200)")
        self.connect_nodes(0, 1)
        self.sync_blocks()
        assert_equal(honest.getblockcount(), 219)
        # The below-H 64-byte tx and both boundary txs are on the honest chain, at their exact sizes.
        for blk, want_size in ((blk151, 64), (blk210, 63), (blk211, 65)):
            tiny = honest.getblock(blk, 2)["tx"][1]
            assert_equal(tiny["size"], want_size)

        # --- REJECT half: the rogue relays a block with a 64-byte tx where honest enforces the ban. ---
        self.log.info("rogue: mine + relay a 64-byte-tx block at height 220; honest must reject "
                      "(bad-txns-size), not adopt, and disconnect the rogue")
        tx64_bad = make_tiny_tx(tx1_id, 3, one_arg, 4)
        bad = self.mine_with_txs([tx64_bad.serialize().hex()])   # valid for the rogue (220 < 1000)
        assert_equal(rogue.getblockcount(), 220)
        self.wait_until(lambda: "bad-txns-size" in honest.debug_log_path.read_text(encoding="utf-8"), timeout=30)
        assert_equal(honest.getblockcount(), 219)                # never adopted
        assert honest.getbestblockhash() != bad
        # The offending block is marked invalid if its header is known at all. (Compact-block
        # relay is exempt from peer punishment upstream, so no disconnect is asserted here —
        # the punishing full-block path is proven next with a python peer.)
        for tip in honest.getchaintips():
            if tip["hash"] == bad:
                assert_equal(tip["status"], "invalid")
        self.disconnect_nodes(0, 1)

        # --- PUNISHMENT half: a python peer delivers a FRESH 64-byte-tx block as a full `block`
        # message (not compact-block relay) — BLOCK_CONSENSUS => Misbehaving(100) + disconnect. ---
        self.log.info("python peer: send a fresh 64-byte-tx block as a full block message; honest "
                      "must reject bad-txns-size AND disconnect the sender")
        tip = honest.getbestblockhash()
        tx64_p2p = make_tiny_tx(tx1_id, 5, one_arg, 4)
        block = create_block(int(tip, 16), create_coinbase(220),
                             honest.getblockheader(tip)["mediantime"] + 1,
                             version=VERSION_SHA256D, txlist=[tx64_p2p])
        block.solve()
        peer = honest.add_p2p_connection(P2PDataStore())
        peer.send_blocks_and_test([block], honest, success=False,
                                  reject_reason="bad-txns-size", expect_disconnect=True)
        assert_equal(honest.getblockcount(), 219)                # still never adopted

        # --- MINER REFUSAL: honest's own template path refuses a 64-byte tx... ---
        self.log.info("honest: generateblock with a 64-byte tx must fail (TestBlockValidity)")
        addr_h = honest.getnewaddress()
        tx64_own = make_tiny_tx(tx1_id, 4, one_arg, 4)
        assert_raises_rpc_error(-25, "bad-txns-size", honest.generateblock,
                                output=addr_h, transactions=[tx64_own.serialize().hex()], invalid_call=False)

        # ...and mines fine once the same spend is padded to 65 bytes (the refusal was the size).
        tx65_own = make_tiny_tx(tx1_id, 4, one_arg, 5)
        honest.generateblock(output=addr_h, transactions=[tx65_own.serialize().hex()], invalid_call=False)
        assert_equal(honest.getblockcount(), 220)

        # --- EXACT HEIGHT BOUNDARY (miner path at exactly H): rewind the honest tip to H-1 and confirm
        # its own template refuses a 64-byte tx at EXACTLY H. The gate is `>=` (active AT H); a `>`
        # off-by-one would build the block at H and wrongly accept it. Every reject above lands ABOVE H
        # (they pass under `>` too), so this pins the boundary to H; inert-below-H is shown at block 151.
        self.log.info("honest: a 64-byte tx is refused at EXACTLY height H (the `>=` gate)")
        honest.invalidateblock(honest.getblockhash(HONEST_H))    # rewind H..220 -> tip at H-1
        assert_equal(honest.getblockcount(), HONEST_H - 1)
        tx64_atH = make_tiny_tx(tx1_id, 6, one_arg, 4)           # fresh OP_TRUE prevout (vout 6)
        assert_raises_rpc_error(-25, "bad-txns-size", honest.generateblock,   # template height == H -> banned
                                output=addr_h, transactions=[tx64_atH.serialize().hex()], invalid_call=False)

        self.log.info("64-byte ban OK: inert below H, boundary 63/65, exact-H gate, P2P reject + disconnect, miner refusal")


if __name__ == "__main__":
    Argentum64ByteTxP2PTest().main()
