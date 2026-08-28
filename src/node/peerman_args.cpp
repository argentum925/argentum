#include <node/peerman_args.h>

#include <common/args.h>
#include <net_processing.h>

#include <algorithm>
#include <limits>

namespace node {

void ApplyArgsManOptions(const ArgsManager& argsman, PeerManager::Options& options)
{
    if (auto value{argsman.GetBoolArg("-txreconciliation")}) options.reconcile_txs = *value;

    if (auto value{argsman.GetIntArg("-maxorphantx")}) {
        options.max_orphan_txs = uint32_t((std::clamp<int64_t>(*value, 0, std::numeric_limits<uint32_t>::max())));
    }

    if (auto value{argsman.GetIntArg("-blockreconstructionextratxn")}) {
        options.max_extra_txs = uint32_t((std::clamp<int64_t>(*value, 0, std::numeric_limits<uint32_t>::max())));
    }

    if (auto value{argsman.GetBoolArg("-capturemessages")}) options.capture_messages = *value;

    if (auto value{argsman.GetBoolArg("-blocksonly")}) options.ignore_incoming_txs = *value;

    // arg/auxpow: test-only knobs to shrink the size-limit 'headers' thresholds so the
    // size-based send/receive paths (which the 20,000 count cap keeps dormant for honest
    // batches: a full 20,000-header auxpow batch is ~57 MiB, under the 62 MiB soft threshold)
    // can be exercised cheaply with small headers. See p2p_headers_size_limit.py.
    if (auto value{argsman.GetIntArg("-maxheaderssize")}) {
        options.max_headers_size = uint32_t((std::clamp<int64_t>(*value, 0, std::numeric_limits<uint32_t>::max())));
    }

    if (auto value{argsman.GetIntArg("-thresholdheaderssize")}) {
        options.threshold_headers_size = uint32_t((std::clamp<int64_t>(*value, 0, std::numeric_limits<uint32_t>::max())));
    }

    // arg/auxpow: test-only knobs to shrink the version-gated 'headers' COUNT caps (new 20,000 /
    // legacy 8,000) so the serve/continuation/receive-reject count paths can be exercised cheaply
    // with a handful of headers instead of a >8,000-block chain. See p2p_headers_size_limit.py.
    if (auto value{argsman.GetIntArg("-maxheadersresults")}) {
        options.max_headers_results = uint32_t((std::clamp<int64_t>(*value, 0, std::numeric_limits<uint32_t>::max())));
    }

    if (auto value{argsman.GetIntArg("-legacymaxheadersresults")}) {
        options.legacy_max_headers_results = uint32_t((std::clamp<int64_t>(*value, 0, std::numeric_limits<uint32_t>::max())));
    }

    // arg: test-only knobs for the LEGACY byte bounds (v14's 32 MiB wire cap and the 30 MiB
    // send-stop under it), so the legacy size-stop and hard-guard paths can be exercised with
    // small headers. See p2p_headers_size_limit.py.
    if (auto value{argsman.GetIntArg("-legacymaxheaderssize")}) {
        options.legacy_max_headers_size = uint32_t((std::clamp<int64_t>(*value, 0, std::numeric_limits<uint32_t>::max())));
    }

    if (auto value{argsman.GetIntArg("-legacythresholdheaderssize")}) {
        options.legacy_threshold_headers_size = uint32_t((std::clamp<int64_t>(*value, 0, std::numeric_limits<uint32_t>::max())));
    }
}

} // namespace node

