// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <consensus/amount.h>
#include <policy/fees.h>
#include <policy/policy.h>

#include <boost/test/unit_test.hpp>

#include <set>

BOOST_AUTO_TEST_SUITE(policy_fee_tests)

BOOST_AUTO_TEST_CASE(FeeRounder)
{
    FastRandomContext rng{/*fDeterministic=*/true};
    FeeFilterRounder fee_rounder{CFeeRate{DEFAULT_MIN_RELAY_TX_FEE}, rng};

    // arg: the buckets start at half the minimum relay fee and grow by 1.1 each step.
    // check that 200000 rounds to 194871 or 214358
    std::set<CAmount> results;
    while (results.size() < 2) {
        results.emplace(fee_rounder.round(DEFAULT_MIN_RELAY_TX_FEE));
    }
    BOOST_CHECK_EQUAL(*results.begin(), 194871);
    BOOST_CHECK_EQUAL(*++results.begin(), 214358);

    // check that negative amounts rounds to 0
    BOOST_CHECK_EQUAL(fee_rounder.round(-0), 0);
    BOOST_CHECK_EQUAL(fee_rounder.round(-1), 0);

    // check that MAX_MONEY rounds to 9270906881
    BOOST_CHECK_EQUAL(fee_rounder.round(MAX_MONEY), 9270906881);
}

BOOST_AUTO_TEST_SUITE_END()
