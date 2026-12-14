#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""arg: NODE_WITNESS peer-selection gate on SegWit activation.

argentum activates SegWit by BIP9 miner signalling on a network whose existing
(v14 / pre-witness) peers never advertise NODE_WITNESS. GetDesirableServiceFlags
(protocol.cpp) therefore demands NODE_WITNESS of automatic outbound peers ONLY
once SegWit is active: UpdatedBlockTip (net_processing.cpp) refreshes the cache
via SetSegwitActiveCache(DeploymentActiveAt(tip, SEGWIT)), and the VERSION
handshake disconnects outbound peers that lack the desirable service bits
("does not offer the expected services"). Inbound and manual connections are
exempt (ExpectServicesFromConn: INBOUND/MANUAL/FEELER never expect services;
addconnection-based test outbounds are real OUTBOUND_FULL_RELAY, not manual).

Coverage (single node, restarted between configurations):
  1. SegWit active (regtest default ALWAYS_ACTIVE): a witness-less outbound
     peer is disconnected at VERSION with the expected-services log line;
     a NODE_NETWORK|NODE_WITNESS outbound peer stays.
  2. SegWit parked inactive (-vbparams=segwit:-2:0): a witness-less
     outbound-full-relay peer completes the handshake and stays connected
     (the v14-compat behavior the gate preserves pre-activation).
  3. An INBOUND witness-less peer stays connected in BOTH configurations.
  4. Live flip (-vbparams=segwit:0:<no_timeout>, real BIP9 walk): witness-less
     outbound peers are acceptable through the last LOCKED_IN tip (the cache is
     DeploymentActiveAt, i.e. at-tip, while getdeploymentinfo "active" is
     next-block DeploymentActiveAfter -- the boundary block proves the
     distinction), and a NEW witness-less outbound peer is rejected once the
     first ACTIVE block connects. The gate is evaluated at handshake only, so
     nothing is asserted about pre-existing peers after the flip.

Phase order runs the always-active configuration FIRST: blocks connected under
it carry the witness-validation flag, so the later restarts (never-active, then
a staged walk whose activation lies above the tip) never trip init's
"witness data ... requires validation / restart with -reindex" check. The
reverse order (never-active first, then always-active) aborts at init.

The gate cache has two writers: UpdatedBlockTip, which fires when a block is
connected, and the init-time seed (init.cpp) that primes it from the loaded
tip before the first peer handshake -- so a node restarting on an
already-active chain demands NODE_WITNESS from its very first outbound peer.
Both writers are covered: the restart-window phase probes the seed by
restarting and asserting the gate BEFORE any block connects; every other
phase mines one block after (re)start so its assertions read the
UpdatedBlockTip path.
"""

from test_framework.address import ADDRESS_BCRT1_UNSPENDABLE
from test_framework.messages import NODE_NETWORK, NODE_WITNESS
from test_framework.p2p import P2PInterface
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal

NO_TIMEOUT = 9223372036854775807
VBPARAMS_STAGED = f"-vbparams=segwit:0:{NO_TIMEOUT}"
VBPARAMS_NEVER = "-vbparams=segwit:-2:0"
# BIP9 on regtest: window 144, segwit per-deployment threshold 137 (95%). With
# the miner auto-signalling every block: DEFINED [0,144) -> STARTED [144,288)
# -> LOCKED_IN [288,432) -> ACTIVE for block 432 onward.
ACTIVATION_HEIGHT = 432

# net_processing VERSION handler: offered = NODE_NETWORK (0x01), expected =
# GetDesirableServiceFlags(offered) = NODE_NETWORK|NODE_WITNESS (0x09).
EXPECTED_SERVICES_LOG = ("does not offer the expected services "
                         "(00000001 offered, 00000009 expected); disconnecting")


class WitnessServicesGateTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        # Start on the regtest default (segwit ALWAYS_ACTIVE) -- see the phase
        # ordering note in the file docstring.
        self.extra_args = [[]]

    def segwit_info(self):
        return self.nodes[0].getdeploymentinfo()["deployments"]["segwit"]

    def mine_one(self):
        # Force an UpdatedBlockTip so the gate cache reflects the current
        # deployment state through that writer. (The other writer, the init
        # seed, is probed by the restart-window phase, which deliberately
        # does NOT mine.)
        self.generatetoaddress(self.nodes[0], 1, ADDRESS_BCRT1_UNSPENDABLE)

    def connect_outbound(self, p2p_idx, services):
        # wait_for_verack=True: the services check runs at the top of VERSION
        # processing, before the node sends verack, so a completed handshake
        # proves the gate let the peer through.
        peer = self.nodes[0].add_outbound_p2p_connection(
            P2PInterface(), p2p_idx=p2p_idx,
            connection_type="outbound-full-relay", services=services)
        peer.sync_with_ping()
        assert peer.is_connected
        return peer

    def assert_outbound_rejected(self, p2p_idx):
        # The node connects, exchanges VERSIONs and drops us within
        # milliseconds, racing add_outbound_p2p_connection's unconditional
        # wait_for_connect() (is_connected can already be False again by the
        # time it polls). Drive the connection manually and wait on message
        # counts instead, like the framework's own feeler path.
        node = self.nodes[0]
        peer = P2PInterface()
        # arg: a peer opened by hand: the test node's helpers, which set this flag, are not used
        peer.p2p_connected_to_node = False

        def addconnection_callback(address, port):
            node.addconnection(f"{address}:{port}", "outbound-full-relay", v2transport=False)

        with node.assert_debug_log([EXPECTED_SERVICES_LOG], timeout=10):
            peer.peer_accept_connection(
                connect_cb=addconnection_callback, connect_id=p2p_idx + 1,
                net=node.chain, timeout_factor=node.timeout_factor,
                supports_v2_p2p=False, reconnect=False,
                services=NODE_NETWORK)()
            # The node always pushes its own VERSION first, so receiving it
            # proves the connection was made; the gate then rejects ours.
            peer.wait_until(lambda: peer.message_count["version"] == 1,
                            check_connected=False)
            peer.wait_until(lambda: not peer.is_connected,
                            check_connected=False)

    def connect_inbound_witnessless(self):
        peer = self.nodes[0].add_p2p_connection(
            P2PInterface(), services=NODE_NETWORK)
        peer.sync_with_ping()
        assert peer.is_connected
        return peer

    def run_test(self):
        node = self.nodes[0]

        self.log.info("SegWit active (regtest default): witness-less outbound "
                      "peer is disconnected at VERSION")
        self.mine_one()  # height 1: cache computed from a real tip update
        info = self.segwit_info()
        assert_equal(info["active"], True)
        assert_equal(info["bip9"]["status"], "active")
        self.assert_outbound_rejected(0)
        self.log.info("SegWit active: NODE_NETWORK|NODE_WITNESS outbound "
                      "peer stays")
        witness_outbound = self.connect_outbound(1, NODE_NETWORK | NODE_WITNESS)
        self.log.info("SegWit active: inbound witness-less peer stays "
                      "(inbound exemption)")
        inbound = self.connect_inbound_witnessless()
        assert witness_outbound.is_connected and inbound.is_connected
        node.disconnect_p2ps()

        self.log.info("Restart window: the init seed closes the gate before "
                      "any block connects")
        # No mine_one() here, deliberately: with no tip change after restart,
        # UpdatedBlockTip has not fired, so a rejection can only come from the
        # init-time seed reading the loaded (segwit-active) tip.
        self.restart_node(0, extra_args=[])
        assert_equal(self.segwit_info()["active"], True)
        self.assert_outbound_rejected(7)

        self.log.info("SegWit inactive (NEVER_ACTIVE): witness-less outbound "
                      "peer is acceptable (v14 compat)")
        self.restart_node(0, extra_args=[VBPARAMS_NEVER])
        # NEVER_ACTIVE deployments are omitted from getdeploymentinfo
        # (DeploymentEnabled gate in rpc/blockchain.cpp).
        assert "segwit" not in node.getdeploymentinfo()["deployments"]
        self.mine_one()  # height 2: refresh the cache after restart
        outbound = self.connect_outbound(2, NODE_NETWORK)
        self.log.info("SegWit inactive: inbound witness-less peer stays")
        inbound = self.connect_inbound_witnessless()
        assert outbound.is_connected and inbound.is_connected
        assert_equal(node.num_test_p2p_connections(), 2)
        node.disconnect_p2ps()

        self.log.info("Live flip: real BIP9 walk from DEFINED to ACTIVE")
        self.restart_node(0, extra_args=[VBPARAMS_STAGED])
        self.mine_one()  # height 3, DEFINED; refresh the cache after restart
        assert_equal(self.segwit_info()["active"], False)
        early_peer = self.connect_outbound(3, NODE_NETWORK)

        self.log.info("Walk to the last LOCKED_IN tip; gate must still be open")
        self.generatetoaddress(
            node, ACTIVATION_HEIGHT - 1 - node.getblockcount(),
            ADDRESS_BCRT1_UNSPENDABLE)
        assert_equal(node.getblockcount(), ACTIVATION_HEIGHT - 1)
        info = self.segwit_info()
        assert_equal(info["bip9"]["status"], "locked_in")
        assert_equal(info["bip9"]["status_next"], "active")
        # RPC "active" is next-block (DeploymentActiveAfter) and is already
        # true here -- but the gate cache is at-tip (DeploymentActiveAt), so a
        # witness-less outbound peer must still be acceptable at this tip.
        assert_equal(info["active"], True)
        self.connect_outbound(4, NODE_NETWORK)
        assert early_peer.is_connected

        self.log.info("Mine the first ACTIVE block: new witness-less outbound "
                      "peers are now rejected")
        self.mine_one()  # UpdatedBlockTip flips the cache
        assert_equal(node.getblockcount(), ACTIVATION_HEIGHT)
        assert_equal(self.segwit_info()["bip9"]["status"], "active")
        self.assert_outbound_rejected(5)
        # Witness-advertising outbound peers are still acceptable post-flip.
        self.connect_outbound(6, NODE_NETWORK | NODE_WITNESS)


if __name__ == '__main__':
    WitnessServicesGateTest().main()
