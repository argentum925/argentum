// Copyright (c) 2026 The argentum* developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef ARGENTUM_CRYPTO_EQUIHASH_BLAKE2B_H
#define ARGENTUM_CRYPTO_EQUIHASH_BLAKE2B_H

// arg: the vendored Zcash equihash (crypto/equihash.{h,cpp,tcc}) hashes with libsodium's
// generichash-BLAKE2b API. argentum does not link libsodium, but it already ships argon2's
// in-tree BLAKE2b (crypto/argon2/blake2*). Both implement standard keyless personalized
// BLAKE2b with the SAME 64-byte parameter block (digest_length @0, salt @32, personal @48)
// and sequential config (fanout=depth=1), so the digests are BYTE-IDENTICAL. This shim maps
// the few libsodium names equihash uses onto argon2's BLAKE2b, keeping the vendored equihash
// sources ~verbatim (only the personalization string differs -- "argentum", not "ZcashPoW").

#include <crypto/argon2/blake2.h>

#include <cstddef>
#include <cstring>

// equihash uses this as a C array size, so it must be a macro.
#define crypto_generichash_blake2b_PERSONALBYTES BLAKE2B_PERSONALBYTES

typedef blake2b_state crypto_generichash_blake2b_state;

// Keyless, personalized (and optionally salted) sequential BLAKE2b init. equihash always
// passes key == nullptr / keylen == 0 and salt == nullptr. Mirrors libsodium's
// crypto_generichash_blake2b_init_salt_personal exactly (fanout = depth = 1).
static inline int crypto_generichash_blake2b_init_salt_personal(
    crypto_generichash_blake2b_state* state,
    const unsigned char* key, size_t keylen,
    size_t outlen,
    const unsigned char* salt,
    const unsigned char* personal)
{
    blake2b_param P;
    std::memset(&P, 0, sizeof(P));
    P.digest_length = static_cast<uint8_t>(outlen);
    P.key_length    = static_cast<uint8_t>(keylen);
    P.fanout        = 1;
    P.depth         = 1;
    if (salt != nullptr)     std::memcpy(P.salt, salt, BLAKE2B_SALTBYTES);
    if (personal != nullptr) std::memcpy(P.personal, personal, BLAKE2B_PERSONALBYTES);
    return blake2b_init_param(state, &P);
}

static inline int crypto_generichash_blake2b_update(
    crypto_generichash_blake2b_state* state, const unsigned char* in, size_t inlen)
{
    return blake2b_update(state, in, inlen);
}

static inline int crypto_generichash_blake2b_final(
    crypto_generichash_blake2b_state* state, unsigned char* out, size_t outlen)
{
    return blake2b_final(state, out, outlen);
}

#endif // ARGENTUM_CRYPTO_EQUIHASH_BLAKE2B_H
