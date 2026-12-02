"""Bounty 01 amendment 3 (IDNI#34): the rule writes the whole action, and the
conditions travel with each payment as a holding.

The composition of the criteria, as the two rule texts of the amendment, each
stepped once on a fresh real engine with the fixed input map:

  * Alice's arrival rule: 30% of every incoming payment goes to Bob as a
    holding governed by the allowance rule, and the holding carries its own
    conditions (start, deadline, weekly cap); the rest stays with Alice.
  * The allowance rule, stepped per holding: Bob draws within the weekly cap
    after the start; at the deadline the remainder returns to the holding's
    source, a key the rule reads from the holding and writes as the recipient.

Skipped when the native tau module is not built.
"""
import pytest

import tau_policy
from consensus.payouts import tau_amount
from consensus.sender_policy import clause_inputs


def _native_available():
    try:
        import tau_native
        tau_native.load_tau_module()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _native_available(), reason="native tau module not built")

DEC1, DEADLINE, WEEK = 1795996800, 1798675200, 604800
ALICE, BOB, CAROL = int("a1" * 48, 16), int("b0" * 48, 16), int("c4" * 48, 16)
ALLOWANCE_ID = int("5e" * 32, 16)          # the governing rule's id, a 256-bit hash
PAY, HOLD, RETURN = 1, 2, 3


def A(n, w=24):
    return f"i{n}[t]:bv[{w}]"


def O(n, w=24):
    return f"o{n}[t]:bv[{w}]"


def c(v, w=24):
    return "{ %d }:bv[%d]" % (v, w)


def K(v):
    return "{ #x%096x }:bv[384]" % v


# Action k (k = 1..4) is written on o(10k+1..10k+8):
#   +1 kind (0 none, 1 pay, 2 hold, 3 return)   +2 recipient (bv[384])
#   +3 amount   +4 governing rule id (bv[256], hold only)   +5..+8 holding params
# Inputs: i1 available, i3 owner, i4 source (bv[384]), i5 now (bv[64]),
#   i12 incoming amount, i13 requested amount, i14 executor (bv[384]),
#   i15 trigger (1 clock, 2 arrival, 3 execute),
#   i40..i43 the holding's params, i44 drawn in the holding's current window.

ARRIVAL = (
    f"{O(11)} = {c(HOLD)} && {O(12, 384)} = {K(BOB)} && {O(13)} = {A(12)} * {c(3)} / {c(10)} && "
    f"{O(14, 256)} = {{ #x{ALLOWANCE_ID:064x} }}:bv[256] && "
    f"{O(15, 64)} = {c(DEC1, 64)} && {O(16, 64)} = {c(DEADLINE, 64)} && "
    f"{O(17)} = {c(100)} && {O(18, 64)} = {c(WEEK, 64)}"
)

DRAW = (f"{A(15)} = {c(3)} && {A(14, 384)} = {K(BOB)} && {A(5, 64)} >= {A(40, 64)} && "
        f"{A(5, 64)} < {A(41, 64)} && {A(13)} <= {A(1)} && {A(44)} + {A(13)} <= {A(42)}")
DUE = f"{A(5, 64)} >= {A(41, 64)}"
ALLOWANCE = (
    f"(({DRAW}) -> ({O(11)} = {c(PAY)} && {O(12, 384)} = {A(14, 384)} && {O(13)} = {A(13)})) && "
    f"(({DUE}) -> ({O(11)} = {c(RETURN)} && {O(12, 384)} = {A(4, 384)} && {O(13)} = {A(1)})) && "
    f"((!({DRAW}) && !({DUE})) -> {O(11)} = {c(0)})"
)


def _inputs(**kw):
    v = {n: 0 for n in (1, 3, 5, 12, 13, 15, 40, 41, 42, 43, 44)}
    v.update({4: ALICE, 14: 0})
    v.update({int(k[1:]): x for k, x in kw.items()})
    return clause_inputs({k: str(x) for k, x in v.items()})


HOLDING = dict(i4=ALICE, i40=DEC1, i41=DEADLINE, i42=100, i43=WEEK)
CASES = [
    # Carol pays Alice 1,000: one action, a 300 holding for Bob carrying its conditions.
    (ARRIVAL, dict(i15=2, i12=1000, i4=CAROL),
     {"o11": HOLD, "o12": BOB, "o13": 300, "o14": ALLOWANCE_ID,
      "o15": DEC1, "o16": DEADLINE, "o17": 100, "o18": WEEK}),
    # The holding, stepped by its own facts.
    (ALLOWANCE, dict(HOLDING, i15=3, i14=BOB, i1=300, i5=DEC1 - 60, i13=50), {"o11": 0}),
    (ALLOWANCE, dict(HOLDING, i15=3, i14=BOB, i1=300, i5=DEC1 + 60, i13=80),
     {"o11": PAY, "o12": BOB, "o13": 80}),
    (ALLOWANCE, dict(HOLDING, i15=3, i14=BOB, i1=220, i5=DEC1 + 120, i13=30, i44=80), {"o11": 0}),
    (ALLOWANCE, dict(HOLDING, i15=3, i14=CAROL, i1=220, i5=DEC1 + 120, i13=10), {"o11": 0}),
    (ALLOWANCE, dict(HOLDING, i15=3, i14=BOB, i1=220, i5=DEC1 + WEEK + 60, i13=100),
     {"o11": PAY, "o12": BOB, "o13": 100}),
    # Deadline, owner offline: the remainder returns to the holding's own source.
    (ALLOWANCE, dict(HOLDING, i15=1, i1=120, i5=DEADLINE),
     {"o11": RETURN, "o12": ALICE, "o13": 120}),
]


@pytest.mark.parametrize("rule,inputs,want", CASES)
def test_composition_on_real_tau(rule, inputs, want):
    ev = tau_policy.PolicyEvaluator(pool="payout")
    try:
        outs = ev.outputs(rule, _inputs(**inputs), timeout=300)
    finally:
        ev.close()
    assert {k: tau_amount(outs.get(k)) for k in want} == want
