#!/usr/bin/env python3
# Copyright (c) 2026 The argentum developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""A wallet resubmit without relay sends nothing on a Dandelion node.

The wallet resubmits its unconfirmed transactions with relay=false when it is loaded -- CWallet::postInitProcess, run
at startup and by loadwallet -- and after some imports (importdescriptors here). A node that embargoed or stem-pushed
those transactions at those moments would single them out as its wallet's, because only a wallet that holds a
transaction resubmits it.

The wallet's transactions: "stem", "manual", "late" and "echo", still in their stem phase; "pub", already in the
mempool and restored from mempool.dat at each restart; "ctrl", the import arm's control send; "hchild" and "lchild",
sends that spend an output of the held "manual" and "late"; "child", a send that spends an output of the held "stem";
"twoin", which spends an output of the held "child" and a confirmed coin; and the window arm's two sends. Two more
are not the wallet's: "raw", sent with sendrawtransaction, and "relayed", sent by a peer.

  restart  node0 restarts with no peers while "stem" waits. The startup resubmit embargoes neither transaction, and
           "stem" is still outside the mempool long after an embargo would have expired.
  import   a stem destination is connected, and an import makes the wallet resubmit: the destination is sent
           neither transaction. Control: a wallet send right after, "ctrl", is pushed to it, so it was live.
  load     node0 restarts without its wallet, a new stem destination is connected, and loadwallet runs the
           load-time resubmit with that destination present: it is sent none of "stem", "pub" and "ctrl",
           and none of them is embargoed.
  by hand  the way out the guide gives for a held transaction, which otherwise waits for the wallet's periodic resend.
           The held "manual" cannot be abandoned. A wallet send, "hchild", that spends it is held with it. Both
           sent again with sendrawtransaction, oldest first, are accepted, get an embargo and are pushed to the
           stem destination, "manual" first, and past their embargoes both reach the mempool.
  public   a wallet send, "lchild", is held with the held "late". A peer then relays "late" as an ordinary
           transaction, so it is public. "lchild" is not sent: it still waits for the resend. Sent again with
           sendrawtransaction, it is accepted, pushed to the stem destination and reaches the mempool.
  child    a new wallet send, "child", spends an output of the held "stem". It is held with its parent from the
           start: it is not pushed (a destination that never saw "stem" could not accept it), it stays out of the
           mempool, the wallet counts it as pending, and "stem" is not pushed either.
  raw      "raw" spends an output of the held "child" but is sent with sendrawtransaction, not by the wallet: it is
           refused with the held-parent error and not pushed. Sent the same way, the wallet's held "child" is
           refused too.
  twoin    a wallet send with one input from the held "child" and one confirmed input is held too: one held input
           is enough.
  relayed  a peer sends, on the stem path, a transaction that spends the other output of the held "stem". It is
           refused at once, as a node without "stem" would refuse it: not kept, not forwarded, not remembered as
           rejected, and the peer is not scored and stays connected. Sent again, it is refused the same way.
  copied   a peer sends, on the stem path, two copies that a node without them would refuse: "echo" with another
           witness, and the held "child", whose parent "stem" is still held. Neither is relayed. Then it sends the
           held "echo" itself, which a node without it would accept, embargo and relay, and this node does the same
           with this first exact copy: one embargo, a push to the stem destination, and the mempool after the
           embargo. A second copy is not relayed again, and the peer is not scored.
  window   a wallet send spends an output of a normal stem parent just after the parent's embargo ends, before the
           expiry pass publishes the parent. That parent is not held, so the send is not held either: it gets its
           own embargo and reaches the mempool after the parent. The log shows that the send came before the pass;
           a try that came after it is repeated, three tries at most.
  resend   the wallet's periodic resend, which relays, stem-pushes "stem" to that destination: the transaction is
           delivered, and the destination was live. It pushes "child" after "stem" and "twoin" after "child", and
           past the new embargoes all three reach the mempool. Sent again now that "child" is public, "raw" is
           accepted as a new transaction, so it was not kept, and it reaches the mempool. Sent again by the peer,
           "relayed" is accepted on the stem path.

The import and load arms each watch a destination that has not been sent these transactions before, so each fails
on its own when a resubmit relays. The arms record their results and are asserted together at the end, so one run
reports all of them. Every check that a destination was sent, or pushed, nothing covers all three forms in which a
transaction can reach it: a stem transaction, an ordinary transaction, and an inv that names it by txid or wtxid.
"""
from decimal import Decimal
import time

from test_framework.authproxy import JSONRPCException
from test_framework.descriptors import descsum_create
from test_framework.messages import (CInv, CTxInWitness, MSG_DANDELION, MSG_WITNESS_FLAG, msg_dandeliontx,
                                     msg_getdata, msg_tx, tx_from_hex)
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import DigiByteTestFramework
from test_framework.util import assert_equal
from test_framework.wallet_util import generate_keypair

# net.h: DANDELION_DISCOVERYHASH is all bits set.
DANDELION_DISCOVERYHASH = 2**256 - 1
LONG_EMBARGO = 600   # seconds: keeps "stem" in its stem phase until the restart arm
SHORT_EMBARGO = 5    # seconds: how long an embargo set by a resubmit would last
QUIET = 6 * SHORT_EMBARGO  # the embargo pass runs every second, so six short embargoes is ample
# The resend arm moves the clock 36 hours ahead; no inactivity check may drop the destination. A peer's stem
# transaction is never fluffed at this hop, so a relayed one that is accepted is certain to be pushed.
ARGS = ["-dandelion=1", "-peertimeout=999999999", "-dandelionfluff=0"]
# util/error.cpp: a send the wallet does not hold, refused because it spends a held transaction.
HELD_ERROR = "Transaction spends one that is held until the wallet's next resend; send it again once that one is public"


class StemDestination(P2PInterface):
    """Answers the discovery probe and records every stem transaction pushed to it.

    It records the other forms in which a transaction can reach it too: an ordinary tx, which the node pushes to a
    stem destination that has not answered the probe, and an inv that names the transaction, which the node sends
    once it is public."""

    def __init__(self):
        super().__init__()
        self.stem_txids = set()
        self.stem_order = []
        self.plain_txids = set()
        self.announced = set()

    def request_dandelion_discovery(self):
        msg = msg_getdata()
        msg.inv.append(CInv(MSG_DANDELION, DANDELION_DISCOVERYHASH))
        self.send_message(msg)

    def on_inv(self, message):
        # Ask for ordinary announcements as the base class would; drop the dandelion ones (the node's only
        # dandelion inv is the discovery hash, which request_dandelion_discovery already answers). Every hash
        # named is kept first, whatever its type: an inv names a transaction by txid or by wtxid.
        want = msg_getdata()
        for i in message.inv:
            self.announced.add(i.hash)
            if i.type != 0 and (i.type & ~MSG_WITNESS_FLAG) != MSG_DANDELION:
                want.inv.append(i)
        if want.inv:
            self.send_message(want)

    def on_dandeliontx(self, message):
        self.stem_txids.add(message.tx.rehash())
        self.stem_order.append(message.tx.rehash())

    def on_tx(self, message):
        # Hashed here, not later: every msg_tx the framework deserializes reuses one CTransaction.
        self.plain_txids.add(message.tx.rehash())

    def got(self, txid):
        with p2p_lock:
            return txid in self.stem_txids

    def sent(self, txid, wtxid):
        """The forms in which the transaction has reached this peer, in order: "dandeliontx", "inv", "tx"."""
        with p2p_lock:
            hits = (("dandeliontx", txid in self.stem_txids),
                    ("inv", bool({int(txid, 16), int(wtxid, 16)} & self.announced)),
                    ("tx", txid in self.plain_txids))
            return [form for form, hit in hits if hit]


class DandelionQuietResubmitTest(DigiByteTestFramework):
    def add_options(self, parser):
        self.add_wallet_options(parser, legacy=False)

    def set_test_params(self):
        self.num_nodes = 1
        self.setup_clean_chain = True
        self.extra_args = [ARGS + [f"-dandelionembargo={SHORT_EMBARGO}"]]

    def skip_test_if_missing_module(self):
        self.skip_if_no_wallet()

    def restart(self, embargo):
        self.restart_node(0, extra_args=ARGS + [f"-dandelionembargo={embargo}"])
        self.wait_until(lambda: self.nodes[0].getmempoolinfo()["loaded"])

    def add_stem_destination(self, node):
        """Attach an outbound Dandelion-capable peer and wait until the node can stem to it."""
        dest = node.add_outbound_p2p_connection(StemDestination(), p2p_idx=0)
        dest.request_dandelion_discovery()
        dest.sync_with_ping()
        self.wait_until(lambda: node.getnetworkinfo()["dandelion"]["stemming"], timeout=20)
        return dest

    def sent(self, dest, txid, tx=None):
        """The forms in which a transaction has reached dest. tx is needed only for one the wallet does not hold."""
        if tx is None:
            tx = tx_from_hex(self.nodes[0].gettransaction(txid)["hex"])
        return dest.sent(txid, tx.getwtxid())

    def quiet(self, cond):
        """Wait up to QUIET seconds for cond(), giving an event the arm forbids every chance to happen."""
        deadline = time.time() + QUIET
        while time.time() < deadline and not cond():
            time.sleep(1)

    def watched(self, node, body, txids):
        """Run body() under a log check: it must submit each of txids and embargo none of them."""
        try:
            with node.assert_debug_log(
                    expected_msgs=[f"Submitting wtx {t} to mempool for relay" for t in txids],
                    unexpected_msgs=["(relay=false)"] + [f"dandeliontx {t} embargoed" for t in txids]):
                body()
        except AssertionError as e:
            return f"AssertionError: {str(e)[:300]}"
        return None

    def log_since(self, node, offset):
        with open(node.debug_log_path, encoding="utf-8", errors="replace") as f:
            f.seek(offset)
            return f.read()

    def run_test(self):
        node = self.nodes[0]
        self.generate(node, 120, sync_fun=self.no_op)
        results = {}

        self.log.info("setup: one public wallet transaction and one still in its stem phase")
        pub = node.sendtoaddress(node.getnewaddress(), Decimal("1.0"))
        self.wait_until(lambda: pub in node.getrawmempool(), timeout=QUIET)
        self.restart(LONG_EMBARGO)
        assert pub in node.getrawmempool(), "the public transaction was not restored from mempool.dat"
        stem = node.sendtoaddress(node.getnewaddress(), Decimal("1.0"))
        assert stem not in node.getrawmempool(), "the stem-phase transaction was not held in its stem phase"
        manual = node.sendtoaddress(node.getnewaddress(), Decimal("1.0"))
        assert manual not in node.getrawmempool(), "the second stem-phase transaction was not held in its stem phase"
        late = node.sendtoaddress(node.getnewaddress(), Decimal("1.0"))
        assert late not in node.getrawmempool(), "the third stem-phase transaction was not held in its stem phase"
        echo = node.sendtoaddress(node.getnewaddress(), Decimal("1.0"))
        assert echo not in node.getrawmempool(), "the fourth stem-phase transaction was not held in its stem phase"

        self.log.info("restart: the startup resubmit embargoes nothing and publishes nothing")

        def restart_and_wait():
            self.restart(SHORT_EMBARGO)
            self.quiet(lambda: stem in node.getrawmempool())
        error = self.watched(node, restart_and_wait, [stem, pub])
        results["restart"] = {"error": error, "stem_in_mempool": stem in node.getrawmempool()}

        self.log.info("import: the resubmit after an import sends the destination nothing")
        dest = self.add_stem_destination(node)
        wif, _ = generate_keypair(wif=True)
        imported = []

        def import_and_wait():
            res = node.importdescriptors([{"desc": descsum_create(f"pkh({wif})"), "timestamp": "now"}])
            imported.append(res[0]["success"])
            self.quiet(lambda: self.sent(dest, stem) or self.sent(dest, pub))
        error = self.watched(node, import_and_wait, [stem, pub])
        results["import"] = {"error": error, "imported": imported == [True],
                             "stem_sent": self.sent(dest, stem), "pub_sent": self.sent(dest, pub)}

        self.log.info("import control: a wallet send is pushed to the same destination")
        ctrl = node.sendtoaddress(node.getnewaddress(), Decimal("1.0"))
        self.quiet(lambda: dest.got(ctrl))
        results["import_control"] = {"pushed": dest.got(ctrl)}

        self.log.info("load: the load-time resubmit sends a destination present at load nothing")
        node.unloadwallet(self.default_wallet_name, load_on_startup=False)
        self.restart(SHORT_EMBARGO)
        assert_equal(node.listwallets(), [])
        assert pub in node.getrawmempool(), "the public transaction was not restored from mempool.dat"
        dest = self.add_stem_destination(node)

        def load_and_wait():
            node.loadwallet(self.default_wallet_name)
            self.quiet(lambda: self.sent(dest, stem) or self.sent(dest, pub) or self.sent(dest, ctrl))
        error = self.watched(node, load_and_wait, [stem, pub, ctrl])
        results["load"] = {"error": error, "stem_sent": self.sent(dest, stem), "pub_sent": self.sent(dest, pub),
                           "ctrl_sent": self.sent(dest, ctrl), "stem_in_mempool": stem in node.getrawmempool()}

        self.log.info("by hand: held transactions sent again with sendrawtransaction, oldest first, go out")
        try:
            node.abandontransaction(manual)
            abandoned = True
        except JSONRPCException:
            abandoned = False
        mvout = next(u["vout"] for u in node.listunspent(0) if u["txid"] == manual)
        offset_h = node.debug_log_size(encoding="utf-8")
        hchild = node.send(outputs=[{node.getnewaddress(): Decimal("0.5")}],
                           options={"inputs": [{"txid": manual, "vout": mvout}], "add_inputs": False})["txid"]
        hchild_held = f"BroadcastTransaction: {hchild} spends a transaction held in the stempool" in self.log_since(node, offset_h)
        sent = []
        for txid in (manual, hchild):
            try:
                sent.append(node.sendrawtransaction(node.gettransaction(txid)["hex"]))
            except JSONRPCException as e:
                sent.append(e.error["message"])
        hlog = self.log_since(node, offset_h)
        self.quiet(lambda: manual in node.getrawmempool() and hchild in node.getrawmempool())
        with p2p_lock:
            horder = list(dest.stem_order)
        mempool = node.getrawmempool()
        results["by_hand"] = {"abandoned": abandoned, "child_held": hchild_held, "accepted": sent == [manual, hchild],
                              "embargoed": all(f"dandeliontx {t} embargoed" in hlog for t in (manual, hchild)),
                              "pushed_in_order": (manual in horder and hchild in horder
                                                  and horder.index(manual) < horder.index(hchild)),
                              "in_mempool": manual in mempool and hchild in mempool}

        self.log.info("public: a send held with a parent that goes public waits for the resend, or is sent by hand")
        lvout = next(u["vout"] for u in node.listunspent(0) if u["txid"] == late)
        offset_p = node.debug_log_size(encoding="utf-8")
        lchild = node.send(outputs=[{node.getnewaddress(): Decimal("0.5")}],
                           options={"inputs": [{"txid": late, "vout": lvout}], "add_inputs": False})["txid"]
        lchild_held = f"BroadcastTransaction: {lchild} spends a transaction held in the stempool" in self.log_since(node, offset_p)
        # Another node publishes "late": a peer relays it as an ordinary transaction.
        publisher = node.add_p2p_connection(P2PInterface())
        publisher.send_and_ping(msg_tx(tx_from_hex(node.gettransaction(late)["hex"])))
        self.wait_until(lambda: late in node.getrawmempool(), timeout=QUIET)
        self.quiet(lambda: self.sent(dest, lchild) or lchild in node.getrawmempool())
        waited = not self.sent(dest, lchild) and lchild not in node.getrawmempool()
        try:
            lsent = node.sendrawtransaction(node.gettransaction(lchild)["hex"])
        except JSONRPCException as e:
            lsent = e.error["message"]
        self.quiet(lambda: dest.got(lchild) and lchild in node.getrawmempool())
        results["public"] = {"child_held": lchild_held, "child_waited": waited, "accepted": lsent == lchild,
                             "pushed": dest.got(lchild), "in_mempool": lchild in node.getrawmempool()}

        self.log.info("child: a new send spending the held transaction is held with it from the start, not pushed")
        # "stem" paid this wallet, so each of its outputs is ours to spend.
        vout = next(u["vout"] for u in node.listunspent(0) if u["txid"] == stem)
        offset = node.debug_log_size(encoding="utf-8")
        child = node.send(outputs=[{node.getnewaddress(): Decimal("0.5")}],
                          options={"inputs": [{"txid": stem, "vout": vout}], "add_inputs": False})["txid"]
        held_msg = (f"BroadcastTransaction: {child} spends a transaction held in the stempool; "
                    "holding it with that parent")
        drop_msg = f"Failed to move tx {child} to mempool: missing inputs and no embargoed parent; dropping it from the stempool"
        # Wait the whole quiet period: a push, a fluff or a drop must all have their chance to happen.
        self.quiet(lambda: self.sent(dest, child) or drop_msg in self.log_since(node, offset) or child in node.getrawmempool())
        clog = self.log_since(node, offset)
        results["child"] = {"held": held_msg in clog, "dropped": drop_msg in clog,
                            "child_in_mempool": child in node.getrawmempool(),
                            "child_trusted": node.gettransaction(child)["trusted"],
                            "child_sent": self.sent(dest, child), "stem_sent": self.sent(dest, stem)}

        self.log.info("raw: a send outside the wallet that spends the held child is refused and not pushed")
        child_vouts = sorted(u["vout"] for u in node.listunspent(0) if u["txid"] == child)
        raw_signed = node.send(outputs=[{node.getnewaddress(): Decimal("0.1")}],
                               options={"inputs": [{"txid": child, "vout": child_vouts[0]}], "add_inputs": False,
                                        "add_to_wallet": False})
        assert raw_signed["complete"]
        raw_hex = raw_signed["hex"]
        raw = tx_from_hex(raw_hex).rehash()
        try:
            node.sendrawtransaction(raw_hex)
            refused = None
        except JSONRPCException as e:
            refused = (e.error["code"], e.error["message"])
        try:
            node.sendrawtransaction(node.gettransaction(child)["hex"])
            child_refused = None
        except JSONRPCException as e:
            child_refused = (e.error["code"], e.error["message"])
        dest.sync_with_ping()
        results["raw"] = {"refused": refused == (-25, HELD_ERROR), "sent": self.sent(dest, raw, tx_from_hex(raw_hex)),
                          "child_resent_refused": child_refused == (-25, HELD_ERROR)}

        self.log.info("twoin: a wallet send with one held input and one confirmed input is held")
        coin = min(node.listunspent(1), key=lambda u: (u["txid"], u["vout"]))
        offset_t = node.debug_log_size(encoding="utf-8")
        twoin = node.send(outputs=[{node.getnewaddress(): Decimal("0.3")}],
                          options={"inputs": [{"txid": child, "vout": child_vouts[1]},
                                              {"txid": coin["txid"], "vout": coin["vout"]}],
                                   "add_inputs": False})["txid"]
        dest.sync_with_ping()
        twoin_held = f"BroadcastTransaction: {twoin} spends a transaction held in the stempool"
        results["twoin"] = {"held": twoin_held in self.log_since(node, offset_t), "sent": self.sent(dest, twoin),
                            "in_mempool": twoin in node.getrawmempool()}

        self.log.info("relayed: a peer's stem transaction spending the held one is refused at once, as without it")
        vout2 = next(u["vout"] for u in node.listunspent(0) if u["txid"] == stem)
        # Signed by the wallet, which knows "stem", but neither kept nor sent by it: the peer sends it.
        signed = node.send(outputs=[{node.getnewaddress(): Decimal("0.4")}],
                           options={"inputs": [{"txid": stem, "vout": vout2}], "add_inputs": False,
                                    "add_to_wallet": False})
        assert signed["complete"]
        relayed_tx = tx_from_hex(signed["hex"])
        relayed = relayed_tx.rehash()
        offset2 = node.debug_log_size(encoding="utf-8")
        feeder = node.add_p2p_connection(P2PInterface())
        feeder_id = max(p["id"] for p in node.getpeerinfo())
        # A node without "stem" refuses it as missing inputs, and keeps, forwards, remembers and scores nothing.
        # Sent twice.
        for _ in range(2):
            feeder.send_and_ping(msg_dandeliontx(relayed_tx))
        # The whole quiet period unless it is sent: one that is accepted is embargoed before it is pushed.
        self.quiet(lambda: self.sent(dest, relayed, relayed_tx))
        lines2 = self.log_since(node, offset2).splitlines()
        results["relayed"] = {
            "refused_twice": sum(relayed in ln and "held until the wallet's resend; refused" in ln for ln in lines2) == 2,
            "accepted": any(f"accepted {relayed}" in ln for ln in lines2),
            "embargoed": any(f"dandeliontx {relayed} embargoed" in ln for ln in lines2),
            "sent": self.sent(dest, relayed, relayed_tx),
            "remembered": any(relayed in ln and "already rejected" in ln for ln in lines2),
            "scored": any(f"Misbehaving: peer={feeder_id} (" in ln for ln in lines2),
            "peer_kept": feeder.is_connected,
            "in_mempool": relayed in node.getrawmempool()}

        self.log.info("copied: only the first exact stem copy of a held transaction that spends no held one is relayed")
        echo_tx = tx_from_hex(node.gettransaction(echo)["hex"])
        # The same txid with another witness, which fails validation where the transaction is not held.
        bad_echo = tx_from_hex(node.gettransaction(echo)["hex"])
        if not bad_echo.wit.vtxinwit:
            bad_echo.wit.vtxinwit = [CTxInWitness() for _ in bad_echo.vin]
        bad_echo.wit.vtxinwit[0].scriptWitness.stack = [b"\x30" * 71]
        assert bad_echo.rehash() == echo and bad_echo.getwtxid() != echo_tx.getwtxid()
        child_tx = tx_from_hex(node.gettransaction(child)["hex"])
        offset_e = node.debug_log_size(encoding="utf-8")
        for copy in (bad_echo, child_tx):
            feeder.send_and_ping(msg_dandeliontx(copy))
        self.quiet(lambda: self.sent(dest, echo) or self.sent(dest, child))
        others_sent = bool(self.sent(dest, echo) or self.sent(dest, child))
        blog = self.log_since(node, offset_e)
        offset_x = node.debug_log_size(encoding="utf-8")
        for _ in range(2):
            feeder.send_and_ping(msg_dandeliontx(echo_tx))
        self.quiet(lambda: dest.got(echo) and echo in node.getrawmempool())
        elog = self.log_since(node, offset_x)
        not_relayed = "is held for the wallet's resend; not an exact copy, or it spends a held transaction: not relayed"
        results["copied"] = {
            "others_refused": all(f"dandeliontx {t} from peer={feeder_id} {not_relayed}" in blog for t in (echo, child)),
            "others_relayed": others_sent or any(f"dandeliontx {t} embargoed" in blog for t in (echo, child)),
            "relayed": f"dandeliontx {echo} from peer={feeder_id} was held for the wallet's resend; relayed as a first arrival" in elog,
            "embargoed_once": elog.count(f"dandeliontx {echo} embargoed") == 1,
            "pushed": dest.got(echo), "in_mempool": echo in node.getrawmempool(),
            "scored": f"Misbehaving: peer={feeder_id} (" in blog + elog, "peer_kept": feeder.is_connected}

        self.log.info("window: a wallet send just after a normal parent's embargo ends is not held")
        # The send tests the hold only if it enters the stempool before the expiry pass, which runs once a second,
        # takes up the parent. The log shows whether it did; a try that came too late is repeated, three tries at most.
        for attempt in range(1, 4):
            coin = min(node.listunspent(1), key=lambda u: (u["txid"], u["vout"]))
            t0 = max(int(time.time()), (node.mocktime or 0) + 1)
            node.setmocktime(t0)
            offset_w = node.debug_log_size(encoding="utf-8")
            wparent = node.send(outputs=[{node.getnewaddress(): Decimal("1.0")}],
                                options={"inputs": [{"txid": coin["txid"], "vout": coin["vout"]}],
                                         "add_inputs": False})["txid"]
            self.wait_until(lambda: f"dandeliontx {wparent} embargoed" in self.log_since(node, offset_w), timeout=10)
            wvout = min(u["vout"] for u in node.listunspent(0) if u["txid"] == wparent)
            offset_w = node.debug_log_size(encoding="utf-8")
            # Past the parent's deadline and sent at once, before the expiry pass publishes the parent.
            node.setmocktime(t0 + SHORT_EMBARGO + 1)
            wchild = node.send(outputs=[{node.getnewaddress(): Decimal("0.5")}],
                               options={"inputs": [{"txid": wparent, "vout": wvout}], "add_inputs": False})["txid"]
            wlog = self.log_since(node, offset_w)
            node.setmocktime(t0 + 3 * SHORT_EMBARGO + 2)
            self.quiet(lambda: wchild in node.getrawmempool())
            entered = f"submitting transaction {wchild} to stempool"
            expired = f"dandeliontx {wparent} embargo expired"
            reached = entered in wlog and (expired not in wlog or wlog.index(entered) < wlog.index(expired))
            self.log.info(f"window: try {attempt} came before the expiry pass: {reached}")
            if reached:
                break
        results["window"] = {"reached": reached,
                             "held": f"BroadcastTransaction: {wchild} spends a transaction held" in wlog,
                             "embargoed": f"dandeliontx {wchild} embargoed" in wlog,
                             "child_in_mempool": wchild in node.getrawmempool()}

        self.log.info("resend: the wallet's periodic resend stem-pushes the pending transaction")
        t1 = int(time.time()) + 6 * 60
        node.setmocktime(t1)
        # A block more than five minutes after the sends: the resend skips younger transactions.
        self.generate(node, 1, sync_fun=self.no_op)
        # Set correct m_best_block_time, which is used in ResubmitWalletTransactions
        node.syncwithvalidationinterfacequeue()
        node.setmocktime(t1 + 36 * 3600)
        node.mockscheduler(60)
        self.quiet(lambda: dest.got(stem) and dest.got(child) and dest.got(twoin))
        with p2p_lock:
            order = list(dest.stem_order)
        parent_first = (all(t in order for t in (stem, child, twoin))
                        and order.index(stem) < order.index(child) < order.index(twoin))
        # Past the embargoes the resend set: the held transaction and its child reach the mempool.
        node.setmocktime(t1 + 36 * 3600 + 3 * SHORT_EMBARGO)
        self.quiet(lambda: all(t in node.getrawmempool() for t in (stem, child, twoin)))
        mempool = node.getrawmempool()
        results["resend"] = {"stem_pushed": dest.got(stem), "child_pushed": dest.got(child),
                             "twoin_pushed": dest.got(twoin), "parent_first": parent_first,
                             "stem_in_mempool": stem in mempool, "child_in_mempool": child in mempool,
                             "twoin_in_mempool": twoin in mempool}

        self.log.info("raw again: now that its parent is public, the refused send is accepted as a new transaction")
        offset_r = node.debug_log_size(encoding="utf-8")
        try:
            node.sendrawtransaction(raw_hex)
            accepted = True
        except JSONRPCException:
            accepted = False
        # The peer's refused transaction too: its parent is out, so it is accepted on the stem path.
        feeder.send_and_ping(msg_dandeliontx(relayed_tx))
        rlog = self.log_since(node, offset_r)
        node.setmocktime(t1 + 36 * 3600 + 6 * SHORT_EMBARGO)
        self.quiet(lambda: raw in node.getrawmempool())
        results["raw_again"] = {"accepted": accepted, "was_kept": f"Transaction {raw} already in stempool" in rlog,
                                "in_mempool": raw in node.getrawmempool()}
        results["relayed_again"] = {"accepted": f"accepted {relayed}" in rlog}

        expected = {
            "restart": {"error": None, "stem_in_mempool": False},
            "import": {"error": None, "imported": True, "stem_sent": [], "pub_sent": []},
            "import_control": {"pushed": True},
            "load": {"error": None, "stem_sent": [], "pub_sent": [], "ctrl_sent": [],
                     "stem_in_mempool": False},
            "by_hand": {"abandoned": False, "child_held": True, "accepted": True, "embargoed": True,
                        "pushed_in_order": True, "in_mempool": True},
            "public": {"child_held": True, "child_waited": True, "accepted": True, "pushed": True, "in_mempool": True},
            "child": {"held": True, "dropped": False, "child_in_mempool": False, "child_trusted": True,
                      "child_sent": [], "stem_sent": []},
            "raw": {"refused": True, "sent": [], "child_resent_refused": True},
            "twoin": {"held": True, "sent": [], "in_mempool": False},
            "relayed": {"refused_twice": True, "accepted": False, "embargoed": False, "sent": [],
                        "remembered": False, "scored": False, "peer_kept": True, "in_mempool": False},
            "copied": {"others_refused": True, "others_relayed": False, "relayed": True, "embargoed_once": True,
                       "pushed": True, "in_mempool": True, "scored": False, "peer_kept": True},
            "window": {"reached": True, "held": False, "embargoed": True, "child_in_mempool": True},
            "resend": {"stem_pushed": True, "child_pushed": True, "twoin_pushed": True, "parent_first": True,
                       "stem_in_mempool": True, "child_in_mempool": True, "twoin_in_mempool": True},
            "raw_again": {"accepted": True, "was_kept": False, "in_mempool": True},
            "relayed_again": {"accepted": True},
        }
        for arm, r in results.items():
            self.log.info(f"{arm}: {r}")
        failures = [f"{arm}: got {results.get(arm)}, expected {want}" for arm, want in expected.items() if results.get(arm) != want]
        assert not failures, "arms failed -- " + "; ".join(failures)


if __name__ == '__main__':
    DandelionQuietResubmitTest().main()
