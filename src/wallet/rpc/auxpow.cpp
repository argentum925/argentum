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
#include <util/translation.h>
#include <wallet/rpc/util.h>
#include <wallet/wallet.h>

#include <univalue.h>

#include <memory>

namespace wallet {

namespace {

/* arg: a wallet getauxblock is just a convenience wrapper around the node-level
   createauxblock/submitauxblock engine (AuxpowMiner): it picks the coinbase
   payout from the wallet and defaults the parent algo to sha256d. A wallet RPC
   only holds a WalletContext and must not name node-lib symbols directly (it
   would break the digibyte-wallet tool link), so the engine is reached through
   the interfaces::Chain create/submitAuxBlock bridge (pwallet->chain()).

   The reserved coinbase destination must persist across the no-arg polls so
   that repeated calls return the SAME block template/hash until a block is
   found (a fresh key each poll would change the hash out from under the miner).
   This mirrors v14's static CReserveScript. */
RecursiveMutex cs_aux_wallet;
std::unique_ptr<ReserveDestination> g_aux_reservedest GUARDED_BY(cs_aux_wallet);
CScript g_aux_script GUARDED_BY(cs_aux_wallet);
const CWallet* g_aux_wallet GUARDED_BY(cs_aux_wallet) = nullptr;

} // anonymous namespace

RPCHelpMan getauxblock()
{
    return RPCHelpMan{"getauxblock",
        "\nCreate or submit a merge-mined block.\n"
        "\nWithout arguments, creates a new block and returns information\n"
        "required to merge-mine it (the coinbase pays to a new wallet address,\n"
        "and the parent algorithm is sha256d).  With arguments, submits a\n"
        "solved auxpow for a previously returned block.\n"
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
                    {RPCResult::Type::STR, "bits", "compressed target of the block"},
                    {RPCResult::Type::NUM, "height", "height of the block"},
                    {RPCResult::Type::STR_HEX, "target", "target in reversed byte order, deprecated"},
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

    /* Submit a block (two arguments). */
    if (!request.params[0].isNull() && !request.params[1].isNull()) {
        const bool fAccepted = pwallet->chain().submitAuxBlock(
            request.params[0].get_str(), request.params[1].get_str());
        if (fAccepted) {
            LOCK(cs_aux_wallet);
            if (g_aux_reservedest) {
                LOCK(pwallet->cs_wallet);
                g_aux_reservedest->KeepDestination();
            }
            g_aux_reservedest.reset();
            g_aux_wallet = nullptr;
            g_aux_script.clear();
        }
        return fAccepted;
    }

    if (!request.params[0].isNull() || !request.params[1].isNull())
        throw JSONRPCError(RPC_INVALID_PARAMETER,
                           "getauxblock takes either zero or two arguments");

    /* Create a block (no arguments). Reserve (once) a persistent coinbase
       destination so repeated polls return the same template/hash. */
    LOCK(cs_aux_wallet);
    if (!g_aux_reservedest || g_aux_wallet != pwallet.get()) {
        LOCK(pwallet->cs_wallet);
        if (!pwallet->CanGetAddresses())
            throw JSONRPCError(RPC_WALLET_KEYPOOL_RAN_OUT,
                               "Error: Keypool ran out, please call keypoolrefill first");
        auto reservedest = std::make_unique<ReserveDestination>(
            pwallet.get(), pwallet->m_default_address_type);
        auto op_dest = reservedest->GetReservedDestination(/*internal=*/false);
        if (!op_dest)
            throw JSONRPCError(RPC_WALLET_KEYPOOL_RAN_OUT,
                               util::ErrorString(op_dest).original);
        g_aux_script = GetScriptForDestination(*op_dest);
        g_aux_reservedest = std::move(reservedest);
        g_aux_wallet = pwallet.get();
    }

    return pwallet->chain().createAuxBlock(g_aux_script, ALGO_SHA256D);
},
    };
}

} // namespace wallet
