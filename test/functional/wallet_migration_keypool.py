#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""arg: migrate legacy wallets whose keypool was filled at 4.14.x's size (100) on a node whose default is
larger, the case an upgrading argentum user meets.

A  encrypted, never unlocked, migratewallet with the passphrase (what the GUI's File > Migrate Wallet does:
   its unlock does not top up the keypool): refused with the short-keypool error, the wallet stays legacy
B  walletpassphrase first, then migratewallet without the passphrase: refused
C  walletpassphrase first, then migratewallet with the passphrase (the documented recipe): migrated
D  control for A: same as A, but the keypool was filled at the node's default size: migrated
E  the unnamed wallet.dat, recipe C through the root endpoint: migrated, backup default_wallet-<time>.legacy.bak
F  not encrypted, pool 100, migratewallet directly (load tops the pool up): migrated
"""
import shutil
import uuid

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

PASS = "pass"
SHORT = 100
FULL = 1000  # DEFAULT_KEYPOOL_SIZE (src/wallet/scriptpubkeyman.h:63); the framework conf sets keypool=1, so pass it explicitly


class WalletMigrationKeypoolTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 1
        self.supports_cli = False

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()
        self.skip_if_no_sqlite()
        self.skip_if_no_bdb()

    def make_plain_legacy(self, name):
        self.nodes[0].createwallet(wallet_name=name, descriptors=False)
        self.nodes[0].unloadwallet(name)

    def make_encrypted_legacy(self, name):
        node = self.nodes[0]
        if name == "":
            tmp = uuid.uuid4().hex
            node.createwallet(wallet_name=tmp, descriptors=False)
            node.get_wallet_rpc(tmp).encryptwallet(PASS)
            node.unloadwallet(tmp)
            shutil.move(node.wallets_path / tmp / "wallet.dat", node.wallets_path / "wallet.dat")
            shutil.rmtree(node.wallets_path / tmp)
        else:
            node.createwallet(wallet_name=name, descriptors=False)
            node.get_wallet_rpc(name).encryptwallet(PASS)
            node.unloadwallet(name)

    def info(self, name):
        return self.nodes[0].get_wallet_rpc(name).getwalletinfo()

    def run_test(self):
        node = self.nodes[0]
        self.log.info(f"Make A, B, C, E with -keypool={SHORT} (4.14.x size)")
        self.restart_node(0, extra_args=[f"-keypool={SHORT}"])
        for n in ["A", "B", "C", ""]:
            self.make_encrypted_legacy(n)
        self.make_plain_legacy("F")
        self.nodes[0].loadwallet("F")
        assert_equal(self.info("F")["keypoolsize"], SHORT)  # precondition: F was filled at 4.14.x's size
        self.nodes[0].unloadwallet("F")
        self.log.info(f"Make D with -keypool={FULL} (the release default)")
        self.restart_node(0, extra_args=[f"-keypool={FULL}"])
        self.make_encrypted_legacy("D")
        self.log.info(f"Migration phase: node runs with -keypool={FULL}")
        self.restart_node(0, extra_args=[f"-keypool={FULL}"])

        self.log.info("A: never unlocked, migratewallet with the passphrase")
        node.loadwallet("A")
        a_before = self.info("A")
        self.log.info(f"A keypoolsize before: {a_before['keypoolsize']}")
        assert_equal(a_before["keypoolsize"], SHORT)  # precondition: A holds 4.14.x's pool, not the node's
        assert_raises_rpc_error(-4, "fewer derived keys than the current keypool size", node.migratewallet, "A", PASS)
        a_after = self.info("A")
        assert_equal(a_after["descriptors"], False)
        assert_equal(a_after["format"], "bdb")
        self.log.info("A: refused with the short-keypool error; the wallet is still the legacy one")

        self.log.info("D (control): same as A, keypool filled at the default size")
        node.loadwallet("D")
        self.log.info(f"D keypoolsize before: {self.info('D')['keypoolsize']}")
        assert_equal(self.info("D")["keypoolsize"], FULL)  # precondition: the control holds the node's full pool
        node.migratewallet("D", PASS)
        assert_equal(self.info("D")["descriptors"], True)
        self.log.info("D: migrated")

        self.log.info("B: walletpassphrase first, migratewallet without the passphrase")
        node.loadwallet("B")
        node.get_wallet_rpc("B").walletpassphrase(PASS, 600)
        self.log.info(f"B keypoolsize after unlock: {self.info('B')['keypoolsize']}")
        assert_equal(self.info("B")["keypoolsize"], FULL)  # walletpassphrase topped it up
        assert_raises_rpc_error(-4, "the wallet passphrase was not provided or was incorrect", node.migratewallet, "B")
        assert_equal(self.info("B")["descriptors"], False)
        self.log.info("B: refused, passphrase not provided")

        self.log.info("C: walletpassphrase first, migratewallet with the passphrase")
        node.loadwallet("C")
        node.get_wallet_rpc("C").walletpassphrase(PASS, 600)
        node.migratewallet("C", PASS)
        assert_equal(self.info("C")["descriptors"], True)
        self.log.info("C: migrated")

        self.log.info("E: unnamed wallet.dat, walletpassphrase, then migratewallet \"\" \"pass\" on the root endpoint")
        node.loadwallet("")
        node.get_wallet_rpc("").walletpassphrase(PASS, 600)
        res = node.migratewallet("", PASS)
        self.log.info(f"E result keys: {sorted(res.keys())}; wallet_name={res.get('wallet_name')!r}")
        backups = sorted(p.name for p in node.wallets_path.glob("*.legacy.bak"))
        self.log.info(f"backups: {backups}")
        assert any(b.startswith("default_wallet-") for b in backups)
        assert_equal(self.info("")["descriptors"], True)
        self.log.info("E: migrated; backup named default_wallet-<time>.legacy.bak")

        self.log.info("F: unencrypted, pool 100, migratewallet directly")
        node.loadwallet("F")
        self.log.info(f"F keypoolsize after load: {self.info('F')['keypoolsize']}")
        assert_equal(self.info("F")["keypoolsize"], FULL)  # load topped it up
        node.migratewallet("F")
        assert_equal(self.info("F")["descriptors"], True)
        self.log.info("F: migrated")


if __name__ == "__main__":
    WalletMigrationKeypoolTest().main()
