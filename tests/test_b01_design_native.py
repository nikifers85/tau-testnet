"""Bounty 01 (IDNI/tau-testnet#34, #35, #63): the design, run on the real engine.

Every rule step below is evaluated by tau-lang through main's policy worker
(`payments_ref.evaluator`).  The ledger around it is the reference machine of
the design (`payments_ref.machine`), not the node: it shows that the rule texts
and the one path step -> decode -> check -> apply -> record do what the design
says.  Skipped when the native tau module is not built.
"""
from datetime import datetime, timezone

import pytest

from consensus import rule_fragment
from payments_ref import band, form, texts
from payments_ref.machine import (CLOCK_STEPS_PER_BLOCK, HOLDING_LIFE, Machine, calendar_facts)


def _native_available():
    try:
        import tau_native
        tau_native.load_tau_module()
        return True
    except Exception:
        return False


native = pytest.mark.skipif(not _native_available(), reason="native tau module not built")


def ts(year, month, day, hour=0):
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())


def key(byte):
    return int(("%02x" % byte) * 48, 16)


ALICE, BOB, CAROL, DAVE, ERIN, FRANK, GRACE, HEIDI = (key(b) for b in (0xA1, 0xB0, 0xC4, 0xD4, 0xE7, 0xF2, 0x61, 0x83))
PROPOSER = 0xFEE
DEC1, JAN1, WEEK, DAY = ts(2026, 12, 1), ts(2027, 1, 1), 7 * 86400, 86400
FOREVER = 1 << 62
T = {name: form.text_id(text) for name, text in texts.ALL.items()}
T_HASH = {name: form.screen(text).text_hash for name, text in texts.ALL.items()}


@pytest.fixture(scope="module")
def ev():
    from payments_ref.evaluator import PartEvaluator
    with PartEvaluator() as evaluator:
        yield evaluator


def machine(ev, balances, **kwargs):
    return Machine(ev, balances, proposer=PROPOSER, **kwargs)


def regs(s=(), k=(), h=()):
    return (list(s) + [0] * 8)[:8] + (list(k) + [0] * 2)[:2] + (list(h) + [0] * 2)[:2]


def order(owner, slot, text, *, s=(), k=(), h=(), wake=0, arrival=False, under=()):
    return {"type": "order_set", "from": owner, "slot": slot, "text": text, "registers": regs(s, k, h),
            "wake": wake, "arrival": arrival, "under_texts": list(under)}


def pay(sender, to, amount):
    return {"type": "transfer", "from": sender, "to": to, "amount": amount}


def ask(sender, instance, amount=0, named=0):
    return {"type": "request", "from": sender, "instance": instance, "amount": amount, "named": named}


# --- the screen: no engine ---------------------------------------------------

def test_the_screen_admits_the_seven_texts_and_gives_each_its_parts():
    for name, text in texts.ALL.items():
        rule = form.screen(text)
        assert len(rule.leaves) == len(rule.guards) + 1, name
        assert len(rule.parts) == 2 * len(rule.guards) + 1, name
        assert form.screen(rule.text).text == rule.text, name          # canonical
        assert max(len(part) for part in rule.parts) <= 1024, name     # every part is small
    assert len(form.screen(texts.ESCROW).outputs) == 16                # 4 actions in one step
    assert len(form.screen(texts.RENT).guards) == 7


def test_no_text_holds_a_number_or_a_key_of_a_payment():
    """A rate, an amount, a date and a party are registers.  The only constants
    are the trigger codes, 0, 1, a day in seconds and three bounds of a share."""
    import re
    allowed = {0, 1, 2, 3, 86400, 9000, 10000, 1 << 32}
    for name, text in texts.ALL.items():
        found = {int(v) for v in re.findall(r"\{ (\d+) \}", form.screen(text).text)}
        assert found <= allowed, (name, found - allowed)


@pytest.mark.parametrize("why, text", [
    ("a bitwise operator", f"({band.I('amount')} & {band.I('s0')} = {band.c(0)}) ? ({band.O('amount0')} = {band.c(1)}) : ({band.O('amount0')} = {band.c(0)})"),
    ("a shift", f"{band.O('amount0')} = {band.I('amount')} << {band.c(1)}"),
    ("a guard that reads an output", f"({band.O('amount0')} = {band.c(1)}) ? ({band.O('amount1')} = {band.c(1)}) : ({band.O('amount1')} = {band.c(0)})"),
    ("a product in a guard", f"({band.I('amount')} * {band.I('s0')} > {band.c(5)}) ? ({band.O('amount0')} = {band.c(1)}) : ({band.O('amount0')} = {band.c(0)})"),
    ("leaves that write different outputs", f"({band.I('amount')} > {band.c(5)}) ? ({band.O('amount0')} = {band.c(1)}) : ({band.O('amount1')} = {band.c(0)})"),
    ("an output written twice", f"{band.O('amount0')} = {band.c(1)} && {band.O('amount0')} = {band.c(2)}"),
    ("an output that reads an output", f"{band.O('amount0')} = {band.c(1)} && {band.O('amount1')} = {band.O('amount0')}"),
    ("an output left to an inequality", f"{band.O('amount0')} <= {band.I('amount')}"),
    ("a stream outside the band", f"{band.O('amount0')} = i1[t]:bv[64]"),
    ("main's policy stream", f"o5[t]:bv[64] = {band.I('amount')}"),
    ("a band stream at another width", f"{band.O('amount0')} = i402[t]:bv[24]"),
    ("the node's own output", f"o498[t]:bv[64] = {band.I('amount')}"),
    ("a step other than the current one", f"{band.O('amount0')} = i402[t-1]:bv[64]"),
    ("an implication", f"({band.I('amount')} > {band.c(5)}) -> ({band.O('amount0')} = {band.c(1)})"),
    ("a conditional inside a leaf", f"{band.O('amount0')} = (({band.I('amount')} > {band.c(5)}) ? {band.c(1)} : {band.c(0)})"),
    ("a key compared by order", f"({band.I('actor')} < {band.I('owner')}) ? ({band.O('amount0')} = {band.c(1)}) : ({band.O('amount0')} = {band.c(0)})"),
    ("arithmetic on a key", f"{band.O('to0')} = {band.I('actor')} + {band.I('owner')}"),
    ("nine cases", texts._list(*[(f"{band.I('amount')} = {band.c(n)}", f"{band.O('amount0')} = {band.c(1)}") for n in range(9)], f"{band.O('amount0')} = {band.c(0)}")),
    ("nine comparisons in a guard", texts._list((" && ".join(f"{band.I('amount')} > {band.c(n)}" for n in range(9)), f"{band.O('amount0')} = {band.c(1)}"), f"{band.O('amount0')} = {band.c(0)}")),
    ("five operators in an assignment", f"{band.O('amount0')} = " + " + ".join([band.I('amount')] * 6)),
])
def test_the_screen_refuses_what_is_outside_the_form(why, text):
    with pytest.raises(form.NotAPaymentRule):
        form.screen(text)


def test_a_text_is_a_rule_of_mains_syntax():
    """Each text, read whole, is one `always ( wff )` unit that main's own parser
    takes.  The one widening: SPLIT and ROUTE multiply two inputs in a leaf,
    where main asks for a constant operand."""
    for name, text in texts.ALL.items():
        unit = rule_fragment.clause_unit(form.screen(text).text)
        if name in ("SPLIT", "ROUTE"):
            with pytest.raises(rule_fragment.RuleFragmentError, match="needs a constant as one operand"):
                rule_fragment.parse_rule_unit(unit)
        else:
            shape = rule_fragment.parse_rule_unit(unit)
            assert shape.max_width == 384 or name == "RENT"


def test_the_calendar_facts_are_those_of_the_block_time():
    assert calendar_facts(ts(2027, 1, 31, 13)) == {410: 684, 411: 31, 412: 31, 413: ts(2027, 2, 1), 414: 28}
    assert calendar_facts(ts(2028, 1, 31)) == {410: 696, 411: 31, 412: 31, 413: ts(2028, 2, 1), 414: 29}
    assert calendar_facts(ts(2026, 12, 1)) == {410: 683, 411: 1, 412: 31, 413: ts(2027, 1, 1), 414: 31}


# --- the parts and the whole text ---------------------------------------------

VECTORS = [
    dict(trigger=band.ARRIVAL, available=1000, amount=1000, actor=CAROL, owner=ALICE, now=DEC1 - 5,
         s0=3000, s1=10000, s2=DEC1, s3=JAN1, s4=WEEK, s5=100, k0=BOB, h0=T["ALLOWANCE"]),
    dict(trigger=band.REQUEST, available=300, amount=80, actor=BOB, beneficiary=BOB, source=CAROL,
         owner=ALICE, now=DEC1 + 10, s0=DEC1, s1=JAN1, s2=WEEK, s3=100),
    dict(trigger=band.REQUEST, available=220, amount=30, actor=BOB, beneficiary=BOB, source=CAROL,
         owner=ALICE, now=DEC1 + 20, s0=DEC1, s1=JAN1, s2=WEEK, s3=100, s4=DEC1 + 10, s5=80),
    dict(trigger=band.REQUEST, available=220, amount=20, actor=BOB, beneficiary=BOB, source=CAROL,
         owner=ALICE, now=DEC1 + 20, s0=DEC1, s1=JAN1, s2=WEEK, s3=100, s4=DEC1 + 10, s5=80, k0=ERIN, k1=FRANK),
    dict(trigger=band.CLOCK, available=99, now=JAN1, source=CAROL, beneficiary=BOB, owner=ALICE,
         s0=DEC1, s1=JAN1, s2=WEEK, s3=100, s4=DEC1 + 10, s5=100, wake_now=JAN1),
    dict(trigger=band.CLOCK, available=5000, now=ts(2027, 1, 31), owner=ALICE, s0=1000, s1=31, s2=3,
         s3=683, s4=FOREVER, k0=BOB, wake_now=ts(2027, 1, 31)),
    dict(trigger=band.REQUEST, available=1000, amount=7, actor=ERIN, named=DAVE, owner=ALICE, source=CAROL,
         beneficiary=BOB, now=DEC1, s0=50, s1=100, s2=DEC1 + 5, s3=JAN1, s4=JAN1, s5=2, k0=ERIN, k1=FRANK,
         h0=T["TIMELOCK"], h1=T["TIMELOCK"]),
    dict(trigger=band.ARRIVAL, available=101, amount=101, actor=DAVE, owner=ALICE, now=DEC1,
         s0=2000, s3=FOREVER, k0=ERIN),
    dict(),
]


def _facts(named):
    numbers = {name: n for n, (name, _) in band.INPUTS.items()}
    facts = {numbers[name]: value for name, value in named.items()}
    if "now" in named:
        facts.update(calendar_facts(named["now"]))
    return facts


def _random_facts(rng):
    """Facts drawn from small pools, so that guards meet both answers."""
    keys = [0, ALICE, BOB, CAROL]
    times = [0, DEC1 - DAY, DEC1, DEC1 + 10, DEC1 + WEEK + 20, JAN1 - 1, JAN1, ts(2027, 2, 28), FOREVER]
    small = [0, 1, 2, 3, 5, 28, 31, 50, 100, 101, 300, 1000, 2000, 9000, 10000, 8389, band.MAX_AMOUNT]
    named = dict(trigger=rng.choice([1, 2, 3, 3, 2]), available=rng.choice(small), amount=rng.choice(small),
                 actor=rng.choice(keys), named=rng.choice(keys), owner=ALICE, source=rng.choice(keys),
                 beneficiary=rng.choice(keys), now=rng.choice(times[1:8]), created=DEC1 - DAY,
                 k0=rng.choice(keys), k1=rng.choice(keys), h0=rng.choice([0, T["ALLOWANCE"], T["TIMELOCK"]]),
                 h1=rng.choice([0, T["TIMELOCK"]]), wake_now=rng.choice(times))
    for n in range(8):
        named["s%d" % n] = rng.choice(small + times + [684, 683, 685])
    return named


@native
def test_the_parts_give_the_one_result_of_the_whole_text(ev):
    """The node steps guards and one leaf.  The engine, handed the whole text as
    one spec, gives the same outputs: 7 texts, on 9 written fact sets and on 40
    drawn ones each, and the drawn ones reach more than one leaf of every text."""
    import random
    rng = random.Random(34)
    for name, text in texts.ALL.items():
        taken = set()
        for named in VECTORS + [_random_facts(rng) for _ in range(40)]:
            facts = _facts(named)
            piecewise, leaf = ev.step(text, facts)
            taken.add(leaf)
            assert piecewise == ev.whole_text_outputs(text, facts), (name, named)
        assert len(taken) >= 2, (name, taken)


@native
def test_a_division_by_zero_has_one_answer_and_the_checks_refuse_what_it_would_pay(ev):
    """The engine divides by zero to all ones, the same on every node.  A text
    that does so asks for more than is available, and the step is refused."""
    leaf = f"{band.O('amount0')} = {band.I('amount')} / {band.I('s0')} && {band.O('to0')} = {band.I('k0')}"
    outs, _ = ev.step(leaf, _facts(dict(amount=100, s0=0, k0=BOB, trigger=band.ARRIVAL)))
    assert outs[400] == (1 << 64) - 1
    m = machine(ev, {ALICE: 10, DAVE: 500})
    m.apply_block(DEC1, [order(ALICE, 0, leaf, k=[BOB], arrival=True)])
    m.apply_block(DEC1 + 1, [pay(DAVE, ALICE, 100)])
    assert m.outcomes == [("refused", "OVER_AVAILABLE")] and m.balances[DAVE] == 500


@native
def test_a_step_asks_the_engine_at_most_guards_plus_one_times(ev):
    for name, text in texts.ALL.items():
        rule = form.screen(text)
        before = ev.calls
        ev.step(text, _facts(VECTORS[-1]))
        assert ev.calls - before <= len(rule.guards) + 1, name


# --- the composition of the criteria ------------------------------------------

def _alice_splits(m, share=(3000, 10000), cap=100, start=DEC1, deadline=JAN1, at=None):
    """Alice: 30% of what arrives is held for Bob, 100 a week from 1 Dec, back at 1 Jan."""
    m.apply_block(at or DEC1 - 10 * DAY, [order(
        ALICE, 0, texts.SPLIT, s=[share[0], share[1], start, deadline, WEEK, cap], k=[BOB],
        h=[T["ALLOWANCE"]], arrival=True, under=[texts.ALLOWANCE])])
    assert m.outcomes == [("applied", "")]
    return m.balances[ALICE]


@native
def test_the_composition_of_the_criteria(ev):
    """An incoming payment is split; a share is held under an allowance with a
    time condition; it is spent in part; the rest returns by itself while the
    owner is offline.  Alice signs one transaction, before anything arrives."""
    m = machine(ev, {ALICE: 10, BOB: 10, CAROL: 2000, DAVE: 10})
    supply = m.supply()
    alice = _alice_splits(m)

    # Carol pays Alice 1,000: one transfer, one fee, one step.
    (rec,) = m.apply_block(DEC1 - 5 * DAY, [pay(CAROL, ALICE, 1000)])
    assert m.balances[CAROL] == 2000 - 1000 - 1 and m.balances[ALICE] == alice + 700
    assert [(a["amount"], a["to"], a["under"] == "%064x" % T["ALLOWANCE"]) for a in rec["actions"]] == [(300, BOB, True)]
    (hid,) = m.holdings
    h = m.holdings[hid]
    assert (h.balance, h.source, h.beneficiary, h.owner, h.wake) == (300, CAROL, BOB, ALICE, JAN1)
    assert h.registers[:6] == [DEC1, JAN1, WEEK, 100, 0, 0]

    def draw(who, amount, now):
        before = m.balances.get(BOB, 0)
        (r,) = m.apply_block(now, [ask(who, hid, amount)])
        return m.balances.get(BOB, 0) - before + (1 if who == BOB else 0), r["outcome"]

    assert draw(BOB, 80, DEC1 - DAY) == (0, "nothing")            # before the start
    assert draw(BOB, 80, DEC1 + 10) == (80, "paid")               # opens a window
    assert m.holdings[hid].registers[4:6] == [DEC1 + 10, 80]      # written by the rule
    assert draw(BOB, 30, DEC1 + 20) == (0, "nothing")             # 110 would pass the cap
    assert draw(CAROL, 10, DEC1 + 30) == (0, "nothing")           # not the beneficiary
    assert draw(BOB, 20, DEC1 + 40) == (20, "paid")
    assert draw(BOB, 1, DEC1 + 50) == (0, "nothing")              # the window is full
    assert draw(BOB, 100, DEC1 + 10 + WEEK) == (100, "paid")      # a new window, by the rule
    assert draw(BOB, 101, DEC1 + 20 + 2 * WEEK) == (0, "nothing")
    assert m.holdings[hid].balance == 100

    # The deadline.  Nobody sends anything: the clock steps the holding, the
    # holding pays its own step, and the rest goes back to who paid.
    carol = m.balances[CAROL]
    (rec,) = m.apply_block(JAN1, [])
    assert (rec["trigger"], rec["fee"], rec["outcome"]) == (band.CLOCK, 1, "paid")
    assert m.balances[CAROL] == carol + 99 and not m.holdings
    assert m.supply() == supply                                   # nothing made, nothing lost
    assert m.check_payments(BOB) and m.check_payments(CAROL)
    assert [i["record"]["height"] for i in m.payments_to(BOB)] == [2, 4, 7, 9]


@native
def test_the_grant_of_5000_at_500_a_week_from_1_december_returns_the_right_remainder(ev):
    m = machine(ev, {ALICE: 10, BOB: 10, CAROL: 6000})
    deadline = DEC1 + 6 * WEEK
    alice = _alice_splits(m, share=(1, 1), cap=500, deadline=deadline)
    m.apply_block(DEC1 - DAY, [pay(CAROL, ALICE, 5000)])
    (hid,) = m.holdings
    assert m.holdings[hid].balance == 5000 and m.balances[ALICE] == alice
    for week in range(3):                                         # Bob takes three weeks of six
        m.apply_block(DEC1 + week * WEEK + 60, [ask(BOB, hid, 500)])
    m.apply_block(DEC1 + 2 * WEEK + 120, [ask(BOB, hid, 1)])      # a fourth draw in week three: no
    assert m.balances[BOB] == 10 + 1500 - 4
    carol = m.balances[CAROL]
    m.apply_block(deadline, [])
    assert m.balances[CAROL] == carol + 3500 - 1                  # the remainder, less its own step
    assert not m.holdings


@native
def test_two_arrivals_are_two_holdings_each_with_its_own_window_and_deadline(ev):
    """One pool per rule was the review of 2 Dec.  Here each payment travels alone."""
    m = machine(ev, {ALICE: 10, BOB: 10, CAROL: 2000, DAVE: 2000})
    _alice_splits(m)
    m.apply_block(DEC1 + 5, [pay(CAROL, ALICE, 1000), pay(DAVE, ALICE, 500)])
    first, second = sorted(m.holdings.values(), key=lambda h: -h.balance)
    assert (first.balance, first.source, second.balance, second.source) == (300, CAROL, 150, DAVE)
    m.apply_block(DEC1 + 10, [ask(BOB, first.key, 100)])
    m.apply_block(DEC1 + 20, [ask(BOB, second.key, 100)])         # its own cap, untouched by the first
    assert m.holdings[first.key].registers[4:6] == [DEC1 + 10, 100]
    assert m.holdings[second.key].registers[4:6] == [DEC1 + 20, 100]
    carol, dave = m.balances[CAROL], m.balances[DAVE]
    m.apply_block(JAN1, [])
    assert (m.balances[CAROL] - carol, m.balances[DAVE] - dave) == (199, 49)   # each to its own payer


@native
def test_two_draws_in_one_block_are_judged_one_after_the_other(ev):
    """Each step sees the state the one before it left: the cap holds inside a block."""
    m = machine(ev, {ALICE: 10, BOB: 10, CAROL: 2000})
    _alice_splits(m)
    m.apply_block(DEC1 + 5, [pay(CAROL, ALICE, 1000)])
    (hid,) = m.holdings
    first, second, third = m.apply_block(DEC1 + 6, [ask(BOB, hid, 60), ask(BOB, hid, 60), ask(BOB, hid, 40)])
    assert [r["outcome"] for r in (first, second, third)] == ["paid", "nothing", "paid"]
    assert m.holdings[hid].balance == 200 and m.holdings[hid].registers[5] == 100
    assert m.balances[BOB] == 10 - 3 + 100                        # three requests, two of them paid


# --- #35: routes ---------------------------------------------------------------

def _route(owner, bps, dest, slot=0):
    return order(owner, slot, texts.ROUTE, s=[bps, 0, 0, FOREVER], k=[dest], arrival=True)


@native
def test_101_routed_at_a_fifth_gives_20_and_81_with_one_fee(ev):
    m = machine(ev, {ALICE: 10, DAVE: 500})
    m.apply_block(DEC1, [_route(ALICE, 2000, ERIN)])
    (rec,) = m.apply_block(DEC1 + 1, [pay(DAVE, ALICE, 101)])
    assert (m.balances[ERIN], m.balances[ALICE], m.balances[DAVE]) == (20, 8 + 81, 500 - 101 - 1)
    assert (rec["amount"], rec["actions"][0]["amount"], rec["fee"]) == (101, 20, 0)   # gross and routed, in the record


@native
def test_a_royalty_of_5_percent_on_101_pays_5_once(ev):
    m = machine(ev, {ALICE: 10, DAVE: 500})
    m.apply_block(DEC1, [_route(ALICE, 500, GRACE)])
    m.apply_block(DEC1 + 1, [pay(DAVE, ALICE, 101)])
    assert (m.balances[GRACE], m.balances[ALICE]) == (5, 8 + 96)
    assert m.paid_in[GRACE][0] == 1


@native
def test_a_routed_share_is_never_routed_again(ev):
    """Alice routes to Erin, Erin routes to Frank, Frank routes to Alice: one hop."""
    m = machine(ev, {ALICE: 10, ERIN: 10, FRANK: 10, DAVE: 500})
    m.apply_block(DEC1, [_route(ALICE, 2000, ERIN), _route(ERIN, 5000, FRANK), _route(FRANK, 5000, ALICE)])
    records = m.apply_block(DEC1 + 1, [pay(DAVE, ALICE, 100)])
    assert len(records) == 1                                      # one step for the whole payment
    assert (m.balances[ERIN], m.balances[FRANK], m.balances[ALICE]) == (9 + 20, 9, 8 + 80)


@native
def test_a_route_is_the_exact_floor_where_a_bv24_product_wraps(ev):
    """(amount * 2000) / 10000 at bv[24] pays 0 at 8,389 (measured on #35).  The band's
    scalars are bv[64]: the share is exact up to the largest amount main's ledger has."""
    for bps in (2000, 3333, 4000, 9000):
        for amount in (4, 101, 8388, 8389, 9999, 10000, 123457, band.MAX_AMOUNT):
            outs, taken = ev.step(texts.ROUTE, _facts(dict(
                trigger=band.ARRIVAL, amount=amount, available=amount, now=5, s0=bps, s3=FOREVER, k0=ERIN)))
            assert (outs[400], taken) == (amount * bps // 10000, 0), (bps, amount)


@native
def test_a_route_to_the_account_itself_to_no_key_or_above_the_limit_never_moves_half_a_payment(ev):
    m = machine(ev, {ALICE: 10, BOB: 10, CAROL: 10, DAVE: 500})
    # A text that pays half of what arrives to its own account, with no register to name it.
    to_self = texts._list(
        (f"{band.I('trigger')} = {band.c(band.ARRIVAL)}",
         f"{band.O('amount0')} = {band.I('amount')} / {band.c(2)} && {band.O('to0')} = {band.I('owner')}"),
        f"{band.O('amount0')} = {band.c(0)} && {band.O('to0')} = {texts.ZERO_KEY}")
    m.apply_block(DEC1, [_route(ALICE, 2000, ALICE), order(ALICE, 0, to_self, arrival=True),
                         _route(BOB, 2000, 0), _route(CAROL, 9500, ERIN)])
    # A route to the account itself is refused when it is set: a key register never names the owner.
    assert m.outcomes == [("refused", "SELF_REGISTER"), ("applied", ""), ("applied", ""), ("applied", "")]
    root = m.root()
    assert m.apply_block(DEC1 + 1, [pay(DAVE, ALICE, 100), pay(DAVE, BOB, 100)]) == []
    # The first step ran and was refused; it was the block's one cold step, so the second transfer waits.
    assert m.outcomes == [("refused", "SELF_PAY"), ("refused", "BLOCK_COLD")]
    assert m.apply_block(DEC1 + 2, [pay(DAVE, BOB, 100)]) == [] and m.outcomes == [("refused", "RECIPIENT")]
    assert m.balances[DAVE] == 500 and m.root() == root           # nothing moved, no fee: as a refused transfer on main
    m.apply_block(DEC1 + 3, [pay(DAVE, CAROL, 100)])              # above 90%: the text routes nothing
    assert m.balances[CAROL] == 9 + 100 and ERIN not in m.balances


# --- #34: the standing order -----------------------------------------------------

def _rent(m, day=31, window=3, amount=1000, end=FOREVER, first=None, at=None):
    at = at or ts(2027, 1, 2)
    first = first or ts(2027, 1, day)
    m.apply_block(at, [order(ALICE, 1, texts.RENT, s=[amount, day, window, 0, end], k=[BOB], wake=first)])
    assert m.outcomes == [("applied", "")], m.outcomes
    return "%d/1" % ALICE


@native
def test_a_monthly_payment_on_the_31st_runs_on_the_last_day_of_a_shorter_month(ev):
    """Alice signs once.  The clock pays on 31 Jan, 28 Feb, 31 Mar and 30 Apr 2027:
    each step writes the next due time itself, from the calendar facts."""
    m = machine(ev, {ALICE: 5000, BOB: 0})
    rent = _rent(m)
    for due in (ts(2027, 1, 31), ts(2027, 2, 28), ts(2027, 3, 31), ts(2027, 4, 30)):
        assert m.apply_block(due - 1, []) == []                   # a second early: nothing is due
        (rec,) = m.apply_block(due, [])
        assert (rec["trigger"], rec["outcome"], rec["actions"][0]["amount"]) == (band.CLOCK, "paid", 1000)
    assert m.orders[rent].wake == ts(2027, 5, 31)
    assert m.balances[BOB] == 4000 and m.balances[ALICE] == 5000 - 4 - 4000 - 4   # the set, four rents, four clock steps
    assert (m.orders[rent].paid_steps, m.orders[rent].total_paid, m.orders[rent].last_paid) == (4, 4000, ts(2027, 4, 30))


@native
def test_a_leap_february_pays_on_the_29th(ev):
    m = machine(ev, {ALICE: 5000, BOB: 0})
    _rent(m, at=ts(2028, 1, 2), first=ts(2028, 1, 31))
    m.apply_block(ts(2028, 1, 31), [])
    assert m.apply_block(ts(2028, 2, 28), []) == []
    (rec,) = m.apply_block(ts(2028, 2, 29), [])
    assert rec["outcome"] == "paid" and m.balances[BOB] == 2000


@native
def test_rent_pays_at_most_once_in_a_calendar_month_whoever_asks(ev):
    """Before the window, after it and a second time in the month: nothing.  The
    payee may collect by request; a stranger's request changes no term."""
    m = machine(ev, {ALICE: 5000, BOB: 10, ERIN: 10})
    rent = _rent(m, day=10, window=3, first=FOREVER - 1)          # no clock: requests only
    assert m.apply_block(ts(2027, 1, 9), [ask(BOB, rent)])[0]["outcome"] == "nothing"       # early
    rec = m.apply_block(ts(2027, 1, 10, 9), [ask(ERIN, rent, amount=4999, named=ERIN)])[0]  # a stranger asks
    assert [(a["amount"], a["to"]) for a in rec["actions"]] == [(1000, BOB)]                # the signed terms
    assert m.apply_block(ts(2027, 1, 11), [ask(BOB, rent)])[0]["outcome"] == "nothing"      # twice
    assert m.apply_block(ts(2027, 2, 13), [ask(BOB, rent)])[0]["outcome"] == "nothing"      # after the window
    assert m.apply_block(ts(2027, 3, 12), [ask(BOB, rent)])[0]["outcome"] == "paid"
    assert m.balances[BOB] == 10 + 2000 - 4 and m.balances[ERIN] == 9


@native
def test_short_of_money_nothing_is_paid_the_month_stays_open_then_is_skipped_and_never_caught_up(ev):
    m = machine(ev, {ALICE: 300, BOB: 0, CAROL: 5000})
    rent = _rent(m, day=10, window=3, first=ts(2027, 1, 10))
    # 10 Jan: short.  No debt, no part payment, the month is not marked.
    (rec,) = m.apply_block(ts(2027, 1, 10), [])
    assert rec["outcome"] == "nothing" and m.balances[BOB] == 0 and m.orders[rent].registers[3] == 0
    assert m.orders[rent].wake == ts(2027, 1, 11)                 # the rule looks again in a day
    m.apply_block(ts(2027, 1, 11), [])
    # Carol refills on the 12th, the last day of the window: the clock pays.
    m.apply_block(ts(2027, 1, 12), [pay(CAROL, ALICE, 1000)])
    assert m.balances[BOB] == 1000 and m.orders[rent].wake == ts(2027, 2, 10)
    # February: short through the whole window.  March pays once: no catch-up.
    m.balances[ALICE] = 50
    for day in (10, 11, 12):
        m.apply_block(ts(2027, 2, day), [])
    assert m.orders[rent].wake == ts(2027, 3, 10) and m.balances[BOB] == 1000
    m.balances[ALICE] = 5000
    m.apply_block(ts(2027, 3, 10), [])
    assert m.balances[BOB] == 2000 and m.orders[rent].paid_steps == 2


@native
def test_a_cancel_stops_every_later_step_also_in_its_own_block(ev):
    m = machine(ev, {ALICE: 5000, BOB: 10})
    rent = _rent(m, day=10, first=ts(2027, 1, 10))
    records = m.apply_block(ts(2027, 1, 10), [
        {"type": "order_cancel", "from": ALICE, "slot": 1}, ask(BOB, rent)])
    assert records == [] and m.outcomes == [("applied", ""), ("refused", "NO_INSTANCE")]
    assert m.balances[BOB] == 10 and not m.orders and not m.texts   # the clock found nothing


@native
def test_an_end_stops_the_order_and_its_clock(ev):
    m = machine(ev, {ALICE: 5000, BOB: 0})
    rent = _rent(m, day=10, first=ts(2027, 1, 10), end=ts(2027, 2, 15))
    m.apply_block(ts(2027, 1, 10), [])
    m.apply_block(ts(2027, 2, 10), [])
    assert m.balances[BOB] == 2000 and m.orders[rent].wake == ts(2027, 3, 10)
    (rec,) = m.apply_block(ts(2027, 3, 10), [])
    assert rec["outcome"] == "nothing" and m.orders[rent].wake == 0   # past the end: it sleeps
    assert m.apply_block(ts(2027, 4, 10), []) == []


@native
def test_the_wallet_clause_judges_a_payment_out_of_the_balance_and_not_a_routed_share(ev):
    """#34: the payer's current policy is asked with the real recipient and amount."""
    blocked = set()
    m = machine(ev, {ALICE: 5000, BOB: 0, DAVE: 500}, policy=lambda owner, to, amount: to not in blocked)
    rent = _rent(m, day=10, first=ts(2027, 1, 10))
    m.apply_block(ts(2027, 1, 3), [_route(ALICE, 2000, BOB)])
    blocked.add(BOB)                                              # Alice freezes payments to Bob
    (rec,) = m.apply_block(ts(2027, 1, 10), [])
    assert rec["outcome"] == "refused:POLICY" and m.balances[BOB] == 0 and m.orders[rent].wake == 0
    asks = m.policy_asks
    m.apply_block(ts(2027, 1, 10, 1), [pay(DAVE, ALICE, 100)])    # the route is not Alice's spend
    assert m.balances[BOB] == 20 and m.policy_asks == asks
    (rec,) = m.apply_block(ts(2027, 1, 10, 2), [ask(BOB, rent)])  # he asks while frozen: nothing moves, he pays for asking
    assert rec["outcome"] == "refused:POLICY" and rec["fee"] == 1 and m.outcomes == [("applied", "")]
    assert m.balances[BOB] == 20 - 1 and m.balances[ALICE] == 5000 - 4 - 2 - 1 + 80   # sets, her refused clock step, her 80
    blocked.clear()
    m.apply_block(ts(2027, 1, 11), [ask(BOB, rent)])              # lifted: the payee collects in the window
    assert m.balances[BOB] == 20 + 1000 - 2


@native
def test_a_refused_clock_step_keeps_its_fee_and_leaves_the_wakes_after_it_alone(ev):
    m = machine(ev, {ALICE: 5000, BOB: 0, CAROL: 0}, policy=lambda owner, to, amount: to != BOB)
    day5, day6 = ts(2027, 1, 5), ts(2027, 1, 6)
    m.apply_block(ts(2027, 1, 2), [order(ALICE, 1, texts.RENT, s=[100, 5, 3, 0, FOREVER], k=[BOB], wake=day5),
                                   order(ALICE, 2, texts.RENT, s=[70, 5, 3, 0, FOREVER], k=[CAROL], wake=day5 + 1)])
    alice = m.balances[ALICE]
    first, second = m.apply_block(day5 + 2, [])                   # Bob's is asked first, and the clause blocks it
    assert (first["outcome"], second["outcome"]) == ("refused:POLICY", "paid")
    assert (m.balances[BOB], m.balances[CAROL], m.balances[ALICE]) == (0, 70, alice - 70 - 2)
    assert m.orders["%d/1" % ALICE].wake == 0 and m.orders["%d/2" % ALICE].wake > day6
    assert m.apply_block(day6, []) == [] and m.balances[CAROL] == 70       # paid once: its wake moved on


@native
def test_the_rule_change_guard_judges_set_and_cancel(ev):
    allowed = {"set"}
    m = machine(ev, {ALICE: 100}, guard=lambda owner, kind: kind in allowed)
    m.apply_block(DEC1, [_route(ALICE, 2000, ERIN)])
    m.apply_block(DEC1 + 1, [{"type": "order_cancel", "from": ALICE, "slot": 0}])
    assert m.outcomes == [("refused", "GUARD")] and m.arrival
    allowed.clear()
    m.apply_block(DEC1 + 2, [_route(ALICE, 2000, FRANK, slot=3)])
    assert m.outcomes == [("refused", "GUARD")]


@native
def test_an_order_is_never_changed_in_place_and_an_account_has_one_arrival_order(ev):
    m = machine(ev, {ALICE: 100})
    m.apply_block(DEC1, [_route(ALICE, 2000, ERIN), _route(ALICE, 5000, FRANK), _route(ALICE, 5000, FRANK, slot=2),
                         order(ALICE, 3, "o5[t]:bv[24] = { 0 }:bv[24]")])
    assert [code for _, code in m.outcomes] == ["", "SLOT_TAKEN", "ARRIVAL_TAKEN", "SCREEN"]
    assert m.balances[ALICE] == 98                                # one fee and one KiB; a refused transaction pays nothing
    m.apply_block(DEC1 + 1, [order(ALICE, 4, texts.OPEN, h=[T["ESCROW"]])])   # names a text the book does not hold
    assert m.outcomes == [("refused", "TEXT_REGISTER")]


# --- #63: a payout the rule computes ---------------------------------------------

@native
def test_an_escrow_settles_in_one_step_and_its_four_amounts_sum_to_what_is_held(ev):
    """Poster Carol locks 1,000 for worker Bob.  Two reviewers approve; the second
    approval pays both reviewers, moves the holdback into a time lock and pays
    the worker the rest.  After the holdback opens Bob takes it."""
    m = machine(ev, {CAROL: 2000, BOB: 10, ERIN: 10, FRANK: 10})
    supply = m.supply()
    opens, hold_end, escrow_end = DEC1 + 30 * DAY, DEC1 + 60 * DAY, DEC1 + 20 * DAY
    m.apply_block(DEC1, [order(
        CAROL, 0, texts.OPEN, s=[50, 200, opens, hold_end, escrow_end, 0, escrow_end], k=[ERIN, FRANK],
        h=[T["ESCROW"], T["TIMELOCK"]], under=[texts.ESCROW, texts.TIMELOCK])])
    m.apply_block(DEC1 + 1, [ask(CAROL, "%d/0" % CAROL, amount=1000, named=BOB)])
    (hid,) = m.holdings
    e = m.holdings[hid]
    assert (e.balance, e.source, e.beneficiary, e.wake) == (1000, CAROL, BOB, escrow_end)
    assert m.apply_block(DEC1 + 2, [ask(BOB, hid)])[0]["outcome"] == "nothing"     # the worker cannot settle
    assert m.apply_block(DEC1 + 3, [ask(ERIN, hid)])[0]["outcome"] == "nothing"    # first approval: a register
    assert m.holdings[hid].registers[5] == 1
    assert m.apply_block(DEC1 + 4, [ask(ERIN, hid)])[0]["outcome"] == "nothing"    # the same reviewer twice
    (rec,) = m.apply_block(DEC1 + 5, [ask(FRANK, hid)])                            # second approval settles
    assert [a["amount"] for a in rec["actions"]] == [50, 50, 200, 700]
    assert sum(a["amount"] for a in rec["actions"]) == 1000
    assert (m.balances[ERIN], m.balances[FRANK], m.balances[BOB]) == (10 - 2 + 50, 10 - 1 + 50, 10 - 1 + 700)
    (lock,) = m.holdings.values()                                                  # the holdback travels on
    assert (lock.balance, lock.beneficiary, lock.source, lock.registers[:2]) == (200, BOB, CAROL, [opens, hold_end])
    assert m.apply_block(opens - 1, [ask(BOB, lock.key)])[0]["outcome"] == "nothing"
    m.apply_block(opens, [ask(BOB, lock.key)])
    assert m.balances[BOB] == 9 + 700 + 200 - 2 and not m.holdings
    assert m.supply() == supply


@native
def test_an_escrow_nobody_settles_goes_back_to_the_poster_at_its_deadline(ev):
    m = machine(ev, {CAROL: 2000, BOB: 10, ERIN: 10, FRANK: 10})
    end = DEC1 + 20 * DAY
    m.apply_block(DEC1, [order(CAROL, 0, texts.OPEN, s=[50, 200, 0, 0, end, 0, end], k=[ERIN, FRANK],
                               h=[T["ESCROW"], T["TIMELOCK"]], under=[texts.ESCROW, texts.TIMELOCK])])
    m.apply_block(DEC1 + 1, [ask(CAROL, "%d/0" % CAROL, amount=1000, named=BOB)])
    m.apply_block(DEC1 + 3, [ask(ERIN, next(iter(m.holdings)))])                   # one approval is not two
    carol = m.balances[CAROL]
    m.apply_block(end, [])
    assert m.balances[CAROL] == carol + 999 and not m.holdings


# --- fees, bounds, records ---------------------------------------------------------

@native
def test_who_pays_for_a_step(ev):
    """An arrival: nobody beyond the payer's one fee.  A request: its sender, also
    when the rule says no.  A clock step: the holding, or the owner of an order."""
    m = machine(ev, {ALICE: 5000, BOB: 10, CAROL: 2000, DAVE: 100}, fee=3)
    _alice_splits(m)
    # A set pays one fee, and one more per started KiB of text the book does not hold yet:
    # SPLIT and ALLOWANCE are 2 KiB together.  Dave, who sets the same text, pays for none.
    assert m.balances[PROPOSER] == 3 * (1 + 2)
    m.apply_block(DEC1 - 9 * DAY, [order(DAVE, 0, texts.SPLIT, k=[BOB], h=[T["ALLOWANCE"]], arrival=True)])
    assert m.balances[DAVE] == 100 - 3
    fees = m.balances.get(PROPOSER, 0)
    m.apply_block(DEC1 + 5, [pay(CAROL, ALICE, 1000)])
    assert m.balances[PROPOSER] - fees == 3
    (hid,) = m.holdings
    m.apply_block(DEC1 + 6, [ask(BOB, hid, 500)])                 # over the cap: the rule says no
    assert m.balances[BOB] == 10 - 3 and m.balances[PROPOSER] - fees == 6
    carol = m.balances[CAROL]
    m.apply_block(JAN1, [])                                       # the holding pays its own last step
    assert m.balances[CAROL] == carol + 297 and m.balances[PROPOSER] - fees == 9


@native
def test_an_order_signs_the_most_it_pays_for_a_clock_step(ev):
    m = machine(ev, {ALICE: 5000, BOB: 10}, fee=3)
    m.apply_block(ts(2027, 1, 2), [dict(order(ALICE, 1, texts.RENT, s=[1000, 5, 3, 0, FOREVER], k=[BOB],
                                              wake=ts(2027, 1, 5)), clock_fee_limit=2)])
    alice = m.balances[ALICE]
    (rec,) = m.apply_block(ts(2027, 1, 5), [])                    # the fee is 3, the owner signed 2
    assert rec["outcome"] == "asleep_fee_limit" and rec["fee"] == 0 and m.balances[ALICE] == alice
    (rec,) = m.apply_block(ts(2027, 1, 5) + 60, [ask(BOB, "%d/1" % ALICE)])   # the payee asks, and pays for asking
    assert rec["outcome"] == "paid" and m.balances[ALICE] == alice - 1000 and m.balances[BOB] == 10 - 3 + 1000


@native
def test_a_holding_that_cannot_pay_its_step_sleeps_and_goes_back_at_the_end_of_its_life(ev):
    m = machine(ev, {ALICE: 100, BOB: 10, CAROL: 2000}, fee=5)
    _alice_splits(m, cap=1000)
    m.apply_block(DEC1 + 5, [pay(CAROL, ALICE, 1000)])
    (hid,) = m.holdings
    m.apply_block(DEC1 + 6, [ask(BOB, hid, 297)])                 # 3 left: less than one step
    (rec,) = m.apply_block(JAN1, [])
    assert rec["outcome"] == "asleep_no_fee" and m.holdings[hid].wake == 0
    assert m.apply_block(JAN1 + DAY, []) == []
    carol = m.balances[CAROL]
    (rec,) = m.apply_block(DEC1 + 5 + HOLDING_LIFE, [])
    assert rec["outcome"] == "expired" and m.balances[CAROL] == carol + 3 and not m.holdings


@native
def test_a_block_serves_the_oldest_wakes_up_to_its_budget_and_the_rest_wait(ev):
    m = machine(ev, {ALICE: 10, CAROL: 9000})
    _alice_splits(m, cap=5)
    count = CLOCK_STEPS_PER_BLOCK + 7
    for n in range(count):
        m.apply_block(DEC1 + n, [pay(CAROL, ALICE, 10)])          # one holding of 3 each
    assert len(m.holdings) == count
    carol = m.balances[CAROL]
    assert len(m.apply_block(JAN1, [])) == CLOCK_STEPS_PER_BLOCK
    assert len(m.holdings) == 7
    assert len(m.apply_block(JAN1 + 30, [])) == 7                 # delayed one block, not skipped
    assert not m.holdings and m.balances[CAROL] == carol + count * 2


def _adder(n, trigger=band.REQUEST):
    """A small text of its own (no part of it is a part of another text): at
    `trigger` it adds n to s0."""
    return texts._list(
        (f"{band.I('trigger')} = {band.c(trigger)} && !({band.I('amount')} = {band.c(1000000 + n)})",
         f"{band.O('s0')} = {band.I('s0')} + {band.c(n)}"),
        f"{band.O('s0')} = ({band.I('s0')} + {band.c(n)}) - {band.c(n)}")


@native
def test_a_cold_text_waits_for_the_cold_slot_and_a_hot_one_never_does(ev):
    """A text outside the hot list is built whole at its step, and a block takes
    one such step among its transactions.  A text on the list builds nothing."""
    m = machine(ev, {ALICE: 1000})
    a, b, c = (_adder(n) for n in (1, 2, 3))
    ida, idb, idc = (form.screen(t).text_hash for t in (a, b, c))
    one, two, three = ("%d/%d" % (ALICE, n) for n in range(3))
    built = ev.builds
    m.apply_block(100, [order(ALICE, 0, a), order(ALICE, 1, b), order(ALICE, 2, c)])
    assert m.hot == [] and ev.builds == built                    # a set is a parse: no step, no build
    m.apply_block(200, [ask(ALICE, one), ask(ALICE, two), ask(ALICE, one)])
    assert m.outcomes == [("applied", ""), ("refused", "BLOCK_COLD"), ("applied", "")]
    assert m.hot == [ida] and ev.builds - built == 3             # one text, built whole: 3 parts
    m.apply_block(300, [ask(ALICE, two), ask(ALICE, three)] + [ask(ALICE, one)] * 5)
    assert m.outcomes == [("applied", ""), ("refused", "BLOCK_COLD")] + [("applied", "")] * 5
    m.apply_block(400, [ask(ALICE, three)] + [ask(ALICE, (one, two)[n % 2]) for n in range(10)])
    assert all(outcome == ("applied", "") for outcome in m.outcomes)   # one cold step and ten hot ones
    assert ev.builds - built == 9 and m.hot[-1] == idc and set(m.hot) == {ida, idb, idc}
    assert [m.orders[k].registers[0] for k in (one, two, three)] == [1 * 12, 2 * 6, 3]


@native
def test_cold_wakes_are_served_one_a_block_and_do_not_hold_the_hot_ones_back(ev):
    m = machine(ev, {ALICE: 1000})
    cold = [_adder(n, band.CLOCK) for n in (11, 12, 13)]
    hot = _adder(14, band.CLOCK)
    m.apply_block(100, [order(ALICE, n, text, wake=500) for n, text in enumerate(cold)]
                  + [order(ALICE, 3, hot, wake=400), order(ALICE, 4, hot, wake=600), order(ALICE, 5, hot, wake=600)])
    assert len(m.apply_block(400, [])) == 1                      # `hot` is stepped once: now it is on the list
    records = m.apply_block(600, [])
    # Due: three cold wakes of 500, the oldest, and two hot ones of 600.
    served = [r["instance"] for r in records]
    assert len(served) == 3 and {"%d/4" % ALICE, "%d/5" % ALICE} <= set(served)
    waiting = [k for k in ("%d/%d" % (ALICE, n) for n in range(3)) if k not in served]
    assert len(waiting) == 2 and all(m.orders[k].wake == 500 for k in waiting)   # still due, not skipped
    later = [r["instance"] for r in m.apply_block(601, [])] + [r["instance"] for r in m.apply_block(602, [])]
    assert sorted(later) == sorted(waiting) and m.apply_block(603, []) == []
    assert sorted(m.orders["%d/%d" % (ALICE, n)].registers[0] for n in range(6)) == [11, 12, 13, 14, 14, 14]


@native
def test_the_hot_list_is_state_and_keeps_the_texts_stepped_last(ev, monkeypatch):
    from payments_ref import machine as reference
    monkeypatch.setattr(reference, "HOT_PARTS", 6)             # room for two of these texts of 3 parts
    texts3 = [_adder(n) for n in (21, 22, 23)]
    ids = [form.screen(t).text_hash for t in texts3]
    keys = ["%d/%d" % (ALICE, n) for n in range(3)]

    def run():
        m = machine(ev, {ALICE: 1000})
        m.apply_block(100, [order(ALICE, n, text) for n, text in enumerate(texts3)])
        seen = []
        for now, key_ in ((200, keys[0]), (300, keys[1]), (400, keys[2])):   # a third text: the one stepped longest ago leaves
            m.apply_block(now, [ask(ALICE, key_)])
            seen.append(list(m.hot))
        m.apply_block(500, [ask(ALICE, keys[1]), ask(ALICE, keys[0])])       # hot, then cold again by the book
        seen.append(list(m.hot))
        return seen, m.root(), m.outcomes

    seen, root, outcomes = run()
    assert seen == [[ids[0]], [ids[1], ids[0]], [ids[2], ids[1]], [ids[0], ids[1]]]
    assert outcomes == [("applied", ""), ("applied", "")]
    # Cold and hot are read from the book, not from what a node happens to have
    # built: a second node, whose worker has every part built, counts the same.
    assert run() == (seen, root, outcomes)


@native
def test_a_struck_text_is_not_stepped_and_what_it_holds_goes_back(ev):
    """The remedy if a part is ever found dearer than the search: a vote strikes
    the text.  Nothing of it is stepped again and nothing stays held under it."""
    m = machine(ev, {ALICE: 100, BOB: 10, CAROL: 2000, DAVE: 100})
    _alice_splits(m)
    m.apply_block(DEC1 + 5, [pay(CAROL, ALICE, 1000)])            # 300 held for Bob under ALLOWANCE
    (hid,) = m.holdings
    m.strike(T_HASH["ALLOWANCE"])
    carol, steps = m.balances[CAROL], ev.calls
    (rec,) = m.apply_block(DEC1 + 6, [ask(BOB, hid, 50)])
    assert m.outcomes == [("refused", "STRUCK")] and m.balances[BOB] == 10       # no step, no fee
    assert rec["outcome"] == "struck" and not m.holdings and m.balances[CAROL] == carol + 300
    m.apply_block(DEC1 + 7, [order(DAVE, 0, texts.ALLOWANCE)])
    assert m.outcomes == [("refused", "STRUCK")]
    m.strike(T_HASH["SPLIT"])                                      # an arrival order under a struck text: closed, not open
    m.apply_block(DEC1 + 8, [pay(CAROL, ALICE, 100)])
    assert m.outcomes == [("refused", "STRUCK")] and ev.calls == steps and m.supply() == 2210


@native
def test_a_replay_gives_the_same_state_and_a_payee_can_check_its_payments(ev):
    def run():
        m = machine(ev, {ALICE: 5000, BOB: 10, CAROL: 2000, DAVE: 500})
        blocks = [
            (DEC1 - 10 * DAY, [order(ALICE, 0, texts.SPLIT, s=[3000, 10000, DEC1, JAN1, WEEK, 100], k=[BOB],
                                     h=[T["ALLOWANCE"]], arrival=True, under=[texts.ALLOWANCE]),
                               order(ALICE, 1, texts.RENT, s=[40, 5, 3, 0, FOREVER], k=[BOB], wake=ts(2026, 12, 5))]),
            (DEC1 + 5, [pay(CAROL, ALICE, 1000), pay(DAVE, ALICE, 100)]),
            (ts(2026, 12, 5), []),
            (DEC1 + 6 * DAY, [ask(BOB, None, 60)]),
            (JAN1, []),
            (ts(2027, 1, 5), []),
        ]
        roots = []
        for now, txs in blocks:
            for tx in txs:
                if tx["type"] == "request" and tx["instance"] is None:
                    tx["instance"] = sorted(m.holdings.values(), key=lambda h: -h.balance)[0].key
            m.apply_block(now, [dict(tx) for tx in txs])
            roots.append(m.root())
        return m, roots

    first, roots = run()
    second, again = run()
    assert roots == again and len(set(roots)) == len(roots)
    # Two shares held for him, one draw, two rents: five records name Bob.
    assert first.paid_in[BOB][0] == 5 and first.check_payments(BOB)
    # A node that leaves one of Bob's payments out of its answer is caught by the head.
    first.records = [r for r in first.records if not (r["outcome"] == "paid" and r["time"] == ts(2026, 12, 5))]
    assert not first.check_payments(BOB)


@native
def test_a_reorganisation_is_a_replay_of_the_other_branch(ev):
    """The model has no forks of its own: as on main, the state of a branch is
    what its blocks give from the start.  The records of the dropped block are
    gone with it, and a payee's head is the head of the branch that stands."""
    setup = (DEC1 - 10 * DAY, [order(ALICE, 0, texts.SPLIT, s=[3000, 10000, DEC1, JAN1, WEEK, 100], k=[BOB],
                                     h=[T["ALLOWANCE"]], arrival=True, under=[texts.ALLOWANCE])])
    shared = (DEC1 + 5, [pay(CAROL, ALICE, 1000)])

    def branch(*blocks):
        m = machine(ev, {ALICE: 5000, BOB: 10, CAROL: 2000})
        for now, txs in (setup, shared) + blocks:
            txs = [dict(tx, instance=next(iter(m.holdings))) if tx["type"] == "request" else dict(tx) for tx in txs]
            m.apply_block(now, txs)
        return m

    a = branch((DEC1 + 6, [ask(BOB, None, 80)]))                  # on branch A Bob drew 80
    b = branch((DEC1 + 6, [ask(BOB, None, 30)]), (DEC1 + 7, [ask(BOB, None, 30)]))   # on branch B, 30 and 30
    again = branch((DEC1 + 6, [ask(BOB, None, 30)]), (DEC1 + 7, [ask(BOB, None, 30)]))
    assert b.root() == again.root() != a.root()                  # the switch is a replay: same blocks, same state
    assert (a.balances[BOB], b.balances[BOB]) == (10 - 1 + 80, 10 - 2 + 60)
    assert a.paid_in[BOB] != b.paid_in[BOB] and a.check_payments(BOB) and b.check_payments(BOB)
    dropped = [r for r in a.records if r["time"] == DEC1 + 6]
    assert dropped and all(r["hash"] not in {x["hash"] for x in b.records} for r in dropped)
    b.records = b.records[:-1] + dropped                          # a node that still serves the dropped block's record
    assert not b.check_payments(BOB)
