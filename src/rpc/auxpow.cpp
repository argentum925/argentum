// Copyright (c) 2018-2024 Daniel Kraft
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <addresstype.h>
#include <init.h>
#include <key_io.h>
#include <node/context.h>
#include <primitives/pureheader.h>
#include <rpc/auxpow_miner.h>
#include <rpc/server.h>
#include <rpc/server_util.h>
#include <rpc/util.h>
#include <script/script.h>
#include <univalue.h>
#include <validation.h>

using node::NodeContext;

namespace {

/* arg: parse the optional algo argument; without one, use the -algo setting. AuxpowMiner::createAuxBlock, which
   createauxblock and the wallet's getauxblock both call, refuses every algo but sha256d and scrypt (the
   CheckAuxPowProofOfWork rule). */
int ParseAuxAlgo(const UniValue& param)
{
    // arg: strict-parse. GetAlgoByName returns the fallback for an UNRECOGNIZED name, so a default there would turn a
    // typo (e.g. "scrpyt") into some algo and hand the pool the wrong templates -- 100% silent share rejection. The -1
    // sentinel makes an unknown name refused by the merge-mining check instead.
    return param.isNull() ? miningAlgo : GetAlgoByName(param.get_str(), -1);
}

} // anonymous namespace

static RPCHelpMan createauxblock()
{
    return RPCHelpMan{"createauxblock",
        "\nCreates a new block and returns information required to merge-mine it.\n",
        {
            {"address", RPCArg::Type::STR, RPCArg::Optional::NO, "Payout address for the coinbase transaction"},
            {"algo", RPCArg::Type::STR, RPCArg::Default{GetAlgoName(miningAlgo)}, "Parent mining algorithm (sha256d or scrypt)"},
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
                {RPCResult::Type::STR_HEX, "target", "target in reversed byte order"},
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
