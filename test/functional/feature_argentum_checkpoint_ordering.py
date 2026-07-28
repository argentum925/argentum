#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""The checkpoint test runs BEFORE the difficulty calculation in ContextualCheckBlockHeader.

Argentum's retarget is not a fixed-cost function: the per-algo adjustment is proportional to the
gap back to the previous block of the same algorithm, so on the real chain it can run for over a
million iterations. The checkpoint test is a lookup over a fixed table and already knows the height.
Cheap rejections therefore have to run first, and this pins that ordering.

Ordering is observable through the reject REASON. A header that is BOTH below the last checkpoint
AND carries the wrong nBits fails two rules at once, so whichever runs first names the failure:

    checkpoint first  ->  bad-fork-prior-to-checkpoint      (what this asserts)
    retarget first    ->  bad-diffbits                      (what it said before)

Reverting the hoist turns the first assertion red, which is the only reason this test exists --
acceptance is identical either way, so nothing else here can tell the two orderings apart.

Regtest normally cannot reach this rule at all: its shipped checkpoint set is genesis alone, and no
block precedes height 0, so `nHeight < pcheckpoint->nHeight` is never true. The -checkpoint knob
(regtest-only) supplies one above genesis. The hash cannot be known before the chain exists, so the
chain is mined first and the node restarted with the mined hash handed back to it.
"""

from test_framework.blocktools import create_block, create_coinbase
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

CHECKPOINT_HEIGHT = 15
FORK_PARENT_HEIGHT = 5          # < CHECKPOINT_HEIGHT, so a child of it is "prior to checkpoint"
REGTEST_EXPECTED_BITS = 0x207fffff
WRONG_BITS = 0x207ffffe         # anything != the expected value; forces bad-diffbits


class CheckpointOrderingTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def _block_on(self, parent_hash, *, bits=None):
        """A structurally valid block whose parent is `parent_hash`."""
        node = self.nodes[0]
        hdr = node.getblockheader(parent_hash)
        block = create_block(int(parent_hash, 16),
                             create_coinbase(hdr["height"] + 1),
                             hdr["mediantime"] + 1)
        if bits is not None:
            block.nBits = bits
        block.solve()
        return block

    def run_test(self):
        node = self.nodes[0]
        self.generate(node, 20)

        checkpoint_hash = node.getblockhash(CHECKPOINT_HEIGHT)
        fork_parent = node.getblockhash(FORK_PARENT_HEIGHT)
        tip = node.getbestblockhash()

        # Confirm the premise before relying on it: with only the genesis checkpoint, a block below
        # our intended checkpoint height is refused for its nBits, NOT for the checkpoint. If this
        # already said bad-fork-prior-to-checkpoint the knob below would be proving nothing.
        pre = self._block_on(fork_parent, bits=WRONG_BITS)
        assert_equal(node.submitblock(pre.serialize().hex()), "bad-diffbits")
        self.log.info("baseline (genesis checkpoint only): below-checkpoint fork -> bad-diffbits")

        self.log.info(f"restart with a checkpoint at height {CHECKPOINT_HEIGHT}")
        self.restart_node(0, extra_args=[f"-checkpoint={CHECKPOINT_HEIGHT}:{checkpoint_hash}"])
        assert_equal(node.getbestblockhash(), tip)

        # THE ORDERING ASSERTION. Same block, same two broken rules, checkpoint now reachable.
        # bad-diffbits here means the retarget ran first -- the hoist is gone.
        block = self._block_on(fork_parent, bits=WRONG_BITS)
        res = node.submitblock(block.serialize().hex())
        assert_equal(res, "bad-fork-prior-to-checkpoint")
        self.log.info(f"  below-checkpoint fork with wrong nBits -> {res} (checkpoint ran first)")

        # The checkpoint rule must not swallow everything: above the checkpoint the nBits rule still
        # owns the rejection. Without this, deleting the retarget check entirely would still pass.
        above = self._block_on(tip, bits=WRONG_BITS)
        assert_equal(node.submitblock(above.serialize().hex()), "bad-diffbits")
        self.log.info("  above-checkpoint block with wrong nBits -> bad-diffbits (rule still live)")

        # And a wholly valid block is still accepted, so the rejections above are discriminating
        # rather than the node refusing everything.
        good = self._block_on(tip)
        assert_equal(good.nBits, REGTEST_EXPECTED_BITS)
        assert_equal(node.submitblock(good.serialize().hex()), None)
        assert_equal(node.getbestblockhash(), good.hash)
        self.log.info("  valid block above the checkpoint -> accepted")

        self.log.info("PASS: the checkpoint test precedes the difficulty calculation")


if __name__ == '__main__':
    CheckpointOrderingTest().main()
