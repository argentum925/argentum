#!/usr/bin/env python3
# Copyright (c) 2018-2020 The DigiByte Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Test argentumd shutdown.

A long-running RPC (`waitfornewblock`, which blocks until the tip changes or
the RPC server stops) is issued on a second connection while the node is asked
to shut down. The shutdown path must let that call finish and answer it with
the current tip (see waitfornewblock in rpc/blockchain.cpp: its wait predicate
includes `!IsRPCRunning()` and it then returns `latestblock`), rather than
dropping the connection or hanging.

The long call runs in a thread, and Python discards exceptions raised inside a
thread, so its outcome is handed back to the main thread and asserted there --
otherwise no failure of the long call could ever fail this test.
"""

from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, get_rpc_proxy
from threading import Thread

def test_long_call(node, result):
    """Run the blocking call, reporting its outcome to the main thread."""
    try:
        result.append(node.waitfornewblock())
    except Exception as e:  # noqa: BLE001 - reported and re-raised by the main thread
        result.append(e)

class ShutdownTest(DigiByteTestFramework):

    def set_test_params(self):
        self.setup_clean_chain = True
        self.num_nodes = 1
        self.supports_cli = False

    def run_test(self):
        # With a clean chain and no blocks generated, the tip the shutdown must
        # report back is genesis.
        expected_hash = self.nodes[0].getblockhash(0)
        assert_equal(self.nodes[0].getblockcount(), 0)

        node = get_rpc_proxy(self.nodes[0].url, 1, timeout=600, coveragedir=self.nodes[0].coverage_dir)
        # Force connection establishment by executing a dummy command.
        node.getblockcount()
        result = []
        thread = Thread(target=test_long_call, args=(node, result))
        thread.start()
        # Wait until the server is executing the above `waitfornewblock`.
        self.wait_until(lambda: len(self.nodes[0].getrpcinfo()['active_commands']) == 2)
        # Wait 1 second after requesting shutdown but not before the `stop` call
        # finishes. This is to ensure event loop waits for current connections
        # to close.
        self.stop_node(0, wait=1000)

        # The shutdown must have released the blocking call ...
        thread.join(timeout=60)
        assert not thread.is_alive(), "waitfornewblock did not return when the node shut down"
        assert_equal(len(result), 1)
        block = result[0]
        # ... without dropping the connection or erroring ...
        if isinstance(block, Exception):
            raise AssertionError(f"waitfornewblock failed during shutdown: {block!r}")
        # ... and must have answered it with the current tip.
        assert_equal(block['height'], 0)
        assert_equal(block['hash'], expected_hash)

if __name__ == '__main__':
    ShutdownTest().main()
