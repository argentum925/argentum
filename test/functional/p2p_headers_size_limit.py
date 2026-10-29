#!/usr/bin/env python3
# Copyright (c) 2014-2026 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Version-gated byte-SIZE and COUNT limits on 'headers' messages.

Background
----------
ARG headers carry an optional auxpow blob (CBlockHeader, keyed on nVersion bit 8), so a
merge-mined header serializes to far more than 80 bytes. A pure count cap (20000 new /
8000 legacy, see below) bounds COUNT but not BYTES, so a run of large auxpow headers
threatens two different wire ceilings: OUR hard cap (new peers) and a v14 peer's own
32 MiB cap, above which v14 disconnects. This change adds, against peers that advertise
nVersion >= SIZE_HEADERS_LIMIT_VERSION (1100000 = "new"), a byte-size bound:
  * SEND   : the getheaders serve loop stops at THRESHOLD_HEADERS_SIZE (soft), and before a
             header that would take the batch over MAX_HEADERS_SIZE (hard).
  * RECEIVE: a 'headers' message whose running byte sum exceeds MAX_HEADERS_SIZE is
             rejected (Misbehaving).
  * HAS-MORE: IsHeadersListMax() treats a batch >= THRESHOLD_HEADERS_SIZE as "peer has
             more" even with < its count cap, so size-limited sync keeps going.
There is ALSO a version-gated COUNT cap: NEW peers get MAX_HEADERS_RESULTS = 20000 headers per
batch (serve / has-more / receive-reject), while LEGACY peers keep MAX_HEADERS_RESULTS_LEGACY =
8000 (v14's own value). HeadersCountCap() picks per peer, and the has-more heuristic compares a
batch against the peer's OWN cap -- so a legacy full 8000-batch still reads as "has more" (else
legacy header sync would stall after one batch, the exact bug a flat 20000 cap once caused). Phase-2
below shrinks BOTH caps via the -maxheadersresults / -legacymaxheadersresults test knobs (with the
size thresholds set huge) so the count paths are exercised on a small chain.

LEGACY peers (nVersion == 1090000, i.e. v14) get the 8000 count cap plus, on the SERVE side
only, their own byte bounds (LEGACY_THRESHOLD/MAX_HEADERS_SIZE, 30/32 MiB defaults) sized to
v14's 32 MiB wire cap -- v14 disconnects an oversized message, so an over-cap batch would
wedge it in a disconnect-retry loop. A size-stopped short batch only pauses a v14 peer until
the next tip announcement (its continuation needs a full 8000-count batch). RECEIVE handling
for legacy stays count-only, because a real v14 sender has no size-stop: a short batch from
one genuinely means "done" (legs 2 and 3 pin that deliberate asymmetry).

Why the test-only knobs
-----------------------
Ordinary 80-byte regtest headers stay far below the soft size defaults (4 MiB new, 30 MiB legacy),
so the size branches can't be exercised with them. The daemon exposes two hidden DEBUG_TEST knobs
(-thresholdheaderssize / -maxheaderssize; node/peerman_args.cpp) that shrink the thresholds
so a handful of ordinary 80-byte regtest headers trip every size branch -- and let us prove
new (1100000) behaves differently from legacy (1090000).

No client-side PoW is solved: every header relayed back to the node is one the node itself
mined (fetched via getblockheader), so it passes CheckHeadersPoW; we only relay bytes.
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.messages import (
    CBlockHeader,
    CBlockLocator,
    from_hex,
    msg_getheaders,
    msg_headers,
    msg_sendheaders,
)
from test_framework.p2p import P2PInterface, P2P_SERVICES
from test_framework.util import assert_equal

# Must match src/version.h.
SIZE_HEADERS_LIMIT_VERSION = 1100000   # "new" peers (size-aware)
LEGACY_PROTO_VERSION = 1090000         # v14 peers (count-only)

# Phase-1 shrunk thresholds (bytes). Native regtest header = 80 bytes, so:
#   soft 2000 -> serve stops after 25 headers (25*80 == 2000)
#   hard 3000 -> a >3000-byte received batch is rejected (at header 38: 38*80 == 3040)
# Legacy serve bounds are shrunk INDEPENDENTLY so the test proves each tier stops at its
# OWN threshold: legacy soft 3200 -> a legacy peer is served 40 headers (40*80 == 3200).
SOFT = 2000
HARD = 3000
LEGACY_SOFT = 3200
LEGACY_HARD = 4000
NATIVE_HEADER_BYTES = 80
SOFT_HEADERS = SOFT // NATIVE_HEADER_BYTES               # 25
LEGACY_SOFT_HEADERS = LEGACY_SOFT // NATIVE_HEADER_BYTES  # 40
CHAIN_LEN = 50                               # > LEGACY_SOFT_HEADERS > SOFT_HEADERS; 50*80=4000 > HARD

# Phase-2 (COUNT gate) shrunk caps. The size thresholds are set huge (BIG_SIZE) so COUNT is the
# binding limit; new peers cap at NEW_COUNT, legacy v14 peers at LEGACY_COUNT (< NEW_COUNT < CHAIN_LEN).
NEW_COUNT = 30
LEGACY_COUNT = 20
BIG_SIZE = 64 << 20                          # effectively disables the size gate for 80-byte headers


class SizeLimitPeer(P2PInterface):
    """A peer that advertises a chosen protocol version and captures served headers."""

    def __init__(self, version):
        super().__init__()
        self._my_version = version
        self.last_headers = None

    def peer_connect_send_version(self, services):
        # Build the standard version message, then override only the advertised nVersion
        # so the node classifies us as new (>=1100000) or legacy (==1090000).
        super().peer_connect_send_version(services)
        self.on_connection_send_msg.nVersion = self._my_version

    def on_headers(self, message):
        if message.headers:
            self.last_headers = message.headers

    def send_getheaders(self, locator_hashes, hashstop=0):
        self.last_headers = None
        msg = msg_getheaders()
        msg.locator = CBlockLocator()
        msg.locator.vHave = [int(h, 16) for h in locator_hashes]
        msg.hashstop = hashstop
        self.send_message(msg)

    def get_served_headers(self, locator_hashes, hashstop=0, timeout=30):
        self.send_getheaders(locator_hashes, hashstop)
        self.wait_until(lambda: self.last_headers is not None, timeout=timeout)
        return self.last_headers


class HeadersSizeLimitTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # -debug=net: capture the Misbehaving / "not pushing" NET logs.
        # -whitelist: NoBan so a (deliberate) Misbehaving doesn't disconnect us mid-test.
        # The two size knobs shrink the thresholds so 80-byte headers trip the size paths.
        self.extra_args = [[
            "-dandelion=0", "-whitelist=127.0.0.1", "-debug=net",
            f"-thresholdheaderssize={SOFT}", f"-maxheaderssize={HARD}",
            f"-legacythresholdheaderssize={LEGACY_SOFT}", f"-legacymaxheaderssize={LEGACY_HARD}",
        ]]

    def new_peer(self):
        return self.nodes[0].add_p2p_connection(SizeLimitPeer(SIZE_HEADERS_LIMIT_VERSION))

    def legacy_peer(self):
        return self.nodes[0].add_p2p_connection(
            SizeLimitPeer(LEGACY_PROTO_VERSION), services=P2P_SERVICES)

    def run_test(self):
        node = self.nodes[0]
        addr = node.get_deterministic_priv_key().address

        self.generatetoaddress(node, CHAIN_LEN, addr, 1000000, "sha256d")
        assert_equal(node.getblockcount(), CHAIN_LEN)
        genesis = node.getblockhash(0)

        # All CHAIN_LEN headers, as the node itself serialized them (valid PoW guaranteed).
        own_headers = [from_hex(CBlockHeader(), node.getblockheader(node.getblockhash(i), False))
                       for i in range(1, CHAIN_LEN + 1)]
        # Confirm the size assumption the whole test rests on: native header == 80 bytes.
        assert_equal(len(own_headers[0].serialize()), NATIVE_HEADER_BYTES)

        # ---- (1) SEND soft-break: each tier stops at its OWN byte threshold ----
        self.log.info("(1) SEND: new peer soft-breaks at its threshold, legacy at its own")
        new_served = self.new_peer().get_served_headers([genesis])
        legacy_served = self.legacy_peer().get_served_headers([genesis])
        assert_equal(len(new_served), SOFT_HEADERS)            # new: stopped at soft (25)
        assert_equal(len(legacy_served), LEGACY_SOFT_HEADERS)  # legacy: stopped at ITS soft (40)
        assert len(new_served) < len(legacy_served), \
            "independent thresholds: legacy must stop at its own (larger) bound, not the new one"

        # ---- (2) RECEIVE hard-reject: an over-size batch from a new peer is rejected;
        #          the identical batch from a legacy peer is accepted (no size reject) ----
        self.log.info("(2) RECEIVE: new peer's >hard batch is rejected; legacy's is not")
        oversize = msg_headers(own_headers)                  # 50*80 = 4000 bytes > HARD
        with node.assert_debug_log(expected_msgs=["headers message size = ", " bytes"]):
            p_new = self.new_peer()
            p_new.send_message(oversize)
            p_new.sync_with_ping()
        with node.assert_debug_log(expected_msgs=[], unexpected_msgs=["headers message size = "]):
            p_legacy = self.legacy_peer()
            p_legacy.send_message(oversize)
            p_legacy.sync_with_ping()

        # ---- (3) HAS-MORE (IsHeadersListMax size branch): a new peer's batch that is
        #          >= soft but < hard makes the node ask for more; a legacy peer's does not ----
        self.log.info("(3) HAS-MORE: new peer's >=soft batch makes the node fetch more; legacy's doesn't")
        soft_batch = msg_headers(own_headers[:30])           # 30*80 = 2400 (SOFT <= 2400 < HARD)
        p_new = self.new_peer()
        p_new.last_message.pop("getheaders", None)
        p_new.send_message(soft_batch)
        p_new.wait_for_getheaders(timeout=30)                # node asked us for more

        p_legacy = self.legacy_peer()
        p_legacy.last_message.pop("getheaders", None)
        p_legacy.send_message(soft_batch)
        p_legacy.sync_with_ping()
        assert "getheaders" not in p_legacy.last_message, \
            "legacy peer (no size awareness) should NOT have been asked for more"

        # ---- (4) SEND: with a soft/hard gap smaller than one header, the soft-break would
        #          overshoot the hard cap, so the loop stops before that header. ----
        self.log.info("(4) SEND: the loop stops before a header that would pass the hard cap, and sends what comes before it")
        # soft 1950 -> serve would stop at 25 headers (25*80 = 2000); 2000 > hard 1990 -> it stops at 24.
        # Same trick per tier: legacy soft 3150 -> would stop at 40 (3200); 3200 > legacy hard 3190 -> 39.
        self.restart_node(0, extra_args=[
            "-dandelion=0", "-whitelist=127.0.0.1", "-debug=net",
            "-thresholdheaderssize=1950", "-maxheaderssize=1990",
            "-legacythresholdheaderssize=3150", "-legacymaxheaderssize=3190",
        ])
        with node.assert_debug_log(expected_msgs=[], unexpected_msgs=["not pushing oversized 'headers'"]):
            p_guard = self.new_peer()
            served = p_guard.get_served_headers([genesis])
            assert_equal(len(served), SOFT_HEADERS - 1)
            # The next request picks up at the header held back.
            served[-1].rehash()
            more = p_guard.get_served_headers([served[-1].hash])
            assert_equal(len(more), SOFT_HEADERS - 1)
            more[0].rehash()
            assert_equal(more[0].hashPrevBlock, served[-1].sha256)

        # ---- (4b) the same for the LEGACY tier: a v14 peer at ITS cap ----
        self.log.info("(4b) SEND: the same for a v14 peer at its own cap")
        with node.assert_debug_log(expected_msgs=[], unexpected_msgs=["not pushing oversized 'headers'"]):
            p_lguard = self.legacy_peer()
            assert_equal(len(p_lguard.get_served_headers([genesis])), LEGACY_SOFT_HEADERS - 1)

        # ---- (4 continued) the header held back is not counted as sent ----
        self.log.info("(4) A header held back is not counted as sent: the next block is announced by inv, not as a header that does not connect")
        self.restart_node(0, extra_args=[
            "-dandelion=0", "-whitelist=127.0.0.1", "-debug=net",
            "-thresholdheaderssize=3950", "-maxheaderssize=3990",
        ])
        p_held = self.new_peer()
        p_held.send_message(msg_sendheaders())
        assert_equal(len(p_held.get_served_headers([genesis])), CHAIN_LEN - 1)
        p_held.last_headers = None
        p_held.last_message.pop("inv", None)
        new_block = self.generate(node, 1, sync_fun=self.no_op)[0]
        p_held.wait_until(lambda: "inv" in p_held.last_message and p_held.last_message["inv"].inv[0].hash == int(new_block, 16))
        assert p_held.last_headers is None

        # ---- (4c) SEND hard-guard: one header alone over the cap is not pushed ----
        self.log.info("(4c) SEND: a single header over the hard cap is not pushed")
        self.restart_node(0, extra_args=[
            "-dandelion=0", "-whitelist=127.0.0.1", "-debug=net",
            "-maxheaderssize=70", "-legacymaxheaderssize=70",
        ])
        for make_peer in [self.new_peer, self.legacy_peer]:
            with node.assert_debug_log(expected_msgs=["not pushing oversized 'headers'"]):
                p_single = make_peer()
                p_single.send_getheaders([genesis])
                p_single.sync_with_ping()
            assert p_single.last_headers is None, "the hard guard should have suppressed the 'headers' push"

        # ==================== COUNT gate (version-gated 20000 new / 8000 legacy) ====================
        # Shrink both count caps and set the size thresholds huge so COUNT is the binding limit.
        count_args = [
            "-dandelion=0", "-whitelist=127.0.0.1", "-debug=net",
            f"-thresholdheaderssize={BIG_SIZE}", f"-maxheaderssize={BIG_SIZE}",
            f"-legacythresholdheaderssize={BIG_SIZE}", f"-legacymaxheaderssize={BIG_SIZE}",
            f"-maxheadersresults={NEW_COUNT}", f"-legacymaxheadersresults={LEGACY_COUNT}",
        ]
        self.restart_node(0, extra_args=count_args)

        # ---- (5) SEND count cap: new peer served NEW_COUNT, legacy served LEGACY_COUNT ----
        self.log.info("(5) SEND: new peer count-caps at NEW_COUNT, legacy at LEGACY_COUNT")
        new_served = self.new_peer().get_served_headers([genesis])
        legacy_served = self.legacy_peer().get_served_headers([genesis])
        assert_equal(len(new_served), NEW_COUNT)         # new peer: 30
        assert_equal(len(legacy_served), LEGACY_COUNT)   # legacy peer: 8000-class cap, shrunk to 20
        assert len(new_served) > len(legacy_served), "new count cap must exceed legacy"

        # ---- (6) HAS-MORE: a batch AT the peer's OWN count cap makes the node ask for more; a
        #          sub-cap batch does not. The legacy case is the compat-critical one: a legacy
        #          full-batch (== its 8000-class cap) must read as "has more" even though the new
        #          cap is larger -- else legacy header sync stalls after one batch. ----
        self.log.info("(6) HAS-MORE: a full batch at the peer's own count cap => node fetches more")
        for label, ver, cap in (("new", SIZE_HEADERS_LIMIT_VERSION, NEW_COUNT),
                                 ("legacy", LEGACY_PROTO_VERSION, LEGACY_COUNT)):
            p_full = self.nodes[0].add_p2p_connection(SizeLimitPeer(ver), services=P2P_SERVICES)
            p_full.last_message.pop("getheaders", None)
            p_full.send_message(msg_headers(own_headers[:cap]))          # == cap -> "has more"
            p_full.wait_for_getheaders(timeout=30)
            p_sub = self.nodes[0].add_p2p_connection(SizeLimitPeer(ver), services=P2P_SERVICES)
            p_sub.last_message.pop("getheaders", None)
            p_sub.send_message(msg_headers(own_headers[:cap - 1]))       # < cap -> "done"
            p_sub.sync_with_ping()
            assert "getheaders" not in p_sub.last_message, \
                f"{label} peer's sub-cap batch should mean 'done', not 'has more'"

        # ---- (7) RECEIVE count-reject: a batch above the NEW count cap is rejected (Misbehaving),
        #          for any peer (the receive reject accepts up to the new cap from everyone). ----
        self.log.info("(7) RECEIVE: a >NEW_COUNT 'headers' batch is rejected")
        overcount = msg_headers(own_headers[:NEW_COUNT + 1])            # 31 > 30
        with node.assert_debug_log(expected_msgs=[f"headers message size = {NEW_COUNT + 1}"]):
            p_over = self.new_peer()
            p_over.send_message(overcount)
            p_over.sync_with_ping()


if __name__ == "__main__":
    HeadersSizeLimitTest().main()
