#!/usr/bin/env python3
# Copyright (c) 2018-2024 Daniel Kraft
# Copyright (c) 2014-2025 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Regtest merge-mining (auxpow) round-trip.

arg: Exercises the merge-mining RPC plumbing end-to-end against the
auxpow verification through ProcessNewBlock:

  createauxblock -> build & solve a SHA256D parent in Python -> submitauxblock
  getauxblock (wallet) no-arg work item -> solve -> getauxblock submit

Merge-mining is restricted to SHA256D / SCRYPT, and both are exercised:
  * SHA256D parent -- solved directly in Python with hash256.
  * SCRYPT parent -- not solved here: nonces are tried by submission and the daemon
    computes scrypt(parent) and judges it against the (easy regtest) target. ~half of
    all nonces satisfy a ~2**255 regtest target, so a valid parent is found in a few
    tries. (build_auxpow can also solve a scrypt parent, with algo="scrypt";
    feature_argentum_auxpow_matrix.py uses that.)
"""

import hashlib
import struct

from test_framework.test_framework import DigiByteTestFramework
from test_framework.messages import (
    CBlockHeader,
    COutPoint,
    CTransaction,
    CTxIn,
    hash256,
    ser_uint256,
    uint256_from_str,
)
from test_framework.util import (
    assert_equal,
    assert_raises_rpc_error,
)


def parent_pow_hash(header, algo):
    """arg: a parent header's proof-of-work hash under a merge-mining algorithm, as an integer.

    Scrypt is the node's scrypt_1024_1_1_256 (src/crypto/scrypt.h): N=1024, r=1, p=1, 32 bytes, the header as both
    password and salt. It needs a Python whose OpenSSL has scrypt (hashlib.scrypt)."""
    if algo == "sha256d":
        return uint256_from_str(hash256(header))
    if algo == "scrypt":
        return uint256_from_str(hashlib.scrypt(header, salt=header, n=1024, r=1, p=1, dklen=32))
    raise ValueError(f"no merge mining on {algo}")


def build_auxpow(aux_hash_hex, target_hex, *, commit_hash_hex=None, parent_nonce=None, padding=0, parent_version=1,
                 fail_pow=False, algo="sha256d", pow_ok=None):
    """Build a serialized CAuxPow (hex) committing to aux_hash_hex.

    With parent_nonce=None the parent is solved against target_hex under algo (sha256d by
    default, or scrypt). With parent_nonce set, the parent is left at that nonce and
    NOT solved -- used to grind a SCRYPT parent by trial submission, where the daemon
    judges scrypt(parent) <= target. pow_ok, a test of the serialized parent header,
    replaces the solve rule: the nonce advances until it holds.
    commit_hash_hex overrides what the parent coinbase commits to (to forge an
    invalid auxpow for negative tests). padding adds that many bytes to the coinbase's script. parent_version sets
    the parent header's nVersion (a version with the auxpow flag would make the proof invalid)."""
    commit = bytes.fromhex(commit_hash_hex if commit_hash_hex else aux_hash_hex)
    # createAuxPow format (no merged-mining header): the chain merkle root (= the
    # aux hash, empty chain branch) byte-reversed, then LE32 tree size (1) and
    # LE32 nonce (0). RPC "hash" is already big-endian, matching the reversed root.
    commitment = commit + struct.pack("<I", 1) + struct.pack("<I", 0)
    script_sig = bytes([len(commitment)]) + commitment + bytes(padding)  # direct push (< OP_PUSHDATA1)

    coinbase = CTransaction()
    coinbase.nVersion = 1
    coinbase.vin = [CTxIn(COutPoint(0, 0xffffffff), script_sig, 0xffffffff)]
    coinbase.vout = []
    coinbase.nLockTime = 0
    txid = uint256_from_str(hash256(coinbase.serialize_without_witness()))

    parent = CBlockHeader()
    parent.nVersion = parent_version  # default 1, legacy: must NOT carry the auxpow version
    parent.hashPrevBlock = 0
    parent.hashMerkleRoot = txid   # single-tx parent -> merkle root == coinbase txid
    parent.nTime = 0
    parent.nBits = 0x207fffff      # cosmetic; the daemon checks against the aux bits
    parent.nNonce = 0

    if parent_nonce is None:
        target = uint256_from_str(bytes.fromhex(target_hex))
        if pow_ok is None:
            # arg: fail_pow=True stops at the first nonce whose parent does NOT meet the target (a refused proof)
            def pow_ok(header):
                return (parent_pow_hash(header, algo) <= target) != fail_pow
        while not pow_ok(parent.serialize()):
            parent.nNonce += 1
    else:
        parent.nNonce = parent_nonce

    blob = b""
    blob += coinbase.serialize_without_witness()
    blob += ser_uint256(0)            # hashBlock (unused)
    blob += b"\x00"                   # vMerkleBranch (empty)
    blob += struct.pack("<i", 0)      # nIndex
    blob += b"\x00"                   # vChainMerkleBranch (empty)
    blob += struct.pack("<i", 0)      # nChainIndex
    blob += parent.serialize()        # parentBlock (80-byte header)
    return blob.hex()


class AuxpowMiningTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # arg: most steps below solve a SHA256D parent in Python, so the node runs with -algo=sha256d; the last
        # step restarts it with other -algo settings.
        self.extra_args = [["-algo=sha256d"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # The inherited framework's default init_wallet also imports a deterministic
        # coinbase key. We only need a wallet to hold a payout address, so just
        # create one (a descriptor wallet generates its own valid keys).
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def run_test(self):
        node = self.nodes[0]
        addr = node.getnewaddress()

        # Build a normal tip with native SHA256D mining.
        self.generatetoaddress(node, 5, addr, 1000000, "sha256d")
        assert_equal(node.getblockcount(), 5)

        self.log.info("createauxblock returns a well-formed, cached work item")
        aux = node.createauxblock(addr)
        assert_equal(aux["height"], 6)
        assert_equal(aux["previousblockhash"], node.getbestblockhash())
        for key in ("hash", "chainid", "bits", "target", "coinbasevalue"):
            assert key in aux, f"createauxblock missing '{key}'"
        # Same tip + same address + same algo -> same cached template.
        assert_equal(node.createauxblock(addr)["hash"], aux["hash"])
        # ...but a DIFFERENT algo at that same tip must NOT reuse it. The template cache
        # is keyed on (coinbase script, algo) -- see curBlocks in rpc/auxpow_miner.h and
        # the key built at auxpow_miner.cpp:73. Drop algo from that key and the second
        # caller silently gets the first algo's template: a scrypt pool would be handed
        # sha256d work and every share it found would be rejected. Nothing else in the
        # suite asks for two algos at ONE tip -- at a NEW tip the miner rebuilds anyway,
        # which hides the collision.
        aux_other_algo = node.createauxblock(addr, "scrypt")
        assert aux_other_algo["hash"] != aux["hash"], \
            "scrypt and sha256d templates collided on a single cache entry"
        # Both entries coexist: building the scrypt one did not evict the sha256d one.
        assert_equal(node.createauxblock(addr, "sha256d")["hash"], aux["hash"])

        self.log.info("submitauxblock with a solved parent is accepted")
        assert_equal(node.submitauxblock(aux["hash"], build_auxpow(aux["hash"], aux["target"])), True)
        assert_equal(node.getblockcount(), 6)
        assert_equal(node.getbestblockhash(), aux["hash"])
        # The accepted block carries the auxpow version flag (bit 8).
        assert (node.getblock(aux["hash"])["version"] & (1 << 8)) != 0

        self.log.info("submitauxblock negatives")
        # Unknown saved-block hash.
        assert_raises_rpc_error(-8, "block hash unknown",
                                node.submitauxblock, "00" * 32,
                                build_auxpow(aux["hash"], aux["target"]))
        # arg: a malformed hash (non-hex, or valid hex but not 64 chars) must be a
        # clean ParseHashStr RPC error -- never a permissive SetHex parse that reaches
        # submitAuxBlock's fParsed && GetHash() == hashExpected assert and aborts the node.
        # Regression for the FromHex/SetHex hardening (auxpow_miner.cpp lookupSavedBlock).
        for bad in ("not-a-hex-string!", "abcd", "00" * 31):
            assert_raises_rpc_error(-8, "invalid block hash hex",
                                    node.submitauxblock, bad,
                                    build_auxpow(aux["hash"], aux["target"]))
        # Disallowed algo on createauxblock.
        assert_raises_rpc_error(-8, None, node.createauxblock, addr, "groestl")
        # arg: a TYPO'd algo must be rejected, not silently resolved to the sha256d default
        # (which would hand a scrypt pool sha256d templates -> silent share rejection).
        assert_raises_rpc_error(-8, None, node.createauxblock, addr, "scrpyt")
        # arg: "lyra2" is the 4.14.x client's short name for Lyra2RE2, which is never merge-mined.
        assert_raises_rpc_error(-8, "auxpow is only allowed on the sha256d and scrypt algorithms",
                                node.createauxblock, addr, "lyra2")
        # Valid format but the parent coinbase commits to the wrong block hash.
        aux2 = node.createauxblock(addr)
        forged = build_auxpow(aux2["hash"], aux2["target"], commit_hash_hex="11" * 32)
        assert_equal(node.submitauxblock(aux2["hash"], forged), False)
        assert_equal(node.getblockcount(), 6)  # tip unchanged
        # arg: a VALID hash in UPPER/mixed case must NOT abort the node. lookupSavedBlock
        # matches it case-insensitively (ParseHashStr/IsHex), so submitAuxBlock compares the parsed
        # uint256 rather than GetHash().GetHex()==hashHex -- a mixed-case hash used to reach that
        # string assert and SIGABRT the node. Forged auxpow -> clean False; the point is no crash.
        assert_equal(node.submitauxblock(aux2["hash"].upper(),
                     build_auxpow(aux2["hash"], aux2["target"], commit_hash_hex="22" * 32)), False)
        assert_equal(node.getblockcount(), 6)  # tip unchanged, node survived the mixed-case submit

        self.log.info("wallet getauxblock round-trip")
        work = node.getauxblock()
        for key in ("hash", "chainid", "bits", "target"):
            assert key in work, f"getauxblock missing '{key}'"
        assert_equal(node.getauxblock(work["hash"], build_auxpow(work["hash"], work["target"])), True)
        assert_equal(node.getbestblockhash(), work["hash"])
        assert_equal(node.getblockcount(), 7)

        self.log.info("wallet getauxblock: an accepted submit rotates the reserved key, any hash case")

        def coinbase_script(bhash):
            return node.getblock(bhash, 2)["tx"][0]["vout"][0]["scriptPubKey"]["hex"]

        # The node accepts the submitted hash case-insensitively, and the wallet must
        # release its reserved coinbase key on EVERY accepted submit -- the invariant
        # holds over the hash's spelling, not just the spelling the template returned.
        work2 = node.getauxblock()
        assert_equal(node.getauxblock(work2["hash"].upper(),
                                      build_auxpow(work2["hash"], work2["target"])), True)
        assert_equal(node.getbestblockhash(), work2["hash"])
        work3 = node.getauxblock()
        assert_equal(node.getauxblock(work3["hash"], build_auxpow(work3["hash"], work3["target"])), True)
        # Control first: the lowercase submit of `work` above rotated the key, so
        # work2's block pays a different coinbase script -- proves rotation is
        # observable through the mined blocks before the mixed-case leg relies on it.
        assert coinbase_script(work2["hash"]) != coinbase_script(work["hash"]), \
            "control: rotation after a lowercase submit was not observable"
        # The leg under test: the UPPERCASE submit of work2 must also have rotated.
        assert coinbase_script(work3["hash"]) != coinbase_script(work2["hash"]), \
            "reserved key not rotated after an accepted mixed-case submit"

        self.log.info("wallet getauxblock rejects a bad submit as submitauxblock does, and keeps its key")
        # arg: the submit form of getauxblock goes through the same AuxpowMiner::submitAuxBlock and block checks
        # as submitauxblock, so it must refuse the same bad input. Its own step, moving to a new payout key, must
        # follow only an accepted block: after a refused one the next request returns the same work.
        work4 = node.getauxblock()
        height = node.getblockcount()
        assert_raises_rpc_error(-8, "block hash unknown",
                                node.getauxblock, "00" * 32, build_auxpow(work4["hash"], work4["target"]))
        for bad in ("not-a-hex-string!", "abcd", "00" * 31):
            assert_raises_rpc_error(-8, "invalid block hash hex",
                                    node.getauxblock, bad, build_auxpow(work4["hash"], work4["target"]))
        # The parent coinbase commits to the wrong block hash: refused, in either case of the hash.
        assert_equal(node.getauxblock(work4["hash"],
                                      build_auxpow(work4["hash"], work4["target"], commit_hash_hex="11" * 32)), False)
        assert_equal(node.getauxblock(work4["hash"].upper(),
                                      build_auxpow(work4["hash"], work4["target"], commit_hash_hex="22" * 32)), False)
        # The SHA256D parent does not meet the target: refused by both submit calls.
        aux4 = node.createauxblock(addr, "sha256d")
        for call, bhash, target in ((node.getauxblock, work4["hash"], work4["target"]),
                                    (node.submitauxblock, aux4["hash"], aux4["target"])):
            assert_equal(call(bhash, build_auxpow(bhash, target, fail_pow=True)), False)
        assert_equal(node.getblockcount(), height)
        assert_equal(node.getauxblock()["hash"], work4["hash"])  # no new key after a refused block
        # Control: the same work with a correct proof is accepted.
        assert_equal(node.getauxblock(work4["hash"], build_auxpow(work4["hash"], work4["target"])), True)
        assert_equal(node.getblockcount(), height + 1)

        self.log.info("both submit calls refuse a proof that cannot be read")
        work5 = node.getauxblock()
        aux5 = node.createauxblock(addr, "sha256d")
        for call, bhash in ((node.getauxblock, work5["hash"]), (node.submitauxblock, aux5["hash"])):
            assert_raises_rpc_error(-1, None, call, bhash, "00")
        assert_equal(node.getblockcount(), height + 1)

        self.log.info("scrypt-parent merge-mining round-trip")
        height = node.getblockcount()
        aux_s = node.createauxblock(addr, "scrypt")
        # The scrypt parent is not solved here; try nonces and let the daemon judge
        # scrypt(parent) <= target. A failed submit leaves the saved block intact,
        # so the same aux hash can be retried with a fresh parent.
        for nonce in range(128):
            if node.submitauxblock(aux_s["hash"], build_auxpow(aux_s["hash"], aux_s["target"], parent_nonce=nonce)):
                break
        else:
            raise AssertionError("no scrypt parent satisfied the target in 128 tries")
        assert_equal(node.getbestblockhash(), aux_s["hash"])
        assert_equal(node.getblockcount(), height + 1)
        accepted = node.getblock(aux_s["hash"])
        assert_equal(accepted["pow_algo"], "scrypt")          # aux block mined on scrypt
        assert (accepted["version"] & (1 << 8)) != 0          # auxpow version flag set

        # getblock / getblockheader emit the auxpow proof object for merge-mined
        # blocks (and NOT for native blocks). aux["hash"] is a sha256d auxpow block.
        self.log.info("getblock/getblockheader emit the auxpow object")
        AUXPOW_KEYS = {"tx", "merklebranch", "chainindex", "chainmerklebranch", "parentblock"}
        # getblock verbosity 2 -> auxpow object, parentblock as a nested header object.
        b2 = node.getblock(aux["hash"], 2)
        assert "auxpow" in b2, "getblock v2 dropped auxpow on a merge-mined block"
        assert AUXPOW_KEYS.issubset(b2["auxpow"].keys()), f"auxpow keys: {set(b2['auxpow'].keys())}"
        pb = b2["auxpow"]["parentblock"]
        assert isinstance(pb, dict), "parentblock must be an object at verbosity 2"
        for k in ("hash", "version", "versionHex", "merkleroot", "time", "nonce", "bits"):
            assert k in pb, f"parentblock missing {k}"
        assert isinstance(b2["auxpow"]["tx"], dict) and "txid" in b2["auxpow"]["tx"]
        # getblock verbosity 1 -> parentblock is a raw hex string.
        b1 = node.getblock(aux["hash"], 1)
        assert "auxpow" in b1
        assert isinstance(b1["auxpow"]["parentblock"], str), "parentblock must be hex at verbosity 1"
        # getblockheader verbose -> same auxpow object (exercises the disk-backed header read).
        bh = node.getblockheader(aux["hash"], True)
        assert "auxpow" in bh, "getblockheader dropped auxpow"
        assert AUXPOW_KEYS.issubset(bh["auxpow"].keys())
        assert_equal(bh["auxpow"]["parentblock"]["hash"], pb["hash"])   # cross-check consistency
        # The scrypt auxpow block also carries the object.
        assert "auxpow" in node.getblock(aux_s["hash"], 2)
        # Negative: a NATIVE (non-merge-mined) block emits NO auxpow key, on both RPCs.
        native_hash = node.getblockhash(3)   # mined via generatetoaddress (native sha256d)
        assert "auxpow" not in node.getblock(native_hash, 2), "native block must not emit auxpow"
        assert "auxpow" not in node.getblockheader(native_hash, True), "native header must not emit auxpow"

        # arg: getauxblock reserved-key LIFETIME. The coinbase key is kept
        # immediately and cached as a plain per-wallet script (Namecoin's
        # ReservedKeysForMining), so it can outlive nothing that it points into.
        # The old code stored a live ReserveDestination in a process-global keyed
        # by wallet POINTER and crashed (use-after-free) when the wallet was
        # unloaded/reloaded or on shutdown before a submit.
        self.log.info("getauxblock reserved-key survives poll / unload-reload / 2nd-wallet / shutdown (no UAF)")
        wname = self.default_wallet_name
        w = node.get_wallet_rpc(wname)
        # (a) persists across no-arg polls with no submit -> same template/hash.
        first = w.getauxblock()
        assert_equal(w.getauxblock()["hash"], first["hash"])
        # (b) unload + reload the wallet, then poll again. Old code: the global
        # held a ReserveDestination into the freed wallet and the wallet-pointer
        # mismatch destroyed it here -> UAF. New code: returns a work item.
        node.unloadwallet(wname)
        node.loadwallet(wname)
        w = node.get_wallet_rpc(wname)
        after = w.getauxblock()
        assert "hash" in after, "getauxblock after wallet reload must return a work item"
        # (c) a second wallet reserves its OWN key (per-wallet map, not a single
        # global): distinct payout -> distinct template, and both work.
        node.createwallet(wallet_name="aux_w2", descriptors=self.options.descriptors)
        w2 = node.get_wallet_rpc("aux_w2")
        aux_w2 = w2.getauxblock()
        assert "hash" in aux_w2
        assert aux_w2["hash"] != after["hash"], "distinct wallets must reserve distinct coinbase keys"
        # (d) a private-keys-disabled (watch-only) wallet must not merge-mine:
        # getauxblock refuses rather than hand out an unspendable template.
        node.createwallet(wallet_name="aux_wo", disable_private_keys=True,
                          descriptors=self.options.descriptors)
        assert_raises_rpc_error(-4, "Private keys are disabled",
                                node.get_wallet_rpc("aux_wo").getauxblock)
        # (e) leave an un-submitted reservation outstanding so the node teardown
        # exercises the shutdown path (old code: static-dtor UAF at process exit).
        w.getauxblock()

        self.log.info("with no algorithm named, createauxblock and getauxblock follow -algo")
        # arg: the template cache is keyed on (payout, algo), so at one tip a call that names no algorithm returns
        # the template of the call that names the -algo algorithm.
        assert_equal(node.getmininginfo()["pow_algo"], "sha256d")
        assert_equal(node.createauxblock(addr)["hash"], node.createauxblock(addr, "sha256d")["hash"])
        self.restart_node(0, extra_args=["-algo=scrypt"])
        assert_equal(node.getmininginfo()["pow_algo"], "scrypt")
        assert_equal(node.createauxblock(addr)["hash"], node.createauxblock(addr, "scrypt")["hash"])
        assert node.createauxblock(addr)["hash"] != node.createauxblock(addr, "sha256d")["hash"]
        wallet = node.get_wallet_rpc(self.default_wallet_name)
        # arg: this loop does not solve scrypt in Python: the node judges each try. Keep asking getauxblock for
        # scrypt work until it has both refused a parent that misses the target and accepted one that meets it: a
        # refusal leaves the tip and the work (so the payout key) as they were; an acceptance adds one scrypt block.
        refused = accepted = 0
        for _ in range(32):
            work = wallet.getauxblock()
            height = node.getblockcount()
            for nonce in range(128):
                if wallet.getauxblock(work["hash"], build_auxpow(work["hash"], work["target"], parent_nonce=nonce)):
                    accepted += 1
                    assert_equal(node.getblockcount(), height + 1)
                    assert_equal(node.getblock(work["hash"])["pow_algo"], "scrypt")
                    break
                refused += 1
                assert_equal(node.getblockcount(), height)
                assert_equal(wallet.getauxblock()["hash"], work["hash"])
            else:
                raise AssertionError("no parent satisfied the target in 128 tries")
            if refused and accepted:
                break
        assert refused > 0 and accepted > 0, f"scrypt getauxblock: {refused} refused, {accepted} accepted"

        self.log.info("an -algo that cannot be merge-mined is refused by both calls")
        self.restart_node(0, extra_args=["-algo=lyra2re2"])
        assert_equal(node.getmininginfo()["pow_algo"], "lyra2re2")
        for call in (lambda: node.createauxblock(addr), node.get_wallet_rpc(self.default_wallet_name).getauxblock):
            assert_raises_rpc_error(-8, "auxpow is only allowed on the sha256d and scrypt algorithms", call)


if __name__ == "__main__":
    AuxpowMiningTest().main()
