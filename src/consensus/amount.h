// Copyright (c) 2009-2010 Satoshi Nakamoto
// Copyright (c) 2009-2021 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_CONSENSUS_AMOUNT_H
#define DIGIBYTE_CONSENSUS_AMOUNT_H

#include <cstdint>

/** Amount in satoshis (Can be negative) */
typedef int64_t CAmount;

/** The amount of satoshis in one DGB. */
static constexpr CAmount COIN = 100000000;

/** No amount larger than this (in satoshi) is valid.
 *
 * Note that this constant is *not* the total money supply, which currently
 * happens to be well below it for various reasons, but rather a sanity check.
 * As this sanity check is used by consensus-critical validation code, the exact
 * value of the MAX_MONEY constant is consensus critical; in unusual
 * circumstances like a(nother) overflow bug that allowed for the creation of
 * coins out of thin air modification could lead to a fork.
 * */
// arg: element 47 guardrail. Supply reaches ~26.65M by the end of the DigitalSilver
// step schedule (block 10,450,000, about four and a half years past 7,300,000 at 45s);
// 47M is a non-binding bug fuse the 0.25 ARG floor would take ~116 years to approach.
// Legacy 64M retired.
static constexpr CAmount MAX_MONEY = 47000000LL * COIN;
inline bool MoneyRange(const CAmount& nValue) { return (nValue >= 0 && nValue <= MAX_MONEY); }

#endif // DIGIBYTE_CONSENSUS_AMOUNT_H
