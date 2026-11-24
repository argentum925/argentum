// Copyright (c) 2011-2022 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <test/data/key_io_invalid.json.h>
#include <test/data/key_io_valid.json.h>

#include <key.h>
#include <key_io.h>
#include <script/script.h>
#include <test/util/json.h>
#include <test/util/setup_common.h>
#include <util/chaintype.h>
#include <util/strencodings.h>

#include <boost/test/unit_test.hpp>

#include <univalue.h>

BOOST_FIXTURE_TEST_SUITE(key_io_tests, BasicTestingSetup)

// Goal: check that parsed keys match test payload
BOOST_AUTO_TEST_CASE(key_io_valid_parse)
{
    UniValue tests = read_json(json_tests::key_io_valid);
    CKey privkey;
    CTxDestination destination;
    SelectParams(ChainType::MAIN);

    for (unsigned int idx = 0; idx < tests.size(); idx++) {
        const UniValue& test = tests[idx];
        std::string strTest = test.write();
        if (test.size() < 3) { // Allow for extra stuff (useful for comments)
            BOOST_ERROR("Bad test: " << strTest);
            continue;
        }
        std::string exp_base58string = test[0].get_str();
        const std::vector<std::byte> exp_payload{ParseHex<std::byte>(test[1].get_str())};
        const UniValue &metadata = test[2].get_obj();
        bool isPrivkey = metadata.find_value("isPrivkey").get_bool();
        SelectParams(ChainTypeFromString(metadata.find_value("chain").get_str()).value());
        bool try_case_flip = metadata.find_value("tryCaseFlip").isNull() ? false : metadata.find_value("tryCaseFlip").get_bool();
        if (isPrivkey) {
            bool isCompressed = metadata.find_value("isCompressed").get_bool();
            // Must be valid private key
            privkey = DecodeSecret(exp_base58string);
            BOOST_CHECK_MESSAGE(privkey.IsValid(), "!IsValid:" + strTest);
            BOOST_CHECK_MESSAGE(privkey.IsCompressed() == isCompressed, "compressed mismatch:" + strTest);
            BOOST_CHECK_MESSAGE(Span{privkey} == Span{exp_payload}, "key mismatch:" + strTest);

            // Private key must be invalid public key
            destination = DecodeDestination(exp_base58string);
            BOOST_CHECK_MESSAGE(!IsValidDestination(destination), "IsValid privkey as pubkey:" + strTest);
        } else {
            // Must be valid public key
            destination = DecodeDestination(exp_base58string);
            CScript script = GetScriptForDestination(destination);
            BOOST_CHECK_MESSAGE(IsValidDestination(destination), "!IsValid:" + strTest);
            BOOST_CHECK_EQUAL(HexStr(script), HexStr(exp_payload));

            // Try flipped case version
            std::string flipped_string = exp_base58string;
            
            // Check if this is a bech32 address
            bool is_bech32 = (flipped_string.find("ag1") == 0 || flipped_string.find("tag1") == 0 ||
                              flipped_string.find("agrt1") == 0 || flipped_string.find("bc1") == 0 ||
                              flipped_string.find("tb1") == 0 || flipped_string.find("bcrt1") == 0);
            
            if (is_bech32 && try_case_flip) {
                // For bech32 addresses with tryCaseFlip, convert to all uppercase (valid bech32)
                for (char& c : flipped_string) {
                    if (c >= 'a' && c <= 'z') {
                        c = (c - 'a') + 'A';
                    }
                }
            } else {
                // For base58 addresses, flip each character individually
                for (char& c : flipped_string) {
                    if (c >= 'a' && c <= 'z') {
                        c = (c - 'a') + 'A';
                    } else if (c >= 'A' && c <= 'Z') {
                        c = (c - 'A') + 'a';
                    }
                }
            }
            
            destination = DecodeDestination(flipped_string);
            BOOST_CHECK_MESSAGE(IsValidDestination(destination) == try_case_flip, "!IsValid case flipped:" + strTest);
            if (IsValidDestination(destination)) {
                script = GetScriptForDestination(destination);
                BOOST_CHECK_EQUAL(HexStr(script), HexStr(exp_payload));
            }

            // Public key must be invalid private key
            privkey = DecodeSecret(exp_base58string);
            BOOST_CHECK_MESSAGE(!privkey.IsValid(), "IsValid pubkey as privkey:" + strTest);
        }
    }
}

// Goal: check that generated keys match test vectors
BOOST_AUTO_TEST_CASE(key_io_valid_gen)
{
    UniValue tests = read_json(json_tests::key_io_valid);

    for (unsigned int idx = 0; idx < tests.size(); idx++) {
        const UniValue& test = tests[idx];
        std::string strTest = test.write();
        if (test.size() < 3) // Allow for extra stuff (useful for comments)
        {
            BOOST_ERROR("Bad test: " << strTest);
            continue;
        }
        std::string exp_base58string = test[0].get_str();
        std::vector<unsigned char> exp_payload = ParseHex(test[1].get_str());
        const UniValue &metadata = test[2].get_obj();
        bool isPrivkey = metadata.find_value("isPrivkey").get_bool();
        SelectParams(ChainTypeFromString(metadata.find_value("chain").get_str()).value());
        if (isPrivkey) {
            bool isCompressed = metadata.find_value("isCompressed").get_bool();
            CKey key;
            key.Set(exp_payload.begin(), exp_payload.end(), isCompressed);
            assert(key.IsValid());
            BOOST_CHECK_MESSAGE(EncodeSecret(key) == exp_base58string, "result mismatch: " + strTest);
        } else {
            CTxDestination dest;
            CScript exp_script(exp_payload.begin(), exp_payload.end());
            BOOST_CHECK(ExtractDestination(exp_script, dest));
            std::string address = EncodeDestination(dest);

            BOOST_CHECK_EQUAL(address, exp_base58string);
        }
    }

    SelectParams(ChainType::MAIN);
}


// Goal: check that base58 parsing code is robust against a variety of corrupted data
BOOST_AUTO_TEST_CASE(key_io_invalid)
{
    UniValue tests = read_json(json_tests::key_io_invalid); // Negative testcases
    CKey privkey;
    CTxDestination destination;

    for (unsigned int idx = 0; idx < tests.size(); idx++) {
        const UniValue& test = tests[idx];
        std::string strTest = test.write();
        if (test.size() < 1) // Allow for extra stuff (useful for comments)
        {
            BOOST_ERROR("Bad test: " << strTest);
            continue;
        }
        std::string exp_base58string = test[0].get_str();

        // must be invalid as public and as private key
        for (const auto& chain : {ChainType::MAIN, ChainType::TESTNET, ChainType::SIGNET, ChainType::REGTEST}) {
            SelectParams(chain);
            destination = DecodeDestination(exp_base58string);
            BOOST_CHECK_MESSAGE(!IsValidDestination(destination), "IsValid pubkey in mainnet:" + strTest);
            privkey = DecodeSecret(exp_base58string);
            BOOST_CHECK_MESSAGE(!privkey.IsValid(), "IsValid privkey in mainnet:" + strTest);
        }
    }
}


// arg: a mainnet P2PKH address can begin with "Ag" or "AG", which lower-cases to the mainnet bech32
// prefix "ag". A mistyped one must get the base58 error, not bech32 error locations; a single-case
// bech32 string with an error must still get its locations. The addresses were made with the test
// framework's encoders (base58 version 23 for a hash of a fixed label; the BIP 173 P2WPKH program
// with HRP "ag"), then one character was changed.
BOOST_AUTO_TEST_CASE(key_io_mainnet_ag_prefix_errors)
{
    SelectParams(ChainType::MAIN);
    std::string error;
    std::vector<int> locations;

    BOOST_CHECK(IsValidDestination(DecodeDestination("AGHLXQJ91hrYZmLX7xGTTF1v9fv83pWWZe", error, &locations)));
    BOOST_CHECK_EQUAL(error, "");

    BOOST_CHECK(!IsValidDestination(DecodeDestination("AGHLXQJ91h2YZmLX7xGTTF1v9fv83pWWZe", error, &locations)));
    BOOST_CHECK_EQUAL(error, "Invalid checksum or length of Base58 address (P2PKH or P2SH)");
    BOOST_CHECK(locations.empty());

    BOOST_CHECK(IsValidDestination(DecodeDestination("ag1qw508d6qejxtdg4y5r3zarvary0c5xw7kzkrqur", error, &locations)));

    for (const std::string& typo : {std::string{"ag1qw508d6qejxtdg4y5r3zarvary0c5xw7kzkrquq"}, std::string{"AG1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KZKRQUQ"}}) {
        locations.clear();
        BOOST_CHECK(!IsValidDestination(DecodeDestination(typo, error, &locations)));
        BOOST_CHECK_EQUAL(error, "Invalid Bech32 checksum");
        BOOST_CHECK(locations == std::vector<int>{41});
    }
}

BOOST_AUTO_TEST_SUITE_END()
