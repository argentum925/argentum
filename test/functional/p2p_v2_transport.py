#!/usr/bin/env python3
# Copyright (c) 2021-present The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""
Test v2 transport
"""
import socket

from test_framework.authproxy import JSONRPCException
from test_framework.messages import MAGIC_BYTES, NODE_P2P_V2
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import (
    assert_equal,
    p2p_port,
    assert_raises_rpc_error
)


class V2TransportTest(DigiByteTestFramework):
    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 5
        self.extra_args = [["-v2transport=1"], ["-v2transport=1"], ["-v2transport=0"], ["-v2transport=0"], ["-v2transport=0"]]

    def run_test(self):
        sending_handshake = "start sending v2 handshake to peer"
        downgrading_to_v1 = "retrying with v1 transport protocol for peer"
        self.disconnect_nodes(0, 1)
        self.disconnect_nodes(1, 2)
        self.disconnect_nodes(2, 3)
        self.disconnect_nodes(3, 4)

        # verify local services
        network_info = self.nodes[2].getnetworkinfo()
        assert_equal(int(network_info["localservices"], 16) & NODE_P2P_V2, 0)
        assert "P2P_V2" not in network_info["localservicesnames"]
        network_info = self.nodes[1].getnetworkinfo()
        assert_equal(int(network_info["localservices"], 16) & NODE_P2P_V2, NODE_P2P_V2)
        assert "P2P_V2" in network_info["localservicesnames"]

        # V2 nodes can sync with V2 nodes
        assert_equal(self.nodes[0].getblockcount(), 0)
        assert_equal(self.nodes[1].getblockcount(), 0)
        with self.nodes[0].assert_debug_log(expected_msgs=[sending_handshake],
                                            unexpected_msgs=[downgrading_to_v1]):
            self.connect_nodes(0, 1, peer_advertises_v2=True)
        self.generate(self.nodes[0], 5, sync_fun=lambda: self.sync_all(self.nodes[0:2]))
        assert_equal(self.nodes[1].getblockcount(), 5)
        # verify there is a v2 connection between node 0 and 1
        node_0_info = self.nodes[0].getpeerinfo()
        node_1_info = self.nodes[1].getpeerinfo()
        assert_equal(len(node_0_info), 1)
        assert_equal(len(node_1_info), 1)
        assert_equal(node_0_info[0]["transport_protocol_type"], "v2")
        assert_equal(node_1_info[0]["transport_protocol_type"], "v2")
        assert_equal(len(node_0_info[0]["session_id"]), 64)
        assert_equal(len(node_1_info[0]["session_id"]), 64)
        assert_equal(node_0_info[0]["session_id"], node_1_info[0]["session_id"])

        # V1 nodes can sync with each other
        assert_equal(self.nodes[2].getblockcount(), 0)
        assert_equal(self.nodes[3].getblockcount(), 0)

        # addnode rpc error when v2transport requested but not enabled
        ip_port = "127.0.0.1:{}".format(p2p_port(3))
        assert_raises_rpc_error(-8, "Error: v2transport requested but not enabled (see -v2transport)", self.nodes[2].addnode, node=ip_port, command='add', v2transport=True)

        with self.nodes[2].assert_debug_log(expected_msgs=[],
                                            unexpected_msgs=[sending_handshake, downgrading_to_v1]):
            self.connect_nodes(2, 3, peer_advertises_v2=False)
        self.generate(self.nodes[2], 8, sync_fun=lambda: self.sync_all(self.nodes[2:4]))
        assert_equal(self.nodes[3].getblockcount(), 8)
        assert self.nodes[0].getbestblockhash() != self.nodes[2].getbestblockhash()
        # verify there is a v1 connection between node 2 and 3
        node_2_info = self.nodes[2].getpeerinfo()
        node_3_info = self.nodes[3].getpeerinfo()
        assert_equal(len(node_2_info), 1)
        assert_equal(len(node_3_info), 1)
        assert_equal(node_2_info[0]["transport_protocol_type"], "v1")
        assert_equal(node_3_info[0]["transport_protocol_type"], "v1")
        assert_equal(len(node_2_info[0]["session_id"]), 0)
        assert_equal(len(node_3_info[0]["session_id"]), 0)

        # V1 nodes can sync with V2 nodes
        self.disconnect_nodes(0, 1)
        self.disconnect_nodes(2, 3)
        with self.nodes[2].assert_debug_log(expected_msgs=[],
                                            unexpected_msgs=[sending_handshake, downgrading_to_v1]):
            self.connect_nodes(2, 1, peer_advertises_v2=False) # cannot enable v2 on v1 node
        self.sync_all(self.nodes[1:3])
        assert_equal(self.nodes[1].getblockcount(), 8)
        assert self.nodes[0].getbestblockhash() != self.nodes[1].getbestblockhash()
        # verify there is a v1 connection between node 1 and 2
        node_1_info = self.nodes[1].getpeerinfo()
        node_2_info = self.nodes[2].getpeerinfo()
        assert_equal(len(node_1_info), 1)
        assert_equal(len(node_2_info), 1)
        assert_equal(node_1_info[0]["transport_protocol_type"], "v1")
        assert_equal(node_2_info[0]["transport_protocol_type"], "v1")
        assert_equal(len(node_1_info[0]["session_id"]), 0)
        assert_equal(len(node_2_info[0]["session_id"]), 0)

        # V2 nodes can sync with V1 nodes
        self.disconnect_nodes(1, 2)
        with self.nodes[0].assert_debug_log(expected_msgs=[],
                                            unexpected_msgs=[sending_handshake, downgrading_to_v1]):
            self.connect_nodes(0, 3, peer_advertises_v2=False)
        self.sync_all([self.nodes[0], self.nodes[3]])
        assert_equal(self.nodes[0].getblockcount(), 8)
        # verify there is a v1 connection between node 0 and 3
        node_0_info = self.nodes[0].getpeerinfo()
        node_3_info = self.nodes[3].getpeerinfo()
        assert_equal(len(node_0_info), 1)
        assert_equal(len(node_3_info), 1)
        assert_equal(node_0_info[0]["transport_protocol_type"], "v1")
        assert_equal(node_3_info[0]["transport_protocol_type"], "v1")
        assert_equal(len(node_0_info[0]["session_id"]), 0)
        assert_equal(len(node_3_info[0]["session_id"]), 0)

        # V2 node mines another block and everyone gets it
        self.connect_nodes(0, 1, peer_advertises_v2=True)
        self.connect_nodes(1, 2, peer_advertises_v2=False)
        self.generate(self.nodes[1], 1, sync_fun=lambda: self.sync_all(self.nodes[0:4]))
        assert_equal(self.nodes[0].getblockcount(), 9) # sync_all() verifies tip hashes match

        # V1 node mines another block and everyone gets it
        self.generate(self.nodes[3], 2, sync_fun=lambda: self.sync_all(self.nodes[0:4]))
        assert_equal(self.nodes[2].getblockcount(), 11) # sync_all() verifies tip hashes match

        assert_equal(self.nodes[4].getblockcount(), 0)
        # Peer 4 is v1 p2p, but is falsely advertised as v2.
        with self.nodes[1].assert_debug_log(expected_msgs=[sending_handshake, downgrading_to_v1]):
            self.connect_nodes(1, 4, peer_advertises_v2=True)
        self.sync_all()
        assert_equal(self.nodes[4].getblockcount(), 11)

        # Check v1 prefix detection
        V1_PREFIX = MAGIC_BYTES["regtest"] + b"version\x00\x00\x00\x00\x00"
        assert_equal(len(V1_PREFIX), 16)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            with self.nodes[0].wait_for_new_peer():
                s.connect(("127.0.0.1", p2p_port(0)))
            s.sendall(V1_PREFIX[:-1])
            assert_equal(self.nodes[0].getpeerinfo()[-1]["transport_protocol_type"], "detecting")
            s.sendall(bytes([V1_PREFIX[-1]]))  # send out last prefix byte
            self.wait_until(lambda: self.nodes[0].getpeerinfo()[-1]["transport_protocol_type"] == "v1")

        # Check wrong network prefix detection (hits if the next 12 bytes correspond to a v1 version message)
        # arg: the framework's MAGIC_BYTES["signet"] is currently overridden to the regtest magic
        # (fa bf b5 db), which would MATCH node 0's own regtest MessageStart and be (mis)detected as a
        # v1-prefix match instead of a wrong-network peer. Use Argentum's actual signet magic
        # (0a 03 cf 40, derived from the standard signet challenge) so the first 4 bytes differ from
        # the regtest magic, exercising the "V1 peer with wrong MessageStart" path as intended.
        signet_magic = b"\x0a\x03\xcf\x40"
        assert signet_magic != MAGIC_BYTES["regtest"]
        wrong_network_magic_prefix = signet_magic + V1_PREFIX[4:]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            with self.nodes[0].wait_for_new_peer():
                s.connect(("127.0.0.1", p2p_port(0)))
            with self.nodes[0].assert_debug_log(["V2 transport error: V1 peer with wrong MessageStart"]):
                s.sendall(wrong_network_magic_prefix + b"somepayload")

        # Check detection of missing garbage terminator (hits after fixed amount of data if terminator never matches garbage)
        MAX_KEY_GARB_AND_GARBTERM_LEN = 64 + 4095 + 16
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            with self.nodes[0].wait_for_new_peer():
                s.connect(("127.0.0.1", p2p_port(0)))
            s.sendall(b'\x00' * (MAX_KEY_GARB_AND_GARBTERM_LEN - 1))
            self.wait_until(lambda: self.nodes[0].getpeerinfo()[-1]["bytesrecv"] == MAX_KEY_GARB_AND_GARBTERM_LEN - 1)
            with self.nodes[0].assert_debug_log(["V2 transport error: missing garbage terminator"]):
                peer_id = self.nodes[0].getpeerinfo()[-1]["id"]
                s.sendall(b'\x00')  # send out last byte
                # should disconnect immediately
                self.wait_until(lambda: not peer_id in [p["id"] for p in self.nodes[0].getpeerinfo()])

        self.test_manual_connections_follow_v2transport()

    # arg: added coverage, not in Bitcoin Core. Core made this change in PRs 29058 and 29239; its functional
    # tests reach the addnode RPC default only through connect_nodes, and do not check -addnode, -connect,
    # -seednode or the v1 retry. Every manual way to open a link must follow the connecting node's own
    # -v2transport setting: v2 when it is on, with a v1 retry when the peer is v1 only, and v1 when it is off.
    def disconnect_all(self):
        for node in self.nodes:
            for peer in node.getpeerinfo():
                try:
                    node.disconnectnode(nodeid=peer["id"])
                except JSONRPCException:
                    pass  # already gone
        for node in self.nodes:
            self.wait_until(lambda: len(node.getpeerinfo()) == 0)

    def wait_for_link(self, a, b):
        """Wait until nodes a and b each have exactly one peer that completed the version handshake."""
        for n in (a, b):
            self.wait_until(lambda: len(self.nodes[n].getpeerinfo()) == 1 and self.nodes[n].getpeerinfo()[0]["version"] != 0)
        return self.nodes[a].getpeerinfo()[0], self.nodes[b].getpeerinfo()[0]

    def assert_link(self, a, b, transport, conn_type="manual"):
        out_peer, in_peer = self.wait_for_link(a, b)
        assert_equal(out_peer["inbound"], False)
        assert_equal(out_peer["connection_type"], conn_type)
        assert_equal(out_peer["transport_protocol_type"], transport)
        assert_equal(in_peer["transport_protocol_type"], transport)

    def test_manual_connections_follow_v2transport(self):
        sending_handshake = "start sending v2 handshake to peer"
        downgrading_to_v1 = "retrying with v1 transport protocol for peer"
        v2_args = ["-v2transport=1"]
        v1_args = ["-v2transport=0"]
        ip_port_1 = "127.0.0.1:{}".format(p2p_port(1))  # node 1 runs -v2transport=1
        ip_port_3 = "127.0.0.1:{}".format(p2p_port(3))  # node 3 runs -v2transport=0
        self.disconnect_all()

        self.log.info("addnode onetry without the v2transport argument uses v2 when -v2transport=1")
        self.nodes[0].addnode(node=ip_port_1, command="onetry")
        self.assert_link(0, 1, "v2")
        self.disconnect_all()

        self.log.info("addnode add without the v2transport argument uses v2 when -v2transport=1")
        self.nodes[0].addnode(node=ip_port_1, command="add")
        self.assert_link(0, 1, "v2")
        self.nodes[0].addnode(node=ip_port_1, command="remove")
        self.disconnect_all()

        self.log.info("-addnode uses v2 when -v2transport=1")
        self.restart_node(0, extra_args=v2_args + [f"-addnode={ip_port_1}"])
        self.assert_link(0, 1, "v2")

        self.log.info("-connect uses v2 when -v2transport=1")
        self.restart_node(0, extra_args=v2_args + [f"-connect={ip_port_1}"])
        self.assert_link(0, 1, "v2")

        self.log.info("-seednode (address fetch) uses v2 when -v2transport=1")
        # The framework's connect=0 stops the thread that opens address-fetch links, so drop it for this start.
        conf = self.nodes[0].digibyteconf
        conf_text = conf.read_text(encoding="utf8")
        assert "connect=0\n" in conf_text
        conf.write_text(conf_text.replace("connect=0\n", ""), encoding="utf8")
        self.restart_node(0, extra_args=v2_args + [f"-seednode={ip_port_1}"])
        self.assert_link(0, 1, "v2", conn_type="addr-fetch")
        conf.write_text(conf_text, encoding="utf8")

        self.log.info("A v2 manual connection to a v1-only peer retries with v1")
        self.restart_node(0, extra_args=v2_args)
        self.disconnect_all()
        with self.nodes[0].assert_debug_log(expected_msgs=[sending_handshake, downgrading_to_v1], timeout=30):
            self.nodes[0].addnode(node=ip_port_3, command="add")
            self.assert_link(0, 3, "v1")
        self.nodes[0].addnode(node=ip_port_3, command="remove")
        self.disconnect_all()
        with self.nodes[0].assert_debug_log(expected_msgs=[sending_handshake, downgrading_to_v1], timeout=30):
            self.restart_node(0, extra_args=v2_args + [f"-addnode={ip_port_3}"])
            self.assert_link(0, 3, "v1")
        with self.nodes[0].assert_debug_log(expected_msgs=[sending_handshake, downgrading_to_v1], timeout=30):
            self.restart_node(0, extra_args=v2_args + [f"-connect={ip_port_3}"])
            self.assert_link(0, 3, "v1")
        self.restart_node(0, extra_args=v2_args)
        self.disconnect_all()

        self.log.info("Control: an explicit v2transport=false still gives v1")
        self.nodes[0].addnode(node=ip_port_1, command="onetry", v2transport=False)
        self.assert_link(0, 1, "v1")
        self.disconnect_all()

        self.log.info("Control: with -v2transport=0 the connecting node stays on v1, also towards a v2 peer")
        with self.nodes[2].assert_debug_log(expected_msgs=[], unexpected_msgs=[sending_handshake, downgrading_to_v1]):
            self.nodes[2].addnode(node=ip_port_1, command="onetry")
            self.assert_link(2, 1, "v1")
        self.disconnect_all()
        with self.nodes[3].assert_debug_log(expected_msgs=[], unexpected_msgs=[sending_handshake, downgrading_to_v1]):
            self.restart_node(3, extra_args=v1_args + [f"-addnode={ip_port_1}"])
            self.assert_link(3, 1, "v1")


if __name__ == '__main__':
    V2TransportTest().main()
