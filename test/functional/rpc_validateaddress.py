#!/usr/bin/env python3
# Copyright (c) 2023 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test validateaddress.

The inherited version of this test carried the upstream Bitcoin BIP-173/BIP-350
tables (bc1.../tb1... vectors, upstream error strings and Bech32 error
locations). Both premises are false here:

  * argentum's Bech32 HRPs are "ag" (main), "tag" (test/signet) and "agrt"
    (regtest), and its Base58 versions are 23/5 (main) and 111/196 (regtest)
    -- see kernel/chainparams.cpp. So every bc1/tb1 vector is only ever an
    *invalid* address for this chain, and the upstream tables could never
    exercise a successful decode.
  * bech32::LocateErrors() is not wired up in key_io.cpp (see the TODO there),
    so argentum returns "Invalid address format" with an empty error_locations
    array where upstream returns a specific message plus indices.

The tables below are therefore re-derived for argentum. The witness programs
and scriptPubKeys are the published BIP-173/BIP-350 ones (they are chain
independent); only the address strings are re-encoded with argentum's regtest
HRP, using an encoder independent of the node, and the expected error strings
are read off src/key_io.cpp DecodeDestination().
"""

from test_framework.test_framework import DigiByteTestFramework

from test_framework.util import assert_equal

# hash160 / sha256 / x-only-pubkey values are the BIP-173 and BIP-350 ones.
HASH160 = "751e76e8199196d454941c45d1b3a323f1433bd6"
SHA256 = "1863143c14c5166804bd19203356da136c985678cd4d27a1b8c6329604903262"
XONLY = "79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"

# (address, canonical form the node must echo back, scriptPubKey, DescribeAddress fields)
VALID_DATA = [
    # P2WPKH -- witness v0, 20-byte program
    (
        "agrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kwvg4kr",
        "agrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kwvg4kr",
        "0014" + HASH160,
        {"isscript": False, "iswitness": True, "witness_version": 0, "witness_program": HASH160},
    ),
    # Same address in upper case: bech32::Decode() accepts it and lower-cases
    # the HRP, so the node must canonicalise it on the way back out.
    (
        "AGRT1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KWVG4KR",
        "agrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kwvg4kr",
        "0014" + HASH160,
        {"isscript": False, "iswitness": True, "witness_version": 0, "witness_program": HASH160},
    ),
    # P2WSH -- witness v0, 32-byte program
    (
        "agrt1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qfxajq6",
        "agrt1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qfxajq6",
        "0020" + SHA256,
        {"isscript": True, "iswitness": True, "witness_version": 0, "witness_program": SHA256},
    ),
    # P2TR -- witness v1, bech32m
    (
        "agrt1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqngqm7y",
        "agrt1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqngqm7y",
        "5120" + XONLY,
        {"isscript": True, "iswitness": True, "witness_version": 1, "witness_program": XONLY},
    ),
    # Unknown witness versions must still decode (forward compatibility).
    # DescribeAddress() emits no "isscript" for WitnessUnknown.
    (
        "agrt1sw50qwkpfzk",
        "agrt1sw50qwkpfzk",
        "6002751e",
        {"iswitness": True, "witness_version": 16, "witness_program": "751e"},
    ),
    (
        "agrt1zw508d6qejxtdg4y5r3zarvaryvya4z5z",
        "agrt1zw508d6qejxtdg4y5r3zarvaryvya4z5z",
        "5210" + HASH160[:32],
        {"iswitness": True, "witness_version": 2, "witness_program": HASH160[:32]},
    ),
    # Base58 P2PKH -- regtest PUBKEY_ADDRESS version 111
    (
        "mrCDrCybB6J1vRfbwM5hemdJz73FwDBC8r",
        "mrCDrCybB6J1vRfbwM5hemdJz73FwDBC8r",
        "76a914" + HASH160 + "88ac",
        {"isscript": False, "iswitness": False},
    ),
    # Base58 P2SH -- regtest SCRIPT_ADDRESS version 196
    (
        "2N3vVYSK5XRgVSGWy21PnsRmBUywSQNdCsf",
        "2N3vVYSK5XRgVSGWy21PnsRmBUywSQNdCsf",
        "a914" + HASH160 + "87",
        {"isscript": True, "iswitness": False},
    ),
]

# (address, exact error string from key_io.cpp DecodeDestination)
INVALID_DATA = [
    # -- Bech32 strings that reach the argentum HRP branch --------------------
    # Last checksum character flipped. argentum does not run LocateErrors(),
    # so this falls through to the generic message.
    ("agrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kwvg4kp", "Invalid address format"),
    # Mixed case is rejected by bech32::CheckCharacters().
    ("AGRT1qw508d6qejxtdg4y5r3zarvary0c5xw7kwvg4kr", "Invalid address format"),
    # HRP "agrt" with an empty data section.
    ("agrt1vyrgrj", "Empty Bech32 data section"),
    # Witness v0 with a 16-byte program: neither P2WPKH nor P2WSH.
    (
        "agrt1qw508d6qejxtdg4y5r3zarvaryvttn2mh",
        "Invalid Bech32 v0 address program size (16 bytes), per BIP141",
    ),
    # Witness v1 program carrying a Bech32 (not Bech32m) checksum.
    (
        "agrt1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqx5shmx",
        "Version 1+ witness address must use Bech32m checksum",
    ),
    # Witness v0 program carrying a Bech32m (not Bech32) checksum.
    (
        "agrt1qw508d6qejxtdg4y5r3zarvary0c5xw7kmscenp",
        "Version 0 witness address must use Bech32 checksum",
    ),
    # Witness v1, 41-byte program -- one over BECH32_WITNESS_PROG_MAX_LEN.
    (
        "agrt1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqqqqqqqqqqqqqqq4ytdv6",
        "Invalid Bech32 address program size (41 bytes)",
    ),
    # Witness v1, 1-byte program (note the singular "byte").
    ("agrt1pqqueavlc", "Invalid Bech32 address program size (1 byte)"),
    # Witness version 17, above the highest version (16). The program and the Bech32m checksum of the
    # BIP-350 vector "bc130xlx...", re-encoded with the regtest HRP.
    (
        "agrt130xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vq0u6etg",
        "Invalid Bech32 address witness version",
    ),
    # 33 data symbols after the version leave 5 bits of padding, which the
    # strict 5-to-8 conversion rejects.
    (
        "agrt1pqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqg2d4cy",
        "Invalid padding in Bech32 data section",
    ),
    # Shares argentum's regtest prefix but is not its HRP.
    (
        "agrtx1qw508d6qejxtdg4y5r3zarvary0c5xw7ka3af4e",
        "Invalid or unsupported prefix for Segwit (Bech32) address (expected agrt, got agrtx).",
    ),
    # -- Bech32 strings for another network / another chain -------------------
    # DecodeDestination() only takes the Bech32 branch when the string starts
    # with this network's HRP, so these fall through to Base58 and fail there
    # on the '0' character, which is not in the Base58 alphabet.
    (
        "ag1qw508d6qejxtdg4y5r3zarvary0c5xw7kzkrqur",  # argentum mainnet P2WPKH
        "Invalid or unsupported Segwit (Bech32) or Base58 encoding.",
    ),
    (
        "tag1qw508d6qejxtdg4y5r3zarvary0c5xw7kcs3fqg",  # argentum testnet P2WPKH
        "Invalid or unsupported Segwit (Bech32) or Base58 encoding.",
    ),
    (
        "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4",  # bitcoin mainnet
        "Invalid or unsupported Segwit (Bech32) or Base58 encoding.",
    ),
    (
        "bcrt1qtmp74ayg7p24uslctssvjm06q5phz4yrrhkqgv",  # bitcoin regtest
        "Invalid or unsupported Segwit (Bech32) or Base58 encoding.",
    ),
    (
        "dgb1qtmp74ayg7p24uslctssvjm06q5phz4yr0123456",  # digibyte mainnet
        "Invalid or unsupported Segwit (Bech32) or Base58 encoding.",
    ),
    ("invalid_address_format", "Invalid or unsupported Segwit (Bech32) or Base58 encoding."),
    # -- Base58 -----------------------------------------------------------
    # Well-formed Base58Check, but a version byte this network does not use.
    (
        "AST9CekEhDWuxHPynRmeyjg5biNFSijvb3",  # argentum mainnet P2PKH (v23)
        "Invalid or unsupported Base58-encoded address.",
    ),
    (
        "3CNHUhP3uyB9EUtRLsmvFUmvGdjGdkTxJw",  # argentum mainnet P2SH (v5)
        "Invalid or unsupported Base58-encoded address.",
    ),
    (
        "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",  # bitcoin mainnet P2PKH (v0)
        "Invalid or unsupported Base58-encoded address.",
    ),
    # Right version byte, 19-byte payload instead of 20.
    (
        "BALJs7nu9dYVkpjH5A5h2JpCKq3HQnWPi",
        "Invalid length for Base58 address (P2PKH or P2SH)",
    ),
    # Valid regtest P2PKH with its last character changed: the Base58 decode
    # succeeds, the checksum does not.
    (
        "mrCDrCybB6J1vRfbwM5hemdJz73FwDBC8s",
        "Invalid checksum or length of Base58 address (P2PKH or P2SH)",
    ),
    ("123", "Invalid checksum or length of Base58 address (P2PKH or P2SH)"),
    ("", "Invalid checksum or length of Base58 address (P2PKH or P2SH)"),
]


class ValidateAddressMainTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 1
        self.extra_args = [[]] * self.num_nodes

    def check_valid(self, addr, canonical, spk, describe):
        info = self.nodes[0].validateaddress(addr)
        assert_equal(info["isvalid"], True)
        assert_equal(info["scriptPubKey"], spk)
        assert_equal(info["address"], canonical)
        for key, value in describe.items():
            assert_equal(info[key], value)
        # WitnessUnknown has no "isscript"; nothing else may be reported either.
        assert_equal(set(info.keys()), {"isvalid", "address", "scriptPubKey"} | set(describe))
        # Re-validating the node's own canonical encoding is idempotent.
        assert_equal(self.nodes[0].validateaddress(canonical), info)

    def check_invalid(self, addr, error_str):
        res = self.nodes[0].validateaddress(addr)
        assert_equal(res["isvalid"], False)
        assert_equal(res["error"], error_str)
        # key_io.cpp does not call bech32::LocateErrors(), so this is always
        # empty; it is asserted so that wiring it up cannot go unnoticed.
        assert_equal(res["error_locations"], [])
        assert "address" not in res
        assert "scriptPubKey" not in res

    def test_validateaddress(self):
        self.log.info("Valid argentum addresses decode to the expected scriptPubKey")
        for (addr, canonical, spk, describe) in VALID_DATA:
            self.check_valid(addr, canonical, spk, describe)

        self.log.info("Malformed and foreign-network addresses are rejected with the expected error")
        for (addr, error_str) in INVALID_DATA:
            self.check_invalid(addr, error_str)

    def run_test(self):
        self.test_validateaddress()


if __name__ == "__main__":
    ValidateAddressMainTest().main()
