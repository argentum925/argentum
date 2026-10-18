#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Wire-level tests for the Dandelion++ stem path.

Stem transactions arrive unsolicited and are fully validated, including script
checks, so the handler keeps the reject cache the ordinary transaction path
has. Unlike that path it does not score the sender (case 3). This exercises the
receive path in both directions:

1. ACCEPTANCE -- a valid stem transaction sent to node0 over the wire is
   embargoed, fluffed into node0's mempool, and relayed on to node1.
2. REJECTION (policy) -- a stem transaction conflicting with node0's mempool is
   refused by the stem layer and never relayed. Conflicting is not invalid, so
   the sender is not punished, but a resend is served from the reject cache
   instead of being validated again.
3. REJECTION (consensus) -- a consensus-invalid stem transaction is refused and
   a resend is served from the reject cache, but the sender is not discouraged:
   whether a refused stem transaction gets as far as the checks that would score
   it depends on what the stempool holds (case 3a). The same transaction sent as
   an ordinary transaction still gets the sender scored and disconnected.
3a. NO SCORE ON WHAT THE STEMPOOL HOLDS -- a consensus-invalid stem transaction
   spending a coin the stempool holds a spend of, or an output of a transaction
   only the stempool holds, is refused and the sender kept, as for one spending a
   coin nothing spends or an output of a transaction the node never saw.

The stem relay itself must not amplify. A stem transaction travelling a cycle
arrives at a node it already passed through, and re-relaying on every arrival
turns the cycle into a self-sustaining storm that also re-rolls the fluff
probability until the embargo governs nothing. Delivery does not depend on
re-relaying: every hop that accepts a stem transaction sets its own embargo and
fluffs at expiry if the stem dies. So:

4. RELAY-ONCE (wire) -- the same stem transaction received repeatedly is
   forwarded to the stem destination exactly once.
5. PUSH-ONCE (origination) -- a locally submitted transaction is handed to the
   stem destination exactly once, not once per embargo-scheduler tick, and still
   fluffs when its embargo expires.
6. NO RE-ROUTE -- if the stem destination disconnects while the transaction is
   embargoed, it is not handed to a remaining destination. Only a transaction
   this node originated could be re-routed, so doing it would mark the surviving
   edge's arrivals as ours; the transaction fluffs at expiry instead.

Cases 4-6 pin exact message counts, so they run with -dandelionfluff=0 (no
probabilistic stem->fluff transition) and a fixed -dandelionembargo.
"""

import copy
import time
from decimal import Decimal

from test_framework.messages import CInv, COIN, MSG_TX, msg_dandeliontx, msg_getdata, msg_inv, msg_tx
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet

FEE = Decimal("0.00070000")

# protocol.h: MSG_DANDELION_TX
MSG_DANDELION_TX = 6
# protocol.h: MSG_WITNESS_FLAG (1 << 30); wtxid-relay peers see the witness variant.
MSG_WITNESS_FLAG = 1 << 30
# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
# Must match -dandelionembargo below; case 5 waits out a full embargo.
EMBARGO_SECONDS = 25
# What CountingDandelionPeer.forms() reports for a transaction that never reached the peer.
NO_FORMS = {"dandeliontx": 0, "tx": 0, "inv": 0}
# -dandelionpublishdelay for the last case, in milliseconds: how long node0's embargo pass is held between ending an
# expired embargo and publishing the transaction. The case acts and reads inside the hold, about 2.5 s of work, so the
# hold leaves room for a loaded host.
PUBLISH_DELAY_MS = 15000
# The lines CheckDandelionEmbargoes writes at the start and at the end of that hold.
HOLD_START = "CheckDandelionEmbargoes: -dandelionpublishdelay hold start"
HOLD_END = "CheckDandelionEmbargoes: -dandelionpublishdelay hold end"


class CountingDandelionPeer(P2PInterface):
    """A Dandelion-capable peer that counts every stem transaction pushed to it.

    The node forwards a stem transaction by pushing the full DANDELIONTX and nothing
    else; it sends no inv for it. The only dandelion inv it sends is the discovery hash,
    which request_dandelion_discovery already answers, so the mock drops dandelion
    announcements instead of requesting them. The count is therefore the number of
    UNSOLICITED stem forwards, which is what the relay-once fix bounds.

    A transaction can reach a peer in two other forms. The node pushes it as an ordinary
    tx to a stem destination that has not answered the discovery probe, and it names it
    in an inv once it is public. Both are counted too, so a check made with forms() that
    a transaction never reached this peer covers every form, not only the DANDELIONTX.
    """

    def __init__(self):
        super().__init__()
        self.dandelion_txs = {}
        self.plain_txs = {}
        self.announced = {}

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION_TX, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_inv(self, message):
        # Base P2PInterface auto-getdata's every announcement. Drop the dandelion ones -- the
        # node's only one is the discovery hash, which request_dandelion_discovery already
        # answers; request anything else exactly as the base class would.
        want = msg_getdata()
        for i in message.inv:
            # Counted first, whatever the type: an inv names a transaction by txid or by wtxid.
            self.announced[i.hash] = self.announced.get(i.hash, 0) + 1
            if i.type != 0 and (i.type & ~MSG_WITNESS_FLAG) != MSG_DANDELION_TX:
                want.inv.append(i)
        if want.inv:
            self.send_message(want)

    def on_dandeliontx(self, message):
        # on_message dispatches with p2p_lock already held; taking it here deadlocks
        # the network thread.
        txid = message.tx.rehash()
        self.dandelion_txs[txid] = self.dandelion_txs.get(txid, 0) + 1

    def on_tx(self, message):
        # Hashed here, not later: every msg_tx the framework deserializes reuses one
        # CTransaction (msg_tx's default argument), so a stored message changes under its reader.
        txid = message.tx.rehash()
        self.plain_txs[txid] = self.plain_txs.get(txid, 0) + 1

    def dandelion_count(self, txid):
        with p2p_lock:
            return self.dandelion_txs.get(txid, 0)

    def forms(self, tx):
        """How many times tx, a MiniWallet transaction, has reached this peer in each form."""
        with p2p_lock:
            hashes = {int(tx["txid"], 16), int(tx["wtxid"], 16)}
            return {"dandeliontx": self.dandelion_txs.get(tx["txid"], 0),
                    "tx": self.plain_txs.get(tx["txid"], 0),
                    "inv": sum(self.announced.get(h, 0) for h in hashes)}


class P2PDandelionDoSTest(DigiByteTestFramework):
    def set_test_params(self):
        self.num_nodes = 2
        # Dandelion is on by default outside regtest; the stem path is how transactions really arrive.
        # The fixed embargo and disabled fluff dice make the relay-count cases exact
        # instead of probabilistic; the rejection cases are indifferent to both.
        self.extra_args = [[
            "-dandelion=1",
            "-dandelionembargo={}".format(EMBARGO_SECONDS),
            "-dandelionfluff=0",
            "-debug=mempool",
            "-debug=mempoolrej",
            "-debug=dandelion",
            "-debug=net",
        ]] * 2

    def run_test(self):
        node0, node1 = self.nodes
        self.wallet = MiniWallet(node0)
        self.generate(self.wallet, 120)

        self.test_wire_acceptance(node0, node1)
        self.test_conflict_refused(node0)
        self.test_refusal_does_not_reveal_a_held_spend(node0)
        self.test_consensus_invalid_not_discouraged(node0)
        self.test_consensus_invalid_child_of_mempool_parent_not_discouraged(node0)
        self.test_valid_stem_child_of_mempool_parent_accepted(node0)
        self.test_witness_stripped_rejection_is_not_cached(node0)
        self.test_embargo_is_not_bypassable_by_plain_tx_getdata(node0)

        # The relay-count cases need this test's mocks to be the ONLY stem
        # destinations. node1 dialled node0, so it is an inbound peer here and
        # holds no destination slot; it is detached anyway, and the wait checks
        # that node0 holds no destination before the cases add their own.
        self.disconnect_nodes(0, 1)
        self.wait_until(lambda: not self.stemming(node0), timeout=20)

        self.test_repeat_receipt_relays_once(node0)
        self.test_origination_pushes_once(node0)
        self.test_no_reroute_after_destination_disconnect(node0)
        self.test_relayed_tx_is_not_rerouted_to_a_second_edge(node0)
        self.test_resend_is_not_handed_to_a_second_destination(node0)
        self.test_resend_after_no_destination_is_not_handed_on(node0)
        # Last two: the first restarts node0 with the test-only -dandelionpublishdelay, which holds every expiry fluff
        # after it, and the second runs inside such a hold.
        self.test_resend_during_publish_is_not_handed_to_a_second_destination(node0)
        self.test_relay_during_publish_stays_in_the_stempool(node0)

    def log_has(self, node, needle):
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as dl:
            return needle in dl.read()

    def log_index(self, node, needle, start):
        """Byte offset of the first needle at or after byte offset start in node's debug log, or -1."""
        with open(node.debug_log_path, "rb") as dl:
            dl.seek(start)
            found = dl.read().find(needle.encode())
        return -1 if found < 0 else start + found

    def stemming(self, node):
        return node.getnetworkinfo()["dandelion"]["stemming"]

    def add_stem_destination(self, node, p2p_idx):
        """Attach an outbound Dandelion-capable mock and wait until it can be stemmed to."""
        dest = node.add_outbound_p2p_connection(CountingDandelionPeer(), p2p_idx=p2p_idx)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(lambda: self.stemming(node), timeout=20)
        return dest

    def test_wire_acceptance(self, node0, node1):
        self.log.info("A valid stem transaction is fluffed and relayed to the second node")
        peer = node0.add_p2p_connection(P2PInterface())
        tx = self.wallet.create_self_transfer(fee=FEE)

        peer.send_and_ping(msg_dandeliontx(tx["tx"]))
        self.wait_until(lambda: self.log_has(node0, "accepted {}".format(tx["txid"])), timeout=30)

        # The embargo is the fixed -dandelionembargo (EMBARGO_SECONDS), so allow
        # generous headroom before the transaction is fluffed into the mempool.
        self.wait_until(lambda: tx["txid"] in node0.getrawmempool(), timeout=120)
        # ...and from there it must reach the second node over the wire.
        self.wait_until(lambda: tx["txid"] in node1.getrawmempool(), timeout=60)

        node0.disconnect_p2ps()
        # Confirm it so the next case starts from an empty mempool.
        self.generate(self.wallet, 1)
        assert_equal(node0.getrawmempool(), [])

    def test_conflict_refused(self, node0):
        self.log.info("A stem transaction conflicting with the mempool is refused, not relayed, and not revalidated on resend")
        coin = self.wallet.get_utxo()
        tx_first = self.wallet.create_self_transfer(utxo_to_spend=coin, fee=FEE)
        # A locally submitted transaction is embargoed too, so it reaches the
        # mempool only once its own embargo expires. The conflict below has to be
        # raced against the mempool, not the stempool.
        node0.sendrawtransaction(tx_first["hex"])
        self.wait_until(lambda: tx_first["txid"] in node0.getrawmempool(), timeout=180)

        # Same input, higher fee. On the direct path this is txn-mempool-conflict;
        # first-seen has no replacement.
        tx_conflict = self.wallet.create_self_transfer(utxo_to_spend=coin, fee=2 * FEE)
        peer = node0.add_p2p_connection(P2PInterface())

        with node0.assert_debug_log(expected_msgs=["txn-mempool-conflict"],
                                    unexpected_msgs=["accepted {}".format(tx_conflict["txid"])],
                                    timeout=10):
            peer.send_and_ping(msg_dandeliontx(tx_conflict["tx"]))

        # The reject cache must serve the resend; revalidating is the DoS.
        with node0.assert_debug_log(expected_msgs=["already rejected; not revalidating"], timeout=10):
            peer.send_and_ping(msg_dandeliontx(tx_conflict["tx"]))

        # Conflicting is not invalid, so the sender keeps its connection.
        assert peer.is_connected

        assert tx_first["txid"] in node0.getrawmempool()
        assert tx_conflict["txid"] not in node0.getrawmempool()
        assert_equal(len(node0.getrawmempool()), 1)

        node0.disconnect_p2ps()
        self.generate(self.wallet, 1)
        assert_equal(node0.getrawmempool(), [])

    def overspend(self, coin):
        """A transaction spending coin whose output is worth more than the coin: bad-txns-in-belowout,
        a consensus failure. MiniWallet's outputs are anyone-can-spend, so no signature is invalidated."""
        bad = self.wallet.create_self_transfer(utxo_to_spend=coin)
        bad["tx"].vout[0].nValue = int(coin["value"] * COIN) + COIN
        bad["tx"].rehash()
        return bad["tx"]

    def test_refusal_does_not_reveal_a_held_spend(self, node0):
        self.log.info("A refused stem transaction does not get its sender scored, whether or not the stempool holds what it spends")
        # A peer can build a consensus-invalid stem transaction on any coin it names. Whether the
        # stem accept gets as far as the checks that would score it depends on what the stempool
        # holds: a spend of a coin the stempool already spends stops at the conflict check, and a
        # spend of an output of a transaction only the stempool holds resolves where it would
        # otherwise be missing. Each is sent next to its counterpart on something the stempool does
        # not hold, and the sender must be kept, unscored, in all four.
        held_coin = self.wallet.get_utxo()
        held = self.wallet.create_self_transfer(utxo_to_spend=held_coin, fee=FEE)
        feeder = node0.add_p2p_connection(P2PInterface())
        feeder.send_and_ping(msg_dandeliontx(held["tx"]))
        self.wait_until(lambda: self.log_has(node0, "accepted {}".format(held["txid"])), timeout=30)
        assert held["txid"] not in node0.getrawmempool(), "must still be embargoed, held in the stempool only"

        spy = node0.add_p2p_connection(P2PInterface())
        # A spend of the held coin: refused as a conflict.
        with node0.assert_debug_log(expected_msgs=["txn-mempool-conflict"], unexpected_msgs=["Misbehaving"], timeout=10):
            spy.send_and_ping(msg_dandeliontx(self.overspend(held_coin)))
        assert spy.is_connected
        # The same construction on a coin nothing spends: refused as invalid.
        with node0.assert_debug_log(expected_msgs=["bad-txns-in-belowout"], unexpected_msgs=["Misbehaving"], timeout=10):
            spy.send_and_ping(msg_dandeliontx(self.overspend(self.wallet.get_utxo())))
        assert spy.is_connected
        # A spend of the held transaction's output: it resolves from the stempool, and is refused as invalid.
        with node0.assert_debug_log(expected_msgs=["bad-txns-in-belowout"], unexpected_msgs=["Misbehaving"], timeout=10):
            spy.send_and_ping(msg_dandeliontx(self.overspend(held["new_utxo"])))
        assert spy.is_connected
        # The same construction on an output of a transaction the node never saw: missing inputs.
        unseen = dict(held["new_utxo"], txid="ab" * 32)
        with node0.assert_debug_log(expected_msgs=["bad-txns-inputs-missingorspent"], unexpected_msgs=["Misbehaving"], timeout=10):
            spy.send_and_ping(msg_dandeliontx(self.overspend(unseen)))
        spy.sync_with_ping()
        assert spy.is_connected
        # All four ran while the held transaction was in the stempool only.
        assert held["txid"] not in node0.getrawmempool(), "fluffed before the probes finished; the stempool legs proved nothing"

        node0.disconnect_p2ps()
        # The held transaction fluffs at expiry; confirm it so the next case starts from an empty mempool.
        self.wait_until(lambda: held["txid"] in node0.getrawmempool(), timeout=2 * EMBARGO_SECONDS)
        self.generate(self.wallet, 1)
        assert_equal(node0.getrawmempool(), [])

    def test_consensus_invalid_not_discouraged(self, node0):
        self.log.info("A consensus-invalid stem transaction is refused and cached, and the sender is not discouraged")
        bad = self.overspend(self.wallet.get_utxo())

        peer = node0.add_p2p_connection(P2PInterface())
        with node0.assert_debug_log(expected_msgs=["bad-txns-in-belowout"], unexpected_msgs=["Misbehaving"], timeout=10):
            peer.send_and_ping(msg_dandeliontx(bad))
        # The reject cache still spares a resend its revalidation.
        with node0.assert_debug_log(expected_msgs=["already rejected; not revalidating"], unexpected_msgs=["Misbehaving"], timeout=10):
            peer.send_and_ping(msg_dandeliontx(bad))
        assert peer.is_connected
        assert bad.hash not in node0.getrawmempool()

        # CONTROL: the ordinary path is unchanged. The same transaction sent as a plain tx is judged
        # invalid and the sender scored and disconnected -- which also shows it is a consensus
        # failure, not a policy refusal that no path would score. The stem reject filter is read
        # only on the stem path, so this resend is validated.
        plain = node0.add_p2p_connection(P2PInterface())
        with node0.assert_debug_log(expected_msgs=["bad-txns-in-belowout", "Misbehaving"], timeout=10):
            plain.send_message(msg_tx(bad))
            plain.wait_for_disconnect()
        node0.disconnect_p2ps()

    def test_consensus_invalid_child_of_mempool_parent_not_discouraged(self, node0):
        self.log.info("A consensus-invalid stem child of a mempool parent is judged invalid, and the sender is not discouraged")
        # The stem accept once resolved inputs against the stempool alone, so a consensus-invalid
        # child of a mempool parent came back missing-inputs instead of invalid. This pins that it is
        # judged invalid (bad-txns-in-belowout), with the sender kept (case 3). The parent is sent as
        # an ordinary transaction; an ordinary accept is mirrored into the stempool too, which keeps
        # the stempool a superset of the mempool. A parent held by the stempool only is case 3a.
        parent = self.wallet.create_self_transfer()
        feeder = node0.add_p2p_connection(P2PInterface())
        feeder.send_and_ping(msg_tx(parent["tx"]))
        assert parent["txid"] in node0.getrawmempool()

        child = self.overspend(parent["new_utxo"])

        peer = node0.add_p2p_connection(P2PInterface())
        with node0.assert_debug_log(expected_msgs=["bad-txns-in-belowout"], unexpected_msgs=["Misbehaving"], timeout=10):
            peer.send_and_ping(msg_dandeliontx(child))
        assert peer.is_connected

        assert child.hash not in node0.getrawmempool()
        node0.disconnect_p2ps()

    def test_valid_stem_child_of_mempool_parent_accepted(self, node0):
        self.log.info("A valid stem child of a mempool parent is accepted, and does not abort the node")
        # Resolving stem inputs against the mempool means an input can now come from a pool that
        # is not the stempool. The consensus re-check reasoned the other way -- an input absent
        # from the validating pool had to be in the UTXO set -- and asserted so. An unconfirmed
        # mempool parent satisfies neither, so a VALID stem child (an invalid one is rejected
        # before that check is reached) aborted the node. Unsolicited and remote-triggerable.
        parent = self.wallet.create_self_transfer()
        feeder = node0.add_p2p_connection(P2PInterface())
        feeder.send_and_ping(msg_tx(parent["tx"]))
        assert parent["txid"] in node0.getrawmempool()

        child = self.wallet.create_self_transfer(utxo_to_spend=parent["new_utxo"])
        tip_before = node0.getbestblockhash()
        peer = node0.add_p2p_connection(P2PInterface())
        peer.send_and_ping(msg_dandeliontx(child["tx"]))

        # Reaching the stempool means the full script/consensus re-check ran, which is where
        # the abort was.
        self.wait_until(lambda: self.log_has(node0, "accepted {}".format(child["txid"])), timeout=30)
        # And the node is still serving RPC rather than having died mid-validation: a node that
        # aborted cannot answer at all, and one that survived is still on the tip it started on.
        assert_equal(node0.getbestblockhash(), tip_before)
        node0.disconnect_p2ps()

    def test_witness_stripped_rejection_is_not_cached(self, node0):
        self.log.info("A witness-stripped stem transaction does not blacklist the intact transaction")
        # A transaction with no witness has no distinct witness hash -- GetWitnessHash() returns
        # the txid verbatim. So caching the rejection of a STRIPPED copy under its witness hash
        # files the INTACT transaction's txid in the reject filter, and the node then treats every
        # txid-form announcement of the real transaction as already-have until the next block
        # clears it. The two sibling reject sites exclude TX_WITNESS_STRIPPED for exactly this
        # reason (net_processing.cpp:3581, :4963); the stem path did not.
        tx = self.wallet.create_self_transfer(fee=FEE)
        assert tx["tx"].wit.vtxinwit, "MiniWallet tx must carry a witness for this case to mean anything"

        stripped = copy.deepcopy(tx["tx"])
        stripped.wit.vtxinwit = []
        # With the witness gone the two identifiers collapse onto one another.
        assert_equal(stripped.rehash(), tx["tx"].rehash())

        # The poisoned entry is read by TXID, so the observer must be a txid-relay peer. A
        # wtxid-relay peer announces with MSG_WTX and never exercises the poisoned lookup --
        # with one, this case passes (and fails) for reasons that have nothing to do with the
        # reject filter.
        announcer = node0.add_p2p_connection(P2PInterface(wtxidrelay=False))

        # CONTROL: an untouched transaction must be requested through this exact path. Without
        # this the case can go red for a broken oracle rather than for the defect.
        control = self.wallet.create_self_transfer(fee=FEE)
        announcer.send_message(msg_inv([CInv(MSG_TX, int(control["txid"], 16))]))
        # net_processing.cpp:1576 adds TXID_RELAY_DELAY to txid announcements while any
        # wtxid-relay peer is connected, so allow headroom.
        announcer.wait_for_getdata([int(control["txid"], 16)], timeout=30)

        attacker = node0.add_p2p_connection(P2PInterface())
        attacker.send_and_ping(msg_dandeliontx(stripped))
        assert tx["txid"] not in node0.getrawmempool()

        # THE ASSERTION: the intact transaction must still be wanted when announced by txid.
        announcer.send_message(msg_inv([CInv(MSG_TX, int(tx["txid"], 16))]))
        announcer.wait_for_getdata([int(tx["txid"], 16)], timeout=30)
        node0.disconnect_p2ps()

    def test_embargo_is_not_bypassable_by_plain_tx_getdata(self, node0):
        self.log.info("An embargoed stem transaction is not served over a plain TX getdata")
        # BIP 156 gives exactly one serve rule: "Receive GETDATA for Dandelion TX: If the peer is
        # not inbound and the Dandelion transaction has been advertised to this peer, then reply
        # with the Dandelion transaction." ProcessGetData answers a plain MSG_TX getdata from the
        # relay path alone (FindTxForGetData: the mempool and the most recent block), never from
        # the stempool, so an embargoed transaction -- in the stempool, not yet in the mempool --
        # is not reachable on that path.
        #
        # A peer cannot make itself "advertised" either: the INV handler records a hash the peer
        # announces in setDandelionInventoryReceived, and only the send path writes
        # setDandelionInventoryKnown, the set the dandelion serve rule reads.
        #
        # This case pins the property: if a plain TX getdata ever reaches the stempool, an
        # embargoed transaction becomes readable by the peer that asks for it, which is the
        # association the stem phase exists to hide.
        stem = self.wallet.create_self_transfer(fee=FEE)
        sender = node0.add_p2p_connection(P2PInterface())
        sender.send_and_ping(msg_dandeliontx(stem["tx"]))
        self.wait_until(lambda: self.log_has(node0, "accepted {}".format(stem["txid"])), timeout=30)
        assert stem["txid"] not in node0.getrawmempool(), "must still be embargoed, not yet fluffed"

        # A separate peer for the plain-TX path. Its Dandelion state is not what makes this case
        # work: with -dandelion=1 every accepted inbound connection lands in vDandelionInbound
        # (net.cpp), and the framework answers the node's discovery inv automatically, which sets
        # fSupportsDandelion. What holds is that a plain TX getdata is served from FindTxForGetData
        # (the mempool and the most recent block), never from the stempool. It asks by txid, so it
        # must not negotiate wtxid relay -- the node would otherwise announce with MSG_WTX and the
        # control below would never be requested through the path under test.
        prober = node0.add_p2p_connection(P2PInterface(wtxidrelay=False))

        # CONTROL: this peer's plain-TX getdata path must be answered for a transaction the node
        # is willing to serve. Without it, "nothing was served" is not evidence -- a node that
        # ignored the request entirely would pass just as well. A mempool transaction is only
        # served to a peer it was announced to, so wait for the announcement first.
        control = self.wallet.create_self_transfer(fee=FEE)
        feeder = node0.add_p2p_connection(P2PInterface())
        feeder.send_and_ping(msg_tx(control["tx"]))
        assert control["txid"] in node0.getrawmempool()
        prober.wait_for_inv([CInv(MSG_TX, int(control["txid"], 16))], timeout=30)
        prober.send_and_ping(msg_getdata([CInv(MSG_TX, int(control["txid"], 16))]))
        prober.wait_for_tx(control["txid"], timeout=30)

        # Announce the hash as a dandelion inv; the node records it as received, not as advertised.
        prober.send_and_ping(msg_inv([CInv(MSG_DANDELION_TX, int(stem["txid"], 16))]))
        # Then ask for it as an ordinary transaction, over the path just proven to work.
        prober.send_and_ping(msg_getdata([CInv(MSG_TX, int(stem["txid"], 16))]))

        with p2p_lock:
            served = prober.last_message.get("tx")
        assert served is None or served.tx.rehash() != stem["txid"], \
            "EMBARGO BYPASS: an embargoed stem transaction was served over a plain TX getdata"
        node0.disconnect_p2ps()

    def test_repeat_receipt_relays_once(self, node0):
        self.log.info("A stem transaction received repeatedly is forwarded exactly once")
        dest = self.add_stem_destination(node0, p2p_idx=0)
        spy = node0.add_p2p_connection(P2PInterface())

        tx = self.wallet.create_self_transfer(fee=FEE)
        # A cycle delivers the same stem transaction over and over; model that
        # with repeated sends from one inbound peer.
        for _ in range(10):
            spy.send_and_ping(msg_dandeliontx(tx["tx"]))

        # One handoff must arrive; the timeout bounds only the wait for it.
        self.wait_until(lambda: dest.dandelion_count(tx["txid"]) >= 1, timeout=10)
        # Proving the ABSENCE of re-relay needs a fixed observation window
        # covering several embargo-scheduler ticks (1s each).
        time.sleep(4)
        dest.sync_with_ping()
        assert_equal(dest.dandelion_count(tx["txid"]), 1)
        # Repeats are what a cycle produces; the sender must not be punished.
        assert spy.is_connected

        node0.disconnect_p2ps()
        self.wait_until(lambda: not self.stemming(node0), timeout=20)
        # The transaction is still embargoed; expiry fluffs it. Clean up for
        # the next case.
        self.wait_until(lambda: tx["txid"] in node0.getrawmempool(), timeout=2 * EMBARGO_SECONDS)
        self.generate(self.wallet, 1, sync_fun=self.no_op)
        assert_equal(node0.getrawmempool(), [])

    def test_origination_pushes_once(self, node0):
        self.log.info("A locally submitted transaction is handed to the stem destination once, not once per tick")
        dest = self.add_stem_destination(node0, p2p_idx=1)

        tx = self.wallet.create_self_transfer(fee=FEE)
        node0.sendrawtransaction(tx["hex"])

        self.wait_until(lambda: dest.dandelion_count(tx["txid"]) >= 1, timeout=10)
        # Several scheduler ticks; a scheduler that re-sent stem transactions
        # would have done so by now.
        time.sleep(5)
        dest.sync_with_ping()
        assert_equal(dest.dandelion_count(tx["txid"]), 1)

        # The single handoff must not strand the transaction: the embargo still
        # fluffs it into the mempool.
        self.wait_until(lambda: tx["txid"] in node0.getrawmempool(), timeout=2 * EMBARGO_SECONDS)

        node0.disconnect_p2ps()
        self.wait_until(lambda: not self.stemming(node0), timeout=20)
        self.generate(self.wallet, 1, sync_fun=self.no_op)
        assert_equal(node0.getrawmempool(), [])

    def test_no_reroute_after_destination_disconnect(self, node0):
        self.log.info("An embargoed transaction is not re-routed when its stem destination disconnects")
        # A transaction is handed to the stem path once and never re-routed. Re-routing could
        # only ever move a transaction this node originated -- a relayed one belongs to its
        # inbound connection's edge and no other -- so a peer holding a destination slot could
        # disconnect and read our originations off the surviving edge: exactly the origin the
        # stem phase hides. Delivery is covered by the embargo failsafe BIP 156 defines, which
        # the last assertion checks: the transaction fluffs when its timer expires.
        dest_a = self.add_stem_destination(node0, p2p_idx=2)
        dest_b = self.add_stem_destination(node0, p2p_idx=3)

        tx = self.wallet.create_self_transfer(fee=FEE)
        node0.sendrawtransaction(tx["hex"])

        # Exactly one destination is handed the stem transaction.
        self.wait_until(lambda: dest_a.dandelion_count(tx["txid"]) + dest_b.dandelion_count(tx["txid"]) >= 1, timeout=10)
        time.sleep(2)
        assert_equal(dest_a.dandelion_count(tx["txid"]) + dest_b.dandelion_count(tx["txid"]), 1)

        holder, other = (dest_a, dest_b) if dest_a.dandelion_count(tx["txid"]) else (dest_b, dest_a)
        peers_before = len(node0.getpeerinfo())
        holder.peer_disconnect()
        # Count from node0 dropping the peer, not from the test closing its socket: a re-route
        # would be triggered by node0 finalizing the departed destination.
        self.wait_until(lambda: len(node0.getpeerinfo()) == peers_before - 1, timeout=10)

        # Nothing re-sends the transaction after a destination change: the surviving
        # destination never sees it, in any form. Several scheduler ticks pass here, so a
        # re-route would have happened by the time this is read.
        time.sleep(8)
        other.sync_with_ping()
        seen = other.forms(tx)
        # The read must come before the embargo expires: a public transaction is announced to
        # every peer, and that inv, and the tx the mock fetches after it, are no re-route.
        # Nothing here takes a transaction out of the mempool, so one still outside it after
        # the read was outside it at the read.
        assert tx["txid"] not in node0.getrawmempool(), "the embargo ended before the read; the read proves nothing"
        assert_equal(seen, NO_FORMS)

        # It still gets out, by the route the spec provides.
        self.wait_until(lambda: tx["txid"] in node0.getrawmempool(), timeout=2 * EMBARGO_SECONDS)


    def test_relayed_tx_is_not_rerouted_to_a_second_edge(self, node0):
        self.log.info("A relayed stem transaction is never emitted on a second stem edge")
        # BIP 156: "All Dandelion transactions that arrive via a given inbound connection MUST be
        # transmitted to the same Dandelion destination." A RELAYED transaction therefore belongs
        # to its inbound connection's edge and to no other. Losing that destination must not put
        # the transaction on a second edge -- two edges is the multi-observation data point the
        # stem phase exists to deny an adversary. Delivery is covered instead by the per-hop
        # embargo failsafe: every hop that accepted it fluffs at its own expiry.
        #
        # An ORIGINATED transaction is not re-routed either, and for a second reason: it is the
        # only kind that could be, so moving it would tell whoever holds the surviving slot
        # which transactions are ours -- see test_no_reroute_after_destination_disconnect.
        # The re-route this suite pins as absent went to localDandelionDestination, under
        # `if (localDandelionDestination == pnode)` -- so it is the ORIGINATION destination
        # whose loss must be exercised, with every embargoed transaction still pending,
        # relayed ones included. Disconnecting the relayed transaction's own edge never
        # took that branch, so a test that does only that passes vacuously.
        # Start from no destinations: DANDELION_MAX_DESTINATIONS is 2, and the previous case
        # leaves a live one, so fresh mocks would not get a slot and the stem would go to a peer
        # this case does not observe.
        node0.disconnect_p2ps()
        self.wait_until(lambda: not self.stemming(node0), timeout=20)
        dest_a = self.add_stem_destination(node0, p2p_idx=4)
        dest_b = self.add_stem_destination(node0, p2p_idx=5)

        # A RELAYED transaction: routed by its inbound edge, via getDandelionDestination(peer).
        peer = node0.add_p2p_connection(P2PInterface())
        relayed = self.wallet.create_self_transfer(fee=FEE)
        peer.send_and_ping(msg_dandeliontx(relayed["tx"]))
        self.wait_until(lambda: dest_a.dandelion_count(relayed["txid"]) + dest_b.dandelion_count(relayed["txid"]) >= 1, timeout=10)

        # An ORIGINATED transaction: pushed to localDandelionDestination, which identifies it.
        local = self.wallet.create_self_transfer(fee=FEE)
        node0.sendrawtransaction(local["hex"])
        self.wait_until(lambda: dest_a.dandelion_count(local["txid"]) + dest_b.dandelion_count(local["txid"]) >= 1, timeout=10)
        time.sleep(2)

        local_dest, other = (dest_a, dest_b) if dest_a.dandelion_count(local["txid"]) else (dest_b, dest_a)
        before = other.forms(relayed)

        # Losing our origination destination replaces localDandelionDestination; nothing is re-sent.
        local_dest.peer_disconnect()
        time.sleep(8)

        # The relayed transaction must NOT gain a second edge as collateral of that replacement,
        # in any form. As in the case above, the read must come before the embargo expires.
        other.sync_with_ping()
        after = other.forms(relayed)
        assert relayed["txid"] not in node0.getrawmempool(), "the embargo ended before the read; the read proves nothing"
        assert_equal(after, before)

        # ...and it is still delivered, by fluffing at embargo expiry.
        self.wait_until(lambda: relayed["txid"] in node0.getrawmempool(), timeout=2 * EMBARGO_SECONDS)
        node0.disconnect_p2ps()

    def test_resend_is_not_handed_to_a_second_destination(self, node0):
        self.log.info("A transaction sent again during its stem phase is not handed to a second destination")
        # BIP 156: "two transactions from the same node take the same network path", so that an
        # adversary sees "one observed message rather than a rich profile of multiple transaction
        # paths". Only the originator sends a transaction twice, so a second send that put it on a
        # second stem edge after the destination changed would mark this node as its source. Both
        # destinations here never answer the discovery probe, so each is sent an ordinary tx -- the
        # case in which every destination change used to make the second edge. Delivery is the
        # embargo's job, as in the cases above.
        self.wait_until(lambda: not self.stemming(node0), timeout=20)
        dest_a = node0.add_outbound_p2p_connection(CountingDandelionPeer(), p2p_idx=6)
        dest_b = node0.add_outbound_p2p_connection(CountingDandelionPeer(), p2p_idx=7)
        self.wait_until(lambda: self.stemming(node0), timeout=20)

        tx = self.wallet.create_self_transfer(fee=FEE)
        node0.sendrawtransaction(tx["hex"])
        self.wait_until(lambda: dest_a.forms(tx)["tx"] + dest_b.forms(tx)["tx"] >= 1, timeout=10)
        time.sleep(2)
        assert_equal(dest_a.forms(tx)["tx"] + dest_b.forms(tx)["tx"], 1)
        holder, other = (dest_a, dest_b) if dest_a.forms(tx)["tx"] else (dest_b, dest_a)

        peers_before = len(node0.getpeerinfo())
        holder.peer_disconnect()
        self.wait_until(lambda: len(node0.getpeerinfo()) == peers_before - 1, timeout=10)

        # CONTROL: a new transaction now goes to the surviving destination, so its silence below
        # about the first one means something.
        control = self.wallet.create_self_transfer(fee=FEE)
        node0.sendrawtransaction(control["hex"])
        self.wait_until(lambda: other.forms(control)["tx"] == 1, timeout=10)

        # The first transaction is sent again by hand while it is still embargoed.
        node0.sendrawtransaction(tx["hex"])
        time.sleep(5)
        other.sync_with_ping()
        assert tx["txid"] not in node0.getrawmempool(), "the embargo ended before the read; the read proves nothing"
        assert_equal(other.forms(tx), NO_FORMS)
        # The second send reached the code that declines it.
        assert self.log_has(node0, "BroadcastTransaction: {} is already in its stem phase; not handing it to a destination again".format(tx["txid"]))

        # It still gets out, when its embargo expires.
        self.wait_until(lambda: tx["txid"] in node0.getrawmempool(), timeout=2 * EMBARGO_SECONDS)
        node0.disconnect_p2ps()

    def test_resend_during_publish_is_not_handed_to_a_second_destination(self, node0):
        self.log.info("A transaction sent again while its embargo pass is publishing it is not handed to a second destination")
        # The case above, at the end of the embargo. The embargo pass erases an expired entry under the embargo lock and
        # publishes the transaction only after it releases the lock, because the publish takes cs_main. In between the
        # transaction has no embargo entry and is not in the mempool, so a second send recorded a new embargo and handed
        # the transaction to the current stem destination: a second stem edge whenever that destination had changed
        # since the first send. The node now marks the transaction as being published for that moment, and a second
        # send declines as it does during the embargo. The moment is about one mempool accept long, so the test-only
        # -dandelionpublishdelay (read on regtest only) holds the pass inside it, and the second send lands there on
        # every run.
        self.generate(self.wallet, 1, sync_fun=self.no_op)
        self.restart_node(0, extra_args=self.extra_args[0] + ["-dandelionpublishdelay={}".format(PUBLISH_DELAY_MS)])
        # Every log offset below is read from here on, in bytes.
        base = node0.debug_log_size(mode="rb")
        # Transactions still in their stem phase are not kept across a restart; read the wallet's coins again.
        self.wallet.rescan_utxos()
        # The listen ports of the case above, free again: p2p_idx 10 and 11 would take node1's and node0's own ports.
        dest_a = node0.add_outbound_p2p_connection(CountingDandelionPeer(), p2p_idx=6)
        dest_b = node0.add_outbound_p2p_connection(CountingDandelionPeer(), p2p_idx=7)
        self.wait_until(lambda: self.stemming(node0), timeout=20)

        tx = self.wallet.create_self_transfer(fee=FEE)
        node0.sendrawtransaction(tx["hex"])
        self.wait_until(lambda: dest_a.forms(tx)["tx"] + dest_b.forms(tx)["tx"] >= 1, timeout=10)
        time.sleep(2)
        assert_equal(dest_a.forms(tx)["tx"] + dest_b.forms(tx)["tx"], 1)
        holder, other = (dest_a, dest_b) if dest_a.forms(tx)["tx"] else (dest_b, dest_a)

        peers_before = len(node0.getpeerinfo())
        holder.peer_disconnect()
        self.wait_until(lambda: len(node0.getpeerinfo()) == peers_before - 1, timeout=10)

        # CONTROL (a): a new transaction now goes to the surviving destination, so its silence below about the first
        # one means something.
        control = self.wallet.create_self_transfer(fee=FEE)
        node0.sendrawtransaction(control["hex"])
        self.wait_until(lambda: other.forms(control)["tx"] == 1, timeout=10)

        # Wait until the pass that ends the first transaction's embargo is held between the erase and the publish.
        expired = "CheckDandelionEmbargoes: dandeliontx {} embargo expired".format(tx["txid"])
        self.wait_until(lambda: self.log_index(node0, expired, base) >= 0, timeout=2 * EMBARGO_SECONDS)
        expired_at = self.log_index(node0, expired, base)
        self.wait_until(lambda: self.log_index(node0, HOLD_START, expired_at) >= 0, timeout=10)
        hold_start = self.log_index(node0, HOLD_START, expired_at)

        # The first transaction is sent again by hand, inside the hold.
        node0.sendrawtransaction(tx["hex"])
        time.sleep(2)
        other.sync_with_ping()
        seen = other.forms(tx)
        # The read must come before the publish: a public transaction is announced to every peer. The send's RPC had
        # returned before this, so the send was done before the hold ended too.
        assert self.log_index(node0, HOLD_END, hold_start) < 0, "the hold ended before the read; the read proves nothing"
        assert tx["txid"] not in node0.getrawmempool(), "published before the read; the read proves nothing"

        # It is still published, by the pass that was held.
        moved = "CheckDandelionEmbargoes: Successfully moved tx {} to mempool".format(tx["txid"])
        self.wait_until(lambda: self.log_index(node0, moved, base) >= 0, timeout=PUBLISH_DELAY_MS // 1000 + 30)
        assert tx["txid"] in node0.getrawmempool()

        # CONTROL (b): the second send ran inside the hold. Its first log line, which only a send of a transaction
        # already in the stempool writes, follows the start of the hold; the check above showed the send was done before
        # the end of the hold; and the publish follows the end of the hold.
        resent = self.log_index(node0, "BroadcastTransaction: Transaction {} already in stempool".format(tx["txid"]), base)
        hold_end = self.log_index(node0, HOLD_END, hold_start)
        published = self.log_index(node0, moved, base)
        assert 0 <= hold_start < resent < hold_end < published, (hold_start, resent, hold_end, published)

        # THE ASSERTION: the second send put nothing on the new edge, in any form.
        assert seen == NO_FORMS, "SECOND STEM EDGE: the send during the publish reached the new destination: {}".format(seen)
        # It declined because the transaction was being published, and it recorded no new embargo.
        assert self.log_index(node0, "insertDandelionEmbargo: {} is being published; no new embargo".format(tx["txid"]), base) >= 0
        with open(node0.debug_log_path, "rb") as dl:
            dl.seek(base)
            assert_equal(dl.read().count("dandeliontx {} embargoed for".format(tx["txid"]).encode()), 1)
        node0.disconnect_p2ps()

    def test_resend_after_no_destination_is_not_handed_on(self, node0):
        self.log.info("A transaction whose first send found no destination is not handed to one that connects later")
        # The cost of test_resend_is_not_handed_to_a_second_destination, pinned: the second send declines on the embargo entry alone,
        # so a transaction that found no destination when it was first sent is not handed to a
        # destination that connects before it is sent again. It waits out its embargo and this node
        # publishes it itself.
        self.wait_until(lambda: not self.stemming(node0), timeout=20)
        tx = self.wallet.create_self_transfer(fee=FEE)
        with node0.assert_debug_log(expected_msgs=["No stem destination available",
                                                   "BroadcastTransaction: no stem destination for {}".format(tx["txid"])]):
            node0.sendrawtransaction(tx["hex"])

        dest = node0.add_outbound_p2p_connection(CountingDandelionPeer(), p2p_idx=8)
        self.wait_until(lambda: self.stemming(node0), timeout=20)

        # CONTROL: a new transaction goes to that destination, so its silence below means something.
        control = self.wallet.create_self_transfer(fee=FEE)
        node0.sendrawtransaction(control["hex"])
        self.wait_until(lambda: dest.forms(control)["tx"] == 1, timeout=10)

        with node0.assert_debug_log(expected_msgs=["BroadcastTransaction: {} is already in its stem phase; not handing it to a destination again".format(tx["txid"])]):
            node0.sendrawtransaction(tx["hex"])
        time.sleep(5)
        dest.sync_with_ping()
        assert tx["txid"] not in node0.getrawmempool(), "the embargo ended before the read; the read proves nothing"
        assert_equal(dest.forms(tx), NO_FORMS)

        # It goes out when its embargo expires.
        self.wait_until(lambda: tx["txid"] in node0.getrawmempool(), timeout=2 * EMBARGO_SECONDS)
        node0.disconnect_p2ps()

    def served_as_stem_transaction(self, peer, tx):
        """Whether node0 answers peer's Dandelion getdata for tx with the transaction.

        That getdata is the only serve that reads the stempool (BIP 156: "Receive GETDATA for Dandelion TX"). For an
        outbound peer node0 pushed tx to, once tx's embargo has ended, the stempool alone decides the answer: the
        transaction while the stempool holds it, NOTFOUND once it does not. Exactly one of the two must come back."""
        txid = int(tx["txid"], 16)
        before = peer.dandelion_count(tx["txid"])
        with p2p_lock:
            peer.last_message.pop("notfound", None)
        peer.send_and_ping(msg_getdata([CInv(MSG_DANDELION_TX, txid)]))
        with p2p_lock:
            notfound = peer.last_message.get("notfound")
            refused = notfound is not None and any(i.type == MSG_DANDELION_TX and i.hash == txid for i in notfound.vec)
        served = peer.dandelion_count(tx["txid"]) - before
        assert_equal(served + int(refused), 1)
        return served == 1

    def test_relay_during_publish_stays_in_the_stempool(self, node0):
        self.log.info("A transaction that arrives by ordinary relay while its embargo pass is publishing it stays in the stempool")
        # BIP 156: "When a typical Bitcoin transaction arrives, the transaction MUST be added to the mempool and MUST be
        # added to the stempool." The embargo pass checks the mempool, ends an expired embargo, and tries its own
        # mempool accept only later. A transaction that arrives as an ordinary one in between enters both pools, so
        # that accept fails with txn-already-in-mempool, and the pass dropped the transaction from the stempool as a
        # rejected one, its stem descendants with it: the stempool no longer held a mempool transaction. The node now
        # treats it as published. Node0 still runs with the hold that
        # test_resend_during_publish_is_not_handed_to_a_second_destination set up, and the transaction arrives inside
        # it. The observer is the Dandelion getdata (served_as_stem_transaction).
        # p2p_idx 0 is free again: its peer left in the first relay-count case. The mock listens on
        # p2p_port(MAX_NODES - 1 - p2p_idx), so 10 and 11 would fall on node1's and node0's own ports.
        holder = self.add_stem_destination(node0, p2p_idx=0)
        # The ordinary transaction comes from an inbound peer, connected now so that nothing slow happens in the hold.
        feeder = node0.add_p2p_connection(P2PInterface())
        # A confirmed coin, so the transaction depends on nothing an earlier case left unconfirmed.
        tx = self.wallet.create_self_transfer(utxo_to_spend=self.wallet.get_utxo(confirmed_only=True), fee=FEE)
        base = node0.debug_log_size(mode="rb")
        node0.sendrawtransaction(tx["hex"])
        self.wait_until(lambda: holder.dandelion_count(tx["txid"]) >= 1, timeout=10)

        # Wait until the pass that ends its embargo is held between the erase and the publish.
        expired = "CheckDandelionEmbargoes: dandeliontx {} embargo expired".format(tx["txid"])
        self.wait_until(lambda: self.log_index(node0, expired, base) >= 0, timeout=2 * EMBARGO_SECONDS)
        expired_at = self.log_index(node0, expired, base)
        self.wait_until(lambda: self.log_index(node0, HOLD_START, expired_at) >= 0, timeout=10)
        hold_start = self.log_index(node0, HOLD_START, expired_at)

        # CONTROL (a): the observer sees the transaction in the stempool now, before it arrives as an ordinary one.
        # The running embargo refused this read until the erase; from here on the stempool alone decides it.
        assert tx["txid"] not in node0.getrawmempool(), "published before the hold; the case proves nothing"
        assert self.served_as_stem_transaction(holder, tx), "the observer does not see the stempool; the read below proves nothing"

        # Inside the hold, the transaction arrives as an ordinary one and enters the mempool.
        feeder.send_and_ping(msg_tx(tx["tx"]))
        assert tx["txid"] in node0.getrawmempool()
        assert self.log_index(node0, HOLD_END, hold_start) < 0, "the hold ended before the arrival; the case proves nothing"

        # The pass resumes, and its own accept finds the transaction in the mempool already.
        self.wait_until(lambda: self.log_index(node0, HOLD_END, hold_start) >= 0, timeout=30)
        hold_end = self.log_index(node0, HOLD_END, hold_start)
        dropped = "CheckDandelionEmbargoes: Failed to move tx {} to mempool: txn-already-in-mempool; dropping it from the stempool".format(tx["txid"])
        kept = "CheckDandelionEmbargoes: {} is in the mempool already (txn-already-in-mempool); keeping it in the stempool".format(tx["txid"])
        self.wait_until(lambda: max(self.log_index(node0, dropped, hold_end), self.log_index(node0, kept, hold_end)) >= 0, timeout=30)
        outcome = max(self.log_index(node0, dropped, hold_end), self.log_index(node0, kept, hold_end))
        # The pass writes either line under cs_main and changes the stempool before it releases cs_main. This call
        # takes cs_main, so it returns only after that.
        node0.getbestblockhash()

        # CONTROL (b): the arrival came after the start of the hold and before its end, and the pass's accept after both.
        delivered = self.log_index(node0, ": accepted {} (wtxid={})".format(tx["txid"], tx["wtxid"]), base)
        assert 0 <= hold_start < delivered < hold_end < outcome, (hold_start, delivered, hold_end, outcome)

        # THE ASSERTION: the transaction is still in the stempool.
        assert self.served_as_stem_transaction(holder, tx), "STEMPOOL DROP: the pass dropped a transaction the mempool holds from the stempool"
        assert self.log_index(node0, kept, hold_end) >= 0
        assert tx["txid"] in node0.getrawmempool()
        node0.disconnect_p2ps()


if __name__ == '__main__':
    P2PDandelionDoSTest().main()
