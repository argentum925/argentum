// Copyright (c) 2026 The argentum developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <auxpow.h>
#include <chainparams.h>
#include <consensus/validation.h>
#include <primitives/block.h>
#include <primitives/transaction.h>
#include <streams.h>
#include <test/fuzz/FuzzedDataProvider.h>
#include <test/fuzz/fuzz.h>
#include <test/fuzz/util.h>
#include <uint256.h>
#include <util/chaintype.h>
#include <validation.h>
#include <version.h>

#include <cassert>
#include <cstdint>
#include <limits>
#include <memory>
#include <optional>
#include <string>
#include <vector>

// arg: fuzz test of the strict chain ID rule (CheckStrictChainId and CheckStrictChainIdProof). The oracle below is
// written from the rule's stated behaviour, not from its code: it reads the version bits by hand and takes the
// expected chain ID field and start height per net as literals. It never calls GetChainId(), IsLegacy() or
// StrictChainIdField().

namespace {

struct Net {
    std::unique_ptr<const CChainParams> params;
    uint32_t field;     // arg: the chain ID field (version bits 16-31) our blocks must carry
    uint32_t bare_id;   // arg: the bare nAuxpowChainId, without the BIP9 top bit folded in
    int64_t start;      // arg: nStrictChainIdHeight, the first height the rule applies at
};

std::vector<Net> g_nets;

// arg: regtest start height set through the regtest-only override, so the boundary is fuzzed at an ordinary height.
constexpr int REGTEST_OVERRIDE_START{1000};

void initialize_strict_chain_id()
{
    SelectParams(ChainType::MAIN);
    // arg: literals: main/test/signet 0x04A3 folded to 0x24A3, regtest 0x005A folded to 0x205A; main starts at
    // 7,650,000, testnet and signet at 0, regtest is parked at 0x7FFFFFFF unless overridden.
    g_nets.push_back({CChainParams::Main(), 0x24A3, 0x04A3, 7650000});
    g_nets.push_back({CChainParams::TestNet(), 0x24A3, 0x04A3, 0});
    g_nets.push_back({CChainParams::SigNet({}), 0x24A3, 0x04A3, 0});
    g_nets.push_back({CChainParams::RegTest({}), 0x205A, 0x005A, 0x7FFFFFFF});
    CChainParams::RegTestOptions opts{};
    opts.strict_chain_id_height = REGTEST_OVERRIDE_START;
    g_nets.push_back({CChainParams::RegTest(opts), 0x205A, 0x005A, REGTEST_OVERRIDE_START});
    // arg: pin the literals to the params, so a changed constant fails here loudly instead of weakening the oracle.
    for (const Net& net : g_nets) {
        const Consensus::Params& c = net.params->GetConsensus();
        assert(c.nStrictChainIdHeight == net.start);
        assert(static_cast<uint32_t>(c.nAuxpowChainId) == net.bare_id);
    }
}

// arg: a version word whose chain ID part is often one of the values the rule tells apart.
int32_t ConsumeVersion(FuzzedDataProvider& fdp, const Net& net)
{
    switch (fdp.ConsumeIntegralInRange<int>(0, 3)) {
    case 0:
        return 1; // a legacy (version 1) block
    case 1:
        return fdp.ConsumeIntegral<int32_t>();
    case 2: {
        const uint32_t ids[] = {net.field, net.bare_id, net.field + 1, net.field - 1, net.field ^ 0x8000,
                                0x23DF, 0, 0xFFFF, fdp.ConsumeIntegral<uint16_t>()};
        const uint32_t id = ids[fdp.ConsumeIntegralInRange<size_t>(0, std::size(ids) - 1)];
        const uint32_t low = fdp.ConsumeIntegral<uint16_t>();
        return static_cast<int32_t>((id << 16) | low);
    }
    default: {
        const int32_t edges[] = {0, -1, 2, std::numeric_limits<int32_t>::min(), std::numeric_limits<int32_t>::max(),
                                 static_cast<int32_t>((net.field << 16) | 1), 0x10001, 0x101};
        return edges[fdp.ConsumeIntegralInRange<size_t>(0, std::size(edges) - 1)];
    }
    }
}

int ConsumeHeight(FuzzedDataProvider& fdp, const Net& net)
{
    int64_t h;
    switch (fdp.ConsumeIntegralInRange<int>(0, 2)) {
    case 0:
        h = net.start + fdp.ConsumeIntegralInRange<int64_t>(-3, 3);
        break;
    case 1: {
        const int64_t edges[] = {0, -1, 1, std::numeric_limits<int>::min(), std::numeric_limits<int>::max()};
        h = edges[fdp.ConsumeIntegralInRange<size_t>(0, std::size(edges) - 1)];
        break;
    }
    default:
        h = fdp.ConsumeIntegral<int>();
    }
    h = std::max<int64_t>(h, std::numeric_limits<int>::min());
    h = std::min<int64_t>(h, std::numeric_limits<int>::max());
    return static_cast<int>(h);
}

// arg: a merge-mining proof built from its wire bytes (the parent header is private), with a chosen parent version.
std::unique_ptr<CAuxPow> MakeAuxpow(FuzzedDataProvider& fdp, int32_t parent_version)
{
    CDataStream ss{SER_NETWORK, PROTOCOL_VERSION};
    CMutableTransaction coinbase;
    coinbase.vin.resize(1);
    coinbase.vout.resize(1);
    ss << coinbase;
    ss << uint256{} << std::vector<uint256>{} << int{0};              // hashBlock, coinbase branch, index
    ss << std::vector<uint256>{} << fdp.ConsumeIntegral<int>();         // chain branch, chain index
    ss << parent_version << uint256{} << uint256{} << fdp.ConsumeIntegral<uint32_t>()
       << fdp.ConsumeIntegral<uint32_t>() << fdp.ConsumeIntegral<uint32_t>();
    auto auxpow = std::make_unique<CAuxPow>();
    ss >> *auxpow;
    assert(ss.empty());
    return auxpow;
}

// arg: the parent's version, read back from the proof's wire bytes (the last 80 bytes are the parent header).
int32_t ParentVersionFromWire(const CAuxPow& auxpow)
{
    CDataStream ss{SER_NETWORK, PROTOCOL_VERSION};
    ss << auxpow;
    assert(ss.size() >= 80);
    const auto* p = reinterpret_cast<const uint8_t*>(ss.data()) + ss.size() - 80;
    return static_cast<int32_t>(uint32_t{p[0]} | (uint32_t{p[1]} << 8) | (uint32_t{p[2]} << 16) | (uint32_t{p[3]} << 24));
}

void CheckOne(const CBlockHeader& header, const Net& net, int height)
{
    const Consensus::Params& params = net.params->GetConsensus();

    // arg: the oracle, from the stated rule. Below the start height everything passes. From it, a non-legacy block
    // (version word exactly 1 is legacy) must carry the field in version bits 16-31, else bad-chain-id; and a block
    // with a merge-mining proof attached whose parent carries the field in its bits 16-31 is refused,
    // bad-parent-chain-id. "Attached" means the proof object is present: the version's auxpow flag alone is not a
    // proof.
    const bool active = static_cast<int64_t>(height) >= net.start;
    const uint32_t version = static_cast<uint32_t>(header.nVersion);
    const bool own_ok = version == 1 || (version >> 16) == net.field;
    const bool parent_bad = header.auxpow && (static_cast<uint32_t>(ParentVersionFromWire(*header.auxpow)) >> 16) == net.field;
    const bool want_full = !active || (own_ok && !parent_bad);
    const bool want_proof = !active || !parent_bad;

    BlockValidationState full_state;
    const bool full = CheckStrictChainId(header, full_state, params, height);
    BlockValidationState proof_state;
    const bool proof = CheckStrictChainIdProof(header, proof_state, params, height);

    assert(full == want_full);
    assert(proof == want_proof);
    assert(full_state.IsValid() == full);
    assert(proof_state.IsValid() == proof);
    if (!full) {
        assert(full_state.GetResult() == BlockValidationResult::BLOCK_INVALID_HEADER);
        assert(full_state.GetRejectReason() == (own_ok ? "bad-parent-chain-id" : "bad-chain-id"));
    }
    if (!proof) {
        assert(proof_state.GetResult() == BlockValidationResult::BLOCK_INVALID_HEADER);
        assert(proof_state.GetRejectReason() == "bad-parent-chain-id");
    }
    // arg: the two functions agree: the full check fails on the proof part exactly when the proof check fails and
    // the block's own chain ID passed.
    const bool full_failed_on_proof = !full && full_state.GetRejectReason() == "bad-parent-chain-id";
    assert(full_failed_on_proof == (!proof && own_ok));
    if (!proof) assert(!full);
}

} // namespace

FUZZ_TARGET(strict_chain_id, .init = initialize_strict_chain_id)
{
    FuzzedDataProvider fdp(buffer.data(), buffer.size());
    for (const Net& net : g_nets) {
        CBlockHeader header;
        if (fdp.ConsumeIntegralInRange<int>(0, 7) == 0) {
            // arg: a header straight off the wire: the auxpow flag and the proof's presence go together here.
            std::optional<CBlockHeader> wire = ConsumeDeserializable<CBlockHeader>(fdp);
            if (!wire) continue;
            header = std::move(*wire);
        } else {
            header.nVersion = ConsumeVersion(fdp, net);
            header.nTime = fdp.ConsumeIntegral<uint32_t>();
            header.nBits = fdp.ConsumeIntegral<uint32_t>();
            header.nNonce = fdp.ConsumeIntegral<uint32_t>();
            // arg: the flag and the proof are set apart, so all four flag/proof cases are reached.
            if (fdp.ConsumeBool()) header.SetAuxpowVersion(fdp.ConsumeBool());
            if (fdp.ConsumeBool()) header.auxpow = MakeAuxpow(fdp, ConsumeVersion(fdp, net));
        }
        CheckOne(header, net, ConsumeHeight(fdp, net));
    }
}
