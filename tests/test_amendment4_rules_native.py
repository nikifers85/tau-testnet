"""Bounty 01 (IDNI#34), the design as it stands: the rule writes the whole
action and its own state; the node keeps no period, cap or deadline.

Two rule texts with NO literal in them -- every number and key is a register of
the account or of the holding -- stepped on a fresh real engine:

  * SPLIT, an account's arrival rule: hold `incoming * a0 / a1` for the key in
    k0 under the rule in h0, and hand the new holding its registers.
  * ALLOWANCE, the holding's rule: the beneficiary draws within a cap per
    window; the rule itself starts a new window and adds up what was drawn, by
    writing the holding's next registers; at the deadline it returns the rest to
    the holding's source.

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
ALLOWANCE_ID = int("5e" * 32, 16)
PAY, HOLD, RETURN = 1, 2, 3
CLOCK, ARRIVAL, EXECUTE = 1, 2, 3


def I(n, w=24):
    return f"i{n}[t]:bv[{w}]"


def O(n, w=24):
    return f"o{n}[t]:bv[{w}]"


def c(v, w=24):
    return "{ %d }:bv[%d]" % (v, w)


# Inputs.  i1 available   i3 owner   i4 source   i5 now   i12 incoming amount
#   i13 requested amount   i14 executor   i15 trigger   i16 the holding's beneficiary
#   registers: i40..i43 time (bv[64]), i44..i47 amount (bv[24]),
#              i48, i49 keys (bv[384], account only), i50 a rule id (bv[256], account only)
# Outputs.  action k on o(10k+1..10k+4): kind, recipient, amount, governing rule id
#   o51..o54, o55..o58 the stepped holding's next registers;  o59 its next wake
#   o61..o64, o65..o68 the registers of a holding this step creates;  o69 its first wake
NO_MORE = f"{O(21)} = {c(0)} && {O(31)} = {c(0)} && {O(41)} = {c(0)}"

# Account registers: a0/a1 the share, a2 the cap per window, t0 start, t1 deadline,
# t2 window length, k0 the beneficiary, h0 the rule that governs the holding.
SPLIT = (
    f"{O(11)} = {c(HOLD)} && {O(12, 384)} = {I(48, 384)} && "
    f"{O(13)} = {I(12)} * {I(44)} / {I(45)} && {O(14, 256)} = {I(50, 256)} && "
    f"{O(61, 64)} = {I(40, 64)} && {O(62, 64)} = {I(41, 64)} && {O(63, 64)} = {I(42, 64)} && "
    f"{O(64, 64)} = {c(0, 64)} && {O(65)} = {I(46)} && {O(66)} = {c(0)} && "
    f"{O(67)} = {c(0)} && {O(68)} = {c(0)} && {O(69, 64)} = {I(41, 64)} && {NO_MORE}"
)

# Holding registers: t0 start, t1 deadline, t2 window length, t3 window start;
# a0 cap per window, a1 drawn in the window.
DRAW = (f"{I(15)} = {c(EXECUTE)} && {I(14, 384)} = {I(16, 384)} && {I(5, 64)} >= {I(40, 64)} && "
        f"{I(5, 64)} < {I(41, 64)} && {I(13)} <= {I(1)} && {I(13)} <= {I(44)}")
FRESH = f"{I(5, 64)} >= {I(43, 64)} + {I(42, 64)}"
ROOM = f"{I(45)} <= {I(44)} - {I(13)}"
DUE = f"{I(5, 64)} >= {I(41, 64)}"
KEEP = (f"{O(51, 64)} = {I(40, 64)} && {O(52, 64)} = {I(41, 64)} && {O(53, 64)} = {I(42, 64)} && "
        f"{O(55)} = {I(44)} && {O(57)} = {I(46)} && {O(58)} = {I(47)} && {O(59, 64)} = {I(41, 64)}")
PAID = (f"{O(11)} = {c(PAY)} && {O(12, 384)} = {I(14, 384)} && {O(13)} = {I(13)} && {KEEP} && {NO_MORE}")
ALLOWANCE = (
    f"((({DRAW}) && ({FRESH})) -> ({PAID} && {O(54, 64)} = {I(5, 64)} && {O(56)} = {I(13)})) && "
    f"((({DRAW}) && !({FRESH}) && ({ROOM})) -> "
    f"({PAID} && {O(54, 64)} = {I(43, 64)} && {O(56)} = {I(45)} + {I(13)})) && "
    f"(({DUE}) -> ({O(11)} = {c(RETURN)} && {O(12, 384)} = {I(4, 384)} && {O(13)} = {I(1)} && {NO_MORE})) && "
    f"((!({DRAW}) && !({DUE})) -> {O(11)} = {c(0)}) && "
    f"((({DRAW}) && !({FRESH}) && !({ROOM})) -> {O(11)} = {c(0)})"
)


def _inputs(**kw):
    v = {n: 0 for n in (1, 5, 12, 13, 15, 40, 41, 42, 43, 44, 45, 46, 47, 50)}
    v.update({3: ALICE, 4: ALICE, 14: 0, 16: BOB, 48: 0, 49: 0})
    v.update({int(k[1:]): x for k, x in kw.items()})
    return clause_inputs({k: str(x) for k, x in v.items()})


def step(rule, **inputs):
    ev = tau_policy.PolicyEvaluator(pool="payout")
    try:
        return ev.outputs(rule, _inputs(**inputs), timeout=300)
    finally:
        ev.close()


def got(outs, *names):
    return {n: tau_amount(outs.get(n)) for n in names}


def test_arrival_one_text_for_every_split():
    """Carol pays Alice 1,000. Alice's account registers say: 3/10 to Bob under
    the allowance rule, 100 per week from 1 Dec to 1 Jan."""
    outs = step(SPLIT, i15=ARRIVAL, i12=1000, i4=CAROL, i44=3, i45=10, i46=100,
                i40=DEC1, i41=DEADLINE, i42=WEEK, i48=BOB, i50=ALLOWANCE_ID)
    assert got(outs, "o11", "o12", "o13", "o14", "o21", "o31", "o41") == {
        "o11": HOLD, "o12": BOB, "o13": 300, "o14": ALLOWANCE_ID, "o21": 0, "o31": 0, "o41": 0}
    assert got(outs, "o61", "o62", "o63", "o64", "o65", "o66", "o69") == {
        "o61": DEC1, "o62": DEADLINE, "o63": WEEK, "o64": 0, "o65": 100, "o66": 0, "o69": DEADLINE}
    # The same text, another account's registers: 1/4 to Carol, 50 per window.
    other = step(SPLIT, i15=ARRIVAL, i12=1000, i4=BOB, i44=1, i45=4, i46=50,
                 i40=DEC1, i41=DEADLINE, i42=WEEK, i48=CAROL, i50=ALLOWANCE_ID)
    assert got(other, "o12", "o13", "o65") == {"o12": CAROL, "o13": 250, "o65": 50}


def test_the_holding_lives_by_its_own_registers():
    """The node feeds back exactly what the rule wrote; it adds up nothing."""
    reg = dict(i40=DEC1, i41=DEADLINE, i42=WEEK, i43=0, i44=100, i45=0)   # as SPLIT wrote them
    bal = 300

    def run(now, amount, executor=BOB, trigger=EXECUTE):
        nonlocal reg, bal
        outs = step(ALLOWANCE, i15=trigger, i14=executor, i13=amount, i5=now, i1=bal, **reg)
        kind = tau_amount(outs.get("o11"))
        if kind == PAY:
            assert tau_amount(outs["o12"]) == executor and tau_amount(outs["o13"]) == amount
            assert got(outs, "o21", "o31", "o41") == {"o21": 0, "o31": 0, "o41": 0}
            bal -= amount
            reg = {f"i{40 + k}": tau_amount(outs[f"o{51 + k}"]) for k in range(6)}
            assert tau_amount(outs["o59"]) == DEADLINE          # next wake: the deadline
        return kind, outs

    assert run(DEC1 - 60, 50)[0] == 0                         # before the start
    assert run(DEC1 + 60, 80)[0] == PAY                       # first draw opens a window
    assert (reg["i43"], reg["i45"]) == (DEC1 + 60, 80)
    assert run(DEC1 + 120, 30)[0] == 0                        # 80 + 30 > 100 in this window
    assert run(DEC1 + 120, 10, executor=CAROL)[0] == 0        # not the beneficiary
    assert run(DEC1 + 180, 20)[0] == PAY                      # 80 + 20 = 100: allowed
    assert (reg["i43"], reg["i45"]) == (DEC1 + 60, 100)
    assert run(DEC1 + 240, 1)[0] == 0                         # the window is full
    assert run(DEC1 + 60 + WEEK, 100)[0] == PAY               # a new window, written by the rule
    assert (reg["i43"], reg["i45"]) == (DEC1 + 60 + WEEK, 100)
    assert run(DEC1 + 61 + WEEK, 101)[0] == 0                 # over the cap in one draw
    assert bal == 100
    kind, outs = run(DEADLINE, 0, executor=0, trigger=CLOCK)  # the wake, owner offline
    assert kind == RETURN
    assert got(outs, "o12", "o13", "o21") == {"o12": ALICE, "o13": 100, "o21": 0}


def test_a_draw_at_the_deadline_is_a_return_not_a_payment():
    outs = step(ALLOWANCE, i15=EXECUTE, i14=BOB, i13=10, i5=DEADLINE, i1=300,
                i40=DEC1, i41=DEADLINE, i42=WEEK, i43=0, i44=100, i45=0)
    assert got(outs, "o11", "o12", "o13") == {"o11": RETURN, "o12": ALICE, "o13": 300}
