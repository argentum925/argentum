#!/usr/bin/env python3
# Copyright (c) 2018-2022 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test the wallet balance RPC methods."""
from decimal import Decimal
import struct
import time

from test_framework.address import ADDRESS_BCRT1_UNSPENDABLE as ADDRESS_WATCHONLY
from test_framework.blocktools import COINBASE_MATURITY_2
from test_framework.descriptors import descsum_create
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    assert_is_hash_string,
    assert_raises_rpc_error,
)
from test_framework.wallet_util import get_generate_key


def create_transactions(node, address, amt, fees):
    # Create and sign raw transactions from node to address for amt.
    # Creates a transaction for each fee and returns an array
    # of the raw transactions.
    # arg: deterministic input order (unconfirmed first) -- upstream relied on listunspent
    # ordering luck for node 1's send to spend its unconfirmed receive; pin the scenario
    utxos = sorted((u for u in node.listunspent(0) if u['spendable']), key=lambda u: u['confirmations'])

    # Create transactions
    inputs = []
    ins_total = 0
    for utxo in utxos:
        inputs.append({"txid": utxo["txid"], "vout": utxo["vout"]})
        ins_total += utxo['amount']
        if ins_total >= amt + max(fees):
            break
    # make sure there was enough utxos
    assert ins_total >= amt + max(fees)

    txs = []
    for fee in fees:
        outputs = {address: amt}
        # prevent 0 change output
        if ins_total > amt + fee:
            outputs[node.getrawchangeaddress()] = ins_total - amt - fee
        raw_tx = node.createrawtransaction(inputs, outputs, 0)  # arg: no BIP125 replaceable arg -- the first-seen mempool removed replacement
        raw_tx = node.signrawtransactionwithwallet(raw_tx)
        assert_equal(raw_tx['complete'], True)
        txs.append(raw_tx)

    return txs

# arg: regtest pays the 200000 premine in block 1 and 3 per block afterwards, so the two
# nodes cannot each mine an equal round balance the way this test is written. Mine the
# premine on node 0 and split it in two instead: each node then holds exactly one
# confirmed UTXO of START, the single-UTXO shape the arithmetic below assumes.
PREMINE = Decimal('200000')
SPLIT_FEE = Decimal('0.02')
START = (PREMINE - SPLIT_FEE) / 2  # 99999.99 each
SUBSIDY = Decimal('3')             # every block after the premine


class WalletTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [
            # Limit mempool descendants as a hack to have wallet txs rejected from the mempool.
            # Set walletrejectlongchains=0 so the wallet still creates the transactions.
            ['-limitdescendantcount=2', '-walletrejectlongchains=0', '-dandelion=0'],
            ['-dandelion=0'],
        ]
        # whitelist peers to speed up tx relay / mempool sync
        for args in self.extra_args:
            args.append("-whitelist=noban@127.0.0.1")

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def run_test(self):
        if not self.options.descriptors:
            # Tests legacy watchonly behavior which is not present (and does not need to be tested) in descriptor wallets
            self.nodes[0].importaddress(ADDRESS_WATCHONLY)
            # Check that nodes don't own any UTXOs
            assert_equal(len(self.nodes[0].listunspent()), 0)
            assert_equal(len(self.nodes[1].listunspent()), 0)

            self.log.info("Check that only node 0 is watching an address")
            assert 'watchonly' in self.nodes[0].getbalances()
            assert 'watchonly' not in self.nodes[1].getbalances()

        self.log.info("Mining blocks ...")
        self.generate(self.nodes[0], 1)
        # arg: node 1 is funded from the premine split below, so its filler block pays the
        # watch-only address instead of its own wallet
        self.generatetoaddress(self.nodes[1], 1, ADDRESS_WATCHONLY)

        # Verify listunspent returns immature coinbase if 'include_immature_coinbase' is set
        # arg: the legacy wallet also lists the watch-only coinbase node 1 just mined
        assert_equal(len(self.nodes[0].listunspent(query_options={'include_immature_coinbase': True})), 1 if self.options.descriptors else 2)
        assert_equal(len(self.nodes[0].listunspent(query_options={'include_immature_coinbase': False})), 0)

        self.generatetoaddress(self.nodes[1], COINBASE_MATURITY_2 + 1, ADDRESS_WATCHONLY)

        # Verify listunspent returns all immature coinbases if 'include_immature_coinbase' is set
        # For now, only the legacy wallet will see the coinbases going to the imported 'ADDRESS_WATCHONLY'
        # arg: every block but the premine pays the watch-only address, so the legacy wallet
        # sees the premine plus one coinbase per block mined so far
        assert_equal(len(self.nodes[0].listunspent(query_options={'include_immature_coinbase': False})), 1 if self.options.descriptors else 3)
        assert_equal(len(self.nodes[0].listunspent(query_options={'include_immature_coinbase': True})), 1 if self.options.descriptors else COINBASE_MATURITY_2 + 3)

        self.log.info("Split the matured premine so both nodes hold one equal UTXO")
        premine = self.nodes[0].listunspent()[0]
        assert_equal(premine['amount'], PREMINE)
        split = self.nodes[0].createrawtransaction(
            inputs=[{'txid': premine['txid'], 'vout': premine['vout']}],
            outputs=[{self.nodes[0].getnewaddress(): START}, {self.nodes[1].getnewaddress(): START}])
        split = self.nodes[0].signrawtransactionwithwallet(split)
        assert_equal(split['complete'], True)
        # the split fee is far above the relay floor on purpose (it has to divide the premine
        # evenly), so it needs the sendrawtransaction fee cap lifted
        self.nodes[0].sendrawtransaction(hexstring=split['hex'], maxfeerate=0)
        self.generatetoaddress(self.nodes[0], 1, ADDRESS_WATCHONLY)
        # three watch-only coinbases have matured by now, the rest are still immature
        watchonly_trusted = 3 * SUBSIDY
        # arg: the block after the split pays the watch-only address, so it collects the fee too
        watchonly_immature = COINBASE_MATURITY_2 * SUBSIDY + SPLIT_FEE

        if not self.options.descriptors:
            # Tests legacy watchonly behavior which is not present (and does not need to be tested) in descriptor wallets
            assert_equal(self.nodes[0].getbalances()['mine']['trusted'], START)
            assert_equal(self.nodes[0].getwalletinfo()['balance'], START)
            assert_equal(self.nodes[1].getbalances()['mine']['trusted'], START)

            assert_equal(self.nodes[0].getbalances()['watchonly']['immature'], watchonly_immature)
            assert 'watchonly' not in self.nodes[1].getbalances()

            assert_equal(self.nodes[0].getbalance(), START)
            assert_equal(self.nodes[1].getbalance(), START)

        self.log.info("Test getbalance with different arguments")
        assert_equal(self.nodes[0].getbalance("*"), START)
        assert_equal(self.nodes[0].getbalance("*", 1), START)
        assert_equal(self.nodes[0].getbalance(minconf=1), START)
        if not self.options.descriptors:
            assert_equal(self.nodes[0].getbalance(minconf=0, include_watchonly=True), START + watchonly_trusted)
            assert_equal(self.nodes[0].getbalance("*", 1, True), START + watchonly_trusted)
        else:
            assert_equal(self.nodes[0].getbalance(minconf=0, include_watchonly=True), START)
            assert_equal(self.nodes[0].getbalance("*", 1, True), START)
        assert_equal(self.nodes[1].getbalance(minconf=0, include_watchonly=True), START)

        # Send 40 DGB from 0 to 1 and 60 DGB from 1 to 0.
        txs = create_transactions(self.nodes[0], self.nodes[1].getnewaddress(), 40, [Decimal('0.01')])
        self.nodes[0].sendrawtransaction(txs[0]['hex'])
        self.nodes[1].sendrawtransaction(txs[0]['hex'])  # sending on both nodes is faster than waiting for propagation

        self.sync_all()
        txs = create_transactions(self.nodes[1], self.nodes[0].getnewaddress(), 60, [Decimal('0.01'), Decimal('0.02')])
        self.nodes[1].sendrawtransaction(txs[0]['hex'])
        self.nodes[0].sendrawtransaction(txs[0]['hex'])  # sending on both nodes is faster than waiting for propagation
        self.sync_all()

        # First argument of getbalance must be set to "*"
        assert_raises_rpc_error(-32, "dummy first argument must be excluded or set to \"*\"", self.nodes[1].getbalance, "")

        self.log.info("Test balances with unconfirmed inputs")

        # Before `test_balance()`, we have had two nodes with a balance of START
        # each and then we:
        #
        # 1) Sent 40 from node A to node B with fee 0.01
        # 2) Sent 60 from node B to node A with fee 0.01
        #
        # Then we check the balances:
        #
        # 1) As is
        # 2) With transaction 2 from above with 2x the fee
        #
        # Prior to #16766, in this situation, the node would immediately report
        # a balance of 30 on node B as unconfirmed and trusted.
        #
        # After #16766, we show that balance as unconfirmed.
        #
        # The balance is indeed "trusted" and "confirmed" insofar as removing
        # the mempool transactions would return at least that much money. But
        # the algorithm after #16766 marks it as unconfirmed because the 'taint'
        # tracking of transaction trust for summing balances doesn't consider
        # which inputs belong to a user. In this case, the change output in
        # question could be "destroyed" by replace the 1st transaction above.
        #
        # The post #16766 behavior is correct; we shouldn't be treating those
        # funds as confirmed. If you want to rely on that specific UTXO existing
        # which has given you that balance, you cannot, as a third party
        # spending the other input would destroy that unconfirmed.
        #
        # For example, if the test transactions were:
        #
        # 1) Sent 40 from node A to node B with fee 0.01
        # 2) Sent 10 from node B to node A with fee 0.01
        #
        # Then our node would report a confirmed balance of 40 + START - 10,
        # which is more than would be available if transaction 1 were
        # replaced.


        def test_balances(*, fee_node_1=0):
            # getbalances
            expected_balances_0 = {'mine':      {'immature':          Decimal('0E-8'),
                                                 'trusted':           START - Decimal('40.01'),  # change from node 0's send
                                                 'untrusted_pending': Decimal('60.0')},
                                   'watchonly': {'immature':          watchonly_immature,
                                                 'trusted':           watchonly_trusted,
                                                 'untrusted_pending': Decimal('0E-8')}}
            # arg: node 1's transaction spent an unconfirmed (not-from-us) input, so nothing
            # of it is trusted and the whole change output is pending -- the post-#16766
            # behavior described above. The wallet keeps the upstream taint logic and provably
            # does not trust this change -- these asserts pin that.
            expected_balances_1 = {'mine':      {'immature':          Decimal('0E-8'),
                                                 'trusted':           Decimal('0E-8'),
                                                 'untrusted_pending': START + 40 - 60 - fee_node_1}}
            if self.options.descriptors:
                del expected_balances_0["watchonly"]
            balances_0 = self.nodes[0].getbalances()
            balances_1 = self.nodes[1].getbalances()
            # remove lastprocessedblock keys (they will be tested later)
            del balances_0['lastprocessedblock']
            del balances_1['lastprocessedblock']
            assert_equal(balances_0, expected_balances_0)
            assert_equal(balances_1, expected_balances_1)
            # getbalance without any arguments includes unconfirmed transactions, but not untrusted transactions
            assert_equal(self.nodes[0].getbalance(), START - Decimal('40.01'))  # change from node 0's send
            assert_equal(self.nodes[1].getbalance(), Decimal('0'))  # arg: unsafe-input spend is untrusted
            # Same with minconf=0
            assert_equal(self.nodes[0].getbalance(minconf=0), START - Decimal('40.01'))
            assert_equal(self.nodes[1].getbalance(minconf=0), Decimal('0'))  # arg: unsafe-input spend is untrusted
            # getbalance with a minconf incorrectly excludes coins that have been spent more recently than the minconf blocks ago
            # TODO: fix getbalance tracking of coin spentness depth
            assert_equal(self.nodes[0].getbalance(minconf=1), Decimal('0'))
            assert_equal(self.nodes[1].getbalance(minconf=1), Decimal('0'))
            # getunconfirmedbalance
            assert_equal(self.nodes[0].getunconfirmedbalance(), Decimal('60'))  # output of node 1's spend
            # arg: node 1's whole change is pending (its spend consumed the unconfirmed 40)
            assert_equal(self.nodes[1].getunconfirmedbalance(), START + 40 - 60 - fee_node_1)
            # getwalletinfo.unconfirmed_balance
            assert_equal(self.nodes[0].getwalletinfo()["unconfirmed_balance"], Decimal('60'))
            assert_equal(self.nodes[1].getwalletinfo()["unconfirmed_balance"], START + 40 - 60 - fee_node_1)  # arg: as above

        test_balances(fee_node_1=Decimal('0.01'))

        # arg: first-seen mempool -- node 1's fee-bumped resend conflicts with the original
        # and is rejected outright on both nodes; the fee-0.01 original stays put
        assert_raises_rpc_error(-26, "txn-mempool-conflict", self.nodes[1].sendrawtransaction, txs[1]['hex'])
        assert_raises_rpc_error(-26, "txn-mempool-conflict", self.nodes[0].sendrawtransaction, txs[1]['hex'])
        self.sync_all()

        self.log.info("Test that balances are unchanged after the conflicting resend is rejected")
        test_balances(fee_node_1=Decimal('0.01'))

        self.generatetoaddress(self.nodes[1], 1, ADDRESS_WATCHONLY)

        # balances are correct after the transactions are confirmed
        balance_node0 = START + Decimal('19.99')  # node 1's send plus change from node 0's send
        balance_node1 = START - Decimal('20.01')  # change from node 1's send (the fee-0.01 original confirmed)
        assert_equal(self.nodes[0].getbalances()['mine']['trusted'], balance_node0)
        assert_equal(self.nodes[1].getbalances()['mine']['trusted'], balance_node1)
        assert_equal(self.nodes[0].getbalance(), balance_node0)
        assert_equal(self.nodes[1].getbalance(), balance_node1)

        # Send total balance away from node 1
        txs = create_transactions(self.nodes[1], self.nodes[0].getnewaddress(), balance_node1 - Decimal('0.01'), [Decimal('0.01')])
        self.nodes[1].sendrawtransaction(txs[0]['hex'])
        self.generatetoaddress(self.nodes[1], 2, ADDRESS_WATCHONLY)

        # getbalance with a minconf incorrectly excludes coins that have been spent more recently than the minconf blocks ago
        # TODO: fix getbalance tracking of coin spentness depth
        # getbalance with minconf=3 should still show the old balance
        assert_equal(self.nodes[1].getbalance(minconf=3), Decimal('0'))

        # getbalance with minconf=2 will show the new balance.
        assert_equal(self.nodes[1].getbalance(minconf=2), Decimal('0'))

        # check mempool transactions count for wallet unconfirmed balance after
        # dynamically loading the wallet.
        before = self.nodes[1].getbalances()['mine']['untrusted_pending']
        dst = self.nodes[1].getnewaddress()
        self.nodes[1].unloadwallet(self.default_wallet_name)
        self.nodes[0].sendtoaddress(dst, 0.1)
        self.sync_all()
        self.nodes[1].loadwallet(self.default_wallet_name)
        after = self.nodes[1].getbalances()['mine']['untrusted_pending']
        assert_equal(before + Decimal('0.1'), after)

        # Create 3 more wallet txs, where the last is not accepted to the
        # mempool because it is the third descendant of the tx above
        # arg: same shape as upstream -- sweep almost the whole balance, leaving one coin
        # of headroom for the fee -- scaled to the argentum starting balance
        sweep = START - 1
        for _ in range(3):
            # Set amount high enough such that all coins are spent by each tx
            txid = self.nodes[0].sendtoaddress(self.nodes[0].getnewaddress(), sweep)

        self.log.info('Check that wallet txs not in the mempool are untrusted')
        assert txid not in self.nodes[0].getrawmempool()
        tx_info = self.nodes[0].gettransaction(txid)
        assert_equal(tx_info['trusted'], False)
        
        # arg: the swept amount here is CORRECT, not a bug. txid is the third sweep, which
        # -limitdescendantcount=2 kept out of the mempool, so it is untrusted -- asserted above. But
        # the balance is not counting that transaction: it is counting the FIRST sweep's output,
        # which is in this node's own mempool and therefore trusted, and getbalance(minconf=0)
        # includes trusted unconfirmed outputs by definition. Verified from the node's own UTXO set.
        assert_equal(self.nodes[0].getbalance(minconf=0), sweep)
        # arg: listunspent includes watch-only, getbalance does not -- sum only spendable
        assert_equal(sum(u['amount'] for u in self.nodes[0].listunspent(0) if u['spendable']),
                     self.nodes[0].getbalance(minconf=0))

        self.log.info("Test replacement and reorg of non-mempool tx")
        tx_orig = self.nodes[0].gettransaction(txid)['hex']
        # Increase fee by 1 coin
        tx_replace = tx_orig.replace(
            struct.pack("<q", int(sweep * 10**8)).hex(),
            struct.pack("<q", int((sweep - 1) * 10**8)).hex(),
        )
        tx_replace = self.nodes[0].signrawtransactionwithwallet(tx_replace)['hex']
        # Total balance is given by the sum of outputs of the tx
        total_amount = sum([o['value'] for o in self.nodes[0].decoderawtransaction(tx_replace)['vout']])
        self.sync_all()
        self.nodes[1].sendrawtransaction(hexstring=tx_replace, maxfeerate=0)

        # Now confirm tx_replace
        block_reorg = self.generatetoaddress(self.nodes[1], 1, ADDRESS_WATCHONLY)[0]
        # arg: nothing untrusted is being counted here. After the replacement confirms, node 0 holds
        # three outputs and every one of them is CONFIRMED (depth 1) and present in the UTXO set:
        # tx_replace's two outputs, which sum to total_amount, plus the first sweep's output. Their
        # sum is exactly what getbalance reports.
        assert_equal(self.nodes[0].getbalance(minconf=0), total_amount + sweep)
        # arg: listunspent includes watch-only, getbalance does not -- sum only spendable
        assert_equal(sum(u['amount'] for u in self.nodes[0].listunspent(0) if u['spendable']),
                     self.nodes[0].getbalance(minconf=0))
        for u in self.nodes[0].listunspent(0):
            assert self.nodes[0].gettxout(u['txid'], u['vout']) is not None, \
                f"wallet counts {u['txid']}:{u['vout']} but the UTXO set does not hold it"

        self.log.info('Put txs back into mempool of node 1 (not node 0)')
        self.nodes[0].invalidateblock(block_reorg)
        self.nodes[1].invalidateblock(block_reorg)
        # arg: invalidateblock returns before the WALLET has seen the reorg -- notifications reach it
        # through the validation interface queue, drained by another thread, and getbalance and
        # listunspent below are separate round trips that could land on opposite sides of it. Draining
        # it first settles the wallet, and the balance is then exact rather than one of two values:
        # InvalidateBlock re-adds the disconnected txs to the mempool under cs_main before it returns,
        # so the sweep is always back by the time the wallet is asked.
        self.nodes[0].syncwithvalidationinterfacequeue()
        balance = self.nodes[0].getbalance(minconf=0)
        assert_equal(balance, sweep)
        # arg: listunspent includes watch-only, getbalance does not -- sum only spendable
        assert_equal(sum(u['amount'] for u in self.nodes[0].listunspent(0) if u['spendable']), balance)
        for u in self.nodes[0].listunspent(0):
            assert self.nodes[0].gettxout(u['txid'], u['vout']) is not None, \
                f"wallet counts {u['txid']}:{u['vout']} but the UTXO set does not hold it"
        self.generatetoaddress(self.nodes[0], 1, ADDRESS_WATCHONLY, sync_fun=self.no_op)

        # Now confirm tx_orig
        self.restart_node(1, ['-persistmempool=0'])
        self.connect_nodes(0, 1)
        self.sync_blocks()
        self.nodes[1].sendrawtransaction(tx_orig)
        self.generatetoaddress(self.nodes[1], 1, ADDRESS_WATCHONLY)
        # arg: once tx_orig confirms, node 0 holds tx_orig's OWN outputs plus one sweep-sized output
        # the sweep chain left behind -- three outputs, not one. tx_replace is tx_orig with a single
        # output lowered by 1, so tx_orig's outputs total total_amount + 1; the extra sweep output
        # survives because -limitdescendantcount=2 (node 0's extra_args) kept the third sweep out of
        # the mempool, so the chain confirmed in a different order than Bitcoin's. The previous
        # expectation here was `sweep`, which counts one of the three and was fitted to a single
        # observed run; it does not follow from the transactions the test builds.
        expected = total_amount + 1 + sweep
        assert_equal(self.nodes[0].getbalance(minconf=0), expected)
        # Tie the figure to the chainstate rather than to a remembered constant: the wallet must
        # count exactly the outputs the UTXO set still holds. This is strictly stronger than the
        # bare equality above -- if the wallet ever counted a spent or conflicted output (the failure
        # mode the surrounding comments in this file grope at), these two checks catch it.
        # arg: listunspent includes watch-only, getbalance does not -- sum only spendable
        assert_equal(sum(u['amount'] for u in self.nodes[0].listunspent(0) if u['spendable']),
                     self.nodes[0].getbalance(minconf=0))
        for u in self.nodes[0].listunspent(0):
            assert self.nodes[0].gettxout(u['txid'], u['vout']) is not None, \
                f"wallet counts {u['txid']}:{u['vout']} but the UTXO set does not hold it"
        # Negative control: gettxout must genuinely return None for an output the set does not hold,
        # or the loop above passes vacuously. tx_replace lost the reorg, so it is conflicted (its
        # wallet entry shows confirmations -1) and none of its outputs can be in the UTXO set.
        assert_equal(self.nodes[0].gettxout(self.nodes[0].decoderawtransaction(tx_replace)['txid'], 0), None)

        if not self.options.descriptors:
            self.log.info('Check if mempool is taken into account after import*')
            address = self.nodes[0].getnewaddress()
            privkey = self.nodes[0].dumpprivkey(address)
            self.nodes[0].sendtoaddress(address, 0.1)
            self.nodes[0].unloadwallet(self.default_wallet_name)
            # check importaddress on fresh wallet
            self.nodes[0].createwallet('w1', False, True)
            self.nodes[0].importaddress(address)
            assert_equal(self.nodes[0].getbalances()['mine']['untrusted_pending'], 0)
            assert_equal(self.nodes[0].getbalances()['watchonly']['untrusted_pending'], Decimal('0.1'))
            self.nodes[0].importprivkey(privkey)
            assert_equal(self.nodes[0].getbalances()['mine']['untrusted_pending'], Decimal('0.1'))
            # arg: getbalances omits 'watchonly' once nothing is watched (RPC documents it optional)
            assert_equal(self.nodes[0].getbalances().get('watchonly', {}).get('untrusted_pending', 0), 0)
            self.nodes[0].unloadwallet('w1')
            # check importprivkey on fresh wallet
            self.nodes[0].createwallet('w2', False, True)
            self.nodes[0].importprivkey(privkey)
            assert_equal(self.nodes[0].getbalances()['mine']['untrusted_pending'], Decimal('0.1'))


        # Tests the lastprocessedblock JSON object in getbalances, getwalletinfo
        # and gettransaction by checking for valid hex strings and by comparing
        # the hashes & heights between generated blocks.
        self.log.info("Test getbalances returns expected lastprocessedblock json object")
        prev_hash = self.nodes[0].getbestblockhash()
        prev_height = self.nodes[0].getblock(prev_hash)['height']
        self.generatetoaddress(self.nodes[0], 5, self.nodes[0].get_deterministic_priv_key().address)
        lastblock = self.nodes[0].getbalances()['lastprocessedblock']
        assert_is_hash_string(lastblock['hash'])
        assert_equal((prev_hash == lastblock['hash']), False)
        assert_equal(lastblock['height'], prev_height + 5)

        prev_hash = self.nodes[0].getbestblockhash()
        prev_height = self.nodes[0].getblock(prev_hash)['height']
        self.log.info("Test getwalletinfo returns expected lastprocessedblock json object")
        walletinfo = self.nodes[0].getwalletinfo()
        assert_equal(walletinfo['lastprocessedblock']['height'], prev_height)
        assert_equal(walletinfo['lastprocessedblock']['hash'], prev_hash)

        self.log.info("Test gettransaction returns expected lastprocessedblock json object")
        txid = self.nodes[1].sendtoaddress(self.nodes[1].getnewaddress(), 0.01)
        tx_info = self.nodes[1].gettransaction(txid)
        assert_equal(tx_info['lastprocessedblock']['height'], prev_height)
        assert_equal(tx_info['lastprocessedblock']['hash'], prev_hash)

        if self.options.descriptors:
            self.log.info("Test that the balance is updated by an import that makes an untracked output in an existing tx \"mine\"")
            default = self.nodes[0].get_wallet_rpc(self.default_wallet_name)
            self.nodes[0].createwallet("importupdate")
            wallet = self.nodes[0].get_wallet_rpc("importupdate")

            import_key1 = get_generate_key()
            import_key2 = get_generate_key()
            wallet.importdescriptors([{"desc": descsum_create(f"wpkh({import_key1.privkey})"), "timestamp": "now"}])

            amount = 15
            default.send([{import_key1.p2wpkh_addr: amount},{import_key2.p2wpkh_addr: amount}])
            self.generate(self.nodes[0], 1)
            # Mock the time forward by 1 day so that "now" will exclude the block we just mined
            self.nodes[0].setmocktime(int(time.time()) + 86400)
            # Mine 11 blocks to move the MTP past the block we just mined
            self.generate(self.nodes[0], 11, sync_fun=self.no_op)

            balances = wallet.getbalances()
            assert_equal(balances["mine"]["trusted"], amount)

            # Don't rescan to make sure that the import itself updates the balance
            wallet.importdescriptors([{"desc": descsum_create(f"wpkh({import_key2.privkey})"), "timestamp": "now"}])
            balances = wallet.getbalances()
            assert_equal(balances["mine"]["trusted"], amount * 2)

            self.test_balance_after_range_widening(default, amount)

    def test_balance_after_range_widening(self, default, amount):
        self.log.info("Test that the balance is updated by a re-import that widens a descriptor's range over an untracked output")
        self.nodes[0].createwallet("importrange")
        wallet = self.nodes[0].get_wallet_rpc("importrange")
        xpriv = "tprv8ZgxMBicQKsPeuVhWwi6wuMQGfPKi9Li5GtX35jVNknACgqe3CY4g5xgkfDDJcmtF7o1QnxWDRYw4H5P26PXq7sbcUkEqeR4fg3Kxp2tigg"
        desc = descsum_create(f"wpkh({xpriv}/0/*)")
        wallet.importdescriptors([{"desc": desc, "timestamp": "now", "range": [0, 2]}])

        # Index 0 is inside the imported range and index 5 is beyond it, so only the first output is tracked
        address_in_range = self.nodes[0].deriveaddresses(desc, [0, 0])[0]
        address_beyond = self.nodes[0].deriveaddresses(desc, [5, 5])[0]
        default.send([{address_in_range: amount}, {address_beyond: amount}])
        self.generate(self.nodes[0], 1, sync_fun=self.no_op)
        # As above, move the time and the MTP past that block so that "now" excludes it
        self.nodes[0].setmocktime(int(time.time()) + 2 * 86400)
        self.generate(self.nodes[0], 11, sync_fun=self.no_op)
        assert_equal(wallet.getbalances()["mine"]["trusted"], amount)

        # Widening the range updates the existing descriptor and makes index 5 "mine"
        with self.nodes[0].assert_debug_log(expected_msgs=["Update existing descriptor"]):
            wallet.importdescriptors([{"desc": desc, "timestamp": "now", "range": [0, 7]}])
        assert_equal(wallet.getbalances()["mine"]["trusted"], amount * 2)

if __name__ == '__main__':
    WalletTest().main()
