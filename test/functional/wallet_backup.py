#!/usr/bin/env python3
# Copyright (c) 2014-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the wallet backup features.

Test case is:
4 nodes. 1 2 and 3 send transactions between each other,
fourth node is a miner.
1 2 3 each mine a block to start, then
Miner creates 100 blocks so 1 2 3 each have 50 mature
coins to spend.
Then 5 iterations of 1/2/3 sending coins amongst
themselves to get transactions in the wallets,
and the miner mining one block.

Wallets are backed up using dumpwallet/backupwallet.
Then 5 more iterations of transactions and mining a block.

Miner then generates 101 more blocks, so any
transaction fees paid mature.

Sanity check:
  Sum(1,2,3,4 balances) == 200339 (1 premine block of 200000 + 113 blocks of 3)

1/2/3 are shutdown, and their wallets erased.
Then restore using wallet.dat backup. And
confirm 1/2/3/4 balances are same as before.

Shutdown again, restore using importwallet,
and confirm again balances are correct.
"""
from decimal import Decimal
import os
from random import randint
import shutil

from test_framework.blocktools import COINBASE_MATURITY_2
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_raises_rpc_error,
    sha256sum_file,
)


class WalletBackupTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 4
        self.setup_clean_chain = True
        # nodes 1, 2,3 are spenders, let's give them a keypool=100
        # whitelist all peers to speed up tx relay / mempool sync
        self.extra_args = [
            ["-whitelist=noban@127.0.0.1", "-keypool=100", "-dandelion=0"],
            ["-whitelist=noban@127.0.0.1", "-keypool=100", "-dandelion=0"],
            ["-whitelist=noban@127.0.0.1", "-keypool=100", "-dandelion=0"],
            ["-whitelist=noban@127.0.0.1", "-dandelion=0"],
        ]
        self.rpc_timeout = 120

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def setup_network(self):
        self.setup_nodes()
        self.connect_nodes(0, 3)
        self.connect_nodes(1, 3)
        self.connect_nodes(2, 3)
        self.connect_nodes(2, 0)
        self.sync_all()

    def one_send(self, from_node, to_address):
        if (randint(1,2) == 1):
            amount = Decimal(randint(1,10)) / Decimal(10)
            self.nodes[from_node].sendtoaddress(to_address, amount)

    def do_one_round(self):
        a0 = self.nodes[0].getnewaddress()
        a1 = self.nodes[1].getnewaddress()
        a2 = self.nodes[2].getnewaddress()

        self.one_send(0, a1)
        self.one_send(0, a2)
        self.one_send(1, a0)
        self.one_send(1, a2)
        self.one_send(2, a0)
        self.one_send(2, a1)

        # Have the miner (node3) mine a block.
        # Must sync mempools before mining.
        self.sync_mempools()
        self.generate(self.nodes[3], 1)

    # As above, this mirrors the original bash test.
    def start_three(self, args=()):
        self.start_node(0, self.extra_args[0] + list(args))
        self.start_node(1, self.extra_args[1] + list(args))
        self.start_node(2, self.extra_args[2] + list(args))
        self.connect_nodes(0, 3)
        self.connect_nodes(1, 3)
        self.connect_nodes(2, 3)
        self.connect_nodes(2, 0)

    def stop_three(self):
        self.stop_node(0)
        self.stop_node(1)
        self.stop_node(2)

    def erase_three(self):
        for node_num in range(3):
            (self.nodes[node_num].wallets_path / self.default_wallet_name / self.wallet_data_filename).unlink()

    def restore_invalid_wallet(self):
        node = self.nodes[3]
        invalid_wallet_file = self.nodes[0].datadir_path / 'invalid_wallet_file.bak'
        open(invalid_wallet_file, 'a', encoding="utf8").write('invald wallet')
        wallet_name = "res0"
        not_created_wallet_file = node.wallets_path / wallet_name
        error_message = "Wallet file verification failed. Failed to load database path '{}'. Data is not in recognized format.".format(not_created_wallet_file)
        assert_raises_rpc_error(-18, error_message, node.restorewallet, wallet_name, invalid_wallet_file)
        assert not not_created_wallet_file.exists()

    def restore_damaged_wallet(self):
        # arg: a backup that is recognised as a Berkeley DB file but fails verification is refused
        # only after the database environment has opened in the new wallet directory, and that
        # environment leaves its own files there. The directory the restore created must still go.
        node = self.nodes[3]
        backup_file = self.nodes[0].datadir_path / 'wallet.bak'
        data = backup_file.read_bytes()
        assert_equal(data[12:16], bytes.fromhex('62310500'))  # Berkeley DB btree magic
        assert len(data) > 4096
        damaged_file = self.nodes[0].datadir_path / 'damaged_wallet.bak'
        damaged_file.write_bytes(data[:4096] + b'\xff' * (len(data) - 4096))
        wallet_name = "res0"
        not_created_wallet_dir = node.wallets_path / wallet_name
        error_message = 'Wallet file verification failed. "{}" corrupt.'.format(not_created_wallet_dir / "wallet.dat")
        assert_raises_rpc_error(-4, error_message, node.restorewallet, wallet_name, damaged_file)
        assert not not_created_wallet_dir.exists()

        # arg: into a directory that already existed, the same failure must leave everything that was
        # there before, environment-named files included: they may belong to another Berkeley DB
        # database in that directory. Only the copied wallet.dat goes.
        wallet_name = "res_existing"
        existing_dir = node.wallets_path / wallet_name
        os.mkdir(existing_dir)
        (existing_dir / "not_a_wallet.txt").write_text("keep", encoding="utf8")
        (existing_dir / "db.log").write_text("pre-existing\n", encoding="utf8")
        (existing_dir / ".walletlock").touch()
        error_message = 'Wallet file verification failed. "{}" corrupt.'.format(existing_dir / "wallet.dat")
        assert_raises_rpc_error(-4, error_message, node.restorewallet, wallet_name, damaged_file)
        assert_equal((existing_dir / "not_a_wallet.txt").read_text(encoding="utf8"), "keep")
        assert (existing_dir / "db.log").read_text(encoding="utf8").startswith("pre-existing\n")
        assert (existing_dir / ".walletlock").exists()
        assert not (existing_dir / "wallet.dat").exists()
        shutil.rmtree(existing_dir)

    def restore_nonexistent_wallet(self):
        node = self.nodes[3]
        nonexistent_wallet_file = self.nodes[0].datadir_path / 'nonexistent_wallet.bak'
        wallet_name = "res0"
        assert_raises_rpc_error(-8, "Backup file does not exist", node.restorewallet, wallet_name, nonexistent_wallet_file)
        not_created_wallet_file = node.wallets_path / wallet_name
        assert not not_created_wallet_file.exists()

    def restore_wallet_existent_name(self):
        node = self.nodes[3]
        backup_file = self.nodes[0].datadir_path / 'wallet.bak'
        wallet_name = "res0"
        wallet_file = node.wallets_path / wallet_name
        error_message = "Failed to restore wallet. Database file exists in '{}'.".format(wallet_file / "wallet.dat")
        assert_raises_rpc_error(-36, error_message, node.restorewallet, wallet_name, backup_file)
        assert wallet_file.exists()

    def restore_unnamed_wallet(self):
        # An empty name resolves to the wallet directory itself. Only migration restoring its own
        # backup may name it, so the RPC must refuse rather than treat the directory as a wallet.
        node = self.nodes[3]
        backup_file = self.nodes[0].datadir_path / 'wallet.bak'
        before = sorted(p.name for p in node.wallets_path.iterdir())
        assert_raises_rpc_error(-8, "Wallet name cannot be empty", node.restorewallet, "", backup_file)
        assert_equal(before, sorted(p.name for p in node.wallets_path.iterdir()))

    def test_restore_existent_dir(self):
        self.log.info("Test restore into a directory that already exists")
        node = self.nodes[3]
        backup_file = self.nodes[0].datadir_path / 'wallet.bak'
        wallet_name = "restored_wallet"
        wallet_dir = node.wallets_path / wallet_name
        wallet_file = wallet_dir / "wallet.dat"

        # An empty directory is not a wallet, so it is no obstacle.
        os.mkdir(wallet_dir)
        assert_equal(node.restorewallet(wallet_name, backup_file)['name'], wallet_name)
        node.unloadwallet(wallet_name)

        # Neither is a directory holding files that are not a wallet database, and restoring must
        # leave them where they are.
        os.remove(wallet_file)
        extra_file = wallet_dir / "not_a_wallet.txt"
        extra_file.touch()
        assert_equal(node.restorewallet(wallet_name, backup_file)['name'], wallet_name)
        assert extra_file.exists()
        node.unloadwallet(wallet_name)

        # A database that would be overwritten is still refused, and survives untouched.
        original_shasum = sha256sum_file(wallet_file)
        error_message = "Failed to restore wallet. Database file exists in '{}'.".format(wallet_file)
        assert_raises_rpc_error(-36, error_message, node.restorewallet, wallet_name, backup_file)
        assert wallet_dir.exists()
        assert_equal(original_shasum, sha256sum_file(wallet_file))

        shutil.rmtree(wallet_dir)

    def run_test(self):
        self.log.info("Generating initial blockchain")
        self.generate(self.nodes[0], 1)
        self.generate(self.nodes[1], 1)
        self.generate(self.nodes[2], 1)
        self.generate(self.nodes[3], COINBASE_MATURITY_2)

        # arg: Argentum regtest subsidy is height1=200000 (premine), height>=2=3.
        # node0 mined block 1 (200000), node1 block 2 (3), node2 block 3 (3).
        assert_equal(self.nodes[0].getbalance(), 200000)
        assert_equal(self.nodes[1].getbalance(), 3)
        assert_equal(self.nodes[2].getbalance(), 3)
        assert_equal(self.nodes[3].getbalance(), 0)

        # arg: a single coinbase leaves nodes 1 and 2 holding 3 units each, and the ten rounds below
        # send up to 1 unit twice per node per round -- so a run of unlucky draws empties them and
        # the test fails on "Insufficient funds". Stake them from the premine. One block is dropped
        # from the generate after the rounds to pay for the one confirming this, so the height, and
        # the supply asserted there, are unchanged.
        for node_num in (1, 2):
            self.nodes[0].sendtoaddress(self.nodes[node_num].getnewaddress(), 50)
        self.generate(self.nodes[3], 1)

        self.log.info("Creating transactions")
        # Five rounds of sending each other transactions.
        for _ in range(5):
            self.do_one_round()

        self.log.info("Backing up")

        for node_num in range(3):
            self.nodes[node_num].backupwallet(self.nodes[node_num].datadir_path / 'wallet.bak')

        if not self.options.descriptors:
            for node_num in range(3):
                self.nodes[node_num].dumpwallet(self.nodes[node_num].datadir_path / 'wallet.dump')

        self.log.info("More transactions")
        for _ in range(5):
            self.do_one_round()

        # Generate 100 more blocks, so any fees paid mature (one of the 101 was spent above
        # confirming the stake for nodes 1 and 2)
        self.generate(self.nodes[3], COINBASE_MATURITY_2)

        balance0 = self.nodes[0].getbalance()
        balance1 = self.nodes[1].getbalance()
        balance2 = self.nodes[2].getbalance()
        balance3 = self.nodes[3].getbalance()
        total = balance0 + balance1 + balance2 + balance3

        # At this point, there are 214 blocks (103 for setup, then 10 rounds, then 101.)
        # arg: 114 are mature: 1 premine block (200000) + 113 flat blocks (3 each) =
        # 200000 + 339 = 200339.
        assert_equal(total, 200339)

        ##
        # Test restoring spender wallets from backups
        ##
        self.log.info("Restoring wallets on node 3 using backup files")

        self.restore_invalid_wallet()
        if not self.options.descriptors:
            self.restore_damaged_wallet()
        self.restore_nonexistent_wallet()

        backup_files = []
        for node_num in range(3):
            backup_files.append(self.nodes[node_num].datadir_path / 'wallet.bak')

        for idx, backup_file in enumerate(backup_files):
            self.nodes[3].restorewallet(f'res{idx}', backup_file)
            assert (self.nodes[3].wallets_path / f'res{idx}').exists()

        res0_rpc = self.nodes[3].get_wallet_rpc("res0")
        res1_rpc = self.nodes[3].get_wallet_rpc("res1")
        res2_rpc = self.nodes[3].get_wallet_rpc("res2")

        assert_equal(res0_rpc.getbalance(), balance0)
        assert_equal(res1_rpc.getbalance(), balance1)
        assert_equal(res2_rpc.getbalance(), balance2)

        self.restore_wallet_existent_name()
        self.restore_unnamed_wallet()
        self.test_restore_existent_dir()

        if not self.options.descriptors:
            self.log.info("Restoring using dumped wallet")
            self.stop_three()
            self.erase_three()

            #start node2 with no chain
            shutil.rmtree(self.nodes[2].blocks_path)
            shutil.rmtree(self.nodes[2].chain_path / 'chainstate')

            self.start_three(["-nowallet"])
            # Create new wallets for the three nodes.
            # We will use this empty wallets to test the 'importwallet()' RPC command below.
            for node_num in range(3):
                self.nodes[node_num].createwallet(wallet_name=self.default_wallet_name, descriptors=self.options.descriptors, load_on_startup=True)
                assert_equal(self.nodes[node_num].getbalance(), 0)
                self.nodes[node_num].importwallet(self.nodes[node_num].datadir_path / 'wallet.dump')

            self.sync_blocks()

            assert_equal(self.nodes[0].getbalance(), balance0)
            assert_equal(self.nodes[1].getbalance(), balance1)
            assert_equal(self.nodes[2].getbalance(), balance2)

        # Backup to source wallet file must fail
        sourcePaths = [
            os.path.join(self.nodes[0].wallets_path, self.default_wallet_name, self.wallet_data_filename),
            os.path.join(self.nodes[0].wallets_path, '.', self.default_wallet_name, self.wallet_data_filename),
            os.path.join(self.nodes[0].wallets_path, self.default_wallet_name)]
        # arg: Berkeley DB backs up into a folder by writing wallet.dat inside it, so the wallets folder is the
        # default wallet's own source only while that wallet is unnamed. It has a name now, and the backup
        # succeeds, writing an unnamed wallet file into the wallets folder; that is checked below.
        if self.options.descriptors:
            sourcePaths.append(os.path.join(self.nodes[0].wallets_path))

        for sourcePath in sourcePaths:
            assert_raises_rpc_error(-4, "backup failed", self.nodes[0].backupwallet, sourcePath)

        if not self.options.descriptors:
            unnamed_wallet_file = self.nodes[0].wallets_path / self.wallet_data_filename
            assert not unnamed_wallet_file.exists()
            self.nodes[0].backupwallet(self.nodes[0].wallets_path)
            assert unnamed_wallet_file.is_file()
            # arg: a second backup into that folder finds wallet.dat there and must leave it as it is
            before = unnamed_wallet_file.read_bytes()
            assert_raises_rpc_error(-4, "backup failed", self.nodes[1].backupwallet, self.nodes[0].wallets_path)
            assert_equal(unnamed_wallet_file.read_bytes(), before)

        # arg: a backup never replaces a file that is already there (Bitcoin Core's backupwallet overwrites it).
        # The file may be another wallet: an argentum 4.14.5 data directory keeps its wallet as wallet.dat.
        existing_file = self.nodes[0].datadir_path / 'overwrite_check.bak'
        self.nodes[0].backupwallet(existing_file)
        before = existing_file.read_bytes()
        assert_raises_rpc_error(-4, "backup failed", self.nodes[1].backupwallet, existing_file)
        assert_equal(existing_file.read_bytes(), before)


if __name__ == '__main__':
    WalletBackupTest().main()
