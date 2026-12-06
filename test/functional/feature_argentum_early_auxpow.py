#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A merge-mined block below nStartAuxPow is refused; from that height it is accepted, on the wire and by RPC.

Regtest starts merge mining at height 1, so the rule is reached only with -startauxpowheight. The switch also moves the
end of the random reward era (GetBlockSubsidy): below the height every block here pays 0, so the hand-built blocks pay 0
and stay valid on every node.

Nodes 0, 1 and 2 start merge mining at START. Node 1 connects out to node 0. Node 2 syncs late, from nothing. Node 3
starts merge mining at 1 (the regtest default) and connects in to node 1, so node 1 may punish it.

- One below START: node 3 accepts a merge-mined block (the control: the block is valid apart from the rule). Node 1
  refuses it from node 3 over the wire and punishes node 3; node 0 refuses it from a Python peer and by submitblock.
- A fresh node syncing from node 3 stops below that block.
- At START: a hand-built merge-mined block and node 0's own (createauxblock) are accepted, over the wire by node 1 and
  by node 2's sync from nothing.
- -reindex keeps the chain.
"""
from io import BytesIO

from test_framework.blocktools import create_block, create_coinbase
from test_framework.messages import CAuxPow, msg_headers, CBlockHeader, uint256_from_compact
from test_framework.p2p import P2PDataStore
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AUXPOW_BLOCK_VERSION

START = 30
REASON = "early-auxpow-block"
PUNISHED = "DISCOURAGE THRESHOLD EXCEEDED"
AUXPOW_FLAG = 1 << 8


class EarlyAuxpowTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 4
        self.setup_clean_chain = True
        start = [f"-startauxpowheight={START}"]
        self.extra_args = [start, start, start, []]

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(1, 0)
        self.connect_nodes(3, 1)

    def merge_mined(self, node):
        """A merge-mined sha256d block at the node's tip that pays 0, with a valid proof."""
        tip = node.getbestblockhash()
        hdr = node.getblockheader(tip)
        block = create_block(int(tip, 16), create_coinbase(hdr["height"] + 1, nValue=0), hdr["time"] + 1,
                             version=AUXPOW_BLOCK_VERSION)
        block.rehash()
        target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
        block.auxpow = CAuxPow()
        block.auxpow.deserialize(BytesIO(bytes.fromhex(build_auxpow(block.hash, target))))
        return block

    def run_test(self):
        honest, live, fresh, rogue = self.nodes
        linked = [honest, live, rogue]
        self.generate(honest, START - 2, sync_fun=lambda: self.sync_blocks(linked))
        assert_equal(honest.getblockchaininfo()["blocks"], START - 2)

        self.log.info("Below START: a merge-mined block one below it is valid where the rule starts at 1")
        tip = live.getbestblockhash()
        early = self.merge_mined(rogue)
        with live.assert_debug_log([REASON, PUNISHED], timeout=30):
            assert_equal(rogue.submitblock(early.serialize().hex()), None)
            self.wait_until(lambda: len(live.getpeerinfo()) == 1, timeout=30)  # node 3 is gone, node 0 stays
        assert_equal(rogue.getbestblockhash(), early.hash)
        assert_equal(rogue.getblockheader(early.hash)["height"], START - 1)
        assert_equal(live.getbestblockhash(), tip)
        assert early.hash not in {t["hash"] for t in live.getchaintips()}

        self.log.info("Below START: refused by submitblock, and from a Python peer, as a header and as a block")
        assert_equal(honest.submitblock(early.serialize().hex()), REASON)
        peer = honest.add_p2p_connection(P2PDataStore())
        with honest.assert_debug_log([REASON, PUNISHED]):
            peer.send_message(msg_headers([CBlockHeader(early)]))
            peer.wait_for_disconnect()
        peer = honest.add_p2p_connection(P2PDataStore())
        peer.send_blocks_and_test([early], honest, success=False, force_send=True, reject_reason=REASON,
                                  expect_disconnect=True)
        assert_equal(honest.getbestblockhash(), tip)

        self.log.info("A fresh node syncing from node 3 stops below the refused block")
        with fresh.assert_debug_log([REASON], timeout=60):
            self.connect_nodes(2, 3)
            self.wait_until(lambda: fresh.getblockchaininfo()["headers"] == START - 2, timeout=60)
        assert_equal(fresh.getblockchaininfo()["headers"], START - 2)
        self.disconnect_nodes(2, 3)

        self.log.info("At START: a hand-built merge-mined block and the node's own are accepted, over the wire too")
        pair = [honest, live]
        self.generate(honest, 1, sync_fun=lambda: self.sync_blocks(pair))
        at_start = self.merge_mined(honest)
        peer = honest.add_p2p_connection(P2PDataStore())
        peer.send_blocks_and_test([at_start], honest, success=True)
        honest.disconnect_p2ps()
        self.sync_blocks(pair)
        assert_equal(live.getbestblockhash(), at_start.hash)
        assert_equal(live.getblockheader(at_start.hash)["height"], START)
        addr = honest.get_deterministic_priv_key().address
        aux = honest.createauxblock(addr, "sha256d")
        assert_equal(honest.submitauxblock(aux["hash"], build_auxpow(aux["hash"], aux["target"])), True)
        self.sync_blocks(pair)
        assert_equal(live.getbestblockhash(), aux["hash"])
        self.generate(live, 2, sync_fun=lambda: self.sync_blocks(pair))
        for block_hash in [at_start.hash, aux["hash"]]:
            assert live.getblockheader(block_hash)["version"] & AUXPOW_FLAG

        self.log.info("A fresh node syncs the chain with them from node 0")
        self.connect_nodes(2, 0)
        self.sync_blocks([honest, live, fresh])
        assert_equal(fresh.getblockcount(), START + 3)
        assert_equal(fresh.getblockheader(aux["hash"])["confirmations"], 3)

        self.log.info("-reindex keeps the chain")
        best = live.getbestblockhash()
        self.restart_node(1, extra_args=[f"-startauxpowheight={START}", "-reindex"])
        self.wait_until(lambda: live.getbestblockhash() == best, timeout=60)


if __name__ == '__main__':
    EarlyAuxpowTest().main()
