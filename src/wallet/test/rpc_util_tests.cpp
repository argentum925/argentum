// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <wallet/rpc/util.h>

#include <rpc/protocol.h>
#include <univalue.h>
#include <util/translation.h>
#include <wallet/db.h>

#include <boost/test/unit_test.hpp>

namespace wallet {

BOOST_AUTO_TEST_SUITE(wallet_util_tests)

BOOST_AUTO_TEST_CASE(util_ParseISO8601DateTime)
{
    BOOST_CHECK_EQUAL(ParseISO8601DateTime("1970-01-01T00:00:00Z"), 0);
    BOOST_CHECK_EQUAL(ParseISO8601DateTime("1960-01-01T00:00:00Z"), 0);
    BOOST_CHECK_EQUAL(ParseISO8601DateTime("2000-01-01T00:00:01Z"), 946684801);
    BOOST_CHECK_EQUAL(ParseISO8601DateTime("2011-09-30T23:36:17Z"), 1317425777);
    BOOST_CHECK_EQUAL(ParseISO8601DateTime("2100-12-31T23:59:59Z"), 4133980799);
}

//! The RPC error code that HandleWalletError throws for a wallet that failed with this status.
static int WalletErrorCode(DatabaseStatus status)
{
    bilingual_str error{Untranslated("error")};
    try {
        HandleWalletError(/*wallet=*/nullptr, status, error);
    } catch (const UniValue& obj) {
        return obj.find_value("code").getInt<int>();
    }
    BOOST_ERROR("HandleWalletError did not throw");
    return 0;
}

// arg: Bitcoin Core has no unit test of HandleWalletError. No functional test makes createwallet fail
// to encrypt, so this is the only test that sees that code.
BOOST_AUTO_TEST_CASE(util_HandleWalletError_codes)
{
    // The statuses that createwallet's CreateWallet sets
    BOOST_CHECK_EQUAL(WalletErrorCode(DatabaseStatus::FAILED_CREATE), RPC_WALLET_ERROR);
    BOOST_CHECK_EQUAL(WalletErrorCode(DatabaseStatus::FAILED_VERIFY), RPC_WALLET_ERROR);
    BOOST_CHECK_EQUAL(WalletErrorCode(DatabaseStatus::FAILED_ENCRYPT), RPC_WALLET_ENCRYPTION_FAILED);
    BOOST_CHECK_EQUAL(WalletErrorCode(DatabaseStatus::FAILED_NEW_UNNAMED), RPC_INVALID_PARAMETER);
    // The other case that shares the unnamed wallet's code
    BOOST_CHECK_EQUAL(WalletErrorCode(DatabaseStatus::FAILED_INVALID_BACKUP_FILE), RPC_INVALID_PARAMETER);
}

BOOST_AUTO_TEST_SUITE_END()

} // namespace wallet
