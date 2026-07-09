// Copyright (c) 2023 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.

#include <bip324.h>
#include <crypto/chacha20poly1305.h>
#include <key.h>
#include <pubkey.h>
#include <span.h>
#include <test/util/setup_common.h>
#include <util/strencodings.h>

#include <array>
#include <cstddef>
#include <vector>

#include <boost/test/unit_test.hpp>

// arg: argentum's v2 (BIP324) transport DEVIATES from stock BIP324 BY DESIGN:
//   (1) the encrypted packet length field is 4 bytes (LENGTH_LEN=4, EXPANSION=21) instead of 3, so v2
//       can carry the 64 MiB message envelope (a single 20,000-header auxpow batch is ~57 MiB); and
//   (2) the HKDF salt is coin-scoped ("argentum_v2_shared_secret") so v2 keys are network-specific.
// Because of (1)+(2), the STOCK BIP324 KDF/session-id/ciphertext vectors CANNOT anchor argentum's
// cipher -- every session id and ciphertext differs. External-standard anchoring is therefore
// impossible for a deliberately-deviated transport, and the old stock-vector assertions were removed.
// This suite is a SELF-CONSISTENCY / framing REGRESSION guard: it pins the ARG framing invariants and
// verifies encrypt->self-decrypt round-trips (crucially at sizes PAST the old 3-byte 16,777,215
// ceiling, which only the 4-byte field can carry) plus AEAD tamper rejection. The full v2 wire
// round-trip (handshake + transport) is covered by net_tests' V2TransportTester. Wire spec:
// doc/argentum-v2-transport.md.

BOOST_FIXTURE_TEST_SUITE(bip324_tests, BasicTestingSetup)

namespace {
// A deterministic, valid keypair (ElligatorSwift encodings borrowed from the BIP324 packet vectors;
// only the keys are reused -- argentum's derived session id / ciphertexts are its own). BIP324Cipher
// is non-movable (it holds std::optional<FSChaCha20>), so we return the key material and construct the
// cipher in place at each use.
CKey TestKey()
{
    const auto priv = ParseHex("61062ea5071d800bbfd59e2e8b53d47d194b095ae5a4df04936b49772ef0d4d7");
    CKey key;
    key.Set(priv.begin(), priv.end(), /*fCompressedIn=*/true);
    return key;
}
EllSwiftPubKey TestOurs()
{
    return EllSwiftPubKey(ParseHex<std::byte>("ec0adff257bbfe500c188c80b4fdd640f6b45a482bbc15fc7cef5931deff0aa186f6eb9bba7b85dc4dcc28b28722de1e3d9108b985e2967045668f66098e475b"));
}
EllSwiftPubKey TestTheirs()
{
    return EllSwiftPubKey(ParseHex<std::byte>("a4a94dfce69b4a2a0a099313d10f9f7e7d649d60501c9e1d274c300e0d89aafaffffffffffffffffffffffffffffffffffffffffffffffffffffffff8faf88d5"));
}
// self_decrypt swaps send/recv keys so one cipher can decrypt what its twin (same keys) encrypted.
} // namespace

BOOST_AUTO_TEST_CASE(argentum_4byte_framing_invariants)
{
    // 4-byte length field => EXPANSION = 4 (length) + 1 (header) + poly1305 tag.
    BOOST_CHECK_EQUAL(BIP324Cipher::LENGTH_LEN, 4U);
    BOOST_CHECK_EQUAL(BIP324Cipher::EXPANSION,
                      BIP324Cipher::LENGTH_LEN + BIP324Cipher::HEADER_LEN + FSChaCha20Poly1305::EXPANSION);
    BOOST_CHECK_EQUAL(BIP324Cipher::EXPANSION, 21U);
    // Both twins derive the same session id (self-consistency of the handshake KDF).
    BIP324Cipher enc(TestKey(), TestOurs());
    enc.Initialize(TestTheirs(), /*initiator=*/true, /*self_decrypt=*/false);
    BIP324Cipher dec(TestKey(), TestOurs());
    dec.Initialize(TestTheirs(), /*initiator=*/true, /*self_decrypt=*/true);
    BOOST_CHECK(Span{enc.GetSessionID()} == Span{dec.GetSessionID()});
}

BOOST_AUTO_TEST_CASE(argentum_4byte_framing_roundtrip)
{
    BIP324Cipher enc(TestKey(), TestOurs());
    enc.Initialize(TestTheirs(), /*initiator=*/true, /*self_decrypt=*/false);
    BIP324Cipher dec(TestKey(), TestOurs());
    dec.Initialize(TestTheirs(), /*initiator=*/true, /*self_decrypt=*/true);
    // Round-trip at boundary sizes, INCLUDING one past the old 3-byte 16,777,215 ceiling: only the
    // 4-byte length field can encode 16,777,216. The ciphers are stateful, so encrypt+decrypt each in
    // lockstep order.
    for (size_t sz : {size_t{0}, size_t{1}, size_t{1000}, size_t{16'777'215}, size_t{16'777'216}}) {
        std::vector<std::byte> contents(sz, std::byte{0x42});
        std::vector<std::byte> ct(sz + BIP324Cipher::EXPANSION);
        enc.Encrypt(contents, /*aad=*/{}, /*ignore=*/false, ct);
        // Decrypt the 4-byte length prefix; it must yield the exact payload size.
        unsigned len = dec.DecryptLength(Span{ct}.first(BIP324Cipher::LENGTH_LEN));
        BOOST_CHECK_EQUAL(len, sz);
        std::vector<std::byte> pt(sz);
        bool ignore{true};
        BOOST_CHECK(dec.Decrypt(Span{ct}.subspan(BIP324Cipher::LENGTH_LEN), /*aad=*/{}, ignore, pt));
        BOOST_CHECK(Span{pt} == Span{contents});
        BOOST_CHECK(!ignore);
    }
}

BOOST_AUTO_TEST_CASE(argentum_tamper_rejected)
{
    BIP324Cipher enc(TestKey(), TestOurs());
    enc.Initialize(TestTheirs(), /*initiator=*/true, /*self_decrypt=*/false);
    BIP324Cipher dec(TestKey(), TestOurs());
    dec.Initialize(TestTheirs(), /*initiator=*/true, /*self_decrypt=*/true);
    std::vector<std::byte> contents(1000, std::byte{0x42});
    std::vector<std::byte> ct(contents.size() + BIP324Cipher::EXPANSION);
    enc.Encrypt(contents, /*aad=*/{}, /*ignore=*/false, ct);
    // Flip a bit in the encrypted body -> the AEAD (poly1305) tag must reject decryption.
    ct[BIP324Cipher::LENGTH_LEN + 5] ^= std::byte{0x01};
    unsigned len = dec.DecryptLength(Span{ct}.first(BIP324Cipher::LENGTH_LEN));
    std::vector<std::byte> pt(len);
    bool ignore{false};
    BOOST_CHECK(!dec.Decrypt(Span{ct}.subspan(BIP324Cipher::LENGTH_LEN), /*aad=*/{}, ignore, pt));
}

BOOST_AUTO_TEST_SUITE_END()
