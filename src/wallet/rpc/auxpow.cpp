// Copyright (c) 2018-2024 Daniel Kraft
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <addresstype.h>
#include <interfaces/chain.h>
#include <primitives/pureheader.h>
#include <rpc/protocol.h>
#include <rpc/util.h>
#include <script/script.h>
#include <sync.h>
#include <util/result.h>
#include <util/strencodings.h>
#include <util/translation.h>
#include <wallet/rpc/util.h>
#include <wallet/wallet.h>

#include <univalue.h>

#include <cassert>
#include <map>
#include <set>
#include <string>

namespace wallet {

namespace {

/* arg: a wallet getauxblock is just a convenience wrapper around the node-level
   createauxblock/submitauxblock engine (AuxpowMiner): it picks the coinbase
   payout from the wallet and takes the parent algo from the -algo setting. A wallet RPC
   only holds a WalletContext and must not name node-lib symbols directly (it
   would break the argentum-wallet tool link), so the engine is reached through
   the interfaces::Chain create/submitAuxBlock bridge (pwallet->chain()).

   Key management follows Namecoin -- the auxpow authority (ReservedKeysForMining):
   the coinbase key is reserved and KEPT immediately, and only a plain CScript
   (which owns no pointers into the wallet) is cached, keyed by wallet NAME. The
   key persists across the no-arg polls so repeated calls return the SAME
   template/hash, and is released only when a block actually built on it is
   submitted. Because nothing that outlives the CWallet holds a pointer into it,
   a wallet unload/reload/shutdown cannot dangle (worst case on a same-name
   reload is mining once to the other wallet's address -- never a use-after-free). */
class ReservedKeysForMining
{
private:
    struct PerWallet
    {
        /* Coinbase script already taken out of the wallet and marked kept;
           reused until a block built on it is submitted. */
        CScript coinbaseScript;
        /* Hex hashes of every block built on the current script. */
        std::set<std::string> blockHashes;
        explicit PerWallet(const CScript& scr) : coinbaseScript(scr) {}
        PerWallet(PerWallet&&) = default;
    };

    /* Keyed by CWallet::GetName() (not a raw wallet pointer). */
    std::map<std::string, PerWallet> data;
    mutable RecursiveMutex cs;

public:
    ReservedKeysForMining() = default;

    CScript GetCoinbaseScript(CWallet* pwallet)
    {
        LOCK2(cs, pwallet->cs_wallet);

        const auto mit = data.find(pwallet->GetName());
        if (mit != data.end())
            return mit->second.coinbaseScript;

        ReserveDestination rdest(pwallet, pwallet->m_default_address_type);
        const auto op_dest = rdest.GetReservedDestination(/*internal=*/false);
        if (!op_dest)
            throw JSONRPCError(RPC_WALLET_KEYPOOL_RAN_OUT,
                               util::ErrorString(op_dest).original);
        rdest.KeepDestination();

        const CScript res = GetScriptForDestination(*op_dest);
        data.emplace(pwallet->GetName(), PerWallet(res));
        return res;
    }

    void AddBlockHash(const CWallet* pwallet, const std::string& hashHex)
    {
        LOCK(cs);
        const auto mit = data.find(pwallet->GetName());
        // arg: tolerate a concurrently-erased entry. GetCoinbaseScript releases cs before the caller's
        // unlocked createAuxBlock; a concurrent MarkBlockSubmitted (below) can erase this wallet's entry
        // in that window, so asserting it is present aborts the node (SIGABRT) under normal pool
        // create+submit concurrency. Match the sibling's end() handling and skip -- the block was
        // already built, and not tracking its hash only delays reserved-key cleanup (never a correctness issue).
        if (mit == data.end())
            return;
        // arg: track hashes in one case. The node parses the submitted hash
        // case-insensitively, so an accepted submit must release the key no
        // matter how the submitter spelled it.
        mit->second.blockHashes.insert(ToLower(hashHex));
    }

    void MarkBlockSubmitted(const CWallet* pwallet, const std::string& hashHex)
    {
        LOCK(cs);
        const auto mit = data.find(pwallet->GetName());
        if (mit == data.end())
            return;
        if (mit->second.blockHashes.count(ToLower(hashHex)) > 0)
            data.erase(mit);
    }
};

ReservedKeysForMining g_mining_keys;

} // anonymous namespace

RPCHelpMan getauxblock()
{
    return RPCHelpMan{"getauxblock",
        "\nCreate or submit a merge-mined block.\n"
        "\nWithout arguments, creates a new block and returns information\n"
        "required to merge-mine it (the coinbase pays to a new wallet address,\n"
        "and the parent algorithm is the -algo setting, sha256d or scrypt).\n"
        "With arguments, submits a solved auxpow for a previously returned block.\n"
        "\nThis is a wallet convenience wrapper around the createauxblock and\n"
        "submitauxblock RPCs.\n",
        {
            {"hash", RPCArg::Type::STR_HEX, RPCArg::Optional::OMITTED, "Hash of the block to submit"},
            {"auxpow", RPCArg::Type::STR_HEX, RPCArg::Optional::OMITTED, "Serialised auxpow found"},
        },
        {
            RPCResult{"without arguments",
                RPCResult::Type::OBJ, "", "",
                {
                    {RPCResult::Type::STR_HEX, "hash", "hash of the created block"},
                    {RPCResult::Type::NUM, "chainid", "chain ID for this block"},
                    {RPCResult::Type::STR_HEX, "previousblockhash", "hash of the previous block"},
                    {RPCResult::Type::NUM, "coinbasevalue", "value of the block's coinbase"},
                    {RPCResult::Type::STR_HEX, "bits", "compressed target of the block"},
                    {RPCResult::Type::NUM, "height", "height of the block"},
                    {RPCResult::Type::STR_HEX, "target", "target in reversed byte order"},
                }},
            RPCResult{"with arguments",
                RPCResult::Type::BOOL, "", "whether the submitted block was correct"},
        },
        RPCExamples{
            HelpExampleCli("getauxblock", "")
            + HelpExampleCli("getauxblock", "\"hash\" \"serialised auxpow\"")
            + HelpExampleRpc("getauxblock", "")
        },
        [&](const RPCHelpMan& self, const JSONRPCRequest& request) -> UniValue
{
    const std::shared_ptr<CWallet> pwallet = GetWalletForJSONRPCRequest(request);
    if (!pwallet) return UniValue::VNULL;

    // A private-keys-disabled (watch-only) wallet cannot spend a coinbase, so it
    // must not merge-mine. CanGetAddresses() alone is not enough -- a ranged
    // watch-only descriptor reports true and would yield an unspendable template.
    if (pwallet->IsWalletFlagSet(WALLET_FLAG_DISABLE_PRIVATE_KEYS))
        throw JSONRPCError(RPC_WALLET_ERROR, "Error: Private keys are disabled for this wallet");

    /* Submit a block (two arguments). */
    if (!request.params[0].isNull() && !request.params[1].isNull()) {
        const std::string& hash = request.params[0].get_str();
        const bool fAccepted = pwallet->chain().submitAuxBlock(
            hash, request.params[1].get_str());
        if (fAccepted)
            g_mining_keys.MarkBlockSubmitted(pwallet.get(), hash);
        return fAccepted;
    }

    if (!request.params[0].isNull() || !request.params[1].isNull())
        throw JSONRPCError(RPC_INVALID_PARAMETER,
                           "getauxblock takes either zero or two arguments");

    /* Create a block (no arguments). The coinbase key is reserved+kept once per
       wallet and cached as a plain script, so repeated polls return the same
       template/hash until a block built on it is submitted. */
    const CScript coinbase_script = g_mining_keys.GetCoinbaseScript(pwallet.get());
    UniValue res = pwallet->chain().createAuxBlock(coinbase_script, pwallet->chain().miningAlgo());
    g_mining_keys.AddBlockHash(pwallet.get(), res["hash"].get_str());
    return res;
},
    };
}

} // namespace wallet
