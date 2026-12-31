"""Receive parts (bounty 03) on the REAL Tau engine.

Direct verdicts: the stock parts of the design, screened by the receive screen,
built and stepped by main's policy worker on records the node builds, and the
hold cap found by asking the engine.

Chain cases: a booted node in a child process (stream typing is process-global
in the native engine and it can segfault on teardown, so a child os._exit()s
after emitting its verdict) with receive parts switched on: parts set through
rule_change_request, then transfers, a batch, parks and an approval request
through admission and sealed blocks, and a transfer that skips admission refused
in the block. A second child runs with them off. Run this file on its own.
"""
import json
import subprocess
import sys

import pytest

from consensus import sender_policy
from consensus.admission import _screen_receive_domains
from test_rule_change_guard_native import (
    REPO, SENTINEL, _CHILD_SRC, _env, _native_available, real,  # noqa: F401
)

pytestmark = pytest.mark.skipif(not _native_available(), reason="native tau module not built")

ALLOW, BLOCK = "{ #x000001 }:bv[24]", "{ #x000000 }:bv[24]"
KIND, TIME, HOLD_S, HOLD_B, RECALL, ORIGIN = 460, 461, 462, 463, 464, 465
A, C, R, S = "a" * 96, "c" * 96, "e" * 96, "f" * 96
NOW = 1_800_000_000


def u64(i):
    return f"i{i}[t]:bv[64]"


def lit(n, w=64):
    return f"{{ {n} }}:bv[{w}]"


def klit(k):
    return f"{{ #x{k} }}:bv[384]"


def gate(cond):
    return f"( {cond} ) ? ( o5[t]:bv[24] = {ALLOW} ) : ( o5[t]:bv[24] = {BLOCK} )"


def senders(*keys):
    return gate(" || ".join(f"i3[t]:bv[384] = {klit(k)}" for k in keys))


def hold_cap(seconds, blocks):
    return gate(
        f"( !( {u64(KIND)} = {lit(2)} ) && !( {u64(KIND)} = {lit(3)} ) )"
        f" || ( {u64(KIND)} = {lit(2)} && {u64(HOLD_S)} <= {lit(seconds)}"
        f" && {u64(HOLD_B)} <= {lit(blocks)} )"
        f" || ( {u64(KIND)} = {lit(3)} && {u64(HOLD_B)} <= {lit(blocks)} )")


def amounts(limit):
    return gate(f"i1[t]:bv[24] <= {lit(limit, 24)} || {u64(KIND)} = {lit(1)}")


PARTS = {
    "senders A": senders(A),
    "instant only": hold_cap(0, 0),
    "held up to 10 minutes": hold_cap(600, 0),
    "held up to 5 blocks": hold_cap(0, 5),
    "above 100 only at once": amounts(100),
}


def _values(kind, payer=A, amount=100, hold_s=0, hold_b=0, recall=0):
    record = sender_policy.receive_record(kind, NOW, hold_seconds=hold_s,
                                          hold_blocks=hold_b, recall=recall)
    return sender_policy.receive_values(
        {1: str(amount), 3: klit(payer), 4: klit(R)}, record)


def _allows(name, **rec):
    return not sender_policy.clause_blocks(PARTS[name], _values(**rec), pool="apply")[0]


@pytest.mark.parametrize("name", sorted(PARTS))
def test_each_stock_part_passes_the_receive_screen_and_builds(real, name):
    assert _screen_receive_domains(PARTS[name]) is None
    result = real.validate(PARTS[name])
    assert result.ok, result.error


@pytest.mark.parametrize("name,rec,allowed", [
    ("senders A", dict(kind=1, payer=A), True),                       # #47 case 1
    ("senders A", dict(kind=1, payer=C), False),
    ("instant only", dict(kind=1), True),                             # #76 case 1
    ("instant only", dict(kind=2, hold_s=60, recall=1), False),
    ("instant only", dict(kind=2, hold_b=5, recall=1), False),
    ("instant only", dict(kind=3, hold_b=100), False),
    ("held up to 10 minutes", dict(kind=2, hold_s=600, recall=1), True),   # #76 case 2
    ("held up to 10 minutes", dict(kind=2, hold_s=601, recall=1), False),
    ("held up to 10 minutes", dict(kind=2, hold_s=3600, recall=1), False),
    ("held up to 5 blocks", dict(kind=2, hold_b=5, recall=1), True),
    ("held up to 5 blocks", dict(kind=3, hold_b=6), False),
    ("above 100 only at once", dict(kind=2, amount=101, hold_s=60), False),
    ("above 100 only at once", dict(kind=1, amount=5000), True),
])
def test_the_engine_verdict_on_the_record_the_node_builds(real, name, rec, allowed):
    assert _allows(name, **rec) is allowed


@pytest.mark.parametrize("name,field,refused,cap", [
    ("held up to 10 minutes", HOLD_S, 3600, 600),
    ("held up to 10 minutes", HOLD_S, 601, 600),
    ("held up to 5 blocks", HOLD_B, 100, 5),
])
def test_the_cap_is_found_by_asking_the_engine(real, name, field, refused, cap):
    kind = 2
    values = _values(kind, **({"hold_s": refused} if field == HOLD_S else {"hold_b": refused}),
                     recall=1)
    assert sender_policy.hold_cap(PARTS[name], values, field, refused, pool="apply") == cap


def test_instant_only_is_a_cap_of_zero(real):
    values = _values(2, hold_s=60, recall=1)
    assert sender_policy.hold_cap(PARTS["instant only"], values, HOLD_S, 60,
                                  pool="apply") == 0


def test_a_sender_list_has_no_cap(real):
    values = _values(2, payer=C, hold_s=60, recall=1)
    assert sender_policy.hold_cap(PARTS["senders A"], values, HOLD_S, 60, pool="apply") is None


# --- the node -----------------------------------------------------------------------

CHILD_ACTORS = ("miner", "a", "c", "r", "s", "t", "x")
_PROLOGUE = _CHILD_SRC.split("GUARD_TEXT = os.environ")[0]
for _old, _new in (
    ('ACTORS = ("miner", "alice", "bob")', 'ACTORS = %r' % (CHILD_ACTORS,)),
    ('for name in ("alice", "bob"):', 'for name in ("a", "c", "r", "s", "t", "x"):'),
):
    assert _old in _PROLOGUE
    _PROLOGUE = _PROLOGUE.replace(_old, _new)

_TAIL = r'''
import tau_defs
from commands.sendtx import _compute_transaction_message_id
from consensus import sender_policy
TEXTS = json.loads(os.environ["RECV_TEXTS"])
NAMES = ("a", "c", "r", "s", "t", "x")
ACTIVE = tau_defs.RECEIVE_PARTS_ACTIVE
out = {"pk": PK, "active": ACTIVE}

def res_of(res):
    return {"ok": bool(res.get("ok")), "code": res.get("code"),
            "details": res.get("details"), "message": res.get("message")}

def set_part(name, part, text):
    p = cli_tx.build_rule_change_request_tx(
        sender_pubkey=PK[name], sequence_number=seq(name),
        expiration_time=int(time.time()) + 3600, expire_at_height=head() + 50,
        kind=1, rule_text=text, approvers={}, fee_limit="1000")
    p["part"] = part        # main's CLI builder stops at 4; the node decides
    return res_of(sendtx.queue_transaction(json.dumps(sign(name, p)), propagate=False))

def pay(name, outputs, offset=0):
    p = cli_tx.build_user_tx(
        sender_pubkey=PK[name], sequence_number=seq(name) + offset,
        expiration_time=int(time.time()) + 3600, expire_at_height=head() + 50,
        operations={"1": [[PK[name], PK[to], str(amount)] for to, amount in outputs]},
        fee_limit="1000")
    return sign(name, p)

def submit_quiet(payload):
    return res_of(sendtx.queue_transaction(json.dumps(payload), propagate=False))

def park(name, to, amount, *, blocks=None, seconds=None):
    now = int(time.time())
    kw = ({"release_at_height": head() + blocks, "expire_at_height": head() + blocks}
          if blocks is not None else
          {"release_at_time": now + seconds, "expire_at_height": head() + 50})
    p = cli_tx.build_retractable_transfer_tx(
        sender_pubkey=PK[name], sequence_number=seq(name),
        expiration_time=now + (seconds - 30 if seconds else 3600),
        recipient_pubkey=PK[to], amount=amount, fee_limit="1000", **kw)
    return sign(name, p)

def request(name, to, amount, expire):
    p = cli_tx.build_approval_request_tx(
        sender_pubkey=PK[name], sequence_number=seq(name),
        expiration_time=int(time.time()) + 3600, recipient_pubkey=PK[to], amount=amount,
        expire_at_height=head() + expire, approvers={18: PK["x"]}, fee_limit="1000")
    return sign(name, p)

def bal(name):
    return int(chain_state.get_balance(PK[name]))

def parts(name):
    return sender_policy.receive_parts(
        chain_state._lifecycle_manager.rule_offers.clause_for, PK[name])

seal()
if not ACTIVE:
    out["inactive_set"] = set_part("r", 129, TEXTS["instant only"])
    emit(out)

# Receivers set their parts; no authority rule, so each lands in its block.
out["set_r"] = set_part("r", 129, TEXTS["senders a"])
out["set_s"] = set_part("s", 129, TEXTS["refuse all"])
out["set_t"] = set_part("t", 129, TEXTS["held up to 10 minutes or 5 blocks"])
out["set_x"] = set_part("x", 129, TEXTS["instant only"])
out["set_bad"] = set_part("c", 130, TEXTS["reads i2"])
out["set_a1"] = set_part("a", 1, TEXTS["outbound cap 100"])   # a send part beside
seal()
out["parts"] = {n: [p for p, _ in parts(n)] for n in ("r", "s", "t", "x", "c")}
out["send_parts_a"] = [p for p, _ in sender_policy.policy_parts(
    chain_state._lifecycle_manager.rule_offers.clause_for, PK["a"])]

b0 = {n: bal(n) for n in NAMES}
# #47 case 1: r takes a's payment and refuses c's.
out["a_to_r"] = submit_quiet(pay("a", [("r", 50)]))
out["c_to_r"] = submit_quiet(pay("c", [("r", 50)]))
# #47 case 2 / #76 case 3: an account with no parts takes anything.
out["c_to_a"] = submit_quiet(pay("c", [("a", 70)]))
# #47 case 3: a batch to r and s, s refuses: refused whole.
out["batch_r_s"] = submit_quiet(pay("a", [("r", 10), ("s", 10)], offset=1))
# #47 case 4: a's own outbound part still binds beside r's inbound part.
out["a_to_r_over_cap"] = submit_quiet(pay("a", [("r", 500)], offset=1))
seal()
b1 = {n: bal(n) for n in NAMES}

# #76: x takes only instant payments; t takes parks up to 10 minutes or 5 blocks.
out["x_transfer"] = submit_quiet(pay("c", [("x", 30)]))
seal()
out["x_park_blocks"] = submit_quiet(park("c", "x", 30, blocks=5))
out["t_park_600s"] = submit_quiet(park("c", "t", 40, seconds=590))
seal()
out["t_park_3600s"] = submit_quiet(park("c", "t", 40, seconds=3600))
out["t_park_20_blocks"] = submit_quiet(park("c", "t", 40, blocks=20))
out["x_request"] = submit_quiet(request("a", "x", 500, 30))
out["open_parks"] = len(chain_state._lifecycle_manager.retractable_transfers.open)
b2 = {n: bal(n) for n in NAMES}

# In the block: a transfer that skips admission (admitted before r's part, or
# proposed by a node that skipped admission) is refused there, whole.
p = pay("c", [("r", 25)])
tx_hash, blob = _compute_transaction_message_id(p)
db.add_mempool_tx(blob, tx_hash, int(time.time() * 1000), fee_limit=1000, estimated_fee=0)
blk = seal()
out["skip_block"] = {"sealed": "block_hash" in blk, "dropped": db.get_dropped_tx(tx_hash),
                     "r_balance_unchanged": bal("r") == b2["r"],
                     "c_seq_unchanged": seq("c") == int(p["sequence_number"])}
out["balances"] = {"b0": b0, "b1": b1, "b2": b2}
emit(out)
'''

TEXTS = {
    "senders a": None,           # filled with the child's key below
    # A clause must read an input; no payment has kind 0, so this refuses all.
    "refuse all": "always ( " + gate(u64(KIND) + " = " + lit(0)) + " ).",
    "held up to 10 minutes or 5 blocks": "always ( " + hold_cap(600, 5) + " ).",
    "instant only": "always ( " + PARTS["instant only"] + " ).",
    "reads i2": "always ( " + gate("i2[t]:bv[24] > " + lit(1, 24)) + " ).",
    "outbound cap 100": ("always ( (i1[t]:bv[24] > { #x000064 }:bv[24]) ? "
                         "(o5[t]:bv[24] = { #x000000 }:bv[24]) : "
                         "(o5[t]:bv[24] = { #x000001 }:bv[24]) )."),
}


def _child_pk(name):
    import hashlib
    from py_ecc.bls import G2Basic as bls
    sk = bls.KeyGen(hashlib.sha256(("rule-change-native-" + name).encode()).digest())
    return bls.SkToPk(sk).hex()


def _run_child(tmp_path_factory, active):
    work = tmp_path_factory.mktemp("receive-native-" + ("on" if active else "off"))
    script = work / "child.py"
    script.write_text(_PROLOGUE + _TAIL)
    texts = dict(TEXTS)
    texts["senders a"] = "always ( " + senders(_child_pk("a")) + " )."
    env = _env()
    env.update({"RULE_CHANGE_WORK": str(work), "RECV_TEXTS": json.dumps(texts),
                "TAU_RECEIVE_PARTS": "1" if active else "0"})
    proc = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                          env=env, cwd=REPO, timeout=1200)
    line = next((l for l in proc.stdout.splitlines() if l.startswith(SENTINEL)), None)
    assert line is not None, (
        f"child produced no verdict\nSTDOUT:\n{proc.stdout[-4000:]}\nSTDERR:\n{proc.stderr[-3000:]}")
    return json.loads(line[len(SENTINEL):])


@pytest.fixture(scope="module")
def chain(tmp_path_factory):
    return _run_child(tmp_path_factory, True)


@pytest.fixture(scope="module")
def chain_off(tmp_path_factory):
    return _run_child(tmp_path_factory, False)


def test_before_activation_a_receive_part_is_refused_with_the_reason(chain_off):
    assert chain_off["active"] is False
    assert chain_off["inactive_set"]["ok"] is False
    assert "receive parts are not active on this network" in chain_off["inactive_set"]["message"]


def test_parts_are_set_through_rule_change_request_and_screened(chain):
    assert chain["active"] is True
    for key in ("set_r", "set_s", "set_t", "set_x", "set_a1"):
        assert chain[key]["ok"], (key, chain[key])
    assert chain["set_bad"]["ok"] is False and "found i2" in chain["set_bad"]["message"]
    assert chain["parts"] == {"r": [129], "s": [129], "t": [129], "x": [129], "c": []}
    assert chain["send_parts_a"] == [1]


def test_47_case_1_a_sender_list(chain):
    assert chain["a_to_r"]["ok"] is True
    refused = chain["c_to_r"]
    assert refused["ok"] is False and refused["code"] == "RECIPIENT_POLICY_BLOCK"
    assert refused["details"]["recipient"] == chain["pk"]["r"]
    assert refused["details"]["part"] == 129 and refused["details"]["transfer"] == 1
    assert len(refused["details"]["part_sha256"]) == 64


def test_47_case_2_an_account_without_parts_takes_anything(chain):
    assert chain["c_to_a"]["ok"] is True


def test_47_case_3_a_batch_with_one_refusing_receiver_is_refused_whole(chain):
    batch = chain["batch_r_s"]
    assert batch["ok"] is False and batch["code"] == "RECIPIENT_POLICY_BLOCK"
    assert batch["details"]["recipient"] == chain["pk"]["s"]
    assert batch["details"]["transfer"] == 2


def test_47_case_4_outbound_and_inbound_parts_both_bind(chain):
    over = chain["a_to_r_over_cap"]
    assert over["ok"] is False and over["code"] == "TX_REJECTED"
    assert "policy" in over["message"]


def test_the_sealed_balances_move_only_for_what_was_admitted(chain):
    b0, b1 = chain["balances"]["b0"], chain["balances"]["b1"]
    assert b1["r"] - b0["r"] == 50       # a's 50; c's 50 and the batch refused
    assert b1["s"] == b0["s"]
    assert b1["a"] - b0["a"] < 70        # took c's 70, paid 50 and a fee


def test_76_case_1_instant_only(chain):
    assert chain["x_transfer"]["ok"] is True
    # Instant only is a cap of 0: the refusal says no hold at all is accepted.
    park = chain["x_park_blocks"]
    assert park["ok"] is False and park["code"] == "RECIPIENT_MAX_HOLD", park
    assert park["details"]["max_hold_blocks"] == 0
    req = chain["x_request"]
    assert req["ok"] is False and req["code"] == "RECIPIENT_MAX_HOLD", req
    assert req["details"]["max_hold_blocks"] == 0


def test_76_case_2_and_4_a_park_within_the_cap_parks(chain):
    assert chain["t_park_600s"]["ok"] is True
    assert chain["open_parks"] == 1


def test_76_case_5_the_refusal_carries_the_cap(chain):
    secs = chain["t_park_3600s"]
    assert secs["ok"] is False and secs["code"] == "RECIPIENT_MAX_HOLD", secs
    assert secs["details"]["max_hold_seconds"] == 600 and secs["details"]["part"] == 129
    blocks = chain["t_park_20_blocks"]
    assert blocks["ok"] is False and blocks["code"] == "RECIPIENT_MAX_HOLD", blocks
    assert blocks["details"]["max_hold_blocks"] == 5 and blocks["details"]["part"] == 129


def test_a_transfer_that_skips_admission_is_refused_in_the_block(chain):
    skip = chain["skip_block"]
    assert skip["sealed"] is True
    assert skip["r_balance_unchanged"] and skip["c_seq_unchanged"]
    assert skip["dropped"] is not None
    assert skip["dropped"]["reject_code"] == "recipient_policy_block", skip["dropped"]


def test_no_unexpected_seal_failure(chain):
    assert not any(n.startswith("SEAL FAILED") for n in chain["notes"]), chain["notes"]
