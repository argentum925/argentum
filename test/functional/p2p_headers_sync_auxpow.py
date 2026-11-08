#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A low-work headers sync of a merge-mined chain, between real nodes.

The second phase of a low-work headers sync keeps no merge-mining proof: both phases check each proof at its header's
height, and the buffer then drops it. Acceptance takes a released merge-mined header without its proof. Every part
below runs node to node, so with --v2transport it runs over V2.

- An honest chain. Node 0 mines a merge-mined chain with proofs of several sizes. Node 1, forced into the low-work
  sync by -minimumchainwork, syncs its headers through both phases, downloads the blocks, takes one more block relayed
  live, and keeps the peer. The batch the sync releases is not a full one, so the node reads it as a new-version peer's
  batch: anything that serialized the released headers would abort the node.
- A proof that breaks the strict chain ID rule. Node 2 has the rule parked and holds a chain whose proof at
  BAD_HEIGHT carries our chain ID. Node 3 has the rule and syncs from it: the first phase refuses that proof, so
  nothing is stored. As for every failure inside the sync, the peer is not scored.
- Large proofs. Node 4 holds a chain whose last blocks carry proofs padded to PAD bytes, which the hash does not
  cover. Node 5 syncs it with its minimum set to node 4's whole chain, so the second phase buffers every header before
  it releases any. Its peak memory, read only while no header is stored yet and so before any block is asked for,
  must not follow the padding.

A real node serves the same proof in both phases, so a proof refused only in the second phase cannot be shown here;
p2p_headers_sync_auxpow_reject.py does that from a Python peer, over V1.
"""
import time
from io import BytesIO

from test_framework.messages import CAuxPow, uint256_from_compact
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

from mining_auxpow import build_auxpow
from p2p_auxpow_invalidpow import AuxpowInvalidPowTest

MINIMUM = "0x4000"            # node 1 and node 3: reached at about height 70 of these chains
CHAIN = 120                   # well over the minimum
SHORT_BATCH = 10              # small batches, so each full batch reads as "peer has more" and the sync starts
PROOF_SIZES = [1_000, 50_000, 1_000, 200_000, 1_000]   # a few proof sizes, cycled

OURS = 0x205A                 # regtest chain ID field: nAuxpowChainId 0x5A with the BIP9 top bits folded in
BAD_HEIGHT = 5                # inside node 2's first batch, so the first message the sync gets holds it
CHAIN_B = 90

SMALL_C = 20                  # node 4: small proofs first
PADDED_C = 30                 # then this many proofs padded to PAD bytes, the chain's last blocks
PAD = 8 << 20                 # 8 MiB: under the 10 MiB any peer may send, and the block stays under its size limit
BOUND_MIB = (PADDED_C * PAD >> 20) // 2   # half the padding: a buffer that kept the proofs would hold all of it


class HeadersSyncAuxpowTest(DigiByteTestFramework):
    create_auxpow_block = AuxpowInvalidPowTest.create_auxpow_block

    def add_options(self, parser):
        parser.add_argument("--part", dest="part", default="all", choices=["all", "honest", "chain-id", "large"],
                            help="Run one part only (default: %(default)s)")

    def set_test_params(self):
        self.num_nodes = 6
        self.setup_clean_chain = True
        common = ["-dandelion=0", f"-maxheadersresults={SHORT_BATCH}", f"-legacymaxheadersresults={SHORT_BATCH}"]
        self.extra_args = [
            common,
            common + [f"-minimumchainwork={MINIMUM}"],
            common,                                            # node 2: the strict chain ID rule parked
            common + [f"-minimumchainwork={MINIMUM}", "-strictchainidheight=1"],
            ["-dandelion=0"],
            ["-dandelion=0"],                                  # node 5: restarted with node 4's chain work
        ]

    def setup_network(self):
        self.setup_nodes()

    def mine_merge_mined(self, node, count, *, padding=lambda i: PROOF_SIZES[i % len(PROOF_SIZES)],
                         parent_version=lambda i: 1):
        hashes = []
        for i in range(count):
            block = self.create_auxpow_block(node)
            target = bytes.fromhex("%064x" % uint256_from_compact(block.nBits))[::-1].hex()
            block.auxpow = CAuxPow()
            block.auxpow.deserialize(BytesIO(bytes.fromhex(
                build_auxpow(block.hash, target, padding=padding(i), parent_version=parent_version(i)))))
            assert_equal(node.submitblock(block.serialize().hex()), None)
            hashes.append(block.hash)
        return hashes

    def check_transport(self, node):
        expected = "v2" if self.options.v2transport else "v1"
        for peer in node.getpeerinfo():
            assert_equal(peer["transport_protocol_type"], expected)

    def honest_chain(self):
        producer, syncer = self.nodes[0], self.nodes[1]
        self.log.info(f"Node 0 mines {CHAIN} merge-mined blocks")
        self.mine_merge_mined(producer, CHAIN)
        tip = producer.getbestblockhash()
        height = producer.getblockcount()

        self.log.info("Node 1 syncs the headers through both phases, then downloads the blocks")
        with syncer.assert_debug_log(["Initial headers sync started", "Initial headers sync transition",
                                      "Initial headers sync complete"],
                                     unexpected_msgs=["Initial headers sync aborted", "Misbehaving"], timeout=120):
            self.connect_nodes(1, 0)
            self.sync_blocks([producer, syncer], timeout=120)
        assert_equal(syncer.getbestblockhash(), tip)
        assert_equal(syncer.getblockcount(), height)
        assert_equal(len(syncer.getpeerinfo()), 1)

        self.log.info("Node 0 relays one more merge-mined block live, and node 1 takes it")
        # Move both clocks up to the tip, so the producer is out of initial block download and announces the block
        # it mines (the chain's block times start at the old genesis time).
        tip_time = producer.getblock(tip)["time"]
        for node in (producer, syncer):
            node.setmocktime(tip_time + 100)
        self.mine_merge_mined(producer, 1)
        new_tip = producer.getbestblockhash()
        self.sync_blocks([producer, syncer], timeout=60)
        assert_equal(syncer.getbestblockhash(), new_tip)
        assert_equal(len(syncer.getpeerinfo()), 1)
        self.check_transport(syncer)
        for node in (producer, syncer):
            node.setmocktime(0)

    def chain_id_proof(self):
        rogue, strict = self.nodes[2], self.nodes[3]
        self.log.info(f"Node 2, the rule parked, mines {CHAIN_B} blocks; the proof at height {BAD_HEIGHT} carries "
                      "our chain ID")
        hashes = self.mine_merge_mined(rogue, CHAIN_B, padding=lambda i: 0,
                                       parent_version=lambda i: OURS << 16 if i + 1 == BAD_HEIGHT else 1)
        assert_equal(rogue.getblockcount(), CHAIN_B)

        self.log.info("Node 3 refuses it in the first phase: nothing stored, the peer not scored")
        # The abort and anything the node does about that message happen in one pass of its message handler, so
        # once the abort line is in the log, a score for it would be there too.
        with strict.assert_debug_log(["Initial headers sync started",
                                      f"bad-parent-chain-id at height={BAD_HEIGHT} (presync phase)"],
                                     unexpected_msgs=["Initial headers sync transition", "Saw new header",
                                                      "Misbehaving"], timeout=60):
            self.connect_nodes(3, 2)
        assert_equal(strict.getblockchaininfo()["headers"], 0)
        assert_raises_rpc_error(-5, "Block not found", strict.getblockheader, hashes[BAD_HEIGHT - 1])
        assert_equal(len(strict.getpeerinfo()), 1)
        self.check_transport(strict)

    def large_proofs(self):
        producer = self.nodes[4]
        self.log.info(f"Node 4 mines {SMALL_C} merge-mined blocks, then {PADDED_C} whose proofs carry {PAD >> 20} MiB "
                      "of padding")
        self.mine_merge_mined(producer, SMALL_C, padding=lambda i: 0)
        self.mine_merge_mined(producer, PADDED_C, padding=lambda i: PAD)
        tip = producer.getbestblockhash()
        work = producer.getblockchaininfo()["chainwork"]

        self.log.info("Node 5 needs node 4's whole chain, so its second phase buffers every header")
        args = ["-dandelion=0", f"-minimumchainwork=0x{work}"]
        if self.options.v2transport:
            args.append("-v2transport=1")   # a restart with new arguments drops the framework's -v2transport=1
        self.restart_node(5, extra_args=args)
        syncer = self.nodes[5]
        pid = syncer.process.pid
        before = self.memory_mib(pid, "VmHWM")
        with syncer.assert_debug_log(["Initial headers sync started", "Initial headers sync transition"],
                                     unexpected_msgs=["Initial headers sync aborted", "Misbehaving"], timeout=300):
            self.connect_nodes(5, 4)
            peak = before
            samples = 0
            deadline = time.time() + 300
            # The sync releases every header in one pass that holds cs_main, and the blocks are asked for only after
            # that. So a peak read while the node still stores no header was read before any block came in.
            while time.time() < deadline:
                hwm = self.memory_mib(pid, "VmHWM")
                if syncer.getblockchaininfo()["headers"] > 0:
                    break
                peak = max(peak, hwm)
                samples += 1
                time.sleep(0.05)
        assert_equal(syncer.getblockchaininfo()["headers"], SMALL_C + PADDED_C)
        assert samples > 0, "no memory reading was taken before the headers were stored"
        grown = peak - before
        self.log.info(f"Padding {PADDED_C * PAD >> 20} MiB; peak memory grew {grown} MiB before the headers were stored "
                      f"({samples} readings)")
        assert grown < BOUND_MIB, (f"node grew {grown} MiB for {PADDED_C * PAD >> 20} MiB of padding; the sync "
                                   "buffer is keeping the proofs")
        self.sync_blocks([producer, syncer], timeout=300)
        assert_equal(syncer.getbestblockhash(), tip)
        assert_equal(len(syncer.getpeerinfo()), 1)
        self.check_transport(syncer)

    @staticmethod
    def memory_mib(pid, field):
        with open(f"/proc/{pid}/status", encoding="utf-8") as f:
            for line in f:
                if line.startswith(field):
                    return int(line.split()[1]) >> 10
        raise AssertionError(f"no {field} for pid {pid}")

    def run_test(self):
        parts = {"honest": self.honest_chain, "chain-id": self.chain_id_proof, "large": self.large_proofs}
        for name, part in parts.items():
            if self.options.part in ("all", name):
                part()


if __name__ == '__main__':
    HeadersSyncAuxpowTest().main()
