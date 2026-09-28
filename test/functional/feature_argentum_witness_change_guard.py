#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum Core developers
# Distributed under the MIT software license.
"""Witness outputs are anyone-can-spend until SegWit/Taproot activate, so the wallet must refuse to
produce them — on the RECEIVE path AND the internal CHANGE / auxpow-coinbase paths (the reserved-
destination choke point). Regression for the change-path guard bypass (ReserveDestination::
GetReservedDestination).

Built-in negative control: the SAME binary/wallet/chain is run with SegWit ACTIVE (a witness change
output IS produced) and then SegWit INACTIVE (the guard must refuse the identical calls), proving the
refusal is specifically the witness-inactive guard, not an unrelated failure.

SegWit is a BIP9 deployment (regtest default: always active); the inactive phases defer its
signalling start to 2100 (-vbparams=segwit:4102444800:<no_timeout> -> state DEFINED = inactive;
NEVER_ACTIVE would drop the deployment from getdeploymentinfo). The control runs FIRST: switching a mined chain from inactive
to active would demand a -reindex, and inactive-era blocks then fail re-validation under active rules
(the miner emits the witness commitment unconditionally but pre-activation blocks are stored without
the coinbase witness -> bad-witness-nonce-size), wiping the chain and the wallet balance. Mining under
ACTIVE first and then parking the deployment revalidates nothing and keeps the wallet funded.
"""
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

MAX_TRIES = 100_000_000
GUARD_MSG = "is not active on this network yet"  # from WitnessTypeInactiveError


class WitnessChangeGuardTest(DigiByteTestFramework):
    def add_options(self, parser):
        # without this the framework assumes "wallet not required" and forces -disablewallet
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def _fund(self, node):
        # legacy is always allowed; mine to it and mature (ARG regtest maturity = 100)
        legacy = node.getnewaddress("", "legacy")
        self.generatetoaddress(node, 101, legacy, MAX_TRIES, "scrypt")
        assert node.getbalance() > 0

    def _raw_to_legacy(self, node):
        to = node.getnewaddress("", "legacy")
        return node.createrawtransaction([], {to: 1.0})

    def run_test(self):
        node = self.nodes[0]

        # ===== Phase 1 (NEGATIVE CONTROL): SegWit ACTIVE — witness change IS produced =====
        self.log.info("Phase 1 (negative control): SegWit active — witness change IS produced")
        self.restart_node(0, extra_args=[])  # regtest default: segwit ALWAYS_ACTIVE
        self._fund(node)
        assert_equal(node.getdeploymentinfo()["deployments"]["segwit"]["active"], True)
        rawtx = self._raw_to_legacy(node)
        funded_w = node.fundrawtransaction(rawtx, {"change_type": "bech32"})
        dec_w = node.decoderawtransaction(funded_w["hex"])
        assert_equal(dec_w["vout"][funded_w["changepos"]]["scriptPubKey"]["type"], "witness_v0_keyhash")
        # deliberately NOT broadcast: no witness UTXO enters the wallet, so phase 2 spends
        # pure-legacy coins and exercises only the guard

        # Multisig positive controls (SegWit active): addmultisigaddress + createmultisig CAN
        # produce a witness multisig here. addmultisigaddress needs a legacy wallet
        # (LegacyScriptPubKeyMan); the framework default is descriptor, so spin up a dedicated
        # legacy wallet, use it, then UNLOAD it (a 2nd loaded wallet would break the default
        # wallet's RPC routing the other phases rely on). createmultisig is a util RPC (no wallet).
        k1 = node.getaddressinfo(node.getnewaddress("", "legacy"))["pubkey"]
        k2 = node.getaddressinfo(node.getnewaddress("", "legacy"))["pubkey"]
        BECH32_PREFIX = "agrt1"  # regtest bech32 HRP "agrt" + the '1' separator
        if self.is_bdb_compiled():  # arg: addmultisigaddress needs a legacy (BDB) wallet; sqlite-only builds cannot create one, making that path unreachable in them
            node.createwallet(wallet_name="legms_p1", descriptors=False)
            legms = node.get_wallet_rpc("legms_p1")
            assert legms.addmultisigaddress(2, [k1, k2], "", "bech32")["address"].startswith(BECH32_PREFIX)
            node.unloadwallet("legms_p1")
        assert node.createmultisig(2, [k1, k2], "bech32")["address"].startswith(BECH32_PREFIX)

        # ===== Phase 2: SAME binary/wallet/coins, SegWit INACTIVE — the guard MUST fire =====
        self.log.info("Phase 2: SegWit inactive — witness outputs must be refused everywhere")
        self.restart_node(0, extra_args=["-vbparams=segwit:4102444800:9223372036854775807"])  # DEFINED until 2100 = inactive
        assert_equal(node.getdeploymentinfo()["deployments"]["segwit"]["active"], False)
        rawtx2 = self._raw_to_legacy(node)

        # (1) RECEIVE guard (pre-existing) — sanity that the guard is engaged at all
        assert_raises_rpc_error(None, GUARD_MSG, node.getnewaddress, "", "bech32")
        assert_raises_rpc_error(None, GUARD_MSG, node.getnewaddress, "", "p2sh-segwit")

        # (2) CHANGE guard (THE FIX) — the identical fundrawtransaction calls that produced a
        #     witness change in phase 1 must now refuse instead of silently producing an
        #     anyone-can-spend change output.
        assert_raises_rpc_error(None, GUARD_MSG, node.fundrawtransaction, rawtx2, {"change_type": "bech32"})
        assert_raises_rpc_error(None, GUARD_MSG, node.fundrawtransaction, rawtx2, {"change_type": "p2sh-segwit"})

        # (2b) MULTISIG guard — addmultisigaddress + createmultisig must refuse witness types
        #      (the addmultisigaddress "bech32" hole reached AddAndGetMultisigDestination,
        #      which has no witness-activation check, and returned a native anyone-can-spend
        #      P2WSH). Both witness types, both RPCs; legacy still works.
        assert_raises_rpc_error(None, GUARD_MSG, node.createmultisig, 2, [k1, k2], "bech32")
        assert_raises_rpc_error(None, GUARD_MSG, node.createmultisig, 2, [k1, k2], "p2sh-segwit")
        assert not node.createmultisig(2, [k1, k2], "legacy")["address"].startswith(BECH32_PREFIX)
        if self.is_bdb_compiled():  # arg: see the phase-1 note -- legacy-wallet-only surface
            node.createwallet(wallet_name="legms_p2", descriptors=False)
            legms2 = node.get_wallet_rpc("legms_p2")
            assert_raises_rpc_error(None, GUARD_MSG, legms2.addmultisigaddress, 2, [k1, k2], "", "bech32")
            assert_raises_rpc_error(None, GUARD_MSG, legms2.addmultisigaddress, 2, [k1, k2], "", "p2sh-segwit")
            assert not legms2.addmultisigaddress(2, [k1, k2], "", "legacy")["address"].startswith(BECH32_PREFIX)
            node.unloadwallet("legms_p2")

        # (3) POSITIVE / non-vacuity — legacy change still works and IS legacy (pubkeyhash)
        funded = node.fundrawtransaction(rawtx2, {"change_type": "legacy"})
        dec = node.decoderawtransaction(funded["hex"])
        assert_equal(dec["vout"][funded["changepos"]]["scriptPubKey"]["type"], "pubkeyhash")

        # (4) default send (no explicit change type) succeeds — change mirrors the legacy payment
        txid = node.sendtoaddress(node.getnewaddress("", "legacy"), 1.0)
        assert txid in node.getrawmempool()

        # ===== Phase 3 (control): SegWit ACTIVE, wallet default bech32 — auxpow reserve allowed =====
        # getauxblock reserves the coinbase destination with the wallet's default address type
        # (ReservedKeysForMining -> ReserveDestination), the other path the guard closes.
        # Flipping back to active is safe: the 101 blocks were mined under active SegWit in
        # phase 1, so they carry the witness-validated flag and no -reindex is demanded.
        self.log.info("Phase 3 (control): SegWit active + -addresstype=bech32 — getauxblock reserves a witness coinbase")
        self.restart_node(0, extra_args=["-addresstype=bech32"])  # default: segwit active
        assert_equal(node.getdeploymentinfo()["deployments"]["segwit"]["active"], True)
        aux = node.getauxblock()
        assert_equal(aux["height"], 102)

        # ===== Phase 4: SegWit INACTIVE, wallet default bech32 — the auxpow reserve MUST refuse =====
        self.log.info("Phase 4: SegWit inactive + -addresstype=bech32 — getauxblock must refuse")
        self.restart_node(0, extra_args=["-vbparams=segwit:4102444800:9223372036854775807", "-addresstype=bech32"])
        assert_equal(node.getdeploymentinfo()["deployments"]["segwit"]["active"], False)
        assert_raises_rpc_error(None, GUARD_MSG, node.getauxblock)

        self.log.info("PASS: reserved-destination guard blocks witness change AND auxpow-coinbase outputs pre-activation; controls prove both paths work under active SegWit")


if __name__ == "__main__":
    WitnessChangeGuardTest().main()
