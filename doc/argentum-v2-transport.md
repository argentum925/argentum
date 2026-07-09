# argentum v2 P2P transport — 4-byte packet length (BIP324 deviation)

**Read this before implementing an argentum client that speaks the v2 (encrypted) P2P transport.**
argentum's v2 transport is [BIP324](https://github.com/bitcoin/bips/blob/master/bip-0324.mediawiki)
with **exactly one change: the encrypted packet length field is 4 bytes, not 3.** A stock BIP324
library will complete the handshake and then fail — you must change the length width to interoperate.

## TL;DR for implementers

| | stock BIP324 | **argentum v2** |
|---|---|---|
| encrypted packet length field | 3 bytes LE | **4 bytes LE** |
| max packet contents | 16,777,215 (2²⁴−1) | **4,294,967,295 (2³²−1)**, capped by `MAX_CONTENTS_LEN` |
| per-packet expansion | 3 + 1 + 16 = 20 bytes | **4 + 1 + 16 = 21 bytes** |
| ElligatorSwift key exchange (ellswift encoding + ECDH) | — | **unchanged (stock)** |
| HKDF salt (→ session id, garbage terminators, keys) | `"bitcoin_v2_shared_secret"`+magic | **`"argentum_v2_shared_secret"`+argentum magic** (network-scoped — see Interop) |
| ciphers (FSChaCha20 length cipher, FSChaCha20Poly1305 content cipher, rekey every 224 packets) | — | **unchanged** |
| everything else on the wire | — | **unchanged** |

Nothing except the length-field width and the resulting `EXPANSION` differs. If you already have a
BIP324 implementation, change the length field from 3→4 bytes (little-endian) in packet encode and
decode, bump `EXPANSION` from 20→21, and you have argentum v2.

## Why argentum deviates

The v2 length field bounds the size of a single P2P message. Bitcoin sized its field to 3 bytes
because its largest possible message is 4 MB (16.7 MiB gives 4× headroom). **argentum's message
envelope is 64 MiB** (`MAX_PROTOCOL_MESSAGE_LENGTH` == `MAX_SIZE`; it is DECOUPLED from the 40 MB
block cap (`MAX_BLOCK_SERIALIZED_SIZE` == `MAX_BLOCK_WEIGHT`) — the largest argentum message is a headers batch, not a block), and real traffic exceeds
the 3-byte ceiling: **a full batch of 20,000 auxpow `headers` is ~57 MiB** (each argentum header
carries its complete `CAuxPow` — the merge-mining parent header, coinbase, and merkle branches —
not just 80 bytes). Over stock BIP324, a v2 peer doing headers-first IBD across the auxpow region
would hit >16.7 MiB `headers` messages that cannot fit one packet, and v2 sync would break. 4 bytes
is the minimal width that clears the 64 MiB envelope (and it also removes the silent 3-byte
length-wraparound hazard entirely — no message < 4 GiB can wrap the field).

## Packet format (per BIP324, with the 4-byte length)

```
+------------------------+-------------------------------------------+
| encrypted length       | encrypted { 1-byte header || contents }   |
| 4 bytes  (FSChaCha20)  | (FSChaCha20Poly1305, +16-byte Poly1305 tag)|
+------------------------+-------------------------------------------+
   LENGTH_LEN = 4           HEADER_LEN = 1 ... contents ... tag = 16
   \--------------------- EXPANSION = 4 + 1 + 16 = 21 -------------/ (framing overhead)
```

- **Length** = little-endian byte count of `contents` (the message type + payload), encrypted with
  the dedicated length cipher. Decode: `buf[0] | buf[1]<<8 | buf[2]<<16 | buf[3]<<24`.
- The 1-byte header carries only the decoy/ignore bit (`0x80`); unchanged from BIP324.
- Receivers MUST reject any packet whose decoded length exceeds `MAX_CONTENTS_LEN`
  (= 1 + 12-byte message-type prefix + 64 MiB envelope = 67,108,877) **before allocating** the
  contents buffer, so a hostile 4-byte length claim (up to 4 GiB) cannot force a large allocation.
  The attacker-forced buffer bound is therefore ~the same as the v1 64 MiB message cap.

## Interoperability

argentum's v2 is **not** interoperable with a stock (Bitcoin) BIP324 peer, for two independent
reasons — a client implementer must handle both:

- **Network-scoped key derivation (BIP324-standard).** The v2 HKDF salt is
  `"argentum_v2_shared_secret" + <network magic>` (`src/bip324.cpp` `Initialize`). This is the
  normal BIP324 network-scoping — Bitcoin Core uses `"bitcoin_v2_shared_secret" + <magic>` — so v2
  session keys never match across networks: a foreign peer derives different keys and the handshake
  fails at **key derivation, before any packet is framed**. (The ElligatorSwift key *exchange* — the
  ellswift pubkey encoding and ECDH — is stock.) The coin string is `argentum` (renamed from the
  DigiByte base's `digibyte`, so no foreign brand token is embedded in argentum's wire protocol).
- **4-byte packet length (this change).** After a successful handshake, the packet framing uses a
  4-byte length where stock BIP324 uses 3.

So an argentum v2 client must use BOTH argentum's KDF salt (coin string + argentum magic
`fb c1 b8 dc`) AND the 4-byte packet length. A stock BIP324 library has neither. The argentum network
is argentum-only, so no stock-BIP324 peer legitimately exists.

**v1 (plaintext) transport is unchanged** and is the default (`DEFAULT_V2_TRANSPORT = false`). v1
already carries the full 64 MiB envelope (its length field is 4 bytes), so v1 nodes are unaffected by
any of this.

## Where it lives in code

- `src/bip324.h` — `BIP324Cipher::LENGTH_LEN = 4` (the constant + rationale); `EXPANSION` derives from it.
- `src/bip324.cpp` — `BIP324Cipher::Encrypt` (writes 4 length bytes) / `DecryptLength` (reads 4).
- `src/net.cpp` — `V2Transport` receive state machine (references `LENGTH_LEN`/`EXPANSION`
  symbolically) and the `MAX_CONTENTS_LEN` reject.
- `src/net.h` — `MAX_PROTOCOL_MESSAGE_LENGTH` (the 64 MiB envelope this field is sized to).
- `src/net_processing.h` — `MAX_HEADERS_SIZE` / `THRESHOLD_HEADERS_SIZE` (64/62 MiB) +
  `MAX_HEADERS_RESULTS` (20,000) — the ~57 MiB auxpow headers batches that drove the change.
- Tests: `src/test/net_tests.cpp` `v2transport_argentum_large_message` (an 18 MiB message round-trips
  through the real `V2Transport` in BOTH directions + an oversized-length reject + `LENGTH_LEN`/
  `EXPANSION` invariants); the exhaustive upstream `v2transport_test` (same file) exercises the full
  handshake + message exchange under the 4-byte framing; `test/functional/p2p_v2_transport.py`
  (real 2-node v2 handshake/sync/v1-downgrade). The full-size ~57 MiB auxpow-headers batches are exercised
  end-to-end by running a full mainnet IBD with a `-v2transport` peer across the auxpow region.
  `src/test/bip324_tests.cpp` was reworked for argentum and IS registered: the upstream BIP324 KAT
  vectors cannot pass under the network-scoped salt+magic, so it now holds self-contained 4-byte-framing
  checks — `LENGTH_LEN`/`EXPANSION` invariants (4 / 21) + handshake session-id self-consistency,
  encrypt/`DecryptLength`/decrypt round-trip at sizes spanning the old 3-byte ceiling
  (0, 1, 1000, 16,777,215, **16,777,216** — the first size only a 4-byte field can encode), and an
  AEAD tamper-rejection case.
- Summary entry: `doc/argentum-oddities.md` §8.
