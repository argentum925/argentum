#!/usr/bin/env python3
# Copyright (c) 2020-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test that a wallet file cannot be carried from one chain to another.

Two independent guards refuse it, and which one fires depends on the wallet type:

  * sqlite (descriptor) wallets store the network magic as the sqlite
    application_id, so IsSQLiteFile() (src/wallet/db.cpp) does not even recognise
    a foreign-chain file as a wallet -> "Wallet file verification failed." (-18);
  * BDB (legacy) wallets carry no network marker, so the file opens and the
    refusal comes from CWallet::AttachChain() (src/wallet/wallet.cpp) comparing the
    wallet's recorded best-block locator against the active chain's genesis hash
    -> "Wallet files should not be reused across chains." (-4), which
    -walletcrosschain overrides.

Either way the test is only meaningful with two nodes on chains that have
*different* genesis blocks; on a single chain it asserts nothing.
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error

# src/wallet/walletdb.cpp MakeDatabase() -> DatabaseStatus::FAILED_BAD_FORMAT, which
# HandleWalletError() (src/wallet/rpc/util.cpp) maps to RPC_WALLET_NOT_FOUND == -18.
VERIFY_ERR = 'Wallet file verification failed.'
# src/wallet/wallet.cpp: AttachChain() writes the second sentence, LoadWalletInternal()
# prefixes the first and sets DatabaseStatus::FAILED_LOAD -> default RPC_WALLET_ERROR == -4.
CROSSCHAIN_ERR = ('Wallet loading failed. Wallet files should not be reused across chains. '
                  'Restart argentumd with -walletcrosschain to override.')


class WalletCrossChain(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def repoint_datadir_at_chain(self, node, conf_arg, conf_section):
        """Re-point an already-initialised datadir at another chain.

        Unlike TestNode.replace_in_config() (test_framework/test_node.py), it
        asserts that both regtest markers are present before replacing them.
        """
        conf = node.datadir_path / 'argentum.conf'
        text = conf.read_text(encoding='utf8')
        assert 'regtest=1\n' in text and '[regtest]\n' in text, text
        text = text.replace('regtest=1\n', '{}=1\n'.format(conf_arg))
        text = text.replace('[regtest]\n', '[{}]\n'.format(conf_section))
        conf.write_text(text, encoding='utf8')

    def setup_network(self):
        self.add_nodes(self.num_nodes, extra_args=[['-dandelion=0'], ['-dandelion=0']])

        # arg: node 1 goes on testnet, not signet as upstream Bitcoin does: argentum
        # ships no working signet -- kernel/chainparams.cpp SigNetParams has its genesis
        # asserts commented out and the block it builds fails CheckProofOfWork, so a
        # -signet node aborts at "LoadBlockIndexGuts: CheckProofOfWork failed for genesis
        # block".  Testnet's datadir subdirectory is "testnet4" (chainparamsbase.cpp)
        # while the config arg/section are "testnet"/"[test]" (chaintype.cpp:
        # ChainTypeToString(TESTNET) == "test"), so the two are set separately.
        self.nodes[1].chain = 'testnet4'
        # -maxconnections=0 keeps it off the real testnet.
        self.nodes[1].extra_args = ['-dandelion=0', '-maxconnections=0']
        self.repoint_datadir_at_chain(self.nodes[1], 'testnet', 'test')

        self.start_nodes()

    def run_test(self):
        node0, node1 = self.nodes

        # Everything below is vacuous if the two nodes share a genesis block, which is
        # exactly what this test used to do.  Pin the premise first.
        assert_equal(node0.getblockchaininfo()['chain'], 'regtest')
        assert_equal(node1.getblockchaininfo()['chain'], 'test')
        assert node0.getblockhash(0) != node1.getblockhash(0), "nodes share a genesis block"

        self.log.info("Creating wallets")

        # node.createwallet goes through the framework's RPCOverloadWrapper, which already
        # fills an omitted descriptors argument from self.options.descriptors
        # (test_framework/test_node.py); here it is passed explicitly.
        node0_wallet = node0.datadir_path / 'node0_wallet'
        node0_wallet_backup = node0.datadir_path / 'node0_wallet.bak'
        node0.createwallet(wallet_name=str(node0_wallet), descriptors=self.options.descriptors)
        node0.backupwallet(node0_wallet_backup)
        node0.unloadwallet(node0_wallet)
        node1_wallet = node1.datadir_path / 'node1_wallet'
        node1_wallet_backup = node0.datadir_path / 'node1_wallet.bak'
        node1.createwallet(wallet_name=str(node1_wallet), descriptors=self.options.descriptors)
        node1.backupwallet(node1_wallet_backup)
        node1.unloadwallet(node1_wallet)

        self.log.info("Both wallets load on the node that made them")

        # Positive control: the files are perfectly loadable, so every rejection below is
        # attributable to the chain and not to a broken or unreadable wallet.
        node0.loadwallet(node0_wallet)
        assert_equal(node0.listwallets(), [str(node0_wallet)])
        node0.unloadwallet(node0_wallet)
        node1.loadwallet(node1_wallet)
        assert_equal(node1.listwallets(), [str(node1_wallet)])
        node1.unloadwallet(node1_wallet)

        self.log.info("Loading/restoring wallets into nodes with a different genesis block")

        code, err = (-18, VERIFY_ERR) if self.options.descriptors else (-4, CROSSCHAIN_ERR)
        assert_raises_rpc_error(code, err, node0.loadwallet, node1_wallet)
        assert_raises_rpc_error(code, err, node1.loadwallet, node0_wallet)

        assert_raises_rpc_error(code, err, node0.restorewallet, 'w0', node1_wallet_backup)
        assert_raises_rpc_error(code, err, node1.restorewallet, 'w1', node0_wallet_backup)
        # arg: restorewallet copies the backup into the wallet directory before trying to
        # open it, so a refused restore must also clean up after itself.  RestoreWallet()
        # (src/wallet/wallet.cpp) removes the directory it created when the load fails,
        # with the Berkeley DB environment (database/, db.log, .walletlock) that a legacy
        # load opens there, so nothing is half-restored.  listwalletdir() does not list a
        # directory that holds no wallet.dat, so the directories are checked on disk too.
        assert 'w0' not in [w['name'] for w in node0.listwalletdir()['wallets']]
        assert 'w1' not in [w['name'] for w in node1.listwalletdir()['wallets']]
        assert not (node0.wallets_path / 'w0').exists()
        assert not (node1.wallets_path / 'w1').exists()

        # A refused load leaves no wallet attached to the node either.
        assert_equal(node0.listwallets(), [])
        assert_equal(node1.listwallets(), [])

        self.log.info("Checking what -walletcrosschain does and does not override")

        self.restart_node(0, extra_args=['-dandelion=0', '-walletcrosschain'])
        if self.options.descriptors:
            # -walletcrosschain only bypasses the AttachChain() genesis comparison.  A
            # descriptor wallet never reaches it: the sqlite application_id check in
            # IsSQLiteFile() sits in front, and the flag does not reach that code.
            assert_raises_rpc_error(-18, VERIFY_ERR, node0.loadwallet, node1_wallet)
            assert_equal(node0.listwallets(), [])
        else:
            # The rejection message tells the user how to override it; assert that
            # instruction is true, which also proves the rejections above came from the
            # genesis check and not from an unrelated failure to open the file.
            node0.loadwallet(node1_wallet)
            assert_equal(node0.listwallets(), [str(node1_wallet)])
            node0.unloadwallet(node1_wallet)
            # And the other way round, as in Bitcoin's test.
            self.restart_node(1, extra_args=['-dandelion=0', '-maxconnections=0', '-walletcrosschain'])
            node1.loadwallet(node0_wallet)
            assert_equal(node1.listwallets(), [str(node0_wallet)])
            node1.unloadwallet(node0_wallet)


if __name__ == '__main__':
    WalletCrossChain().main()
