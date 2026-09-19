// Copyright (c) 2020-2021 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <key.h>
#include <test/util/setup_common.h>
#include <script/solver.h>
#include <wallet/scriptpubkeyman.h>
#include <wallet/wallet.h>
#include <wallet/test/util.h>

#include <boost/test/unit_test.hpp>

namespace wallet {
BOOST_FIXTURE_TEST_SUITE(scriptpubkeyman_tests, BasicTestingSetup)

// Test LegacyScriptPubKeyMan::CanProvide behavior, making sure it returns true
// for recognized scripts even when keys may not be available for signing.
BOOST_AUTO_TEST_CASE(CanProvide)
{
    // Set up wallet and keyman variables.
    CWallet wallet(m_node.chain.get(), "", CreateMockableWalletDatabase());
    LegacyScriptPubKeyMan& keyman = *wallet.GetOrCreateLegacyScriptPubKeyMan();

    // Make a 1 of 2 multisig script
    std::vector<CKey> keys(2);
    std::vector<CPubKey> pubkeys;
    for (CKey& key : keys) {
        key.MakeNewKey(true);
        pubkeys.emplace_back(key.GetPubKey());
    }
    CScript multisig_script = GetScriptForMultisig(1, pubkeys);
    CScript p2sh_script = GetScriptForDestination(ScriptHash(multisig_script));
    SignatureData data;

    // Verify the p2sh(multisig) script is not recognized until the multisig
    // script is added to the keystore to make it solvable
    BOOST_CHECK(!keyman.CanProvide(p2sh_script, data));
    keyman.AddCScript(multisig_script);
    BOOST_CHECK(keyman.CanProvide(p2sh_script, data));
}

// arg: MigrateToDescriptor rebuilds each HD chain as a ranged combo() descriptor topped up to the keypool size. A chain
// with fewer derived keys -- an original argentum wallet, whose keypool default was 100, not yet topped up to this
// tree's 1000 -- makes migration fail cleanly with the keypool message instead of hitting upstream's assert.
BOOST_AUTO_TEST_CASE(migrate_hd_chain_shorter_than_keypool)
{
    const unsigned int keypool_size{5};

    // Control: a chain topped up to the keypool size migrates. Each case has its own wallet database, because
    // migration writes the chain's descriptor and a second identical write is refused.
    {
        CWallet wallet(m_node.chain.get(), "", CreateMockableWalletDatabase());
        LOCK(wallet.cs_wallet);
        LegacyScriptPubKeyMan keyman(wallet, keypool_size);
        keyman.SetHDSeed(keyman.GenerateNewSeed());
        BOOST_REQUIRE(keyman.TopUp(keypool_size));
        bilingual_str error;
        BOOST_CHECK(keyman.MigrateToDescriptor(error).has_value());
        BOOST_CHECK(error.empty());
    }

    CWallet wallet(m_node.chain.get(), "", CreateMockableWalletDatabase());
    LOCK(wallet.cs_wallet);
    LegacyScriptPubKeyMan keyman(wallet, keypool_size);
    keyman.SetHDSeed(keyman.GenerateNewSeed());
    BOOST_REQUIRE(keyman.TopUp(keypool_size - 2));
    bilingual_str error;
    BOOST_CHECK(!keyman.MigrateToDescriptor(error).has_value());
    BOOST_CHECK_EQUAL(error.original, "This wallet has fewer derived keys than the current keypool size, so it cannot "
                                      "be migrated as-is. Load the wallet and, if it is encrypted, unlock it with "
                                      "'walletpassphrase' first (this tops up the keypool), then run 'migratewallet' again.");
}

BOOST_AUTO_TEST_SUITE_END()
} // namespace wallet
