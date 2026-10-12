#!/usr/bin/env python3
# Copyright (c) 2018 Bradley Denby
# Distributed under the MIT software license. See the accompanying file COPYING
# or http://www.opensource.org/licenses/mit-license.php.

"""Test transaction behaviors under the Dandelion spreading policy

Tests:
1. Resistance to active probing:
    Stem:    0 --> 1 --> 2 --> 0 where each node has argument "-dandelion=1"
    Probe: TestNode --> 0
    Node 0 generates a Dandelion transaction "tx": 1.0 ARG from Node 0 to Node 2
    TestNode immediately sends getdata for tx to Node 0
    Assert that Node 0 does not reply with tx

2. Loop behavior:
    Stem:    0 --> 1 --> 2 --> 0 where each node has argument "-dandelion=1"
    Probe: TestNode --> 0
    Wait ~5 seconds after Test 1, then TestNode sends getdata for tx to Node 0
    Assert that Node 0 does not reply with tx

3. Resistance to black holes:
    Stem:    0 --> 1 --> 2 --> 0 where each node has argument "-dandelion=1"
    Probe: TestNode --> 0
    Wait for the pinned embargo (EMBARGO_SECONDS) to lift: tx fluffs into Node 0's mempool
    Assert that Node 0 relays tx to TestNode as an ordinary transaction
"""

from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.blocktools import COINBASE_MATURITY_2
from test_framework.messages import (
    CTransaction,
    tx_from_hex,
    msg_getdata,
    CInv,
    MSG_DANDELION,
)
from test_framework.util import assert_equal

import time

# arg: must match -dandelionembargo below.
EMBARGO_SECONDS = 20

class TestP2PConn(P2PInterface):
    def __init__(self):
        super().__init__()

    def send_dandeliontx_getdata(self, dandeliontx_hash):
        msg = msg_getdata()
        # arg: MUST be the dandelion inv type, not a literal. This was hardcoded 5, which
        # became MSG_WTX when MSG_WTX was restored to the value BIP 339 assigns -- the getdata
        # then asked for a witness tx, the node looked in the mempool instead of the stempool,
        # and tests 1-2 ("must NOT reveal the tx during embargo") passed without exercising
        # dandelion at all.
        msg.inv.append(CInv(MSG_DANDELION, dandeliontx_hash))
        self.send_message(msg)

class DandelionTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 3
        self.extra_args = []
        for i in range(self.num_nodes):
            # arg: -dandelionembargo pins the embargo so the waits below are deterministic. With the
            # randomised BIP156 timer (10s + Poisson(mean 20s)) the original test raced its own
            # sleeps and carried a 5-attempt retry loop to hide it. -dandelionfluff=0 stops any hop
            # in the 0->1->2->0 cycle from fluffing the transaction early and relaying it back to
            # node0 as an ordinary transaction before node0's own embargo lifts; each node still
            # fluffs its stempool copy unconditionally at embargo expiry. -debug=dandelion makes the
            # stem-send and fluff log lines the storm regression guard counts.
            self.extra_args.append(["-dandelion=1",
                                    "-dandelionembargo={}".format(EMBARGO_SECONDS),
                                    "-dandelionfluff=0",
                                    "-debug=dandelion"])
    
    def add_options(self, parser):
        self.add_wallet_options(parser)
    
    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def setup_network(self):
        self.setup_nodes()
        # Tests 1,2,3: 0 --> 1 --> 2 --> 0
        self.connect_nodes(0, 1)
        self.connect_nodes(1, 2)
        self.connect_nodes(2, 0)

        # Use default wallet functionality (no need to create separate wallets for this test)
        pass

    def run_test(self):
        # Convenience variables
        node0, node1, node2 = self.nodes
        # Use default wallet functionality
        w0 = node0  # Use node0 directly as wallet
        w1 = node0  # All nodes can use their default wallet
        w2 = node2  # Use node2 for receiving

        # Setup TestP2PConns
        test_node0 = node0.add_p2p_connection(TestP2PConn())

        # Start networking thread
        test_node0.wait_for_verack()

        # Get out of Initial Block Download (IBD)
        for node in self.nodes:
            self.generatetoaddress(node, 1, w0.getnewaddress(), sync_fun=self.no_op)

        # Generate funds for node0
        self.generate(node0, COINBASE_MATURITY_2 + 1)

        # arg: with no stem destination BroadcastTransaction still embargoes the transaction but
        # pushes it to no peer; it stays in the stempool and fluffs when its embargo timer expires
        # (node/transaction.cpp). test_relay_is_bounded() needs node0's own stem send to have
        # happened, and that needs a destination. node1, the peer node0 dialled, took node0's
        # free destination slot as it connected, but until node1 answers the discovery probe
        # node0 would send it an ordinary transaction, which ends the stem at the first hop.
        # So wait for node0 to mark node1 Dandelion-capable.
        self.log.info('Waiting for node0 to mark its stem destination Dandelion-capable...')
        node1_ids = [p['id'] for p in node0.getpeerinfo() if p['connection_type'] == 'manual']
        assert_equal(len(node1_ids), 1)
        capable_line = 'Peer {} requested Dandelion discovery hash, marking as Dandelion-capable'.format(node1_ids[0])
        def destination_is_capable():
            with open(node0.debug_log_path, encoding='utf-8', errors='replace') as dl:
                return capable_line in dl.read()
        self.wait_until(destination_is_capable, timeout=90)
        assert node0.getnetworkinfo()['dandelion']['stemming'], 'node0 has no stem destination'

        # arg: the DANDELIONTX handler relays a stem transaction only on first acceptance, and a
        # transaction already in this node's stempool (its own origination, or the copy that
        # travels 0->1->2->0 back to node0) is skipped without re-relaying. The cycle therefore
        # does not re-roll the fluff die on node0, so node0's copy stays embargoed for the full
        # -dandelionembargo below and the waits are deterministic. test_relay_is_bounded() at the
        # end pins that the storm is gone.
        self.log.info('Starting tests...')

        # Test 1: resistance to active probing -- an embargoed transaction must not be served.
        test_node0.message_count['notfound'] = 0
        node0_txid = node0.sendtoaddress(node2.getnewaddress(), 1.0)
        node0_tx = tx_from_hex(node0.gettransaction(node0_txid)['hex'])
        test_node0.send_dandeliontx_getdata(node0_tx.calc_sha256(True))
        test_node0.sync_with_ping()
        assert_equal(test_node0.message_count['notfound'], 1)
        self.log.info('Success: resistance to active probing')

        # Test 2: loop behaviour -- still embargoed a few seconds later.
        test_node0.message_count['notfound'] = 0
        time.sleep(5)
        test_node0.send_dandeliontx_getdata(node0_tx.calc_sha256(True))
        test_node0.sync_with_ping()
        assert_equal(test_node0.message_count['notfound'], 1)
        self.log.info('Success: loop behavior')

        # Test 3: resistance to black holes -- once the embargo lifts the transaction must not be
        # lost. It fluffs into node0's mempool (observed below; the node checks every second) and
        # from there propagates as an ordinary transaction, so the probe learns it through normal
        # relay like any peer -- node0 announces it and the probe fetches it. This is the
        # black-hole-resistance property: the stemmed tx becomes publicly available after the
        # embargo. (A Dandelion getdata from this same non-destination probe still yields notfound,
        # since serving it over the stem would leak the origin -- that channel is tested in 1-2.)
        test_node0.message_count['tx'] = 0
        self.wait_until(lambda: node0_txid in node0.getrawmempool(), timeout=EMBARGO_SECONDS + 30)
        self.wait_until(lambda: test_node0.message_count['tx'] >= 1, timeout=30)
        self.log.info('Success: resistance to black holes')

        self.test_relay_is_bounded(node0, node0_txid)

    def test_relay_is_bounded(self, node0, txid):
        # Regression guard for the relay storm: in this 0->1->2->0 cycle one transaction once
        # produced 43,561 RelayDandelionTransaction calls and 3,928 fluff decisions on node0.
        # With relay-once, node0 originates (it does not relay its own transaction) and skips the
        # copy that returns around the cycle because it is already in its stempool, so it makes a
        # single-digit number of stem sends and fluff rolls, not thousands.
        with open(node0.debug_log_path, encoding='utf-8', errors='replace') as dl:
            log = dl.read()
        short = txid[:16]
        # The counted line is the queue event in PushDandelionInventory, which every stem
        # handoff passes through: the origination push logs it exactly once, and each relay
        # re-send of the storm logged it again. The relay-path line ("Queued dandelion stem
        # transaction") is NOT counted -- node0 originates this transaction and, with
        # relay-once, never takes the relay path for it, so that count is zero when healthy.
        stem_sends = log.count('Queued Dandelion transaction {}'.format(short))
        fluff_rolls = log.count('Dandelion fluff: {}'.format(short))
        self.log.info('node0 stem sends={}, fluff rolls={} for {} (was 43,561 / 3,928)'.format(
            stem_sends, fluff_rolls, short))
        # Anchor the oracle: node0 originates the transaction with a destination attached, so
        # its handoff logs the counted line exactly once. If that line is ever reworded, this
        # fails here instead of the storm bounds passing on a count of zero.
        assert stem_sends >= 1, 'no stem sends counted -- the log line this guard reads has changed'
        assert stem_sends < 10, 'relay storm: {} stem sends'.format(stem_sends)
        assert fluff_rolls < 10, 'relay storm: {} fluff rolls'.format(fluff_rolls)

if __name__ == '__main__':
    DandelionTest().main()
