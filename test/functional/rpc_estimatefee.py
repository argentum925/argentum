#!/usr/bin/env python3
# Copyright (c) 2018-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the estimatefee RPCs.

Test the following RPCs:
   - estimatesmartfee
   - estimaterawfee

Beyond argument validation this pins the *results* both RPCs return, which are
fully determined by the estimator's state:

  * which time horizons track a given confirmation target, and each horizon's
    decay/scale, from the constants in src/policy/fees.h;
  * the "insufficient data" result shape on a node whose estimator has never
    seen a confirmed mempool transaction;
  * that the reported "blocks" target follows CBlockPolicyEstimator::
    MaxUsableEstimate() -- i.e. that the estimator actually ingests
    transactions and blocks, rather than answering from a constant.
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error
from test_framework.wallet import MiniWallet

# Derived from src/policy/fees.h (CBlockPolicyEstimator):
#   SHORT_BLOCK_PERIODS=12 SHORT_SCALE=1  SHORT_DECAY=.962
#   MED_BLOCK_PERIODS=24   MED_SCALE=2    MED_DECAY=.9952
#   LONG_BLOCK_PERIODS=42  LONG_SCALE=24  LONG_DECAY=.99931
# TxConfirmStats::GetMaxConfirms() == scale * block_periods, and estimaterawfee
# emits a horizon only while conf_target <= that horizon's max confirms.
HORIZONS = {
    #  name    : (max confirms, decay,   scale)
    'short'    : (12,           0.962,   1),
    'medium'   : (48,           0.9952,  2),
    'long'     : (1008,         0.99931, 24),
}

SMART_NO_DATA_ERROR = "Insufficient data or no feerate found"
RAW_NO_DATA_ERROR = "Insufficient data or no feerate found which meets threshold"


class EstimateFeeTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1

    def assert_smartfee_has_no_estimate(self, result, expected_blocks):
        """estimatesmartfee with no usable data: no feerate, an explicit error,
        and a returned target clamped to MaxUsableEstimate()."""
        assert 'feerate' not in result, result
        assert_equal(result['errors'], [SMART_NO_DATA_ERROR])
        assert_equal(result['blocks'], expected_blocks)

    def assert_rawfee_has_no_estimate(self, result, horizon):
        """estimaterawfee with no usable data still reports the horizon's fixed
        decay/scale and an all-zero fail bucket, and never a feerate."""
        _, decay, scale = HORIZONS[horizon]
        h = result[horizon]
        assert 'feerate' not in h, h
        assert 'pass' not in h, h
        assert_equal(h['errors'], [RAW_NO_DATA_ERROR])
        assert_equal(float(h['decay']), decay)
        assert_equal(h['scale'], scale)
        # No transactions were ever tracked, so every counter in the failing
        # bucket range is zero and the range starts at the lowest bucket.
        assert_equal(float(h['fail']['startrange']), 0)
        assert_equal(float(h['fail']['withintarget']), 0)
        assert_equal(float(h['fail']['totalconfirmed']), 0)
        assert_equal(float(h['fail']['inmempool']), 0)
        assert_equal(float(h['fail']['leftmempool']), 0)

    def test_argument_validation(self, node):
        self.log.info("Test estimatesmartfee/estimaterawfee argument validation")

        # missing required params
        assert_raises_rpc_error(-1, "estimatesmartfee", node.estimatesmartfee)
        assert_raises_rpc_error(-1, "estimaterawfee", node.estimaterawfee)

        # wrong type for conf_target
        assert_raises_rpc_error(-3, "JSON value of type string is not of expected type number", node.estimatesmartfee, 'foo')
        assert_raises_rpc_error(-3, "JSON value of type string is not of expected type number", node.estimaterawfee, 'foo')

        # wrong type for estimatesmartfee(estimate_mode)
        assert_raises_rpc_error(-3, "JSON value of type number is not of expected type string", node.estimatesmartfee, 1, 1)
        assert_raises_rpc_error(-8, 'Invalid estimate_mode parameter, must be one of: "unset", "economical", "conservative"', node.estimatesmartfee, 1, 'foo')

        # wrong type for estimaterawfee(threshold)
        assert_raises_rpc_error(-3, "JSON value of type string is not of expected type number", node.estimaterawfee, 1, 'foo')

        # extra params
        assert_raises_rpc_error(-1, "estimatesmartfee", node.estimatesmartfee, 1, 'ECONOMICAL', 1)
        assert_raises_rpc_error(-1, "estimaterawfee", node.estimaterawfee, 1, 1, 1)

        # conf_target is clamped to the longest horizon tracked, LONG_BLOCK_PERIODS *
        # LONG_SCALE == 1008 (src/policy/fees.h). Both ends of the boundary.
        long_max = HORIZONS['long'][0]
        assert_raises_rpc_error(-8, f"Invalid conf_target, must be between 1 and {long_max}", node.estimaterawfee, long_max + 1)
        assert_raises_rpc_error(-8, f"Invalid conf_target, must be between 1 and {long_max}", node.estimatesmartfee, long_max + 1)
        assert_raises_rpc_error(-8, f"Invalid conf_target, must be between 1 and {long_max}", node.estimaterawfee, 0)
        assert_raises_rpc_error(-8, f"Invalid conf_target, must be between 1 and {long_max}", node.estimatesmartfee, 0)
        # threshold outside [0, 1]
        assert_raises_rpc_error(-8, "Invalid threshold", node.estimaterawfee, 1, 1.5)
        assert_raises_rpc_error(-8, "Invalid threshold", node.estimaterawfee, 1, -0.5)

    def test_horizons_tracked(self, node):
        """estimaterawfee returns exactly the horizons whose max confirms covers
        conf_target. That pins SHORT/MED/LONG_BLOCK_PERIODS * _SCALE."""
        self.log.info("Test which fee-estimate horizons track each conf_target")
        # Both sides of every horizon boundary, plus the ends of the range.
        # With the current constants that is 1, 12, 13, 48, 49, 1008.
        conf_targets = sorted({1, 1008} | {t for mc, _, _ in HORIZONS.values() for t in (mc, mc + 1) if t <= 1008})
        for conf_target in conf_targets:
            expected = sorted(h for h, (max_confirms, _, _) in HORIZONS.items() if conf_target <= max_confirms)
            assert expected, conf_target
            result = node.estimaterawfee(conf_target)
            assert_equal(sorted(result.keys()), expected)
            for horizon in expected:
                self.assert_rawfee_has_no_estimate(result, horizon)

    def test_no_data(self, node):
        """A node whose estimator has never counted a confirmed mempool tx has
        MaxUsableEstimate() == 0, so every estimatesmartfee call reports the
        error and a returned target of 0 -- in every estimate mode."""
        self.log.info("Test estimatesmartfee before the estimator has any data")
        for mode in [None, 'ECONOMICAL', 'unset', 'conservative', 'economical', 'CONSERVATIVE']:
            for conf_target in [1, 2, 6, 1008]:
                result = node.estimatesmartfee(conf_target) if mode is None else node.estimatesmartfee(conf_target, mode)
                self.assert_smartfee_has_no_estimate(result, 0)

    def test_returned_target_tracks_block_span(self, node):
        """Feed the estimator real data and check the reported target follows
        MaxUsableEstimate() == min(1008, max(BlockSpan(), HistoricalBlockSpan()) / 2).

        BlockSpan() is (tip height - firstRecordedHeight), and firstRecordedHeight
        is set by CBlockPolicyEstimator::processBlock() at the first block that
        confirms a transaction the estimator was tracking. A node that answers
        estimatesmartfee from a constant cannot follow this.
        """
        self.log.info("Test that the returned target follows the estimator's block span")

        # Mine one block first so the tip timestamp is current: transactions are
        # only counted for fee estimation when IsCurrentForFeeEstimation() holds
        # (see src/validation.cpp), which requires a recent tip.
        self.generate(node, 1)

        wallet = MiniWallet(node)
        wallet.send_self_transfer(from_node=node)
        assert_equal(node.getmempoolinfo()['size'], 1)

        # Still no confirmed data, so still no usable estimate at all.
        self.assert_smartfee_has_no_estimate(node.estimatesmartfee(2), 0)

        # This block confirms the tracked transaction -> firstRecordedHeight.
        self.generate(node, 1)
        first_recorded_height = node.getblockcount()

        # BlockSpan() == 0 right after firstRecordedHeight is set.
        self.assert_smartfee_has_no_estimate(node.estimatesmartfee(1008), 0)

        for extra_blocks in [4, 10, 20]:
            self.generate(node, extra_blocks - (node.getblockcount() - first_recorded_height))
            block_span = node.getblockcount() - first_recorded_height
            assert_equal(block_span, extra_blocks)
            max_usable = min(HORIZONS['long'][0], block_span // 2)

            # Asking for more than is usable clamps down to max_usable ...
            self.assert_smartfee_has_no_estimate(node.estimatesmartfee(1008), max_usable)
            # ... asking for less returns the request unchanged ...
            self.assert_smartfee_has_no_estimate(node.estimatesmartfee(max_usable), max_usable)
            # ... and conf_target 1 is bumped to 2 before the clamp, per
            # "It's not possible to get reasonable estimates for confTarget of 1".
            self.assert_smartfee_has_no_estimate(node.estimatesmartfee(1), min(2, max_usable))

    def run_test(self):
        node = self.nodes[0]
        self.test_argument_validation(node)
        self.test_horizons_tracked(node)
        self.test_no_data(node)
        self.test_returned_target_tracks_block_span(node)


if __name__ == '__main__':
    EstimateFeeTest().main()
