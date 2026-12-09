// Copyright (c) 2010 Satoshi Nakamoto
// Copyright (c) 2009-2022 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <chainparams.h>

#include <chainparamsbase.h>
#include <common/args.h>
#include <consensus/params.h>
#include <deploymentinfo.h>
#include <logging.h>
#include <tinyformat.h>
#include <util/chaintype.h>
#include <util/strencodings.h>
#include <util/string.h>

#include <cassert>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <vector>

void ReadSigNetArgs(const ArgsManager& args, CChainParams::SigNetOptions& options)
{
    if (args.IsArgSet("-signetseednode")) {
        options.seeds.emplace(args.GetArgs("-signetseednode"));
    }
    if (args.IsArgSet("-signetchallenge")) {
        const auto signet_challenge = args.GetArgs("-signetchallenge");
        if (signet_challenge.size() != 1) {
            throw std::runtime_error("-signetchallenge cannot be multiple values.");
        }
        const auto val{TryParseHex<uint8_t>(signet_challenge[0])};
        if (!val) {
            throw std::runtime_error(strprintf("-signetchallenge must be hex, not '%s'.", signet_challenge[0]));
        }
        options.challenge.emplace(*val);
    }
}

// arg: a regtest height switch takes a whole number from 0 up to, not including, INT_MAX, as
// -testactivationheight does. Text, a negative number, an empty value or the -no form stops startup
// instead of reading as 0 or passing through.
static void ReadHeightArg(const ArgsManager& args, const std::string& name, std::optional<int>& out)
{
    if (!args.IsArgSet(name)) return;
    if (args.IsArgNegated(name)) {
        throw std::runtime_error(strprintf("Invalid height value (-no%s) for %s=height.", name.substr(1), name));
    }
    const std::string value{args.GetArg(name, "")};
    int32_t height;
    if (!ParseInt32(value, &height) || height < 0 || height >= std::numeric_limits<int>::max()) {
        throw std::runtime_error(strprintf("Invalid height value (%s) for %s=height.", value, name));
    }
    out = height;
}

void ReadRegTestArgs(const ArgsManager& args, CChainParams::RegTestOptions& options)
{
    if (auto value = args.GetBoolArg("-fastprune")) options.fastprune = *value;
    if (auto value = args.GetBoolArg("-enforcesequentialalgo")) options.enforce_sequential_algo = *value;

    // arg: regtest-only override of the VerusHash algo-swap height (for P2P accept/reject testing).
    ReadHeightArg(args, "-verusswapheight", options.verus_swap_height);

    // arg: regtest-only override of the DigitalSilver economics height (subsidy boundary + P2P tests).
    ReadHeightArg(args, "-digitalsilverheight", options.digital_silver_height);
    ReadHeightArg(args, "-strictalgofieldheight", options.strict_algo_field_height);
    ReadHeightArg(args, "-strictchainidheight", options.strict_chain_id_height);
    ReadHeightArg(args, "-startauxpowheight", options.start_aux_pow);
    ReadHeightArg(args, "-consensuscleanupheight", options.consensus_cleanup_height);
    // arg: regtest-only override of the BIP146 (LOW_S/NULLFAIL) boundary, so a test can stage
    // pre-BIP146 script rules (e.g. exercise DERSIG activation with LOW_S out of range).
    ReadHeightArg(args, "-bip146height", options.bip146_height);

    // arg: regtest-only override of the PoW window [start,end] so a functional test can
    // exercise the in-window PoW rule (declared/sha256d/pin accept + forged-no-work reject) over the wire.
    ReadHeightArg(args, "-powwindowstart", options.pow_window_start);
    ReadHeightArg(args, "-powwindowend", options.pow_window_end);

    // arg: regtest-only extra checkpoint "<height>:<hash>", so a test can reach the checkpoint rule
    // in ContextualCheckBlockHeader. Regtest's shipped checkpoint set is genesis alone, which no
    // block can precede, leaving that rule unreachable on this net.
    if (args.IsArgSet("-checkpoint")) {
        const std::string arg{args.GetArg("-checkpoint", "")};
        const auto sep{arg.find(':')};
        if (sep == std::string::npos) {
            throw std::runtime_error(strprintf("Invalid format (%s) for -checkpoint=height:hash.", arg));
        }
        int32_t height;
        if (!ParseInt32(arg.substr(0, sep), &height) || height < 0) {
            throw std::runtime_error(strprintf("Invalid height (%s) for -checkpoint=height:hash.", arg));
        }
        const std::string hash_str{arg.substr(sep + 1)};
        if (hash_str.size() != 64 || !IsHex(hash_str)) {
            throw std::runtime_error(strprintf("Invalid hash (%s) for -checkpoint=height:hash.", arg));
        }
        options.extra_checkpoint = std::make_pair(int{height}, uint256S(hash_str));
    }

    for (const std::string& arg : args.GetArgs("-testactivationheight")) {
        const auto found{arg.find('@')};
        if (found == std::string::npos) {
            throw std::runtime_error(strprintf("Invalid format (%s) for -testactivationheight=name@height.", arg));
        }

        const auto value{arg.substr(found + 1)};
        int32_t height;
        if (!ParseInt32(value, &height) || height < 0 || height >= std::numeric_limits<int>::max()) {
            throw std::runtime_error(strprintf("Invalid height value (%s) for -testactivationheight=name@height.", arg));
        }

        const auto deployment_name{arg.substr(0, found)};
        if (const auto buried_deployment = GetBuriedDeployment(deployment_name)) {
            options.activation_heights[*buried_deployment] = height;
        } else {
            throw std::runtime_error(strprintf("Invalid name (%s) for -testactivationheight=name@height.", arg));
        }
    }

    if (!args.IsArgSet("-vbparams")) return;

    for (const std::string& strDeployment : args.GetArgs("-vbparams")) {
        std::vector<std::string> vDeploymentParams = SplitString(strDeployment, ':');
        if (vDeploymentParams.size() < 3 || 4 < vDeploymentParams.size()) {
            throw std::runtime_error("Version bits parameters malformed, expecting deployment:start:end[:min_activation_height]");
        }
        CChainParams::VersionBitsParameters vbparams{};
        if (!ParseInt64(vDeploymentParams[1], &vbparams.start_time)) {
            throw std::runtime_error(strprintf("Invalid nStartTime (%s)", vDeploymentParams[1]));
        }
        if (!ParseInt64(vDeploymentParams[2], &vbparams.timeout)) {
            throw std::runtime_error(strprintf("Invalid nTimeout (%s)", vDeploymentParams[2]));
        }
        if (vDeploymentParams.size() >= 4) {
            if (!ParseInt32(vDeploymentParams[3], &vbparams.min_activation_height)) {
                throw std::runtime_error(strprintf("Invalid min_activation_height (%s)", vDeploymentParams[3]));
            }
        } else {
            vbparams.min_activation_height = 0;
        }
        bool found = false;
        for (int j=0; j < (int)Consensus::MAX_VERSION_BITS_DEPLOYMENTS; ++j) {
            if (vDeploymentParams[0] == VersionBitsDeploymentInfo[j].name) {
                options.version_bits_parameters[Consensus::DeploymentPos(j)] = vbparams;
                found = true;
                LogPrintf("Setting version bits activation parameters for %s to start=%ld, timeout=%ld, min_activation_height=%d\n", vDeploymentParams[0], vbparams.start_time, vbparams.timeout, vbparams.min_activation_height);
                break;
            }
        }
        if (!found) {
            throw std::runtime_error(strprintf("Invalid deployment (%s)", vDeploymentParams[0]));
        }
    }
}

static std::unique_ptr<const CChainParams> globalChainParams;

const CChainParams &Params() {
    assert(globalChainParams);
    return *globalChainParams;
}

std::unique_ptr<const CChainParams> CreateChainParams(const ArgsManager& args, const ChainType chain)
{
    switch (chain) {
    case ChainType::MAIN:
        return CChainParams::Main();
    case ChainType::TESTNET:
        return CChainParams::TestNet();
    case ChainType::SIGNET: {
        auto opts = CChainParams::SigNetOptions{};
        ReadSigNetArgs(args, opts);
        return CChainParams::SigNet(opts);
    }
    case ChainType::REGTEST: {
        auto opts = CChainParams::RegTestOptions{};
        ReadRegTestArgs(args, opts);
        return CChainParams::RegTest(opts);
    }
    }
    assert(false);
}

void SelectParams(const ChainType chain)
{
    SelectBaseParams(chain);
    globalChainParams = CreateChainParams(gArgs, chain);
}
