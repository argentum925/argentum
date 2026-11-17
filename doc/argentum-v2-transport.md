# argentum v2 P2P transport — implementation guide (BIP324 with a 4-byte length)

**Read this before implementing an argentum client that speaks the v2 (encrypted) P2P transport** —
a wallet, pool, explorer, or alternative node. argentum's v2 transport is
[BIP324](https://github.com/bitcoin/bips/blob/master/bip-0324.mediawiki) with **two deviations, and
only two**:

1. the encrypted packet **length field is 4 bytes, not 3**; and
2. the KDF is **argentum-scoped** — the HKDF Extract salt string is `argentum_v2_shared_secret`
   (not `bitcoin_v2_shared_secret`).

Everything else — the ElligatorSwift key exchange, the ECDH tagged hash, the HKDF Expand labels, the
FSChaCha20 / FSChaCha20Poly1305 ciphers, the handshake choreography, the message-type-ID table — is
**byte-identical stock BIP324**. A stock BIP324 library therefore will NOT interoperate: it derives the
wrong keys (deviation 2) and, even if you fix the salt, misreads every packet length (deviation 1).

## Do you actually need v2?

Usually **no**. v1 (plaintext) is the default (`DEFAULT_V2_TRANSPORT = false`) and carries the full
64 MiB message envelope on its own (its length field is already 4 bytes). A pool or wallet that talks to
a node over **RPC** never touches the P2P transport at all. A pool or wallet that opens **P2P** sockets
can simply speak **v1** and interoperate with the whole network.

Implement v2 only if you specifically want the encrypted/authenticated transport (traffic-analysis
resistance, tamper-evidence) on a P2P link you control. If you do, this document is the complete spec —
you do not need to read BIP324 end-to-end, but the stock BIP324 sections are cited so you can.

## TL;DR — the two deviations

| | stock BIP324 | **argentum v2** |
|---|---|---|
| encrypted packet length field | 3 bytes LE | **4 bytes LE** |
| max packet contents | 16,777,215 (2²⁴−1) | **4,294,967,295 (2³²−1)**, capped by `MAX_CONTENTS_LEN` |
| per-packet framing overhead (`EXPANSION`) | 3 + 1 + 16 = 20 | **4 + 1 + 16 = 21** |
| HKDF Extract salt string | `"bitcoin_v2_shared_secret"` ‖ magic | **`"argentum_v2_shared_secret"` ‖ argentum magic** |
| ElligatorSwift key exchange (ellswift encode + x-only ECDH) | — | **unchanged (stock)** |
| ECDH tagged hash label | `bip324_ellswift_xonly_ecdh` | **unchanged (stock)** |
| HKDF Expand labels, ciphers, rekey-every-224, garbage terminators, message-type IDs | — | **unchanged (stock)** |

If you already have a working BIP324 implementation: change the length field 3→4 bytes LE in packet
encode/decode, bump `EXPANSION` 20→21, and swap the salt coin-string `bitcoin`→`argentum`. That is the
entire delta.

## Key derivation (the "argentum scope")

Given your ephemeral private key `priv`, your 64-byte ElligatorSwift public key `ellswift_ours`, and the
peer's 64-byte `ellswift_theirs`:

**1. Shared secret (stock BIP324, unchanged).** X-only ECDH over the two ellswift keys, then a tagged
hash. `initiating` is true for the side that opened the connection:

```
ecdh_point_x32 = ellswift_ecdh_xonly(ellswift_theirs, priv)          # secp256k1_ellswift_xdh
if initiating:
    ecdh_secret = sha256_tagged("bip324_ellswift_xonly_ecdh", ellswift_ours   || ellswift_theirs || ecdh_point_x32)
else:
    ecdh_secret = sha256_tagged("bip324_ellswift_xonly_ecdh", ellswift_theirs || ellswift_ours   || ecdh_point_x32)
```
The tag `bip324_ellswift_xonly_ecdh` is a fixed protocol constant — **not** network-scoped.
(argentum: `src/key.cpp` `CKey::ComputeBIP324ECDHSecret` → `secp256k1_ellswift_xdh` with the stock
`secp256k1_ellswift_xdh_hash_function_bip324`.)

**2. HKDF — the ONE argentum change is the Extract salt string.** HKDF-SHA256, IKM = `ecdh_secret`:

```
salt = b"argentum_v2_shared_secret" + NETWORK_MAGIC        # <-- Bitcoin uses b"bitcoin_v2_shared_secret"
prk  = HKDF_Extract(SHA256, salt=salt, ikm=ecdh_secret)
```
`NETWORK_MAGIC` is the 4-byte `pchMessageStart` from chainparams: **mainnet `fb c1 b8 dc`**; testnet and
regtest differ (see `src/kernel/chainparams.cpp`). Because the salt differs from Bitcoin's, the derived
keys never collide across coins/networks — a foreign peer fails **at key derivation, before any packet**.
(argentum: `src/bip324.cpp` `BIP324Cipher::Initialize`.)

**3. HKDF Expand — six 32-byte outputs, stock labels:**

```
session_id           = HKDF_Expand(prk, b"session_id",           32)
initiator_L          = HKDF_Expand(prk, b"initiator_L",          32)   # length-cipher key
initiator_P          = HKDF_Expand(prk, b"initiator_P",          32)   # packet-AEAD key
responder_L          = HKDF_Expand(prk, b"responder_L",          32)
responder_P          = HKDF_Expand(prk, b"responder_P",          32)
garbage_terminators  = HKDF_Expand(prk, b"garbage_terminators",  32)   # [0:16]=initiator, [16:32]=responder
```

**4. Role assignment.** The **initiator** sends with `initiator_L`/`initiator_P` and its garbage
terminator = `garbage_terminators[0:16]`; it receives with `responder_L`/`responder_P` and expects
`garbage_terminators[16:32]`. The **responder** is the mirror image. `*_L` keys create an `FSChaCha20`
length cipher; `*_P` keys create an `FSChaCha20Poly1305` AEAD; both rekey every `REKEY_INTERVAL = 224`
packets (stock). Wipe `ecdh_secret`, the OKM buffer, and the private key after deriving.

## Handshake sequence

All lengths below are exact. `‖` is concatenation.

1. **Keys.** Each side generates a fresh ephemeral secp256k1 key and its **64-byte** `EllSwiftPubKey`.
2. **Initiator → responder:** `ellswift_ours (64 bytes) ‖ garbage`, where `garbage` is 0–`MAX_GARBAGE_LEN`
   (4095) random bytes.
3. **v1 detection (responder side).** Before assuming v2, the responder compares the first 16 received
   bytes to the **v1 prefix** = `NETWORK_MAGIC (4) ‖ "version\0\0\0\0\0"` (the leading 16 bytes of a v1
   `version` message header). If they match, the peer is v1 → the responder transparently **downgrades to
   v1**. Otherwise it is v2 and those bytes are the start of the peer's ellswift key. (This is why a v2
   listener also serves v1 without a separate port.)
4. **Responder → initiator:** `ellswift_ours (64) ‖ garbage` (its own 0–4095 bytes).
5. **Derive keys.** As soon as a side has the peer's 64-byte ellswift key, it runs the KDF above
   (`Initialize`) to obtain the ciphers, `session_id`, and both garbage terminators.
6. **Garbage terminator + first packets.** Each side then sends its **16-byte** garbage terminator,
   immediately followed by encrypted packets: zero or more **decoy** packets (see below) and then the
   **version packet**. The **AAD of the first encrypted packet a side sends is all of the garbage bytes it
   sent** in steps 2/4 (this authenticates the garbage). The receiver reads and discards incoming bytes,
   accumulating them as AAD, until it sees the 16-byte **receive** garbage terminator; the first packet
   after that terminator is decrypted with the accumulated garbage as AAD.
7. **Transport version.** The version packet's **contents are empty** (`VERSION_CONTENTS = {}`); v2.0 has
   no feature negotiation, and the peer ignores the contents. (Future versions may put features here, so
   accept and skip unknown version-packet contents rather than rejecting.)
8. **Steady state.** Every subsequent P2P message is one packet (below). Either side may insert **decoy**
   packets at any time.

## Packet format

```
+------------------------+---------------------------------------------+
| encrypted length       | encrypted { 1-byte header || contents }     |
| 4 bytes  (FSChaCha20)  | (FSChaCha20Poly1305, +16-byte Poly1305 tag) |
+------------------------+---------------------------------------------+
   LENGTH_LEN = 4           HEADER_LEN = 1 ... contents ... tag = 16
   \--------------------- EXPANSION = 4 + 1 + 16 = 21 ------------------/  (framing overhead)
```

- **Length** = little-endian byte count of `contents`, encrypted with the dedicated length cipher.
  Encode `len[0..3] = size & 0xFF, (size>>8)&0xFF, (size>>16)&0xFF, (size>>24)&0xFF`; decode
  `buf[0] | buf[1]<<8 | buf[2]<<16 | buf[3]<<24`. (argentum: `Encrypt` / `DecryptLength`.)
- **1-byte header** carries only the **decoy/ignore bit** `IGNORE_BIT = 0x80`. A packet with this bit set
  is a decoy: authenticate/decrypt it normally, then **discard** it (it is not a message). All other
  header bits are reserved 0.
- **contents** = the message-type ID ‖ payload (next section).
- Receivers **MUST reject** any packet whose decoded length exceeds `MAX_CONTENTS_LEN`
  (= 1 + `COMMAND_SIZE`(12) + 64 MiB envelope = **67,108,877**) **before allocating** the contents buffer,
  so a hostile 4-byte length claim (up to 4 GiB) cannot force a large allocation. (argentum: `net.cpp`
  `MAX_CONTENTS_LEN`.) A receiver also skips a packet longer than it reads from that peer, without decrypting
  it, and the connection stays up: 10 MiB from most peers, more from a peer it chose or is waiting on for a block
  (argentum: `MaxContentsAllowed`). Until the version packet has arrived, a packet over that limit closes the
  connection. A shorter packet whose type may not be that long is dropped after decrypting.

## Message-type encoding (stock BIP324)

Inside `contents`, the message type is encoded exactly as in BIP324 and is **not** an argentum
deviation: a single non-zero byte selects a short numeric ID from BIP324's message-type table for common
messages; a leading `0x00` byte means the next **12 bytes** are the ASCII command name (space of a v1
`CMessageHeader` command), padded with `\0`. The payload follows. argentum uses argentum's own command
strings where they differ from Bitcoin, but the *encoding* is stock. (argentum: the v2 message-id map in
`src/net.cpp`.)

## Constants reference

| constant | value | source |
|---|---|---|
| `LENGTH_LEN` | **4** (argentum; stock is 3) | `bip324.h` |
| `HEADER_LEN` | 1 | `bip324.h` |
| `EXPANSION` | **21** = 4 + 1 + 16 | `bip324.h` |
| Poly1305 tag | 16 | `crypto/chacha20poly1305.h` |
| `IGNORE_BIT` (decoy) | `0x80` | `bip324.h` |
| `SESSION_ID_LEN` | 32 | `bip324.h` |
| `GARBAGE_TERMINATOR_LEN` | 16 | `bip324.h` |
| `REKEY_INTERVAL` | 224 packets | `bip324.h` |
| `MAX_GARBAGE_LEN` | 4095 | `net.h` |
| `EllSwiftPubKey` size | 64 | `pubkey.h` |
| `V1_PREFIX_LEN` | 16 (`magic ‖ "version\0\0\0\0\0"`) | `net.h` / `net.cpp` |
| `VERSION_CONTENTS` | `{}` (empty) | `net.h` |
| `MAX_CONTENTS_LEN` | 67,108,877 = 1 + 12 + 64 MiB | `net.cpp` |
| KDF salt | `"argentum_v2_shared_secret"` ‖ magic | `bip324.cpp` |
| `NETWORK_MAGIC` (main) | `fb c1 b8 dc` | `kernel/chainparams.cpp` |
| envelope `MAX_PROTOCOL_MESSAGE_LENGTH` | 64 MiB | `net.h` |

## Why argentum deviates (the 4-byte length)

The v2 length field bounds a single P2P message. Bitcoin sized its field to 3 bytes because its largest
message is ~4 MB (16.7 MiB gives headroom). **argentum's message envelope is 64 MiB**
(`MAX_PROTOCOL_MESSAGE_LENGTH` == `MAX_SIZE`; DECOUPLED from the 40 MB block cap
`MAX_BLOCK_SERIALIZED_SIZE` == `MAX_BLOCK_WEIGHT`), and real traffic exceeds the 3-byte ceiling: **a block
can be 40 MB**. Over stock BIP324, such a block cannot fit one packet, and v2 sync would break. 4 bytes is the minimal width that clears the 64 MiB envelope (and removes the 3-byte
length-wraparound hazard entirely — no message < 4 GiB can wrap the field).

## Interoperability

argentum's v2 is **not** interoperable with a stock (Bitcoin) BIP324 peer, for the two independent
reasons above — an implementer must handle both:

- **argentum-scoped KDF (deviation 2).** The HKDF Extract salt is `"argentum_v2_shared_secret"` ‖ argentum
  magic (`src/bip324.cpp` `Initialize`) — normal BIP324 network-scoping, but with the coin string renamed
  from the DigiByte base's `digibyte` so no foreign brand token is embedded in argentum's wire protocol,
  and with argentum's magic. Session keys never match across coins/networks: a foreign peer derives
  different keys and the handshake fails at key derivation, before any packet is framed. The ellswift key
  *exchange* and ECDH tagged hash are stock.
- **4-byte packet length (deviation 1).** After a successful handshake, the framing uses a 4-byte length
  where stock BIP324 uses 3.

So an argentum v2 client must use BOTH argentum's salt (coin string + argentum magic `fb c1 b8 dc`) AND
the 4-byte length. A stock BIP324 library has neither. The argentum network is argentum-only, so no
stock-BIP324 peer legitimately exists.

**v1 (plaintext) transport is unchanged** and is the default (`DEFAULT_V2_TRANSPORT = false`). v1 already
carries the full 64 MiB envelope (its length field is 4 bytes), so v1 nodes are unaffected by any of this.

### The 64 MiB envelope never reaches a legacy (v14) peer

Legacy argentum (v14, `PROTOCOL_VERSION = 1090000`) caps incoming messages at
`MAX_PROTOCOL_MESSAGE_LENGTH = 32 MiB` and disconnects a peer that sends more. A v26 node's envelope is
64 MiB, so the natural question is whether v26 can ever fork the v14 population off by sending an oversize
message. It cannot — the guarantee is **structural**, on three independent legs, so no send-side clamp is
required:

- **Blocks.** v14 does not advertise `NODE_WITNESS`, so a `getdata` without `MSG_WITNESS_FLAG` is served
  with `SERIALIZE_TRANSACTION_NO_WITNESS` — a witness-stripped block. A stripped block's size equals its
  base size, and `base ≤ weight/4 = MAX_BLOCK_WEIGHT/4 = 10 MB` always (weight = base×4 + witness ≥
  base×4). So a v14 peer's block is always ≤ 10 MB, in both eras: pre-segwit no block exceeds ~9.5 MiB at
  all (no witness → weight = size×4), and post-segwit the full >32 MiB witness block is delivered only to
  `NODE_WITNESS` (v26) peers, whose envelope is 64 MiB. The 40 MB `MAX_BLOCK_SERIALIZED_SIZE` bounds only
  the full witness block, never what a v14 peer receives.
- **Headers.** The byte-stopped batch is gated to `nVersion ≥ SIZE_HEADERS_LIMIT_VERSION` (1,100,000 = v26).
  A v14 peer gets the legacy count cap `MAX_HEADERS_RESULTS_LEGACY = 8,000` (`HeadersCountCap`), the same
  response v14 nodes have served each other on the live network for years, and the send stops by bytes
  within its 32 MiB.
- **v2 transport.** The 4-byte packet length that the 64 MiB envelope drives (this document's subject) is a
  v2/BIP324 feature, and v2 is v26-only; v14 speaks v1 exclusively and never negotiates it.

So the v14 tier cannot be partitioned off by an oversize message — nothing a v26 node emits to a v14 peer
can exceed 32 MiB.

## Where it lives in code

- `src/bip324.h` — `LENGTH_LEN = 4` / `HEADER_LEN` / `EXPANSION` / `IGNORE_BIT` / `SESSION_ID_LEN` /
  `GARBAGE_TERMINATOR_LEN` / `REKEY_INTERVAL` (constants + rationale).
- `src/bip324.cpp` — `Initialize` (the KDF: salt, ECDH, HKDF Expand, role assignment, garbage
  terminators, session id); `Encrypt` (writes the 4-byte length + AEAD); `DecryptLength` (reads 4);
  `Decrypt`.
- `src/key.cpp` — `CKey::ComputeBIP324ECDHSecret` (stock `secp256k1_ellswift_xdh`).
- `src/net.cpp` — `V2Transport` handshake state machine (ellswift exchange, v1-prefix downgrade
  detection, garbage/terminator, AAD-of-garbage, decoy handling) and the `MAX_CONTENTS_LEN` reject.
- `src/net.h` — `MAX_PROTOCOL_MESSAGE_LENGTH` (64 MiB envelope), `MAX_GARBAGE_LEN`, `V1_PREFIX_LEN`,
  `VERSION_CONTENTS`.
- `src/net_processing.h` — `MAX_HEADERS_SIZE` / `THRESHOLD_HEADERS_SIZE` (16/4 MiB) +
  `MAX_HEADERS_RESULTS` (20,000).
- Tests: `src/test/net_tests.cpp` `v2transport_argentum_large_message` (an 18 MiB message round-trips
  through the real `V2Transport` in BOTH directions + an oversized-length reject + `LENGTH_LEN`/
  `EXPANSION` invariants); the exhaustive upstream `v2transport_test` (same file) exercises the full
  handshake + message exchange under the 4-byte framing; `test/functional/p2p_v2_transport.py`
  (real 2-node v2 handshake / sync / v1-downgrade).
  `src/test/bip324_tests.cpp` was reworked for argentum and IS registered: the upstream BIP324 KAT vectors
  cannot pass under the network-scoped salt+magic, so it now holds self-contained 4-byte-framing checks —
  `LENGTH_LEN`/`EXPANSION` invariants (4 / 21) + handshake session-id self-consistency,
  encrypt/`DecryptLength`/decrypt round-trip at sizes spanning the old 3-byte ceiling
  (0, 1, 1000, 16,777,215, **16,777,216** — the first size only a 4-byte field can encode), and an AEAD
  tamper-rejection case. `packet_error_matrix` runs upstream's decryption error matrix over the inputs of the
  seven BIP324 packet vectors, without their expected outputs: a packet must not decrypt for the wrong side,
  with one bit flipped, with changed or longer associated data, or at a wrong packet index.
- Summary entry: `doc/argentum-oddities.md` §8.
