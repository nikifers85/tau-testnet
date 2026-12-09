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
# Three cases; the node closes the text with "in any other case, nothing"
# (`closed` below), so a refused draw is the closing case.
ALLOWANCE_CASES = (
    f"((({DRAW}) && ({FRESH})) -> ({PAID} && {O(54, 64)} = {I(5, 64)} && {O(56)} = {I(13)})) && "
    f"((({DRAW}) && !({FRESH}) && ({ROOM})) -> "
    f"({PAID} && {O(54, 64)} = {I(43, 64)} && {O(56)} = {I(45)} + {I(13)})) && "
    f"(({DUE}) -> ({O(11)} = {c(RETURN)} && {O(12, 384)} = {I(4, 384)} && {O(13)} = {I(1)} && "
    f"{KEEP} && {O(54, 64)} = {I(43, 64)} && {O(56)} = {I(45)} && {NO_MORE}))"
)


class NotCaseForm(ValueError):
    pass


def _split_top(text, sep):
    parts, depth, start, i = [], 0, 0, 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and text.startswith(sep, i):
            parts.append(text[start:i].strip())
            i += len(sep)
            start = i
            continue
        i += 1
    parts.append(text[start:].strip())
    return parts


def _bare(text):
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        for i, ch in enumerate(text):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(text) - 1:
                return text
        text = text[1:-1].strip()
    return text


def closed(text):
    """The form a payment rule must have, checked without the engine, and the
    text the node builds from it.

    A rule is cases `(guard) -> (body)` joined by `&&` (or one body alone).  A
    guard reads inputs only.  A body is `o = term` for each output, the term
    reading inputs only, and every body writes the same outputs.  The node adds
    the closing case: when no guard holds, every one of those outputs is 0.

    So for any input: a guard holds and its body fixes every output, or the
    closing case does.  Two guards that hold with bodies that disagree leave no
    result at all, which is a refused step.  There is never a second result."""
    import re
    out_stream = re.compile(r"\bo\d+\[t\]")
    assign = re.compile(r"^o(\d+)\[t\]:bv\[(\d+)\] = (.+)$", re.S)

    def body_outputs(body):
        seen = {}
        for part in _split_top(_bare(body), "&&"):
            m = assign.match(_bare(part))
            if not m or out_stream.search(m.group(3)):
                raise NotCaseForm(f"not `output = term over inputs`: {_bare(part)[:60]}")
            if int(m.group(1)) in seen:
                raise NotCaseForm(f"o{m.group(1)} is written twice in one case")
            seen[int(m.group(1))] = int(m.group(2))
        return seen

    parts = [_bare(p) for p in _split_top(_bare(text), "&&")]
    if not any(len(_split_top(p, "->")) > 1 for p in parts):
        body_outputs(text)
        return text                       # one unconditional body: nothing to close
    guards, written = [], None
    for part in parts:
        sides = _split_top(part, "->")
        if len(sides) != 2:
            raise NotCaseForm(f"not a case `(guard) -> (body)`: {part[:60]}")
        if out_stream.search(sides[0]):
            raise NotCaseForm("a guard reads an output")
        outs = body_outputs(sides[1])
        if written is not None and outs != written:
            raise NotCaseForm("the cases do not write the same outputs")
        guards.append(sides[0])
        written = outs
    nothing = " && ".join(f"o{n}[t]:bv[{w}] = {c(0, w)}" for n, w in sorted(written.items()))
    none_holds = " && ".join(f"!({g})" for g in guards)
    return f"{text} && (({none_holds}) -> ({nothing}))"


ALLOWANCE = closed(ALLOWANCE_CASES)

# An allowance with the amount left open in the idle case: what a careless
# author writes.  Registration must refuse it.
OPEN_RULE = (
    f"(({I(15)} = {c(EXECUTE)}) -> ({O(11)} = {c(PAY)} && {O(12, 384)} = {I(16, 384)} && {NO_MORE})) && "
    f"(!({I(15)} = {c(EXECUTE)}) -> ({O(11)} = {c(RETURN)} && {O(12, 384)} = {I(4, 384)} && "
    f"{O(13)} = {I(1)} && {NO_MORE}))"
)

WIDTH = {**{10 * k + 1: 24 for k in (1, 2, 3, 4)}, **{10 * k + 2: 384 for k in (1, 2, 3, 4)},
         **{10 * k + 3: 24 for k in (1, 2, 3, 4)}, **{10 * k + 4: 256 for k in (1, 2, 3, 4)},
         **{n: 64 for n in (51, 52, 53, 54, 59, 61, 62, 63, 64, 69)},
         **{n: 24 for n in (55, 56, 57, 58, 65, 66, 67, 68)}}


def two_results(rule, differ=True):
    """The question the node asks the engine once, when a rule is registered:
    is there an input for which this text has two different results?

    The text is written twice over the same inputs -- the inputs renamed to
    free streams (i<n> -> o<200+n>), the second copy's outputs to o<300+n> --
    and the two copies are required to differ on an output the text names.
    The engine answers `unsat` exactly when no input has two results."""
    import re
    first = re.sub(r"\bi(\d+)\[t\]", lambda m: f"o{200 + int(m.group(1))}[t]", rule)
    second = re.sub(r"\bo(\d+)\[t\]",
                    lambda m: m.group(0) if int(m.group(1)) >= 200 else f"o{300 + int(m.group(1))}[t]", first)
    named = [n for n in sorted(WIDTH) if re.search(rf"\bo{n}\[t\]", rule)]
    same = " && ".join(f"o{n}[t]:bv[{WIDTH[n]}] = o{300 + n}[t]:bv[{WIDTH[n]}]" for n in named)
    # o399 only gives the text an input to read; the evaluator asks for one.
    need = f" && !({same})" if differ else ""
    return f"({first}) && ({second}){need} && (o399[t]:bv[24] = i1[t]:bv[24])"


def one_result_only(rule):
    """(True, None) when the engine shows the text has one result per input;
    (False, the outputs that can differ) when it finds an input with two."""
    ev = tau_policy.PolicyEvaluator(pool="payout")
    try:
        question = two_results(rule)
        build = ev.validate(question, timeout=300)
        if not build.ok:
            # The engine's own words for "no input has two results"; its log
            # is capped, so any of the three it prints on the way counts.
            assert any(m in build.error for m in (
                "specification is unsat", "no executable candidate", "reduces to false")), build.error[-300:]
            return True, None
        outs = ev.outputs(question, {"i1": "0"}, timeout=300)
        return False, sorted(k for k in outs if int(k[1:]) < 200 and outs.get(f"o{300 + int(k[1:])}") not in (None, outs[k]))
    finally:
        ev.close()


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


def test_the_form_is_checked_without_the_engine():
    """Registration reads the form of the text; it asks the engine nothing."""
    assert closed(SPLIT) == SPLIT
    assert ALLOWANCE.startswith(ALLOWANCE_CASES) and ALLOWANCE.count("->") == 4
    with pytest.raises(NotCaseForm, match="do not write the same outputs"):
        closed(OPEN_RULE)
    with pytest.raises(NotCaseForm, match="not `output = term over inputs`"):
        closed(f"(({I(15)} = {c(EXECUTE)}) -> ({O(13)} <= {I(1)}))")
    with pytest.raises(NotCaseForm, match="not `output = term over inputs`"):
        closed(f"(({I(15)} = {c(EXECUTE)}) -> ({O(13)} = {O(11)}))")
    with pytest.raises(NotCaseForm, match="a guard reads an output"):
        closed(f"(({O(11)} = {c(1)}) -> ({O(13)} = {I(1)}))")
    with pytest.raises(NotCaseForm, match="written twice"):
        closed(f"(({I(15)} = {c(EXECUTE)}) -> ({O(13)} = {I(1)} && {O(13)} = {I(13)}))")


def test_both_rules_have_one_result_for_every_input():
    """The form promises one result per input.  Here the engine is asked the
    question itself, once per text: is there an input with two results?  For
    both rules, as the node would build them, it answers no."""
    assert one_result_only(SPLIT) == (True, None)
    assert one_result_only(ALLOWANCE) == (True, None)


def test_a_rule_that_leaves_an_amount_open_is_caught():
    """The pay case never says how much.  The engine finds an input with two
    results and names the output they differ on; registration refuses the text."""
    single, differ = one_result_only(OPEN_RULE)
    assert single is False and differ == ["o13"]
