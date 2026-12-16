#!/usr/bin/env python3
"""End-to-end payment rules against REAL, disposable node processes: two nodes.

The tests under tests/test_payments_node_*.py drive one process. This drives
live nodes the way scripts/e2e_retractable.py does, on that script's own
harness (its Node class, its isolation checks, its chain driving), so it
exercises what only exists between processes: the RPC commands, the mempool
and the payments gossip topic, the miner's own wake for a due payment, a
restart of a running node, and a second node that applies every block of the
first with its own engine and ends on the same state.

Every node runs from its own tree under --dir, with its own keys, genesis
(made with --payment-rules), database and ports.

USAGE
    python scripts/e2e_payments.py provision --dir .local/payments-e2e
    python scripts/e2e_payments.py run --dir .local/payments-e2e

SCENARIOS
    a. an arrival is routed in the block of its transfer, with one fee (#35);
       checktx shows the step first; the payee recomputes its committed head
    b. an amount is held for a third party under a rule (#63)
    c. a rent is set for the clock (#34)
    d. node1 restarts with both wakes pending: the book, the heads and the hot
       list come back. With nobody online, the first block after the wakes are
       due pays the rent; the holding's text is cold too, a block has one cold
       step on the clock, so its wake stays due and the next block returns it
    e. a second ask in the paid month pays its fee and nothing else
    f. node2 starts, follows node1 from block 0 and agrees: head, state hash,
       balances, orders, holdings, heads, and the rows of the book on disk
    g. an order sent to node2 reaches node1 over gossip and is mined there
    h. node1's own miner seals a block for a due wake, and node2 follows
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_base():
    """main's own end-to-end harness, as a module."""
    spec = importlib.util.spec_from_file_location(
        "e2e_retractable", os.path.join(REPO, "scripts", "e2e_retractable.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = _load_base()
base.NETWORK_ID = "tau-payments-e2e"
base.RPC_PORTS = {"node1": 64810, "node2": 64820}
base.P2P_PORTS = {"node1": 64830, "node2": 64840}
base.PORT_MIN, base.PORT_MAX = 64810, 64890
say, check, ok, err_code = base.say, base.check, base.ok, base.err_code
produce, wait_until = base.produce, base.wait_until

BASE_FEE = 10
FUNDS = 1_000_000
ACTORS = ("miner", "owner", "payee", "third", "ward", "tenant", "landlord",
          "tenant2", "landlord2")
# Top-level names a node tree does not take from this one.
SKIP_IN_TREE = {".git", "data", "data_local", "logs", ".local", "__pycache__", ".venv", "venv",
                "node_modules", ".pytest_cache"}


# What main's standalone image sets for its one node; a harness node takes
# none of it, so two nodes never share a data directory or a key file.
IMAGE_ONLY_ENV = ("TAU_DATA_DIR", "TAU_PROGRAM_FILE", "TAU_MINER_PRIVKEY_PATH",
                  "TAU_MINER_PUBKEY_PATH", "TAU_HOST")


class Node(base.Node):
    def env(self):
        env = super().env()
        for name in IMAGE_ONLY_ENV:
            env.pop(name, None)
        # Every root of the payment book is also summed over all of its rows.
        env["TAU_PAYMENT_VERIFY_ROOT"] = "1"
        return env


# --------------------------------------------------------------------------- #
# provisioning
# --------------------------------------------------------------------------- #
def make_keys():
    bls = base._bls()
    keys = {}
    for name in ACTORS:
        sk = bls.KeyGen(hashlib.sha256(f"payments-e2e-{name}".encode()).digest())
        keys[name] = {"sk": format(sk, "064x"), "pk": bls.SkToPk(sk).hex()}
    return keys


def _is_git_checkout() -> bool:
    try:
        probe = subprocess.run(["git", "-C", REPO, "rev-parse", "--is-inside-work-tree"],
                               capture_output=True, text=True)
    except OSError:                       # no git at all, as in main's image
        return False
    return probe.returncode == 0 and probe.stdout.strip() == "true"


def assert_isolated(root, paths):
    """main's isolation check in a git checkout; without one, every node path
    must still lie under the harness directory and outside this tree."""
    if _is_git_checkout():
        return base.assert_isolated(root, paths)
    root, repo = os.path.realpath(root), os.path.realpath(REPO)
    for label, path in paths:
        rp = os.path.realpath(path)
        say(f"[isolation] {label}: {rp}")
        if not rp.startswith(root + os.sep) or rp.startswith(repo + os.sep):
            raise SystemExit(f"REFUSING: {label} resolves to {rp}, outside {root} or inside {repo}")


def export_tree(tree, overlay):
    """The committed code when this is a git checkout (plus uncommitted edits
    with --overlay-worktree); else the files as they are, as in main's image."""
    os.makedirs(tree, exist_ok=True)
    if _is_git_checkout():
        say(f"Exporting HEAD into {tree}")
        subprocess.run(f"git -C {REPO} archive HEAD | tar -x -C {tree}", shell=True, check=True)
        if overlay:
            say(f"  overlaid uncommitted files: {base.overlay_worktree(tree)}")
        return
    say(f"Copying the tree into {tree} (not a git checkout)")
    for name in sorted(os.listdir(REPO)):
        if name in SKIP_IN_TREE or os.path.realpath(os.path.join(REPO, name)) == os.path.realpath(
                os.path.dirname(tree)):
            continue
        src, dst = os.path.join(REPO, name), os.path.join(tree, name)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        else:
            shutil.copy2(src, dst)


def provision(root, overlay=False):
    root = os.path.abspath(root)
    os.makedirs(root, exist_ok=True)
    # tau_native looks for the engine in a tau-lang checkout beside the tree.
    # The node trees live under `root`, so the one beside this tree is linked there.
    sibling = os.path.join(os.path.dirname(REPO), "tau-lang")
    link = os.path.join(root, "tau-lang")
    if os.path.isdir(sibling) and not os.path.lexists(link):
        os.symlink(sibling, link)
    keys = make_keys()
    json.dump(keys, open(os.path.join(root, "keys.json"), "w"), indent=2)
    for node in ("node1", "node2"):
        tree = base.tree_of(root, node)
        export_tree(tree, overlay)
        os.makedirs(os.path.join(tree, "data"), exist_ok=True)
        for stale in ("node.db", "data/node.db", "data/identity.key"):
            if os.path.exists(os.path.join(tree, stale)):
                os.remove(os.path.join(tree, stale))
    cmd = [base.PYTHON, "scripts/gen_genesis.py", "--validator-privkey", keys["miner"]["sk"],
           "--base-fee", str(BASE_FEE), "--network-id", base.NETWORK_ID, "--payment-rules",
           "--out", "data/genesis.json"]
    for name, k in keys.items():
        if name != "miner":
            cmd += ["--account", f"{k['pk']}:{FUNDS}"]
    subprocess.run(cmd, cwd=base.tree_of(root, "node1"), check=True)
    shutil.copy(os.path.join(base.tree_of(root, "node1"), "data", "genesis.json"),
                os.path.join(base.tree_of(root, "node2"), "data", "genesis.json"))
    say(f"Provisioned {root}")
    return 0


# --------------------------------------------------------------------------- #
# the client
# --------------------------------------------------------------------------- #
class Signer(base.Signer):
    """main's e2e signer, with the three payment transaction types."""

    def __init__(self, keys, tree):
        super().__init__(keys, tree)
        from payments_ref import form, texts
        self.texts = texts
        self.hash_of = lambda text: form.screen(text).text_hash
        self.bytes_of = lambda text: len(form.screen(text).text.encode())
        self.network = None

    def kib(self, *new_texts):
        """The started KiB of the texts a set brings that the book does not hold."""
        distinct = {self.hash_of(t): t for t in new_texts}
        return (sum(self.bytes_of(t) for t in distinct.values()) + 1023) // 1024

    def _common(self, node, name):
        seq, tip = self._envelope(node, name)
        if self.network is None:
            self.network = node.rpc("getpaymentinterface")["data"]["network"]
        return dict(sender_pubkey=self.pk(name), sequence_number=seq,
                    expiration_time=int(time.time()) + 3600, expire_at_height=tip + 1000,
                    network=self.network, fee_limit="10000")

    def order(self, node, name, slot, text, *, s=(), k=(), h=(), under=(), wake=0,
              arrival=False, clock_fee_limit=None, send=True):
        payload = self.tx.build_payment_order_set_tx(
            **self._common(node, name), slot=slot, text=text,
            registers=self.tx.payment_registers(s, k, h), under_texts=list(under),
            wake=wake, arrival=arrival, clock_fee_limit=clock_fee_limit)
        payload = self.sign(name, payload)
        return self.submit(node, payload) if send else payload

    def cancel(self, node, name, slot):
        return self.submit(node, self.sign(name, self.tx.build_payment_order_cancel_tx(
            **self._common(node, name), slot=slot)))

    def request(self, node, name, instance, amount=0, key="", send=True):
        payload = self.sign(name, self.tx.build_payment_request_tx(
            **self._common(node, name), instance=instance, amount=amount, key=key))
        return self.submit(node, payload) if send else payload

    def transfer_payload(self, node, name, to, amount):
        seq, tip = self._envelope(node, name)
        return self.sign(name, {
            "tx_type": "user_tx", "sender_pubkey": self.pk(name), "sequence_number": seq,
            "expiration_time": int(time.time()) + 3600, "expire_at_height": tip + 1000,
            "fee_limit": "10000",
            "operations": {"1": [[self.pk(name), self.pk(to), str(amount)]]}})


def data(node, command):
    answer = node.rpc(command)
    if answer.get("status") != "ok":
        raise RuntimeError(f"{command.split()[0]} failed: {json.dumps(answer)[:300]}")
    return answer["data"]


def checktx(node, payload):
    return node.rpc("checktx estimate '" + json.dumps(payload, separators=(",", ":")) + "'")


def recompute_head(sg, records, payee):
    """What a reader computes from the records a node served for an address."""
    sys.path.insert(0, sg_tree(sg))
    from consensus import payments
    return payments.payee_head(records, payee)


def sg_tree(sg):
    return os.path.dirname(os.path.dirname(os.path.abspath(sg.tx.__file__)))


def book_rows(node):
    """The payment book as it is on disk, read-only."""
    con = sqlite3.connect(f"file:{node.db_path}?mode=ro", uri=True, timeout=10)
    try:
        return sorted(con.execute("SELECT kind, key, body, due FROM payment_book_v2").fetchall())
    finally:
        con.close()


def mine(node, label, blocks=1, allow_empty=False):
    return check(label, produce(node, node.height() + blocks, allow_empty=allow_empty))


def confirmed(node, res, label, timeout=240):
    tx_hash = (res.get("data") or {}).get("tx_hash")
    done = wait_until(lambda: node.txstatus(tx_hash).get("status") == "confirmed",
                      f"{label} confirmed", timeout)
    check(f"{label}: confirmed", done, node.txstatus(tx_hash))
    return tx_hash


def month_of(now):
    t = datetime.fromtimestamp(now, tz=timezone.utc)
    return (t.year - 1970) * 12 + (t.month - 1)


class Oracle(base.Oracle):
    """main's balance oracle; the miner's column takes every fee."""

    def fee(self, name, amount):
        self.add(name, -amount)
        self.add("miner", amount)


# --------------------------------------------------------------------------- #
# scenarios
# --------------------------------------------------------------------------- #
def scenario_a(node, sg):
    say("a. an arrival is routed in the block of its transfer, with one fee (#35)")
    T = sg.texts
    orc = Oracle(node, sg, "a", ("owner", "payee", "third"))
    res = sg.order(node, "owner", 0, T.ROUTE, s=(2000, 1, 0, 9_999_999_999),
                   k=(sg.pk("payee"),), arrival=True)
    check("a: order admitted", ok(res), json.dumps(res)[:240])
    mine(node, "a: order mined")
    orc.fee("owner", BASE_FEE * (1 + sg.kib(T.ROUTE)))
    orc.verify("after the set")
    orders = data(node, f"getpaymentorders {sg.pk('owner')}")
    check("a: getpaymentorders shows the arrival order",
          orders["arrival_order"] == f"{sg.pk('owner')}/0"
          and [o["text_hash"] for o in orders["orders"]] == [sg.hash_of(T.ROUTE)], orders)

    payload = sg.transfer_payload(node, "third", "owner", 101)
    preview = checktx(node, payload)
    steps = (preview.get("data") or {}).get("payment_steps") or []
    check("a: checktx shows the arrival step before the transfer is sent",
          ok(preview) and len(steps) == 1 and steps[0]["outcome"] == "paid"
          and steps[0]["actions"][0]["amount"] == 20
          and steps[0]["actions"][0]["to"] == sg.pk("payee"), json.dumps(preview)[:300])
    res = sg.submit(node, payload)
    check("a: transfer admitted", ok(res), json.dumps(res)[:240])
    mine(node, "a: transfer mined")
    tx_hash = (res.get("data") or {}).get("tx_hash")
    orc.add("third", -101); orc.fee("third", BASE_FEE)
    orc.add("owner", 81); orc.add("payee", 20)
    orc.verify("after the transfer: 20 routed, 81 kept, one fee")
    status = node.txstatus(tx_hash)
    check("a: gettxstatus gives the transfer the record of its step",
          status.get("status") == "confirmed" and len(status.get("payments") or []) == 1
          and status["payments"][0]["outcome"] == "paid", status)

    got = data(node, f"getpayments {sg.pk('payee')}")
    check("a: the payee's records recompute the committed count and head",
          got["count"] == 1 and recompute_head(sg, got["records"], sg.pk("payee"))
          == (got["count"], got["head"]), got)
    return orc


def scenario_b(node, sg, deadline, orc):
    say("b. an amount is held for a third party under a rule (#63)")
    T = sg.texts
    res = sg.order(node, "owner", 2, T.OPEN, s=(0, deadline, 0, 0, 0, 0, deadline),
                   h=(sg.hash_of(T.TIMELOCK),), under=(T.TIMELOCK,))
    check("b: order admitted", ok(res), json.dumps(res)[:240])
    mine(node, "b: order mined")
    orc.fee("owner", BASE_FEE * (1 + sg.kib(T.OPEN, T.TIMELOCK)))
    res = sg.request(node, "owner", f"{sg.pk('owner')}/2", amount=3000, key=sg.pk("ward"))
    check("b: request admitted", ok(res), json.dumps(res)[:240])
    mine(node, "b: request mined")
    orc.add("owner", -3000); orc.fee("owner", BASE_FEE)
    orc.verify("after the hold")
    for who, role in (("ward", "beneficiary"), ("owner", "source"), ("owner", "owner")):
        held = data(node, f"getholdings {sg.pk(who)} {role}")
        check(f"b: getholdings shows it to its {role}",
              held["held"] == 3000 and len(held["holdings"]) == 1
              and held["holdings"][0]["wake"] == deadline, held)


def scenario_c(node, sg, wake, orc):
    say("c. a rent is set for the clock (#34)")
    T = sg.texts
    today = datetime.fromtimestamp(time.time(), tz=timezone.utc).day
    res = sg.order(node, "tenant", 1, T.RENT, s=(500, today, 5, 0, 9_999_999_999),
                   k=(sg.pk("landlord"),), wake=wake, clock_fee_limit=50)
    check("c: order admitted", ok(res), json.dumps(res)[:240])
    mine(node, "c: order mined")
    orc.fee("tenant", BASE_FEE * (1 + sg.kib(T.RENT)))
    orc.verify("after the set: nothing is paid before the wake")
    view = data(node, f"getpaymentorders {sg.pk('tenant')}")["orders"][0]
    check("c: the order waits for its wake", view["wake"] == wake and view["paying_steps"] == 0, view)


def scenario_d(node, sg, orc, deadline, wake):
    say("d. node1 restarts with both wakes pending; the first block after they are due serves them")
    views = {
        "orders": {n: data(node, f"getpaymentorders {sg.pk(n)}") for n in ("owner", "tenant")},
        "holdings": data(node, f"getholdings {sg.pk('ward')}"),
        "payee": data(node, f"getpayments {sg.pk('payee')}"),
        "interface": data(node, "getpaymentinterface"),
        "head": base.head_fingerprint(node),
        "rows": book_rows(node),
    }
    check("d: the two texts stepped so far are the hot list", views["interface"]["hot_texts"] == 2,
          views["interface"]["hot_texts"])
    node.stop()
    node.start()
    check("d: node1 ready after restart", node.wait_ready(), "")
    after = {
        "orders": {n: data(node, f"getpaymentorders {sg.pk(n)}") for n in ("owner", "tenant")},
        "holdings": data(node, f"getholdings {sg.pk('ward')}"),
        "payee": data(node, f"getpayments {sg.pk('payee')}"),
        "interface": data(node, "getpaymentinterface"),
        "head": base.head_fingerprint(node),
        "rows": book_rows(node),
    }
    for part in views:
        check(f"d: {part} unchanged by the restart", after[part] == views[part])
    log = open(node.log_path, errors="replace").read().split("===== start")[-1]
    check("d: the hot texts were built before the node followed the tip",
          "hot text(s) built" in log and "Payment rules: 0 hot text(s)" not in log)

    due = max(deadline, wake) + 2
    say(f"   waiting {max(0, due - int(time.time()))}s for the wakes; nobody sends anything")
    check("d: both wakes are reached", wait_until(lambda: time.time() >= due, "the wakes", 300, 1.0))
    mine(node, "d: an empty block is sealed", allow_empty=True)
    orc.add("tenant", -500); orc.fee("tenant", BASE_FEE); orc.add("landlord", 500)
    # RENT and TIMELOCK had never been stepped: both are cold, and a block has
    # one cold step on the clock. The older wake took it; the other stays due.
    orc.verify("the rent is paid with its fee; the holding's wake stays due (one cold step a block)")
    held = data(node, f"getholdings {sg.pk('ward')}")
    check("d: the holding is still there after the first block", held["held"] == 3000, held)
    check("d: three texts are hot now",
          data(node, "getpaymentinterface")["hot_texts"] == 3)
    mine(node, "d: the next empty block is sealed", allow_empty=True)
    orc.add("owner", 3000 - BASE_FEE); orc.add("miner", BASE_FEE)
    orc.verify("what was held is back with its source, less the fee of the step")
    held = data(node, f"getholdings {sg.pk('ward')}")
    check("d: no holding is left", held["holdings"] == [], held)
    view = data(node, f"getpaymentorders {sg.pk('tenant')}")["orders"][0]
    check("d: the rent's next wake is in the next month",
          view["paying_steps"] == 1 and view["total_paid"] == 500 and view["wake"] > time.time()
          and month_of(view["wake"]) == month_of(time.time()) + 1, view)
    got = data(node, f"getpayments {sg.pk('landlord')}")
    check("d: the landlord's records recompute the committed head",
          got["count"] == 1 and recompute_head(sg, got["records"], sg.pk("landlord"))
          == (got["count"], got["head"]), got)


def scenario_e(node, sg):
    say("e. a second ask in the paid month pays its fee and nothing else")
    orc = Oracle(node, sg, "e", ("landlord", "tenant"))
    payload = sg.request(node, "landlord", f"{sg.pk('tenant')}/1", send=False)
    preview = checktx(node, payload)
    steps = (preview.get("data") or {}).get("payment_steps") or []
    check("e: checktx says the ask would pay nothing",
          ok(preview) and len(steps) == 1 and steps[0]["outcome"] == "nothing",
          json.dumps(preview)[:300])
    res = sg.submit(node, payload)
    check("e: ask admitted", ok(res), json.dumps(res)[:240])
    mine(node, "e: ask mined")
    orc.fee("landlord", BASE_FEE)
    orc.verify("the asker paid its fee; the tenant paid nothing")
    status = node.txstatus((res.get("data") or {}).get("tx_hash"))
    check("e: its record says nothing",
          [p["outcome"] for p in status.get("payments") or []] == ["nothing"], status)


def agreement(node1, node2, sg, label):
    target = base.head_fingerprint(node1)
    check(f"{label}: node2 reaches node1's head",
          wait_until(lambda: base.head_fingerprint(node2) == target, "head agreement", 600, 3.0),
          f"node1={target} node2={base.head_fingerprint(node2)}")
    check(f"{label}: head state hash agrees", base.head_fingerprint(node2)[1] == target[1])
    pks = [sg.pk(n) for n in ACTORS]
    check(f"{label}: all balances agree", all(node1.balance(p) == node2.balance(p) for p in pks))
    check(f"{label}: all sequences agree", all(node1.sequence(p) == node2.sequence(p) for p in pks))
    for command in ("getpaymentorders", "getholdings", "getpayments"):
        check(f"{label}: {command} agrees for every account",
              all(data(node1, f"{command} {p}") == data(node2, f"{command} {p}") for p in pks))
    check(f"{label}: the interface agrees (limits, struck, hot list)",
          data(node1, "getpaymentinterface") == data(node2, "getpaymentinterface"))
    if base.head_fingerprint(node1) == target:
        check(f"{label}: the rows of the book on disk are the same", book_rows(node1) == book_rows(node2),
              f"{len(book_rows(node1))} rows on node1, {len(book_rows(node2))} on node2")


def scenario_f(node1, node2, sg):
    say("f. node2 follows node1 from block 0 and agrees")
    check("f: node2 applied payment steps with its own engine",
          wait_until(lambda: node2.height() >= node1.height(), "node2 sync", 900, 3.0),
          f"node1={node1.height()} node2={node2.height()}")
    agreement(node1, node2, sg, "f")
    got = data(node2, f"getpayments {sg.pk('payee')}")
    check("f: node2 serves the payee the same records, and they reach the head",
          recompute_head(sg, got["records"], sg.pk("payee")) == (got["count"], got["head"]), got)


def scenario_g(node1, node2, sg):
    say("g. an order sent to node2 reaches node1 over gossip and is mined there")
    T = sg.texts
    orc = Oracle(node1, sg, "g", ("tenant2", "landlord2"))
    today = datetime.fromtimestamp(time.time(), tz=timezone.utc).day
    wake = int(time.time()) + 75
    res = sg.order(node2, "tenant2", 1, T.RENT, s=(500, today, 5, 0, 9_999_999_999),
                   k=(sg.pk("landlord2"),), wake=wake)
    check("g: node2 admits the order", ok(res), json.dumps(res)[:240])
    tx_hash = (res.get("data") or {}).get("tx_hash")
    check("g: node1 hears of it (payments gossip topic)",
          wait_until(lambda: node1.txstatus(tx_hash).get("status") in ("queued", "confirmed"),
                     "gossip to node1", 120, 1.0), node1.txstatus(tx_hash))
    check("g: node1's miner seals it",
          wait_until(lambda: node1.txstatus(tx_hash).get("status") == "confirmed",
                     "mined on node1", 300, 2.0), node1.txstatus(tx_hash))
    check("g: node2 sees it confirmed",
          wait_until(lambda: node2.txstatus(tx_hash).get("status") == "confirmed",
                     "confirmed on node2", 300, 2.0), node2.txstatus(tx_hash))
    orc.fee("tenant2", BASE_FEE)            # RENT is a text the book already holds
    orc.verify("the set cost one fee: its text was already in the book")
    return orc, wake


def scenario_h(node1, node2, sg, orc, wake):
    say("h. node1's own miner seals a block for the due wake, and node2 follows")
    say(f"   waiting {max(0, wake - int(time.time()))}s; no transaction, no createblock")
    paid = wait_until(lambda: node1.balance(sg.pk("landlord2")) == FUNDS + 500,
                      "the miner's wake", max(180, wake - int(time.time()) + 150), 2.0)
    check("h: the rent was paid by a block nobody asked for", paid,
          node1.balance(sg.pk("landlord2")))
    orc.add("tenant2", -500); orc.fee("tenant2", BASE_FEE); orc.add("landlord2", 500)
    orc.verify("the rent and its fee")
    check("h: node2 has paid it too",
          wait_until(lambda: node2.balance(sg.pk("landlord2")) == FUNDS + 500, "node2", 300, 2.0))
    agreement(node1, node2, sg, "h")


# --------------------------------------------------------------------------- #
def run(root, log_dir, deadline_s):
    root = os.path.abspath(root)
    base.DEADLINE[0] = time.time() + deadline_s
    keys = json.load(open(os.path.join(root, "keys.json")))
    node1 = Node("node1", root, keys, os.path.join(log_dir, "payments-e2e-node1.log"),
                 mining=False)
    node2 = Node("node2", root, keys, os.path.join(log_dir, "payments-e2e-node2.log"),
                 mining=False)
    assert_isolated(root, node1.paths() + node2.paths())
    for node in (node1, node2):
        if os.path.exists(node.db_path):
            raise SystemExit(f"REFUSING: {node.db_path} already exists; re-provision for a clean run")
    footprint = base.main_footprint() if _is_git_checkout() else None
    atexit.register(base.stop_all)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: sys.exit(130))
    sg = Signer(keys, node1.tree)
    try:
        node1.start()
        if not node1.wait_ready():
            say("node1 did not become ready")
            return 2
        iface = data(node1, "getpaymentinterface")
        check("payment rules are active from block 0 (genesis --payment-rules)",
              iface["active"] is True and len(iface["network"]) == 64, iface)
        scenario_a(node1, sg)
        now = int(time.time())
        deadline, wake = now + 100, now + 90
        orc = Oracle(node1, sg, "b-d", ("owner", "ward", "tenant", "landlord"))
        scenario_b(node1, sg, deadline, orc)
        scenario_c(node1, sg, wake, orc)
        scenario_d(node1, sg, orc, deadline, wake)
        scenario_e(node1, sg)

        say("restarting node1 with its own miner enabled")
        node1.stop()
        node1.mining = True
        node1.start()
        if not node1.wait_ready():
            say("node1 did not become ready with mining enabled")
            return 2
        node1.peer_id = node1.peer_id or node1._peer_id()
        node2.bootstrap = [{"peer_id": node1.peer_id,
                            "addrs": [f"/ip4/127.0.0.1/tcp/{node1.p2p_port}"]}]
        say(f"node2 bootstrap: {node2.bootstrap}")
        node2.start()
        if not node2.wait_ready():
            say("node2 did not become ready")
            return 2
        scenario_f(node1, node2, sg)
        orc, wake = scenario_g(node1, node2, sg)
        scenario_h(node1, node2, sg, orc, wake)
    finally:
        base.stop_all()
    if footprint is not None:
        check("main repository data/ and node.db untouched", base.main_footprint() == footprint)
    say("")
    if base.FAILED:
        say(f"{len(base.FAILED)} check(s) FAILED:")
        for name in base.FAILED:
            say(f"  - {name}")
        return 1
    say("All checks passed.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=["provision", "run"])
    parser.add_argument("--dir", default=os.path.join(REPO, ".local", "payments-e2e"))
    parser.add_argument("--log-dir", default=os.path.join(REPO, ".local"))
    parser.add_argument("--overlay-worktree", action="store_true",
                        help="provision: also copy uncommitted tracked edits over the exported HEAD")
    parser.add_argument("--deadline", type=int, default=3000, help="overall seconds")
    args = parser.parse_args(argv)
    os.makedirs(args.log_dir, exist_ok=True)
    if args.mode == "provision":
        return provision(args.dir, args.overlay_worktree)
    base.require_native()
    return run(args.dir, args.log_dir, args.deadline)


if __name__ == "__main__":
    raise SystemExit(main())
