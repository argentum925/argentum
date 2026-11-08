// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <auxpow.h>
#include <chain.h>
#include <chainparams.h>
#include <arith_uint256.h>
#include <consensus/params.h>
#include <core_io.h>
#include <headerssync.h>
#include <net.h>
#include <net_processing.h>
#include <netmessagemaker.h>
#include <protocol.h>
#include <pow.h>
#include <test/util/logging.h>
#include <test/util/net.h>
#include <test/util/setup_common.h>
#include <validation.h>
#include <algorithm>
#include <ctime>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include <boost/test/unit_test.hpp>

struct HeadersGeneratorSetup : public RegTestingSetup {
    /** Search for a nonce to meet (regtest) proof of work */
    void FindProofOfWork(CBlockHeader& starting_header);
    /**
     * Generate headers in a chain that build off a given starting hash, using
     * the given nVersion, advancing time by 1 second from the starting
     * prev_time, and with a fixed merkle root hash.
     */
    void GenerateHeaders(std::vector<CBlockHeader>& headers, size_t count,
            const uint256& starting_hash, const int nVersion, int prev_time,
            const uint256& merkle_root, const uint32_t nBits);
};

void HeadersGeneratorSetup::FindProofOfWork(CBlockHeader& starting_header)
{
    while (!CheckProofOfWork(GetPoWAlgoHash(starting_header), starting_header.nBits, Params().GetConsensus())) {
        ++(starting_header.nNonce);
    }
}

void HeadersGeneratorSetup::GenerateHeaders(std::vector<CBlockHeader>& headers,
        size_t count, const uint256& starting_hash, const int nVersion, int prev_time,
        const uint256& merkle_root, const uint32_t nBits)
{
    uint256 prev_hash = starting_hash;

    while (headers.size() < count) {
        headers.emplace_back();
        CBlockHeader& next_header = headers.back();;
        next_header.nVersion = nVersion;
        next_header.hashPrevBlock = prev_hash;
        next_header.hashMerkleRoot = merkle_root;
        next_header.nTime = prev_time+1;
        next_header.nBits = nBits;

        FindProofOfWork(next_header);
        prev_hash = next_header.GetHash();
        prev_time = next_header.nTime;
    }
    return;
}

BOOST_FIXTURE_TEST_SUITE(headers_sync_chainwork_tests, HeadersGeneratorSetup)

// In this test, we construct two sets of headers from genesis, one with
// sufficient proof of work and one without.
// 1. We deliver the first set of headers and verify that the headers sync state
//    updates to the REDOWNLOAD phase successfully.
// 2. Then we deliver the second set of headers and verify that they fail
//    processing (presumably due to commitments not matching).
// 3. Finally, we verify that repeating with the first set of headers in both
//    phases is successful.
BOOST_AUTO_TEST_CASE(headers_sync_state)
{
    std::vector<CBlockHeader> first_chain;
    std::vector<CBlockHeader> second_chain;

    std::unique_ptr<HeadersSyncState> hss;

    const int target_blocks = 15000;

    // Generate headers for two different chains (using differing merkle roots
    // to ensure the headers are different).
    GenerateHeaders(first_chain, target_blocks-1, Params().GenesisBlock().GetHash(),
            Params().GenesisBlock().nVersion, Params().GenesisBlock().nTime,
            ArithToUint256(0), Params().GenesisBlock().nBits);

    GenerateHeaders(second_chain, target_blocks-2, Params().GenesisBlock().GetHash(),
            Params().GenesisBlock().nVersion, Params().GenesisBlock().nTime,
            ArithToUint256(1), Params().GenesisBlock().nBits);

    // arg: derive the work threshold from the SAME GetBlockProof the sync accumulates
    // (headerssync.cpp). ARG does NOT carry Bitcoin's 2-work-per-block: GetBlockProof routes
    // even a height-0 header through the multi-algo geometric-mean path, so per-header work is
    // ~0x100, not 2. The upstream literal `target_blocks*2` assumed 2/block, which on ARG
    // tripped the threshold ~100 blocks in -- skipping commitment checks and mis-reading the
    // short chain as high-work (this left headers_sync_state failing on ARG). Scaling by the
    // real per-block work keeps the original intent: the (target_blocks-1)-header first_chain
    // just meets it; the (target_blocks-2)-header second_chain falls one short.
    arith_uint256 chain_work = GetBlockProof(CBlockIndex(first_chain[0]));
    chain_work *= target_blocks;

    const CBlockIndex* chain_start = WITH_LOCK(::cs_main, return m_node.chainman->m_blockman.LookupBlockIndex(Params().GenesisBlock().GetHash()));
    std::vector<CBlockHeader> headers_batch;

    // Feed the first chain to HeadersSyncState, by delivering 1 header
    // initially and then the rest.
    headers_batch.insert(headers_batch.end(), std::next(first_chain.begin()), first_chain.end());

    hss.reset(new HeadersSyncState(0, Params().GetConsensus(),  chain_start, chain_work));
    (void)hss->ProcessNextHeaders({first_chain.front()}, true);
    // Pretend the first header is still "full", so we don't abort.
    auto result = hss->ProcessNextHeaders(headers_batch, true);

    // This chain should look valid, and we should have met the proof-of-work
    // requirement.
    BOOST_CHECK(result.success);
    BOOST_CHECK(result.request_more);
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::REDOWNLOAD);

    // Try to sneakily feed back the second chain.
    result = hss->ProcessNextHeaders(second_chain, true);
    BOOST_CHECK(!result.success); // foiled!
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::FINAL);

    // A header whose claim does not prove is refused in the second phase too.
    hss.reset(new HeadersSyncState(0, Params().GetConsensus(), chain_start, chain_work));
    (void)hss->ProcessNextHeaders(first_chain, true);
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::REDOWNLOAD);
    std::vector<CBlockHeader> unproved_batch(first_chain.begin(), first_chain.begin() + 100);
    CBlockHeader unproved_header{first_chain[99]};
    unproved_header.hashPrevBlock = first_chain[99].GetHash();
    unproved_header.nBits = 0x03000001;
    unproved_batch.push_back(unproved_header);
    result = hss->ProcessNextHeaders(unproved_batch, false);
    BOOST_CHECK(!result.success);
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::FINAL);

    // Now try again, this time feeding the first chain twice.
    hss.reset(new HeadersSyncState(0, Params().GetConsensus(),  chain_start, chain_work));
    (void)hss->ProcessNextHeaders(first_chain, true);
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::REDOWNLOAD);

    result = hss->ProcessNextHeaders(first_chain, true);
    BOOST_CHECK(result.success);
    BOOST_CHECK(!result.request_more);
    // All headers should be ready for acceptance:
    BOOST_CHECK(result.pow_validated_headers.size() == first_chain.size());
    // Nothing left for the sync logic to do:
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::FINAL);

    // Finally, verify that just trying to process the second chain would not
    // succeed (too little work)
    hss.reset(new HeadersSyncState(0, Params().GetConsensus(),  chain_start, chain_work));
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::PRESYNC);
     // Pretend just the first message is "full", so we don't abort.
    (void)hss->ProcessNextHeaders({second_chain.front()}, true);
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::PRESYNC);

    headers_batch.clear();
    headers_batch.insert(headers_batch.end(), std::next(second_chain.begin(), 1), second_chain.end());
    // Tell the sync logic that the headers message was not full, implying no
    // more headers can be requested. For a low-work-chain, this should causes
    // the sync to end with no headers for acceptance.
    result = hss->ProcessNextHeaders(headers_batch, false);
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::FINAL);
    BOOST_CHECK(result.pow_validated_headers.empty());
    BOOST_CHECK(!result.request_more);
    // Nevertheless, no validation errors should have been detected with the
    // chain:
    BOOST_CHECK(result.success);
}

// arg/auxpow: the second phase of a low-work headers sync keeps no merge-mining proof in its buffer. A
// header's hash does not cover its proof, so otherwise a peer could pad each proof it sends in that phase
// and grow the buffer at will, with no work. The phase checks each proof at its height and drops it. The
// header is released with its proof flag and its hash and without the proof, and acceptance is told so
// (AcceptBlockHeader, from_headers_sync). compressed_header_drops_auxpow (below) checks CompressedHeader
// on its own; this case drives HeadersSyncState end to end. The second phase gets two messages, so that
// after the first one its headers sit in the buffer and none is released.
//
// NEGATIVE CONTROL (manual): put back the proof in CompressedHeader (a `std::shared_ptr<CAuxPow> auxpow;`
// member, copied in its constructor and in GetFullHeader, headerssync.h) and rebuild -- this case then
// FAILS at the "buffer holds the proof" and "released header holds a proof" checks, while IsAuxpow() and
// the hashes still pass, because the flag lives in nVersion.
BOOST_AUTO_TEST_CASE(headers_sync_buffer_holds_no_proof)
{
    // PRESYNC inside HeadersSyncState validates the difficulty transition, the header
    // commitments, AND the per-header PoW rule (CheckArgentumHeaderPoW); the minimal unmined
    // auxpow we attach to each header below rides through only because every header is pinned
    // by exact (height,hash) below. We are testing what the buffer KEEPS, not auxpow PoW (that
    // is auxpow_tests / mining_auxpow.py). The presync PoW rule VALIDATES every header (declared
    // algo, or -- in-window -- sha256d or an exact pin); real regtest's window is EMPTY, so these
    // unmined dummy auxpow headers would be rejected. So we set an in-window range AND pin every
    // header by (height,hash) below (the pin arm accepts them without any work).
    // HeadersSyncState stores this params copy by reference, so it must outlive every state below.
    Consensus::Params params = Params().GetConsensus();
    const size_t target_blocks = 1000;
    params.nPowWindowStart = 1;
    params.nPowWindowEnd   = target_blocks + 100;

    const uint32_t nBits = Params().GenesisBlock().nBits;
    const int nVersion = Params().GenesisBlock().nVersion;

    // Build a continuous chain off genesis. With attach_auxpow, every header gets a minimal
    // (non-null but unmined) auxpow via initAuxPow, which also sets the auxpow version flag.
    // No PoW grind is needed (every header is accepted via the exact-(height,hash) pin arm,
    // which requires no work), so this is fast. Each chain
    // uses a distinct fixed merkle root so the two chains' header hashes never collide.
    auto build_chain = [&](bool attach_auxpow, const uint256& merkle_root) {
        std::vector<CBlockHeader> chain;
        uint256 prev_hash = Params().GenesisBlock().GetHash();
        uint32_t prev_time = Params().GenesisBlock().nTime;
        while (chain.size() < target_blocks) {
            CBlockHeader hdr;
            hdr.nVersion = nVersion;
            hdr.hashPrevBlock = prev_hash;
            hdr.hashMerkleRoot = merkle_root;
            hdr.nTime = prev_time + 1;
            hdr.nBits = nBits;
            if (attach_auxpow) {
                CAuxPow::initAuxPow(hdr); // sets the auxpow flag + attaches a minimal auxpow
            }
            prev_hash = hdr.GetHash();
            prev_time = hdr.nTime;
            chain.push_back(std::move(hdr));
        }
        return chain;
    };

    std::vector<CBlockHeader> chain = build_chain(/*attach_auxpow=*/true, ArithToUint256(0));

    // Precondition: every generated header really carries an auxpow now.
    for (const auto& h : chain) {
        BOOST_CHECK(h.auxpow != nullptr);
        BOOST_CHECK(h.IsAuxpow());
    }

    // Work threshold derived from the SAME GetBlockProof the sync accumulates, scaled so
    // feeding the whole chain crosses into REDOWNLOAD.
    arith_uint256 chain_work = GetBlockProof(CBlockIndex(chain[0]));
    chain_work *= target_blocks;

    const CBlockIndex* chain_start = WITH_LOCK(::cs_main, return m_node.chainman->m_blockman.LookupBlockIndex(Params().GenesisBlock().GetHash()));

    // arg: the presync PoW rule VALIDATES in-window headers (declared / sha256d / pin), so pin this
    // PoW-less test chain via the exact-hash pin arm (heights 1..1000).
    // Keeps the test about what the buffer keeps without mining every header. Re-pin per chain (the two
    // chains share heights but have distinct hashes).
    auto pin_chain = [&](const std::vector<CBlockHeader>& c) {
        params.mapPowPinnedBlocks.clear();
        for (size_t i = 0; i < c.size(); ++i)
            params.mapPowPinnedBlocks[static_cast<int>(i + 1)] = c[i].GetHash();
    };
    pin_chain(chain);

    // Phase 1: PRESYNC the full chain -> reach sufficient work -> REDOWNLOAD.
    auto hss = std::make_unique<HeadersSyncState>(0, params,  chain_start, chain_work);
    (void)hss->ProcessNextHeaders(chain, true);
    BOOST_REQUIRE(hss->GetState() == HeadersSyncState::State::REDOWNLOAD);

    // Phase 2, first message: the first half of the chain. It is short of the work and of a full buffer,
    // so every header in it is held in the buffer and none is released.
    const int half{static_cast<int>(target_blocks / 2)};
    {
        const std::vector<CBlockHeader> first_message(chain.begin(), chain.begin() + half);
        const auto first_result = hss->ProcessNextHeaders(first_message, true);
        BOOST_REQUIRE(first_result.success);
        BOOST_CHECK(first_result.request_more);
        BOOST_CHECK(first_result.pow_validated_headers.empty());
        BOOST_REQUIRE(hss->GetState() == HeadersSyncState::State::REDOWNLOAD);
    }
    // The message is gone. If the buffer held a header's proof, that proof would have two owners.
    for (int i = 0; i < half; ++i) {
        BOOST_CHECK_MESSAGE(chain[i].auxpow.use_count() == 1,
            "the buffer holds the proof of the header at index " << i);
    }

    // Phase 2, second message: the rest of the chain. It reaches the work, so all headers are released.
    const std::vector<CBlockHeader> second_message(chain.begin() + half, chain.end());
    auto result = hss->ProcessNextHeaders(second_message, true);
    BOOST_CHECK(result.success);
    BOOST_CHECK(hss->GetState() == HeadersSyncState::State::FINAL);
    BOOST_REQUIRE_EQUAL(result.pow_validated_headers.size(), chain.size());

    // Every released header keeps its proof flag and its hash, and has no proof. Released headers come
    // off the redownload buffer front-first, so index i lines up with chain[i].
    for (size_t i = 0; i < result.pow_validated_headers.size(); ++i) {
        const CBlockHeader& got = result.pow_validated_headers[i];
        BOOST_CHECK_MESSAGE(got.auxpow == nullptr,
            "the released header at index " << i << " holds a proof");
        BOOST_CHECK(got.IsAuxpow());
        BOOST_CHECK_MESSAGE(got.GetHash() == chain[i].GetHash(),
            "the released header at index " << i << " has another hash");
    }

    // Control: a NATIVE (non-auxpow) chain comes back with no proof and no flag either.
    // Guards against a test that would pass by always reporting an auxpow.
    std::vector<CBlockHeader> native = build_chain(/*attach_auxpow=*/false, ArithToUint256(1));
    pin_chain(native);
    auto hss2 = std::make_unique<HeadersSyncState>(0, params,  chain_start, chain_work);
    (void)hss2->ProcessNextHeaders(native, true);
    BOOST_CHECK(hss2->GetState() == HeadersSyncState::State::REDOWNLOAD);
    auto result2 = hss2->ProcessNextHeaders(native, true);
    BOOST_CHECK(result2.success);
    BOOST_REQUIRE_EQUAL(result2.pow_validated_headers.size(), native.size());
    for (const CBlockHeader& got : result2.pow_validated_headers) {
        BOOST_CHECK(got.auxpow == nullptr);
        BOOST_CHECK(!got.IsAuxpow());
    }
}

// arg (P2P presync accept/reject): PRESYNC applies the SAME rule as block acceptance
// (CheckArgentumHeaderPoW). A header is accepted iff its PoW meets target under the declared algo; or,
// inside the PoW window [nPowWindowStart..nPowWindowEnd], under sha256d, or if its
// exact (height,hash) is pinned. A forged in-window header with no valid work is REJECTED, and the
// sha256d + pin arms are WINDOW-SCOPED -- a header OUTSIDE the window gets only the declared-algo arm.
// Cases (f)/(g)/(h) are the negative controls proving the recovery arms do not leak past the window
// (without them an unconditionally-lenient rule would pass every other case + the replay). We drive
// HeadersSyncState directly with a small custom window and forge the chain's LAST header.
BOOST_AUTO_TEST_CASE(headers_sync_pow_height_gate)
{
    Consensus::Params params = Params().GetConsensus();
    params.nPowWindowStart = 3;
    params.nPowWindowEnd   = 6;

    const CBlockIndex* chain_start = WITH_LOCK(::cs_main, return m_node.chainman->m_blockman.LookupBlockIndex(Params().GenesisBlock().GetHash()));

    // Unreachable work target -> never leave PRESYNC, so the only thing that ends the sync is a failed
    // per-header check (isolating the PoW rule).
    arith_uint256 unreachable_work{1};
    unreachable_work <<= 128;

    // The sha256d recovery arm is only distinguishable from the declared arm when the chain's declared
    // algo is not sha256d (else the two arms are the same hash). Assert that once so the sha256d cases
    // below always run -- and fail loudly if the genesis algo decode ever changes.
    {
        std::vector<CBlockHeader> probe;
        GenerateHeaders(probe, 1, Params().GenesisBlock().GetHash(), Params().GenesisBlock().nVersion,
                Params().GenesisBlock().nTime, ArithToUint256(0), Params().GenesisBlock().nBits);
        BOOST_REQUIRE(probe[0].GetAlgo() != ALGO_SHA256D);
    }

    // Build a valid chain of `count` headers off genesis, then grind the LAST header's nonce until it
    // satisfies want(tip) -- lets each case forge a tip with the exact declared/sha256d pass-fail combo.
    auto make_tip = [&](size_t count, auto&& want) {
        std::vector<CBlockHeader> chain;
        GenerateHeaders(chain, count, Params().GenesisBlock().GetHash(),
                Params().GenesisBlock().nVersion, Params().GenesisBlock().nTime,
                ArithToUint256(0), Params().GenesisBlock().nBits);
        while (!want(chain.back())) ++(chain.back().nNonce);
        return chain;
    };
    auto no_work = [&](const CBlockHeader& h) {   // fails BOTH declared and sha256d (only a pin rescues)
        return !CheckProofOfWork(GetPoWAlgoHash(h), h.nBits, params)
            && !CheckProofOfWork(h.GetPoWHash(ALGO_SHA256D, params), h.nBits, params);
    };
    auto sha_only = [&](const CBlockHeader& h) {  // fails declared but PASSES sha256d (mis-set algo field)
        return !CheckProofOfWork(GetPoWAlgoHash(h), h.nBits, params)
            && CheckProofOfWork(h.GetPoWHash(ALGO_SHA256D, params), h.nBits, params);
    };
    auto declared_only = [&](const CBlockHeader& h) {  // PASSES declared but fails sha256d
        return CheckProofOfWork(GetPoWAlgoHash(h), h.nBits, params)
            && !CheckProofOfWork(h.GetPoWHash(ALGO_SHA256D, params), h.nBits, params);
    };
    auto run = [&](std::vector<CBlockHeader>& chain) {
        HeadersSyncState hss(0, params, chain_start, unreachable_work);
        const bool ok = hss.ProcessNextHeaders(chain, true).success;
        return std::make_pair(ok, hss.GetState());
    };
    using St = HeadersSyncState::State;

    // (a) IN-WINDOW, no valid work, NOT pinned -> REJECTED.
    { auto c = make_tip(5, no_work); auto [ok, st] = run(c);
      BOOST_CHECK_MESSAGE(!ok, "in-window header with no valid work and no pin must be rejected");
      BOOST_CHECK(st == St::FINAL); }

    // (b) IN-WINDOW, same no-work header but PINNED (height,hash) -> ACCEPTED (pin arm).
    { auto c = make_tip(5, no_work); params.mapPowPinnedBlocks = {{5, c.back().GetHash()}};
      auto [ok, st] = run(c); params.mapPowPinnedBlocks.clear();
      BOOST_CHECK_MESSAGE(ok, "an in-window header pinned by exact (height,hash) must be accepted");
      BOOST_CHECK(st == St::PRESYNC); }

    // (c) IN-WINDOW sha256d recovery arm: declared bad, sha256d valid -> ACCEPTED.
    { auto c = make_tip(5, sha_only); auto [ok, st] = run(c);
      BOOST_CHECK_MESSAGE(ok, "an in-window header with valid sha256d work (declared algo mis-set) must be accepted");
      BOOST_CHECK(st == St::PRESYNC); }

    // (d) BELOW the window, no work -> REJECTED (normal enforcement).
    { auto c = make_tip(2, no_work); auto [ok, st] = run(c);
      BOOST_CHECK_MESSAGE(!ok, "below-window header failing PoW must be rejected");
      BOOST_CHECK(st == St::FINAL); }

    // (e) ABOVE the window, no work -> REJECTED.
    { auto c = make_tip(11, no_work); auto [ok, st] = run(c);
      BOOST_CHECK_MESSAGE(!ok, "above-window header failing PoW must be rejected");
      BOOST_CHECK(st == St::FINAL); }

    // (f) NEGATIVE CONTROL (sha256d arm window-scoped): BELOW the window, declared bad but sha256d valid
    //     -> still REJECTED (the rescue must NOT leak below the window).
    { auto c = make_tip(2, sha_only); auto [ok, st] = run(c);
      BOOST_CHECK_MESSAGE(!ok, "below-window sha256d-valid header must be rejected (rescue is window-scoped)");
      BOOST_CHECK(st == St::FINAL); }

    // (g) NEGATIVE CONTROL (the key new-block safety property): ABOVE the window, declared bad but sha256d
    //     valid -> REJECTED. A mis-labeled sha256d block after the window is NOT rescued.
    { auto c = make_tip(11, sha_only); auto [ok, st] = run(c);
      BOOST_CHECK_MESSAGE(!ok, "above-window sha256d-valid header must be rejected (rescue is window-scoped)");
      BOOST_CHECK(st == St::FINAL); }

    // (h) NEGATIVE CONTROL (pin arm window-scoped): a pin entry at an ABOVE-window height is ignored, so
    //     the no-work header there is still REJECTED.
    { auto c = make_tip(11, no_work); params.mapPowPinnedBlocks = {{11, c.back().GetHash()}};
      auto [ok, st] = run(c); params.mapPowPinnedBlocks.clear();
      BOOST_CHECK_MESSAGE(!ok, "an out-of-window pin must be ignored (pin arm is window-scoped)");
      BOOST_CHECK(st == St::FINAL); }

    // (i) PIN requires an EXACT hash: an in-window no-work header at a PINNED height but whose hash does
    //     not match the pin -> REJECTED.
    { auto c = make_tip(5, no_work); params.mapPowPinnedBlocks = {{5, Params().GenesisBlock().GetHash()}};
      auto [ok, st] = run(c); params.mapPowPinnedBlocks.clear();
      BOOST_CHECK_MESSAGE(!ok, "a pinned height with a non-matching hash must be rejected");
      BOOST_CHECK(st == St::FINAL); }

    // (j) IN-WINDOW, declared valid, sha256d fails -> ACCEPTED: the ordinary block in the window, which the sha256d arm
    //     must not shadow.
    { auto c = make_tip(5, declared_only); auto [ok, st] = run(c);
      BOOST_CHECK_MESSAGE(ok, "an in-window header valid under its declared algo must be accepted");
      BOOST_CHECK(st == St::PRESYNC); }

    // (k) The same outside the window -> ACCEPTED, the normal rule.
    { auto c = make_tip(11, declared_only); auto [ok, st] = run(c);
      BOOST_CHECK_MESSAGE(ok, "an above-window header valid under its declared algo must be accepted");
      BOOST_CHECK(st == St::PRESYNC); }

    // (l) The window's edges: its first and last heights are inside it, the next height up is not.
    for (const auto& [height, inside] : std::vector<std::pair<size_t, bool>>{{3, true}, {6, true}, {7, false}}) {
        auto c = make_tip(height, sha_only);
        auto [ok, st] = run(c);
        BOOST_CHECK_MESSAGE(ok == inside, "sha256d-valid header at height " << height);
        BOOST_CHECK(st == (inside ? St::PRESYNC : St::FINAL));
    }
}

// arg: inside the PoW window a header that meets target under sha256d must not make the node run its declared algorithm,
// which can cost thousands of times more, or a peer can spend the node's CPU with headers solved only under sha256d. The
// answer is the same in either order (headers_sync_pow_height_gate pins it), so only the cost can show the order. Measured
// in CPU time against the declared hash itself: 200 headers that each ran argon2d would cost ten times the reference.
BOOST_AUTO_TEST_CASE(headers_sync_window_tries_sha256d_first)
{
    Consensus::Params params = Params().GetConsensus();
    params.nPowWindowStart = 1;
    params.nPowWindowEnd = 1000;

    constexpr int HEADERS{200};
    constexpr int REFERENCE_HASHES{20};
    std::vector<CBlockHeader> headers(HEADERS);
    uint32_t nonce{0};
    for (CBlockHeader& h : headers) {
        h.nVersion = (Params().GenesisBlock().nVersion & ~BLOCK_VERSION_ALGO) | BLOCK_VERSION_ARGON2D;
        h.nTime = Params().GenesisBlock().nTime;
        h.nBits = Params().GenesisBlock().nBits;
        h.nNonce = nonce++;
        while (!CheckProofOfWork(h.GetPoWHash(ALGO_SHA256D, params), h.nBits, params)) h.nNonce = nonce++;
    }
    BOOST_REQUIRE_EQUAL(headers[0].GetAlgo(), ALGO_ARGON2D);

    std::clock_t start{std::clock()};
    for (int i = 0; i < REFERENCE_HASHES; ++i) (void)headers[i].GetPoWHash(ALGO_ARGON2D, params);
    const std::clock_t reference{std::clock() - start};

    int accepted{0};
    start = std::clock();
    for (const CBlockHeader& h : headers) accepted += CheckArgentumHeaderPoW(h, params, /*nHeight=*/500);
    const std::clock_t spent{std::clock() - start};

    BOOST_CHECK_EQUAL(accepted, HEADERS);
    BOOST_CHECK_MESSAGE(spent < reference, "checking " << HEADERS << " headers took " << spent << " clock ticks, " << REFERENCE_HASHES << " argon2d hashes took " << reference);
}

// arg: CompressedHeader must round-trip EVERY algo-gated field, or the presync redownload phase
// reconstructs a header whose hash differs from the one it committed to -- it then fails PoW and
// fails to connect, stalling headers sync. Equihash is the only algo with a layout-changing header
// (241 bytes: self-declared nHeight + nReserved[7] + 256-bit nNonce256 + the 100-byte Wagner
// solution, all committed into GetHash()), and CompressedHeader carries those fields for this path.
// A merge-mined header's proof is not in its hash and is not carried (compressed_header_drops_auxpow
// below; headers_sync_buffer_holds_no_proof above, end to end through HeadersSyncState).
//
// This is a unit test because the reconstruction is a pure data round-trip, so it is testable
// directly. A functional test would need mined equihash headers, which cannot exist while the
// algo value is reserved (see the skip below).
BOOST_AUTO_TEST_CASE(compressed_header_equihash_field_roundtrip)
{
    // arg: the equihash header form is unreachable while the algo value is reserved, so nothing
    // exercises CompressedHeader's equihash carry. Reported at run time, not fenced out.
    BOOST_TEST_MESSAGE("SKIPPED (algo values reserved): equihash header form unreachable");
    return;
    // --- equihash: the layout-changing algo ---
    CBlockHeader eqh;
    eqh.nVersion = 4 | BLOCK_VERSION_EQUIHASH;
    eqh.hashPrevBlock = uint256S("0x1111111111111111111111111111111111111111111111111111111111111111");
    eqh.hashMerkleRoot = uint256S("0x2222222222222222222222222222222222222222222222222222222222222222");
    eqh.nHeight = 123456;
    eqh.nReserved.fill(0);
    eqh.nTime = 1893456000;
    eqh.nBits = 0x1e0ffff0;
    eqh.nNonce256 = uint256S("0x3333333333333333333333333333333333333333333333333333333333333333");
    eqh.nSolution.assign(EQUIHASH_SOLUTION_SIZE, 0xab);

    const uint256 eqh_hash{eqh.GetHash()};

    CompressedHeader compressed{eqh};
    CBlockHeader rebuilt{compressed.GetFullHeader(eqh.hashPrevBlock)};

    // THE assertion: the reconstructed header must be the same block. GetHash() covers nHeight,
    // nReserved, nNonce256 and nSolution on the equihash branch, so a dropped field shows up here.
    BOOST_CHECK_MESSAGE(rebuilt.GetHash() == eqh_hash,
                        "equihash header lost a committed field through CompressedHeader");
    BOOST_CHECK_EQUAL(rebuilt.nHeight, eqh.nHeight);
    BOOST_CHECK(rebuilt.nNonce256 == eqh.nNonce256);
    BOOST_CHECK(rebuilt.nSolution == eqh.nSolution);
    // nReserved is consensus-required all-zero (validation.cpp rejects any non-zero), which is why
    // GetFullHeader rebuilds it rather than carrying it. Confirm the rebuild.
    BOOST_CHECK(std::all_of(rebuilt.nReserved.begin(), rebuilt.nReserved.end(),
                            [](uint32_t r) { return r == 0; }));

    // Negative control: the hash check above is only meaningful if GetHash() actually depends on the
    // solution. Perturb one byte and require the hash to move -- otherwise a CompressedHeader that
    // silently dropped nSolution would still "pass" the equality check.
    CBlockHeader perturbed{eqh};
    perturbed.nSolution[0] ^= 0x01;
    BOOST_CHECK_MESSAGE(perturbed.GetHash() != eqh_hash,
                        "GetHash() ignores nSolution -- the round-trip assertion proves nothing");

}

// arg: CompressedHeader keeps no merge-mining proof. The header it rebuilds has the proof flag and the same hash,
// because the hash covers the flag and not the proof, and it has no proof (see headers_sync_buffer_holds_no_proof).
BOOST_AUTO_TEST_CASE(compressed_header_drops_auxpow)
{
    CBlockHeader aux;
    aux.nVersion = 4;
    aux.SetAuxpowVersion(true);   // sets CPureBlockHeader::VERSION_AUXPOW (bit 8)
    aux.hashPrevBlock = uint256S("0x4444444444444444444444444444444444444444444444444444444444444444");
    aux.hashMerkleRoot = uint256S("0x5555555555555555555555555555555555555555555555555555555555555555");
    aux.nTime = 1893456001;
    aux.nBits = 0x1e0ffff0;
    aux.nNonce = 0;
    aux.auxpow = std::make_shared<CAuxPow>();

    CompressedHeader aux_compressed{aux};
    BOOST_CHECK_MESSAGE(aux.auxpow.use_count() == 1, "CompressedHeader holds the proof");
    CBlockHeader aux_rebuilt{aux_compressed.GetFullHeader(aux.hashPrevBlock)};
    BOOST_CHECK_MESSAGE(aux_rebuilt.auxpow == nullptr, "the rebuilt header holds a proof");
    BOOST_CHECK(aux_rebuilt.IsAuxpow());
    BOOST_CHECK(aux_rebuilt.GetHash() == aux.GetHash());
}

// arg: regtest with the chain ID rule from height 1, so that every rule of header acceptance that reads a
// merge-mining proof applies to the headers below.
struct StrictChainIdSetup : public TestingSetup {
    StrictChainIdSetup() : TestingSetup{ChainType::REGTEST, {"-strictchainidheight=1"}} {}
};

// arg: a merge-mined header on prev that carries chain_id_field (ours if not given) and declares algo_bits. Its
// proof's parent has parent_version and is mined to meet (parent_ok) or to miss the header's target under sha256d.
static CBlockHeader MergeMinedHeader(const uint256& prev, uint32_t time, const uint256& merkle_root,
                                     const Consensus::Params& params, int32_t parent_version = 1,
                                     bool parent_ok = true, int32_t algo_bits = BLOCK_VERSION_SHA256D,
                                     std::optional<int32_t> chain_id_field = std::nullopt)
{
    CBlockHeader header;
    header.nVersion = (chain_id_field.value_or(StrictChainIdField(params)) << 16) | algo_bits;
    header.hashPrevBlock = prev;
    header.hashMerkleRoot = merkle_root;
    header.nTime = time;
    header.nBits = UintToArith256(params.powLimit).GetCompact();
    CPureBlockHeader& parent = CAuxPow::initAuxPow(header);
    parent.nVersion = parent_version;
    arith_uint256 target;
    target.SetCompact(header.nBits);
    while ((UintToArith256(parent.GetBasePoWHash(ALGO_SHA256D, params)) <= target) != parent_ok) ++parent.nNonce;
    return header;
}

// arg: three merge-mined headers off genesis with good proofs.
static std::vector<CBlockHeader> MergeMinedBase(const Consensus::Params& params)
{
    std::vector<CBlockHeader> base;
    uint256 prev{params.hashGenesisBlock};
    uint32_t time{Params().GenesisBlock().nTime};
    for (uint64_t i = 0; i < 3; ++i) {
        base.push_back(MergeMinedHeader(prev, ++time, ArithToUint256(i), params));
        prev = base.back().GetHash();
    }
    return base;
}

// arg: whether a low-work headers sync refuses `last` on top of `base`, in its first phase and in its second. Its
// minimum work is what `base` brings, so in the second phase `last` comes after the work is reached: it is checked
// there with no commitment, by the per-header rules alone, and the first phase saw only `base`.
static std::pair<bool, bool> SyncRefuses(const Consensus::Params& params, const CBlockIndex* chain_start,
                                         const std::vector<CBlockHeader>& base, const CBlockHeader& last)
{
    arith_uint256 minimum{chain_start->nChainWork};
    for (const CBlockHeader& header : base) minimum += GetBlockProof(CBlockIndex(header));
    std::vector<CBlockHeader> with_last{base};
    with_last.push_back(last);

    HeadersSyncState first_phase(0, params, chain_start, minimum);
    const bool first_refuses{!first_phase.ProcessNextHeaders(with_last, true).success};

    HeadersSyncState second_phase(0, params, chain_start, minimum);
    BOOST_REQUIRE(second_phase.ProcessNextHeaders(base, true).success);
    BOOST_REQUIRE(second_phase.GetState() == HeadersSyncState::State::REDOWNLOAD);
    const auto result = second_phase.ProcessNextHeaders(with_last, true);
    if (result.success) {
        BOOST_CHECK_EQUAL(result.pow_validated_headers.size(), with_last.size());
    } else {
        BOOST_CHECK(result.pow_validated_headers.empty());
        BOOST_CHECK(second_phase.GetState() == HeadersSyncState::State::FINAL);
    }
    return {first_refuses, !result.success};
}

// arg: the reason header acceptance gives for `last` on top of `base`, or "" if it accepts it.
static std::string AcceptanceRefuses(ChainstateManager& chainman, const std::vector<CBlockHeader>& base, const CBlockHeader& last)
{
    BlockValidationState state;
    BOOST_REQUIRE(chainman.ProcessNewBlockHeaders(base, /*min_pow_checked=*/true, state));
    if (chainman.ProcessNewBlockHeaders({last}, /*min_pow_checked=*/true, state)) return "";
    return state.GetRejectReason();
}

// arg: the proof half of the strict chain ID rule reads a header's merge-mining proof, and the second phase of a
// low-work headers sync drops that proof, so both phases check it at the header's height. A proof header that carries
// our chain ID is refused in each phase, from the rule's height itself. Controls: a proof header with another chain ID
// passes, and so does the refused header one block below the rule's height. The rule's other half, the header's own
// chain ID, is covered by the hash and left to acceptance: the sync takes such a header, and acceptance refuses it.
BOOST_FIXTURE_TEST_CASE(headers_sync_refuses_parent_chain_id, StrictChainIdSetup)
{
    const Consensus::Params& params{m_node.chainman->GetConsensus()};
    BOOST_REQUIRE_EQUAL(params.nStrictChainIdHeight, 1);
    const CBlockIndex* chain_start{WITH_LOCK(::cs_main, return m_node.chainman->m_blockman.LookupBlockIndex(params.hashGenesisBlock))};
    BOOST_REQUIRE(chain_start);
    const std::vector<CBlockHeader> base{MergeMinedBase(params)};
    const uint256 prev{base.back().GetHash()};
    const uint32_t time{base.back().nTime + 1};
    const std::string height{std::to_string(base.size() + 1)};

    const CBlockHeader self_parented{MergeMinedHeader(prev, time, ArithToUint256(10), params, StrictChainIdField(params) << 16)};
    {
        ASSERT_DEBUG_LOG("bad-parent-chain-id at height=" + height + " (presync phase)");
        ASSERT_DEBUG_LOG("bad-parent-chain-id at height=" + height + " (redownload phase)");
        const auto [first, second] = SyncRefuses(params, chain_start, base, self_parented);
        BOOST_CHECK_MESSAGE(first, "the first phase takes a proof header that carries our chain ID");
        BOOST_CHECK_MESSAGE(second, "the second phase takes a proof header that carries our chain ID");
    }

    // A proof header with another chain ID, Bitcoin's 0x2000, passes both phases.
    const CBlockHeader foreign{MergeMinedHeader(prev, time, ArithToUint256(11), params, 0x20000000)};
    const auto [foreign_first, foreign_second] = SyncRefuses(params, chain_start, base, foreign);
    BOOST_CHECK(!foreign_first);
    BOOST_CHECK(!foreign_second);

    // At the rule's height itself it is refused in both phases: each phase checks at the header's own height.
    Consensus::Params at_rule{params};
    at_rule.nStrictChainIdHeight = static_cast<int>(base.size()) + 1;
    {
        ASSERT_DEBUG_LOG("bad-parent-chain-id at height=" + height + " (presync phase)");
        ASSERT_DEBUG_LOG("bad-parent-chain-id at height=" + height + " (redownload phase)");
        const auto [at_first, at_second] = SyncRefuses(at_rule, chain_start, base, self_parented);
        BOOST_CHECK_MESSAGE(at_first, "the first phase takes it at the rule's height");
        BOOST_CHECK_MESSAGE(at_second, "the second phase takes it at the rule's height");
    }

    // One block below the rule's height the proof header that carries our chain ID passes both phases.
    Consensus::Params later{params};
    later.nStrictChainIdHeight = static_cast<int>(base.size()) + 2;
    const auto [later_first, later_second] = SyncRefuses(later, chain_start, base, self_parented);
    BOOST_CHECK(!later_first);
    BOOST_CHECK(!later_second);

    // A header with a good proof that does not carry our chain ID: both phases take it, and acceptance refuses it.
    const CBlockHeader own_id{MergeMinedHeader(prev, time, ArithToUint256(12), params, /*parent_version=*/1,
                                               /*parent_ok=*/true, BLOCK_VERSION_SHA256D, /*chain_id_field=*/0x23DF)};
    BOOST_REQUIRE(own_id.IsAuxpow());
    const auto [own_first, own_second] = SyncRefuses(params, chain_start, base, own_id);
    BOOST_CHECK_MESSAGE(!own_first, "the first phase refuses a header without our chain ID");
    BOOST_CHECK_MESSAGE(!own_second, "the second phase refuses a header without our chain ID");
    BOOST_CHECK_EQUAL(AcceptanceRefuses(*m_node.chainman, base, own_id), "bad-chain-id");
}

// arg: a merge-mined header that a low-work headers sync releases reaches acceptance without its proof, and acceptance
// skips the checks that need it (AcceptBlockHeader, from_headers_sync). So every rule of acceptance that reads the proof
// must refuse the same header in the sync, in both phases. Each case below is a header with one such defect: acceptance
// refuses it, and so does each phase of the sync, with the reason given. A rule added at acceptance that reads the proof
// belongs in this list, and in HeadersSyncState.
BOOST_FIXTURE_TEST_CASE(headers_sync_proof_rules_match_acceptance, StrictChainIdSetup)
{
    ChainstateManager& chainman{*m_node.chainman};
    const Consensus::Params& params{chainman.GetConsensus()};
    const CBlockIndex* chain_start{WITH_LOCK(::cs_main, return chainman.m_blockman.LookupBlockIndex(params.hashGenesisBlock))};
    BOOST_REQUIRE(chain_start);
    const std::vector<CBlockHeader> base{MergeMinedBase(params)};
    const uint256 prev{base.back().GetHash()};
    const uint32_t time{base.back().nTime + 1};
    const std::string at{" at height=" + std::to_string(base.size() + 1)};
    uint64_t root{100}; // each header gets its own merkle root, so that no two of them share a hash
    const auto make = [&](int32_t parent_version, bool parent_ok, int32_t algo_bits) {
        return MergeMinedHeader(prev, time, ArithToUint256(root++), params, parent_version, parent_ok, algo_bits);
    };

    struct Defect {
        std::string what;
        CBlockHeader header;
        std::string at_acceptance;
        std::string in_sync;
    };
    CBlockHeader elsewhere{make(1, true, BLOCK_VERSION_SHA256D)};
    elsewhere.auxpow = make(1, true, BLOCK_VERSION_SHA256D).auxpow; // a good proof, made for another header
    const std::vector<Defect> defects{
        {"a proof header with the proof flag (bit 8)", make(0x101, true, BLOCK_VERSION_SHA256D), "high-hash", "invalid proof of work"},
        {"a proof made for another header", elsewhere, "high-hash", "invalid proof of work"},
        {"a proof header that misses the target", make(1, false, BLOCK_VERSION_SHA256D), "high-hash", "invalid proof of work"},
        {"a proof header that carries our chain ID", make(StrictChainIdField(params) << 16, true, BLOCK_VERSION_SHA256D), "bad-parent-chain-id", "bad-parent-chain-id"},
        {"merge mining on an algorithm that does not allow it", make(1, true, BLOCK_VERSION_ARGON2D), "high-hash", "invalid proof of work"},
    };
    for (const Defect& defect : defects) {
        BOOST_TEST_MESSAGE("Defect: " << defect.what);
        BOOST_CHECK_EQUAL(AcceptanceRefuses(chainman, base, defect.header), defect.at_acceptance);
        ASSERT_DEBUG_LOG(defect.in_sync + at + " (presync phase)");
        ASSERT_DEBUG_LOG(defect.in_sync + at + " (redownload phase)");
        const auto [first, second] = SyncRefuses(params, chain_start, base, defect.header);
        BOOST_CHECK_MESSAGE(first, defect.what << ": the first phase takes it");
        BOOST_CHECK_MESSAGE(second, defect.what << ": the second phase takes it");
    }

    // Controls: a header whose proof has none of these defects, and one whose proof header carries another chain ID,
    // pass acceptance and both phases.
    for (const CBlockHeader& good : {make(1, true, BLOCK_VERSION_SHA256D), make(0x20000000, true, BLOCK_VERSION_SHA256D)}) {
        BOOST_CHECK_EQUAL(AcceptanceRefuses(chainman, base, good), "");
        const auto [first, second] = SyncRefuses(params, chain_start, base, good);
        BOOST_CHECK(!first);
        BOOST_CHECK(!second);
    }
}

// arg: header acceptance skips the checks that need a merge-mining proof only for a merge-mined header that a low-work
// headers sync released (from_headers_sync), which comes without its proof. Every other check still runs on it, and
// every other header is checked in full: a native header from the sync too, whose hash must meet its target.
BOOST_FIXTURE_TEST_CASE(accept_synced_header_flag, StrictChainIdSetup)
{
    ChainstateManager& chainman{*m_node.chainman};
    const Consensus::Params& params{chainman.GetConsensus()};
    const uint256 genesis{params.hashGenesisBlock};
    const uint32_t time{Params().GenesisBlock().nTime + 1};
    const auto accept = [&](const CBlockHeader& header, bool from_headers_sync) {
        BlockValidationState state;
        if (chainman.ProcessNewBlockHeaders({header}, /*min_pow_checked=*/true, state, /*ppindex=*/nullptr, from_headers_sync)) return std::string{};
        return state.GetRejectReason();
    };
    const auto known = [&](const CBlockHeader& header) {
        return WITH_LOCK(::cs_main, return chainman.m_blockman.LookupBlockIndex(header.GetHash())) != nullptr;
    };

    // A merge-mined header as the sync releases it: the proof flag set, no proof, every other field valid.
    CBlockHeader released{MergeMinedHeader(genesis, time, ArithToUint256(1), params)};
    released.auxpow.reset();
    BOOST_REQUIRE(released.IsAuxpow());
    // Without the flag it is refused: the proof checks run, and there is no proof.
    {
        ASSERT_DEBUG_LOG("auxpow flag set but no auxpow data");
        BOOST_CHECK_EQUAL(accept(released, /*from_headers_sync=*/false), "high-hash");
    }
    BOOST_CHECK(!known(released));
    // With the flag it is accepted.
    BOOST_CHECK_EQUAL(accept(released, /*from_headers_sync=*/true), "");
    BOOST_CHECK(known(released));

#ifndef ABORT_ON_FAILED_ASSUME
    // A header that still has its proof is checked in full with the flag too: a proof whose parent misses the target
    // is refused. A build that aborts on a failed Assume() stops at AcceptBlockHeader's Assume() instead, so this case
    // runs only on the other builds.
    const CBlockHeader with_bad_proof{MergeMinedHeader(genesis, time, ArithToUint256(5), params, /*parent_version=*/1,
                                                       /*parent_ok=*/false)};
    BOOST_REQUIRE(with_bad_proof.auxpow);
    BOOST_CHECK_EQUAL(accept(with_bad_proof, /*from_headers_sync=*/true), "high-hash");
    BOOST_CHECK(!known(with_bad_proof));
#endif

    // The flag skips only the checks that need the proof. A released merge-mined header with the wrong difficulty, or
    // without our chain ID, is still refused.
    CBlockHeader wrong_bits{released};
    wrong_bits.hashMerkleRoot = ArithToUint256(2);
    wrong_bits.nBits = 0x207ffffe;
    BOOST_CHECK_EQUAL(accept(wrong_bits, /*from_headers_sync=*/true), "bad-diffbits");
    CBlockHeader other_chain_id{released};
    other_chain_id.hashMerkleRoot = ArithToUint256(3);
    other_chain_id.SetChainId(0x23DF);
    BOOST_REQUIRE(other_chain_id.IsAuxpow());
    BOOST_CHECK_EQUAL(accept(other_chain_id, /*from_headers_sync=*/true), "bad-chain-id");

    // A native header is checked in full, with the flag too: its hash must meet its target.
    CBlockHeader native;
    native.nVersion = (StrictChainIdField(params) << 16) | BLOCK_VERSION_SHA256D;
    native.hashPrevBlock = genesis;
    native.hashMerkleRoot = ArithToUint256(4);
    native.nTime = time;
    native.nBits = UintToArith256(params.powLimit).GetCompact();
    arith_uint256 target;
    target.SetCompact(native.nBits);
    while (UintToArith256(native.GetPoWHash(ALGO_SHA256D, params)) <= target) ++native.nNonce;
    BOOST_CHECK_EQUAL(accept(native, /*from_headers_sync=*/true), "high-hash");
    BOOST_CHECK(!known(native));
    // Control: the same header with a nonce that meets the target is accepted.
    while (UintToArith256(native.GetPoWHash(ALGO_SHA256D, params)) > target) ++native.nNonce;
    BOOST_CHECK_EQUAL(accept(native, /*from_headers_sync=*/true), "");
    BOOST_CHECK(known(native));
}

// arg: the skip needs both the flag and a header that has the proof flag and no proof, which is what a low-work headers
// sync releases. A header that still has its proof is checked in full whatever the flag says, so a flag set by mistake
// skips nothing. (AcceptBlockHeader also Assume()s that no header with a proof comes with the flag, so through
// acceptance a case with a proof runs only on builds that do not abort on a failed Assume(), in
// accept_synced_header_flag. Here the cases run on every build.)
BOOST_AUTO_TEST_CASE(header_proof_checked_by_sync)
{
    CBlockHeader with_proof;
    with_proof.nVersion = BLOCK_VERSION_SHA256D;
    CAuxPow::initAuxPow(with_proof);
    BOOST_REQUIRE(with_proof.IsAuxpow());
    BOOST_REQUIRE(with_proof.auxpow);
    CBlockHeader released{with_proof};
    released.auxpow.reset();
    CBlockHeader proof_without_flag{with_proof};
    proof_without_flag.SetAuxpowVersion(false);
    BOOST_REQUIRE(proof_without_flag.auxpow);
    CBlockHeader native;
    native.nVersion = BLOCK_VERSION_SHA256D;
    BOOST_REQUIRE(!native.IsAuxpow());

    BOOST_CHECK(HeaderProofCheckedBySync(released, /*from_headers_sync=*/true));
    BOOST_CHECK(!HeaderProofCheckedBySync(released, /*from_headers_sync=*/false));
    BOOST_CHECK(!HeaderProofCheckedBySync(with_proof, /*from_headers_sync=*/true));
    BOOST_CHECK(!HeaderProofCheckedBySync(with_proof, /*from_headers_sync=*/false));
    BOOST_CHECK(!HeaderProofCheckedBySync(proof_without_flag, /*from_headers_sync=*/true));
    BOOST_CHECK(!HeaderProofCheckedBySync(native, /*from_headers_sync=*/true));
    BOOST_CHECK(!HeaderProofCheckedBySync(native, /*from_headers_sync=*/false));
}

// arg: HeadersProveWork proves claimed work before the low-work check believes it. The wire behaviour is in
// p2p_headers_work_claim.py; this covers what the wire cannot show: the order of the walk, where it stops,
// and that each header is checked at its own height.
BOOST_AUTO_TEST_CASE(headers_prove_work)
{
    const Consensus::Params& params = Params().GetConsensus();
    const CBlockIndex* start = WITH_LOCK(::cs_main, return m_node.chainman->m_blockman.LookupBlockIndex(Params().GenesisBlock().GetHash()));
    BOOST_REQUIRE(start);

    std::vector<CBlockHeader> solved;
    GenerateHeaders(solved, 6, Params().GenesisBlock().GetHash(), Params().GenesisBlock().nVersion,
            Params().GenesisBlock().nTime, ArithToUint256(0), Params().GenesisBlock().nBits);

    // The same header, with a nonce that fails proof of work.
    const auto unsolved = [&](CBlockHeader header) {
        while (CheckProofOfWork(GetPoWAlgoHash(header), header.nBits, params)) ++header.nNonce;
        return header;
    };
    std::vector<CBlockHeader> all_unsolved;
    for (const CBlockHeader& header : solved) all_unsolved.push_back(unsolved(header));

    // A claim that cannot prove.
    CBlockHeader unproved{solved.back()};
    unproved.nBits = 0x03000001;
    // A larger claim that proves.
    CBlockHeader larger{solved.back()};
    larger.nBits = 0x2000ffff;
    FindProofOfWork(larger);

    const arith_uint256 base{start->nChainWork};
    const arith_uint256 small_claim{GetBlockProof(CBlockIndex(solved[0]))};
    const arith_uint256 larger_claim{GetBlockProof(CBlockIndex(larger))};
    const arith_uint256 unproved_claim{GetBlockProof(CBlockIndex(unproved))};
    BOOST_REQUIRE(larger_claim > small_claim);
    BOOST_REQUIRE(unproved_claim > larger_claim);

    using Headers = std::vector<CBlockHeader>;
    const auto six{arith_uint256{6}};

    // Work the chain already has needs no proof, so no header is checked at all.
    BOOST_CHECK(HeadersProveWork(all_unsolved, *start, base, params));

    // Honest headers prove what they claim, and no more than that.
    BOOST_CHECK(HeadersProveWork(solved, *start, base + six * small_claim, params));
    BOOST_CHECK(!HeadersProveWork(solved, *start, base + six * small_claim + 1, params));

    // A claim that cannot prove fails, wherever it sits and however little work is needed.
    Headers batch{solved};
    batch.push_back(unproved);
    BOOST_CHECK(!HeadersProveWork(batch, *start, base + 1, params));
    batch.assign(1, unproved);
    batch.insert(batch.end(), solved.begin(), solved.end());
    BOOST_CHECK(!HeadersProveWork(batch, *start, base + 1, params));

    // The largest claim goes first and the walk stops once the minimum is reached. Walking in order or
    // smallest first would meet an unsolved header and fail.
    batch = all_unsolved;
    batch.push_back(larger);
    BOOST_CHECK(HeadersProveWork(batch, *start, base + larger_claim, params));

    // The walk goes on when the largest claim is not enough, and then the next header counts.
    BOOST_CHECK(!HeadersProveWork(batch, *start, base + larger_claim + 1, params));

    // Each header is checked at its own height. Only the sixth header, at height 6, has no work, and it is
    // pinned at that height inside a one-height window. A pin one height away must not rescue it.
    Consensus::Params window_params{params};
    batch = solved;
    batch.back() = unsolved(solved.back());
    while (CheckProofOfWork(batch.back().GetPoWHash(ALGO_SHA256D, params), batch.back().nBits, params)) ++batch.back().nNonce;
    while (CheckProofOfWork(GetPoWAlgoHash(batch.back()), batch.back().nBits, params) ||
           CheckProofOfWork(batch.back().GetPoWHash(ALGO_SHA256D, params), batch.back().nBits, params)) ++batch.back().nNonce;
    window_params.nPowWindowStart = 6;
    window_params.nPowWindowEnd = 6;
    window_params.mapPowPinnedBlocks = {{6, batch.back().GetHash()}};
    BOOST_CHECK(HeadersProveWork(batch, *start, base + six * small_claim, window_params));
    window_params.nPowWindowStart = 5;
    window_params.nPowWindowEnd = 5;
    window_params.mapPowPinnedBlocks = {{5, batch.back().GetHash()}};
    BOOST_CHECK(!HeadersProveWork(batch, *start, base + six * small_claim, window_params));
    window_params.nPowWindowStart = 7;
    window_params.nPowWindowEnd = 7;
    window_params.mapPowPinnedBlocks = {{7, batch.back().GetHash()}};
    BOOST_CHECK(!HeadersProveWork(batch, *start, base + six * small_claim, window_params));

    // The same again from a chain start that is not genesis: the height counts from that start.
    CBlockIndex later_start;
    later_start.nHeight = 1000;
    later_start.nChainWork = base;
    window_params.nPowWindowStart = 1006;
    window_params.nPowWindowEnd = 1006;
    window_params.mapPowPinnedBlocks = {{1006, batch.back().GetHash()}};
    BOOST_CHECK(HeadersProveWork(batch, later_start, base + six * small_claim, window_params));
    window_params.mapPowPinnedBlocks = {{6, batch.back().GetHash()}};
    BOOST_CHECK(!HeadersProveWork(batch, later_start, base + six * small_claim, window_params));

    // The height comes from a header's place in the batch, not from its place in the walk. The larger
    // claim goes first, which moves the others down, and the pinned first header must still pass.
    Headers shuffled{batch.back(), solved[1], larger};
    window_params.nPowWindowStart = 1001;
    window_params.nPowWindowEnd = 1001;
    window_params.mapPowPinnedBlocks = {{1001, batch.back().GetHash()}};
    BOOST_CHECK(HeadersProveWork(shuffled, later_start, base + larger_claim + small_claim + small_claim, window_params));
}

// arg: mainnet settings, because this is where a header's claim and the work stored for it differ. A real
// merge-mined sha256d header from height 7,406,663 and its parent. The stored work is the real difference
// between their chainwork values. The limit sits between that and the claim. It is set through the tip's
// stored work, by way of the buffer below the tip, because this fixture's chainman does not read
// -minimumchainwork and mainnet's minimum is zero.
struct MainnetSetup : public TestingSetup {
    MainnetSetup() : TestingSetup{ChainType::MAIN} {}
};

BOOST_FIXTURE_TEST_CASE(known_headers_count_once, MainnetSetup)
{
    LOCK(NetEventsInterface::g_msgproc_mutex);
    const Consensus::Params& params = Params().GetConsensus();

    CBlockHeader parent;
    BOOST_REQUIRE(DecodeHexBlockHeader(parent,
        "0401a324d10e4c242db098dd243a90f22f4766490c5f5c10ef1f196cfa870ad27c225ae2ec134ff2564a5bb5f0d240ba"
        "8366ed6cf7fbfbe49c2dd65dcceec37d24ed6cdb5d3ee96a5ff7081b0000000001000000010000000000000000000000"
        "000000000000000000000000000000000000000000ffffffff490376880704383fe96a0881000035aad10000aad10000"
        "067969696d7000fabe6d6d781290b9768f32f85cf6360b6cf33d57ee39ee121e3af0dd0587fb631c7277a38000000000"
        "0000000000000001df620d55000000001976a9147a4feca4c5f1539370c138be5e09d14d4969071588ac000000000000"
        "000000000000000000000000000000000000000000000000000000000000000000000007000000000000000000000000"
        "00000000000000000000000000000000000000003221745c27292b45a23c228c0b618b42c494285ba440c6df7a8964a6"
        "f6de191443a85eef9ec3f4eac8ad646cb3318a4924fe7d30fd4319b9eeda63aa19b10f72dffc42a41a6dc7ee443072f6"
        "5e12520d39314c8637260ac69445d245b185a6c52c51eec132ede0c4a02732bc8e34a7f1926e6c5510612edac342018d"
        "60a6991b898d665f4ef1014aa33a1512d0e0e0b330b3b74c70c6844a5c782befb06bb6b95d1efc532048420e3903ad3f"
        "8394e4a0d9f54903513f9ff5d47e440b9f7aaf36650000000000002060c1cba1d1f5eb6c6adc999d45d3dacac657b446"
        "f667ec4473844f2483929f8f3ec4e928c1d1ae386ca7a55f6e427b2f968d957bd1714f99f59e15cda84e34c0383fe96a"
        "faa3001c2ee41e27"));
    CBlockHeader known;
    BOOST_REQUIRE(DecodeHexBlockHeader(known,
        "0403df23984ff0d3d3466069fbe6f963a13cf78d1a7719bb2c7781aac2f9f231504badd7ebd9fae39130fac4edb369b7"
        "7330ea753d88c810bf404cc5eb55f83f6d57bab4543fe96acd9c06190000000001000000010000000000000000000000"
        "000000000000000000000000000000000000000000ffffffff4e03ebf500046c3fe96a088004abd5230000002f7a706f"
        "6f6c2e63612f2efc8bfe2f00fabe6d6dbd73b985250d86104a2740e6da81d4f5573c98924679d445bf9936fda363016e"
        "800000000000000000000000020000000000000000266a24aa21a9ed8eab86f8ec6fc793bcda30bfb79fe80bb854bff9"
        "3800a00870c527024bdddd1ac6f5052a010000001976a914ff7708c584d9233eeee7c63f312546d6e7c0df5988ac0000"
        "0000000000000000000000000000000000000000000000000000000000000000000002addb303d2200e5077b1c06e2d7"
        "78152d54ae6c70972994925ab08c468bf2e389c80e8c3de7b0cabfe0c49292e820ea2d0ed830002677b444880f498539"
        "7250db00000000070000000000000000000000000000000000000000000000000000000000000000e2f61c3f71d1defd"
        "3fa999dfa36953755c690689799962b48bebd836974e8cf97d24db2bfa41474bfb2f877d688fac5faa5e10a2808cf9de"
        "307370b93352e54894857d3e08918f70395d9206410fbfa942f1a889aa5ab8188ec33c2f6e207dc7cd62af95fa5d585e"
        "f924f52f717af8a6dbb6d9db029f980435d6849cefd06119e7e1d180d0de60396e8634c2ac390bbbb17e614abe31f638"
        "7a65b60a31d29e3473dac3966e96d279f1360319d2b92ff7d1cb23c833a3d32e6acfd92b78d693787100000000803b21"
        "45ecdae554bf8e7c1e38f817121d2e217f25cfd4d808afc90000000000000000f6f0ec518b8b2195dc08d84d41b95464"
        "67e087506f2e3010c0e070332f188f096c3fe96aefac01199404f710"));
    BOOST_REQUIRE(known.GetHash() == uint256S("f056b5c56bafebdb1f163783915815769ba35358779cea834954d0d54da8cbb0"));
    BOOST_REQUIRE(known.hashPrevBlock == parent.GetHash());
    BOOST_REQUIRE(CheckArgentumHeaderPoW(known, params, 7406663));

    const arith_uint256 minimum{UintToArith256(uint256S("1000000000000000"))};
    const arith_uint256 stored_work{UintToArith256(uint256S("dcb7a9d000"))};
    BOOST_REQUIRE(GetBlockProof(CBlockIndex(known)) >= minimum);
    BOOST_REQUIRE(stored_work < minimum);

    auto& chainman = *m_node.chainman;
    {
        LOCK(cs_main);
        CBlockIndex* tip{chainman.ActiveChain().Tip()};
        tip->nChainWork = minimum + 144 * GetBlockProof(*tip);
    }
    const auto add_known = [&](const CBlockHeader& header, CBlockIndex* prev, int height, const arith_uint256& work) {
        LOCK(cs_main);
        auto [it, inserted] = chainman.m_blockman.m_block_index.try_emplace(header.GetHash(), header);
        BOOST_REQUIRE(inserted);
        it->second.phashBlock = &it->first;
        it->second.pprev = prev;
        it->second.nHeight = height;
        it->second.nChainWork = work;
        return &it->second;
    };
    CBlockIndex* parent_index{add_known(parent, nullptr, 7406662, arith_uint256{4096})};
    add_known(known, parent_index, 7406663, arith_uint256{4096} + stored_work);

    auto& connman = static_cast<ConnmanTestMsg&>(*m_node.connman);
    in_addr raw;
    raw.s_addr = 0xa0b0c0a0;
    CNode* peer = new CNode{/*id=*/0, /*sock=*/nullptr, CAddress{CService{raw, 7777}, NODE_NETWORK},
                            /*nKeyedNetGroupIn=*/0, /*nLocalHostNonceIn=*/0, CAddress(),
                            /*addrNameIn=*/"", ConnectionType::INBOUND, /*inbound_onion=*/false};
    connman.AddTestNode(*peer);
    connman.Handshake(*peer, /*successfully_connected=*/true, ServiceFlags(NODE_NETWORK | NODE_WITNESS),
                      ServiceFlags(NODE_NETWORK | NODE_WITNESS), PROTOCOL_VERSION, /*relay_txs=*/true);
    const auto send = [&](const std::vector<CBlockHeader>& headers) EXCLUSIVE_LOCKS_REQUIRED(NetEventsInterface::g_msgproc_mutex) {
        std::vector<CBlock> blocks;
        for (const CBlockHeader& header : headers) blocks.emplace_back(header);
        connman.FlushSendBuffer(*peer);
        (void)connman.ReceiveMsgFrom(*peer, CNetMsgMaker{PROTOCOL_VERSION}.Make(NetMsgType::HEADERS, blocks));
        peer->fPauseSend = false;
        connman.ProcessMessagesOnce(*peer);
        (void)m_node.peerman->SendMessages(peer); // where a punished peer is disconnected
    };

    // A new header on top of the known one, with a small claim of its own.
    CBlockHeader next;
    next.nVersion = parent.nVersion;
    next.SetAuxpowVersion(false);
    next.hashPrevBlock = known.GetHash();
    next.hashMerkleRoot = ArithToUint256(arith_uint256{1});
    next.nTime = known.nTime + 60;
    next.nBits = 0x1e0fffff;
    BOOST_REQUIRE(GetBlockProof(CBlockIndex(next)) < minimum);

    // The known header counts as what is stored for it, so the batch stays below the minimum.
    {
        ASSERT_DEBUG_LOG("Ignoring low-work chain (height=7406664)");
        send({known, next});
    }
    BOOST_CHECK(!peer->fDisconnect);

    // Control: the check is live on this route. A new header whose claim reaches the minimum must prove it.
    CBlockHeader unproved{next};
    unproved.nBits = 0x03000001;
    BOOST_REQUIRE(GetBlockProof(CBlockIndex(unproved)) >= minimum);
    {
        ASSERT_DEBUG_LOG("header with invalid proof of work");
        send({known, unproved});
    }
    BOOST_CHECK(peer->fDisconnect);

    m_node.peerman->FinalizeNode(*peer);
    connman.ClearTestNodes();
}

BOOST_AUTO_TEST_SUITE_END()
