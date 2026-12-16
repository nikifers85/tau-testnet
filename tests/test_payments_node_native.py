"""Payment rules on a booted node with the REAL Tau engine everywhere (bounty 01, the node slice).

A node is booted from a genesis made with `--payment-rules --base-fee 10`.
Every transaction enters as a client's does (`sendtx.queue_transaction`: main's
envelope and signature checks, admission against the tip, the fee estimate in
main's admission context, the mempool) and every block is sealed by
`createblock.create_block_from_mempool` (main's proposal, `apply_block`,
`chain_state.process_new_block`, the commit to SQLite).  The fee of every
transaction and of every clock step comes from main's own fee rule on the real
engine; every payment step is evaluated by tau-lang through main's policy worker.

Then the chain is rebuilt with `chain_state.rebuild_state_from_blockchain(0)`.
`[HASH_TRACE]` lines give the four state-hash components per block on both
paths; they must agree at every block.

What the chain does: an arrival routed in the block of the transfer (#35); a
transfer its recipient's rule refuses, stopped at admission; a rent paid by a
block that carries no transaction, sealed because the wake was due (#34); a
second ask that pays nothing; an amount held and returned by the clock at its
deadline with nobody online (#63); seventeen asks of which a block takes
sixteen and the pool keeps one.

One subprocess, as tests/test_retractable_native.py: stream typing is
process-global in the native engine and the child os._exit()s after its verdict.
Run this file on its own.
"""
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest


def _native_available():
    try:
        import tau_native
        tau_native.load_tau_module()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _native_available(), reason="native tau module not built")

_REPO = pathlib.Path(__file__).resolve().parent.parent
SENTINEL = "PAYMENTS_NATIVE_RESULT "
FEE = 10
START = 1_000_000

_CHILD_SRC = r'''
import hashlib, json, logging, os, subprocess, sys, time
os.environ["TAU_ENV"] = "test"
os.environ["TAU_FORCE_TEST"] = "0"
os.environ["TAU_HASH_TRACE"] = "1"
os.environ["TAU_PAYMENT_VERIFY_ROOT"] = "1"    # every root is also summed over all rows

_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(logging.Formatter("LOG %(name)s %(levelname)s %(message)s"))
logging.getLogger().addHandler(_handler)
logging.getLogger().setLevel(logging.WARNING)

SENTINEL = "PAYMENTS_NATIVE_RESULT "
WORK = os.environ["PAYMENTS_WORK"]
FEE = 10
notes = []

def note(msg):
    notes.append(msg)
    print("NOTE " + msg)
    sys.stdout.flush()

def emit(obj):
    obj["notes"] = notes
    print("\n" + SENTINEL + json.dumps(obj))
    sys.stdout.flush()
    os._exit(0)

from tests import bls_keys
ACTORS = ("miner", "alice", "bob", "carol", "dave", "erin")
SK = {name: int.from_bytes(hashlib.sha256(("payments-native-" + name).encode()).digest(), "big")
            % bls_keys.CURVE_ORDER for name in ACTORS}
PK = {name: bls_keys.pubkey_hex(SK[name]) for name in ACTORS}
NOBODY = "ab" * 48                     # 96 hex characters that are no key

genesis_path = os.path.join(WORK, "genesis.json")
cmd = [sys.executable, "scripts/gen_genesis.py", "--validator-privkey", format(SK["miner"], "064x"),
       "--base-fee", str(FEE), "--network-id", "tau-payments-native", "--payment-rules",
       "--out", genesis_path]
for name in ("alice", "bob", "carol", "dave", "erin"):
    cmd += ["--account", PK[name] + ":1000000"]
subprocess.run(cmd, check=True, capture_output=True)

import config
config.set_database_path(os.path.join(WORK, "node.db"))
config.MINER_PRIVKEY = format(SK["miner"], "064x")
config.MINER_PUBKEY = PK["miner"]
config.MINER_PUBKEYS = [PK["miner"]]
import db
db._db_conn = None
db.init_db()
import tau_native, tau_manager, chain_state
from commands import sendtx, createblock
import consensus.payments as payments
from payments_ref import form, texts

chain_state.load_genesis(genesis_path)
tau_manager.tau_direct_interface = tau_native.TauInterface(config.TAU_PROGRAM_FILE)
tau_manager.tau_test_mode = False
tau_manager.tau_process_ready.set()
plan = chain_state.get_tau_restore_plan(use_persisted_state=False)
chain_state.replay_tau_restore_plan(plan, source_prefix="startup")
tau_manager.tau_ready.set()
NETWORK = db.get_genesis_hash()
note("booted; plan entries=%d; payment rules active=%s"
     % (len(plan), chain_state._lifecycle_manager.payment_rules_active))

T = {name: form.screen(text).text_hash for name, text in texts.ALL.items()}
FAR = 9_999_999_999

def bal(n):
    return int(chain_state.get_balance(PK[n]))

def book():
    return chain_state._lifecycle_manager.payments

def head():
    return int(db.get_canonical_head_block()["header"]["block_number"])

_seq = {}
def next_seq(name):
    """The chain's sequence, or one past the last this script signed for the name."""
    chain = int(chain_state.get_sequence_number(PK[name]))
    _seq[name] = max(chain, _seq.get(name, 0))
    value = _seq[name]
    _seq[name] += 1
    return value

def submit(name, tx_type, fields, expect_refusal=False):
    payload = {"tx_type": tx_type, "sender_pubkey": PK[name], "sequence_number": next_seq(name),
               "expiration_time": int(time.time()) + 3600, "expire_at_height": head() + 50,
               "fee_limit": "1000"}
    payload.update(fields)
    bls_keys.sign_payload(payload, SK[name])
    res = sendtx.queue_transaction(json.dumps(payload), propagate=False)
    if not res.get("ok"):
        _seq[name] -= 1
        if not expect_refusal:
            note("REJECTED " + json.dumps(res, default=str)[:400])
    return res

def regs(s=(), k=(), h=()):
    return (list(s) + [0] * 8)[:8] + (list(k) + [""] * 2)[:2] + (list(h) + [""] * 2)[:2]

def order(name, slot, text, *, s=(), k=(), h=(), wake=0, arrival=False, under=()):
    return submit(name, "payment_order_set", {
        "network": NETWORK, "slot": slot, "text": text, "under_texts": list(under),
        "registers": regs(s, k, h), "wake": wake, "arrival": arrival, "clock_fee_limit": None})

def ask(name, instance, amount=0, key=""):
    return submit(name, "payment_request",
                  {"network": NETWORK, "instance": instance, "amount": amount, "key": key})

def cancel(name, slot):
    return submit(name, "payment_order_cancel", {"network": NETWORK, "slot": slot})

def resync(name):
    """After a transaction of `name` was rejected in a block: sign from the chain's sequence again."""
    _seq[name] = int(chain_state.get_sequence_number(PK[name]))

def transfer(name, to_pk, amount, **kw):
    return submit(name, "user_tx", {"operations": {"1": [[PK[name], to_pk, str(amount)]]}}, **kw)

def seal(**kw):
    res = createblock.create_block_from_mempool(**(kw or {"allow_empty": True}))
    if "block_hash" not in res and not kw.get("wake_if_due"):
        note("SEAL FAILED " + json.dumps(res, default=str)[:300])
    return res

def wait_until(moment):
    while time.time() < moment:
        time.sleep(0.25)

def snap(label):
    b = book()
    return {"label": label, "height": head(),
            "bal": {n: bal(n) for n in ACTORS},
            "seq": {n: int(chain_state.get_sequence_number(PK[n])) for n in ACTORS},
            "held": b.held_total(), "root": b.root().hex(), "hot": list(b.hot),
            "orders": sorted(b.orders), "holdings": len(b.holdings),
            "pool": int(db.count_mempool_txs()),
            "records": [[r["height"], r["instance"], r["trigger"], r["outcome"], r["fee"],
                         [[a["amount"], a["to"], a["holding"] != ""] for a in r["actions"]]]
                        for r in db.get_canonical_payment_records()],
            "disk": payments.PaymentBook.restore(db.load_payment_state()[1]).root().hex(),
            "writes": dict(db.payment_write_stats), "rows": len(b.rows()),
            "table_is_the_book": sorted(db._db_conn.execute(
                "SELECT kind, key, body, due FROM payment_book_v2").fetchall()) == sorted(b.rows())}

# Genesis carries no consensus proof and the in-process rebuild verifies it
# anyway; everything after block 0 keeps its real header verification.
from consensus.engine import TauConsensusEngine
_verify = TauConsensusEngine.verify_block_header
def _verify_but_genesis(self, *args, **kwargs):
    blk = next((a for a in args if hasattr(a, "header")), None)
    if blk is not None and blk.header.block_number == 0:
        return True
    return _verify(self, *args, **kwargs)
TauConsensusEngine.verify_block_header = _verify_but_genesis

# Count the blocks main builds on a disposable proposal evaluator (its mining path).
_speculative = createblock._speculative_proposal
proposals = []
def _counted(*args, **kwargs):
    proposal = _speculative(*args, **kwargs)
    proposals.append(proposal is not None)
    return proposal
createblock._speculative_proposal = _counted

# RENT reads the day of the month: stay clear of a day's last minutes.
while 86400 - (int(time.time()) % 86400) < 180:
    time.sleep(5)
TODAY = time.gmtime().tm_mday

snaps = [snap("genesis")]
seal(); snaps.append(snap("warm"))                 # a tip timestamp near the wall clock

# --- two arrival orders: a route to carol, and one whose rule names no key --------
order("bob", 0, texts.ROUTE, s=(2000, 1, 0, FAR), k=(PK["carol"],), arrival=True)
order("dave", 0, texts.ROUTE, s=(2000, 1, 0, FAR), k=(NOBODY,), arrival=True)
seal(); snaps.append(snap("orders"))

# --- an arrival, routed in the block of the transfer; and one refused at admission ---
transfer("erin", PK["bob"], 101)
refused = transfer("erin", PK["dave"], 55, expect_refusal=True)
seal(); snaps.append(snap("arrival"))

# --- a rent the clock pays, in a block sealed because the wake is due --------------
WAKE = int(time.time()) + 8
RENT_KEY = payments.order_key(PK["alice"], 1)
order("alice", 1, texts.RENT, s=(500, TODAY, 5, 0, FAR), k=(PK["bob"],), wake=WAKE)
seal(); snaps.append(snap("rent-set"))
early = seal(wake_if_due=True)                     # nothing is due: no block
early_height = head()
due_seen_by_storage_before = db.has_due_payments(int(time.time()))
wait_until(WAKE + 1)
due_seen_by_storage = db.has_due_payments(int(time.time()))
woken = seal(wake_if_due=True)                     # the pool is empty; the wake is the reason
snaps.append(snap("rent-paid"))

# --- anyone may ask; the month is paid, so the ask pays its fee and nothing else -----
ask("carol", RENT_KEY)
seal(); snaps.append(snap("second-ask"))

# --- an amount held under TIMELOCK, returned by the clock at its deadline -----------
DEADLINE = int(time.time()) + 9
VAULT_KEY = payments.order_key(PK["erin"], 2)
order("erin", 2, texts.OPEN, s=(0, DEADLINE, 0, 0, 0, 0, DEADLINE), h=(T["TIMELOCK"],),
      under=(texts.TIMELOCK,))
order("alice", 3, texts.ROUTE, s=(1, 1, 0, FAR), k=(PK["bob"],))     # an order to cancel below
seal(); snaps.append(snap("vault-set"))
# One block: a cancel; an ask of the cancelled order, admitted at the tip and
# rejected in the block; and the ask that makes the holding. The proposer drops
# the rejected one, so the holding's transaction moves up a place in the sealed block.
SPARE_KEY = payments.order_key(PK["alice"], 3)
cancel("alice", 3)
stale = ask("carol", SPARE_KEY)
ask("erin", VAULT_KEY, amount=3000, key=PK["dave"])
held_block = seal(); snaps.append(snap("held"))
resync("carol")
wait_until(DEADLINE + 1)
seal(wake_if_due=True)
snaps.append(snap("refund"))

# --- seventeen asks: a block starts sixteen steps, the seventeenth waits in the pool ---
for _ in range(17):
    ask("carol", RENT_KEY)
seal(); snaps.append(snap("sixteen"))
seal(); snaps.append(snap("seventeenth"))

final_meta = chain_state._lifecycle_manager.consensus_meta_hash().hex()
rr = chain_state.rebuild_state_from_blockchain(0)
replayed = snap("replayed")
emit({"snaps": snaps, "replay_ok": rr.ok, "replay_stopped": rr.stopped_at_block,
      "replay_reason": rr.reason, "replayed": replayed, "pk": PK, "fee": FEE,
      "refused": refused, "early": {k: str(v)[:120] for k, v in early.items()},
      "early_height": early_height, "woken_txs": len(woken.get("transactions", [])) if isinstance(woken, dict) else -1,
      "woken_ok": "block_hash" in woken, "due_before": due_seen_by_storage_before,
      "due_after": due_seen_by_storage, "final_meta": final_meta,
      "replayed_meta": chain_state._lifecycle_manager.consensus_meta_hash().hex(),
      "proposals": proposals, "stale": stale,
      "held_block_txs": len(held_block.get("transactions", [])) if isinstance(held_block, dict) else -1,
      "keys": {"rent": RENT_KEY, "vault": VAULT_KEY}, "kib": {
          name: (len(form.screen(text).text.encode()) + 1023) // 1024 for name, text in texts.ALL.items()}})
'''

_HASH_TRACE_RE = re.compile(
    r"\[HASH_TRACE\] blk=(?P<blk>\d+) replay=(?P<replay>True|False) "
    r"state=(?P<state>[0-9a-f]+) \| cons=(?P<cons>[0-9a-f]+) app=(?P<app>[0-9a-f]+) "
    r"acc=(?P<acc>[0-9a-f]+) meta=(?P<meta>[0-9a-f]+)"
)


def _parse_trace(stdout):
    out = {}
    for m in _HASH_TRACE_RE.finditer(stdout):
        out[(int(m.group("blk")), m.group("replay") == "True")] = {
            k: m.group(k) for k in ("state", "cons", "app", "acc", "meta")
        }
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    work = tmp_path_factory.mktemp("payments_native")
    script = work / "child.py"
    script.write_text(_CHILD_SRC)
    env = dict(os.environ)
    env["PAYMENTS_WORK"] = str(work)
    env["PYTHONPATH"] = str(_REPO) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                          env=env, cwd=str(_REPO), timeout=900)
    line = next((l for l in proc.stdout.splitlines() if l.startswith(SENTINEL)), None)
    assert line is not None, (
        f"child produced no verdict\nSTDOUT:\n{proc.stdout[-6000:]}\nSTDERR:\n{proc.stderr[-3000:]}")
    result = json.loads(line[len(SENTINEL):])
    result["trace"] = _parse_trace(proc.stdout)
    result["stdout"] = proc.stdout
    return result


def _snap(run, label):
    return next(s for s in run["snaps"] if s["label"] == label)


def _delta(run, before, after, who):
    return _snap(run, after)["bal"][who] - _snap(run, before)["bal"][who]


def test_nothing_was_refused_that_should_have_been_admitted(run):
    assert not any(n.startswith(("REJECTED", "SEAL FAILED")) for n in run["notes"]), run["notes"]
    assert "payment rules active=True" in run["notes"][0]


def test_a_set_pays_one_fee_and_one_more_per_started_kib_of_new_text(run):
    kib = run["kib"]
    # the two ROUTE orders are in one block: the text is new to the first of them only
    paid = sorted(-_delta(run, "warm", "orders", who) for who in ("bob", "dave"))
    assert paid == [FEE, FEE * (1 + kib["ROUTE"])]
    assert -_delta(run, "arrival", "rent-set", "alice") == FEE * (1 + kib["RENT"])
    new_kib = (1052 + 403 + 1023) // 1024                    # OPEN and TIMELOCK, brought together
    assert -_delta(run, "second-ask", "vault-set", "erin") == FEE * (1 + new_kib)
    assert -_delta(run, "second-ask", "vault-set", "alice") == FEE   # ROUTE is in the book already
    assert _snap(run, "orders")["hot"] == []                 # a set steps nothing


def test_an_arrival_is_routed_in_the_block_of_the_transfer_with_one_fee(run):
    assert _delta(run, "orders", "arrival", "erin") == -101 - FEE
    assert _delta(run, "orders", "arrival", "bob") == 81
    assert _delta(run, "orders", "arrival", "carol") == 20
    assert _delta(run, "orders", "arrival", "miner") == FEE
    (record,) = _snap(run, "arrival")["records"]
    assert record[2:5] == [1, "paid", 0]
    assert record[5] == [[20, run["pk"]["carol"], False]]


def test_a_transfer_its_recipients_rule_refuses_is_stopped_at_admission(run):
    refused = run["refused"]
    assert refused.get("ok") is False and "arrival rule" in json.dumps(refused)
    assert "RECIPIENT" in json.dumps(refused)
    assert _delta(run, "orders", "arrival", "dave") == 0
    assert _snap(run, "arrival")["seq"]["erin"] == 1         # one transaction of erin's, not two


def test_the_rent_is_paid_by_a_block_with_no_transaction_sealed_because_the_wake_was_due(run):
    assert "block_hash" not in run["early"], run["early"]    # before the wake: no block
    assert run["early_height"] == _snap(run, "rent-set")["height"]
    assert run["due_before"] is False and run["due_after"] is True
    assert run["woken_ok"] and run["woken_txs"] == 0
    assert _snap(run, "rent-paid")["height"] == _snap(run, "rent-set")["height"] + 1
    assert _delta(run, "rent-set", "rent-paid", "alice") == -500 - FEE
    assert _delta(run, "rent-set", "rent-paid", "bob") == 500
    assert _delta(run, "rent-set", "rent-paid", "miner") == FEE
    record = _snap(run, "rent-paid")["records"][-1]
    assert record[1:5] == [run["keys"]["rent"], 3, "paid", FEE]


def test_a_second_ask_pays_its_fee_and_nothing_else(run):
    assert _delta(run, "rent-paid", "second-ask", "carol") == -FEE
    assert _delta(run, "rent-paid", "second-ask", "bob") == 0
    assert _delta(run, "rent-paid", "second-ask", "alice") == 0
    assert _snap(run, "second-ask")["records"][-1][1:5] == [run["keys"]["rent"], 2, "nothing", FEE]


def test_what_is_held_is_out_of_every_account_and_comes_back_at_the_deadline(run):
    held, refund = _snap(run, "held"), _snap(run, "refund")
    assert held["held"] == 3000 and held["holdings"] == 1
    assert _delta(run, "vault-set", "held", "erin") == -3000 - FEE
    assert sum(held["bal"].values()) == 5 * START - 3000     # main's supply check counted it
    assert refund["held"] == 0 and refund["holdings"] == 0
    assert _delta(run, "held", "refund", "erin") == 3000 - FEE   # the fee came out of the holding
    assert _delta(run, "held", "refund", "dave") == 0
    assert refund["records"][-1][2:5] == [3, "paid", FEE]
    assert sum(refund["bal"].values()) == 5 * START


def test_a_transaction_rejected_in_the_block_is_dropped_and_leaves_nothing_behind(run):
    """The ask of an order that the same block cancels first: admitted at the
    tip, rejected in the block, not in the sealed block, not charged.  The
    holding made by the transaction after it has the id every node recomputes:
    test_replay_reproduces_every_block compares that block too."""
    assert run["stale"].get("ok") is True                    # admitted: the order stood at the tip
    assert run["held_block_txs"] == 2                        # the cancel and the holding's ask
    assert _delta(run, "vault-set", "held", "alice") == -FEE
    assert _delta(run, "vault-set", "held", "carol") == 0
    assert _snap(run, "held")["seq"]["carol"] == _snap(run, "vault-set")["seq"]["carol"]
    assert _snap(run, "held")["pool"] == 0
    assert run["keys"]["rent"] in _snap(run, "held")["orders"]
    assert len(_snap(run, "held")["orders"]) == len(_snap(run, "vault-set")["orders"]) - 1


def test_every_block_was_built_on_mains_proposal_evaluator(run):
    assert run["proposals"] and all(run["proposals"]), run["proposals"]


def test_a_block_takes_sixteen_asks_and_the_pool_keeps_the_seventeenth(run):
    sixteen, last = _snap(run, "sixteen"), _snap(run, "seventeenth")
    assert sixteen["pool"] == 1 and last["pool"] == 0
    assert _delta(run, "refund", "sixteen", "carol") == -16 * FEE
    assert _delta(run, "sixteen", "seventeenth", "carol") == -FEE
    assert len(last["records"]) - len(_snap(run, "refund")["records"]) == 17
    assert last["seq"]["carol"] == 18                        # one ask before, seventeen here


def test_the_book_on_disk_is_the_book_in_memory_after_every_block(run):
    for snapshot in run["snaps"]:
        assert snapshot["disk"] == snapshot["root"], snapshot["label"]


def test_a_commit_writes_the_rows_its_block_changed(run):
    """The node mined these blocks itself: each was applied on the book in
    memory, so after the first write of the table every commit wrote only the
    rows its block changed, under the token main's clause registry uses."""
    snaps = run["snaps"]
    assert all(snapshot["table_is_the_book"] for snapshot in snaps)
    first, last = snaps[0]["writes"], snaps[-1]["writes"]
    assert last["full"] == first["full"], (first, last)
    commits = last["delta"] - first["delta"]
    assert commits >= 8, (first, last)
    # a block touched a few rows of a book that held more
    assert (last["rows"] - first["rows"]) / commits < max(s["rows"] for s in snaps), (first, last)


def test_replay_reproduces_every_block(run):
    assert run["replay_ok"], (
        f"rebuild stopped at {run['replay_stopped']}: {run['replay_reason']}\n{run['stdout'][-3000:]}")
    last = max(s["height"] for s in run["snaps"])
    trace = run["trace"]
    for blk in range(1, last + 1):
        mined, replayed = trace.get((blk, False)), trace.get((blk, True))
        assert mined is not None, f"no mine trace for block {blk}"
        assert replayed is not None, f"no replay trace for block {blk}"
        assert mined == replayed, f"block {blk} diverges: mine={mined} replay={replayed}"


def test_replayed_state_equals_mined_state(run):
    final, replayed = _snap(run, "seventeenth"), run["replayed"]
    for key in ("bal", "seq", "held", "root", "hot", "orders", "holdings", "records", "disk"):
        assert replayed[key] == final[key], key
    assert run["replayed_meta"] == run["final_meta"]


def test_the_book_moves_the_meta_hash_when_it_changes_and_only_then(run):
    trace = run["trace"]
    heights = {s["label"]: s["height"] for s in run["snaps"]}

    def meta(label):
        return trace[(heights[label], False)]["meta"]

    assert meta("orders") != meta("warm")
    assert meta("arrival") != meta("orders")
    assert meta("rent-paid") != meta("rent-set")
    assert meta("refund") != meta("held")
