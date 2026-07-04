// Copyright (c) 2018-2024 Daniel Kraft
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <addresstype.h>
#include <key_io.h>
#include <node/context.h>
#include <primitives/pureheader.h>
#include <rpc/auxpow_miner.h>
#include <rpc/server.h>
#include <rpc/server_util.h>
#include <rpc/util.h>
#include <script/script.h>
#include <univalue.h>

using node::NodeContext;

namespace {

/* arg: merge-mining (auxpow) is permitted only on SHA256D and SCRYPT; the other
   four algos are always native (matches the CheckAuxPowProofOfWork rule).
   Parse the optional algo argument and enforce that restriction. */
int ParseAuxAlgo(const UniValue& param)
{
    // arg: strict-parse. GetAlgoByName returns the fallback for an UNRECOGNIZED name, so passing the
    // sha256d default there means a typo (e.g. "scrpyt") silently resolves to sha256d and hands a
    // scrypt pool the wrong templates -- 100% silent share rejection. Use a -1 sentinel so an
    // unknown (or disallowed) algo is rejected explicitly below.
    const int algo = param.isNull()
        ? ALGO_SHA256D
        : GetAlgoByName(param.get_str(), -1);
    if (algo != ALGO_SHA256D && algo != ALGO_SCRYPT)
        throw JSONRPCError(RPC_INVALID_PARAMETER,
                           "auxpow is only allowed on the sha256d and scrypt algorithms");
    return algo;
}

} // anonymous namespace

static RPCHelpMan createauxblock()
{
    return RPCHelpMan{"createauxblock",
        "\nCreates a new block and returns information required to merge-mine it.\n",
        {
            {"address", RPCArg::Type::STR, RPCArg::Optional::NO, "Payout address for the coinbase transaction"},
            {"algo", RPCArg::Type::STR, RPCArg::Default{GetAlgoName(ALGO_SHA256D)}, "Parent mining algorithm (sha256d or scrypt)"},
        },
        RPCResult{
            RPCResult::Type::OBJ, "", "",
            {
                {RPCResult::Type::STR_HEX, "hash", "hash of the created block"},
                {RPCResult::Type::NUM, "chainid", "chain ID for this block"},
                {RPCResult::Type::STR_HEX, "previousblockhash", "hash of the previous block"},
                {RPCResult::Type::NUM, "coinbasevalue", "value of the block's coinbase"},
                {RPCResult::Type::STR_HEX, "bits", "compressed target of the block"},
                {RPCResult::Type::NUM, "height", "height of the block"},
                {RPCResult::Type::STR_HEX, "target", "target in reversed byte order, deprecated"},
            },
        },
        RPCExamples{
            HelpExampleCli("createauxblock", "\"address\"")
            + HelpExampleRpc("createauxblock", "\"address\"")
        },
        [&](const RPCHelpMan& self, const JSONRPCRequest& request) -> UniValue
{
    /* Check coinbase payout address. */
    const CTxDestination coinbaseScript
        = DecodeDestination(request.params[0].get_str());
    if (!IsValidDestination(coinbaseScript))
        throw JSONRPCError(RPC_INVALID_ADDRESS_OR_KEY, "Invalid coinbase payout address");
    const CScript scriptPubKey = GetScriptForDestination(coinbaseScript);

    const int algo = ParseAuxAlgo(request.params[1]);

    const NodeContext& node = EnsureAnyNodeContext(request.context);
    return AuxpowMiner::get().createAuxBlock(node, scriptPubKey, algo);
},
    };
}

static RPCHelpMan submitauxblock()
{
    return RPCHelpMan{"submitauxblock",
        "\nSubmits a solved auxpow for a block that was previously created by 'createauxblock'.\n",
        {
            {"hash", RPCArg::Type::STR_HEX, RPCArg::Optional::NO, "Hash of the block to submit"},
            {"auxpow", RPCArg::Type::STR_HEX, RPCArg::Optional::NO, "Serialised auxpow found"},
        },
        RPCResult{RPCResult::Type::BOOL, "", "whether the submitted block was correct"},
        RPCExamples{
            HelpExampleCli("submitauxblock", "\"hash\" \"serialised auxpow\"")
            + HelpExampleRpc("submitauxblock", "\"hash\" \"serialised auxpow\"")
        },
        [&](const RPCHelpMan& self, const JSONRPCRequest& request) -> UniValue
{
    const NodeContext& node = EnsureAnyNodeContext(request.context);
    return AuxpowMiner::get().submitAuxBlock(node,
                                             request.params[0].get_str(),
                                             request.params[1].get_str());
},
    };
}

void RegisterAuxpowRPCCommands(CRPCTable& t)
{
    static const CRPCCommand commands[]{
        {"mining", &createauxblock},
        {"mining", &submitauxblock},
    };
    for (const auto& c : commands) {
        t.appendCommand(c.name, &c);
    }
}
