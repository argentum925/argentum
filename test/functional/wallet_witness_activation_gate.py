#!/usr/bin/env python3
# Copyright (c) 2026 The Argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""arg: witness address-type activation gate.

argentum activates SegWit by BIP9 miner signaling, so before the deployment is
ACTIVE a witness output is anyone-can-spend. The wallet must therefore refuse to
hand out P2SH-SegWit / Bech32 (and Bech32m) receive AND change addresses until
activation, and only vend legacy -- otherwise a deposit to such an address is
stealable. Once SegWit activates the gate auto-clears.

Regtest normally has SegWit always active, so this test stages the deployment
with -vbparams=segwit:0:<no_timeout> and walks the real BIP9 ladder:
DEFINED [0,144) -> STARTED [144,288) (miner auto-signals bit 3) -> LOCKED_IN
[288,432) -> ACTIVE for block 432. The wallet gate reads next-block semantics
(isSegwitActive = DeploymentActiveAfter(tip)), so it must keep refusing up to
and including tip 430 (the next block, 431, is still LOCKED_IN -- an output
mined there would be anyone-can-spend) and flip exactly at tip 431, where any
transaction it funds can only ever confirm in block >= 432 under active rules.

node1 additionally sets -addresstype=bech32 to exercise the operator config
path (the sharp edge: a bech32 DEFAULT would poison every deposit
address).

The wallet can still be asked to PAY an external v0 witness address before
activation. That output would be anyone-can-spend, so the node refuses the
payment as nonstandard; the wallet still returns the txid and keeps the
transaction, unconfirmed and not abandoned, as for any send the node does not
take. A second payment to the same address is accepted at the flip and mined in
block 432. The refused one is not dead: the wallet submits it again at each
start and on its resend timer, and once SegWit is active the next of these is
accepted, so a sender who paid again pays twice. The test restarts the node after activation
and requires the refused payment to be mined.

The same holds for an external Taproot (bech32m) address: a v1 witness output is
anyone-can-spend until both SegWit and Taproot are active, so the node refuses the
payment until then. Regtest keeps Taproot always active here, so the refusal
ends at the SegWit flip, and the refused Taproot payment is mined after the same
restart.
"""

from test_framework.descriptors import descsum_create
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal, assert_raises_rpc_error
from test_framework.wallet_util import generate_keypair

NO_TIMEOUT = 9223372036854775807
VBPARAMS = f"-vbparams=segwit:0:{NO_TIMEOUT}"
# BIP9 on regtest: window 144, segwit per-deployment threshold 137 (95%). With
# the miner auto-signalling every block: DEFINED [0,144) -> STARTED [144,288)
# -> LOCKED_IN [288,432) -> ACTIVE for block 432 onward.
ACTIVATION_HEIGHT = 432


class WitnessActivationGateTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser)

    def set_test_params(self):
        self.num_nodes = 2
        self.setup_clean_chain = True
        self.extra_args = [
            [VBPARAMS],
            [VBPARAMS, "-addresstype=bech32"],
        ]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def init_wallet(self, *, node):
        # The inherited init_wallet also imports the deterministic coinbase privkey;
        # we only need a wallet, so just create one.
        self.nodes[node].createwallet(
            wallet_name=self.default_wallet_name,
            descriptors=self.options.descriptors,
            load_on_startup=True)

    def assert_witness_refused(self, node):
        for t in ("bech32", "p2sh-segwit"):
            assert_raises_rpc_error(-12, "SegWit is not active", node.getnewaddress, "", t)
            assert_raises_rpc_error(-12, "SegWit is not active", node.getrawchangeaddress, t)

    def segwit_info(self, node):
        return node.getdeploymentinfo()["deployments"]["segwit"]

    def run_test(self):
        node = self.nodes[0]
        mineto = node.getnewaddress("", "legacy")

        self.log.info("DEFINED: legacy works, witness types refused (receive + change)")
        info = self.segwit_info(node)
        assert_equal(info["active"], False)
        assert_equal(info["bip9"]["status"], "defined")
        node.getnewaddress("", "legacy")     # allowed
        node.getrawchangeaddress("legacy")   # allowed
        self.assert_witness_refused(node)

        self.log.info("Operator -addresstype=bech32 default is refused too (no stealable deposit addr)")
        # node1's wallet default address type is bech32; getnewaddress with no
        # explicit type resolves to that default and must still be refused.
        assert_raises_rpc_error(-12, "SegWit is not active", self.nodes[1].getnewaddress)

        self.log.info("STARTED: signaling underway, per-deployment 95%% threshold live, still refused")
        self.generatetoaddress(node, 200, mineto, 1000000, "sha256d")
        self.sync_all()
        info = self.segwit_info(node)
        assert_equal(info["active"], False)
        assert_equal(info["bip9"]["status"], "started")
        # arg: segwit demands its own 95% supermajority (137/144), not the
        # chain-wide 75% (108/144) -- the per-deployment threshold override.
        assert_equal(info["bip9"]["statistics"]["threshold"], 137)
        assert_equal(info["bip9"]["statistics"]["period"], 144)
        self.assert_witness_refused(node)

        self.log.info("LOCKED_IN (tip %d): next block still LOCKED_IN -- must still refuse" % (ACTIVATION_HEIGHT - 2))
        self.generatetoaddress(node, ACTIVATION_HEIGHT - 2 - 200, mineto, 1000000, "sha256d")
        self.sync_all()
        assert_equal(node.getblockcount(), ACTIVATION_HEIGHT - 2)
        info = self.segwit_info(node)
        assert_equal(info["active"], False)
        assert_equal(info["bip9"]["status"], "locked_in")
        assert_equal(info["bip9"]["status_next"], "locked_in")
        self.assert_witness_refused(node)
        assert_raises_rpc_error(-12, "SegWit is not active", self.nodes[1].getnewaddress)

        self.log.info("LOCKED_IN: the node refuses a payment to an external P2WPKH address; the wallet keeps it")
        _, pubkey = generate_keypair()
        external = node.deriveaddresses(descsum_create(f"wpkh({pubkey.hex()})"))[0]
        with node.assert_debug_log(["Transaction cannot be broadcast immediately, scriptpubkey"]):
            refused = node.sendtoaddress(external, 1)
        assert refused not in node.getrawmempool()
        assert_equal(node.gettransaction(refused)["confirmations"], 0)

        self.log.info("LOCKED_IN: the node refuses a payment to an external Taproot address too; the wallet keeps it")
        _, tr_pubkey = generate_keypair()
        external_tr = node.deriveaddresses(descsum_create(f"tr({tr_pubkey[1:].hex()})"))[0]
        assert external_tr.startswith("agrt1p"), f"expected a regtest bech32m address (agrt1p...), got {external_tr}"
        with node.assert_debug_log(["Transaction cannot be broadcast immediately, scriptpubkey"]):
            refused_tr = node.sendtoaddress(external_tr, 1)
        assert refused_tr not in node.getrawmempool()
        assert_equal(node.gettransaction(refused_tr)["confirmations"], 0)

        self.log.info("FLIP (tip %d): next block is ACTIVE -- witness types auto-enable" % (ACTIVATION_HEIGHT - 1))
        # isSegwitActive() reads DeploymentActiveAfter(tip): at tip 431 any funded
        # transaction can only confirm in block >= 432, which enforces witness rules,
        # so vending witness addresses becomes safe exactly here.
        self.generatetoaddress(node, 1, mineto, 1000000, "sha256d")
        self.sync_all()
        assert_equal(node.getblockcount(), ACTIVATION_HEIGHT - 1)
        info = self.segwit_info(node)
        assert_equal(info["active"], True)
        assert_equal(info["bip9"]["status"], "locked_in")
        assert_equal(info["bip9"]["status_next"], "active")
        addr = node.getnewaddress("", "bech32")
        assert addr.startswith("agrt1"), f"expected regtest bech32 (agrt1...), got {addr}"
        accepted = node.sendtoaddress(external, 1)
        assert accepted in node.getrawmempool()
        accepted_tr = node.sendtoaddress(external_tr, 1)
        assert accepted_tr in node.getrawmempool()

        self.log.info("ACTIVE (tip %d): deployment fully active, still enabled" % ACTIVATION_HEIGHT)
        self.generatetoaddress(node, 1, mineto, 1000000, "sha256d")
        self.sync_all()
        assert_equal(node.getblockcount(), ACTIVATION_HEIGHT)
        info = self.segwit_info(node)
        assert_equal(info["active"], True)
        assert_equal(info["bip9"]["status"], "active")
        assert_equal(info["bip9"]["since"], ACTIVATION_HEIGHT)
        assert_equal(node.gettransaction(accepted)["confirmations"], 1)
        assert_equal(node.gettransaction(accepted_tr)["confirmations"], 1)
        node.getrawchangeaddress("bech32")      # now allowed
        node.getnewaddress("", "p2sh-segwit")   # now allowed
        self.nodes[1].getnewaddress()           # operator bech32 default now allowed

        self.log.info("ACTIVE: a restart resubmits the payments refused at LOCKED_IN, and now they go in")
        for txid in (refused, refused_tr):
            assert_equal(node.gettransaction(txid)["confirmations"], 0)
            assert txid not in node.getrawmempool()
        self.restart_node(0)
        self.wait_until(lambda: refused in node.getrawmempool() and refused_tr in node.getrawmempool(), timeout=30)
        self.generatetoaddress(node, 1, mineto, 1000000, "sha256d", sync_fun=self.no_op)
        assert_equal(node.gettransaction(refused)["confirmations"], 1)
        assert_equal(node.gettransaction(refused_tr)["confirmations"], 1)


if __name__ == "__main__":
    WitnessActivationGateTest().main()
