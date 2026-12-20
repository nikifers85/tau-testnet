"""What `getrules` says of guarded rules, checked against the evaluator (bounty 02, #42).

Each case is recorded by a real worker. The view then replays the journal in its
own worker. Its answer is compared with what the recording evaluator actually
outputs on each side of every guard:

* a rule the view reads `in_force` holds at every sampled step its guard allows;
* a rule the engine says is `implied` holds there too;
* the last rule taken holds wherever its guard holds;
* where no later guard applies, a rule that still keeps a part (in force, partly
  displaced or kept inside) gives the evaluator its value;
* every unit has an owner, and it is a rule the journal took.

The same guards are also taken in the other order: the view and the evaluator
must change together. Skipped when the native module is absent.
"""
import dataclasses
import re

import pytest

import rules_view
import tau_journal


def _native_available():
    try:
        import tau_native
        tau_native.load_tau_module()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _native_available(), reason="native tau module not built")


def _eq(o, v):
    return f"o{o}[t]:bv[24] = {{ {v} }}:bv[24]"


def _always(body):
    return f"always ( {body} )."


def _guarded(i, above, o, v):
    return _always(f"(i{i}[t]:bv[24] > {{ {above} }}:bv[24]) -> ({_eq(o, v)})")


# Each rule: (text, guard over the sampled inputs, output stream, values it allows).
ONLY_7 = (_always(_eq(26, 7)), lambda i1, i2: True, 26, {7})
I1_OVER_5 = (_guarded(1, 5, 26, 3), lambda i1, i2: i1 > 5, 26, {3})
I1_OVER_8 = (_guarded(1, 8, 26, 1), lambda i1, i2: i1 > 8, 26, {1})
I2_OVER_8 = (_guarded(2, 8, 26, 4), lambda i1, i2: i2 > 8, 26, {4})
ONE_OR_TWO = (_always(f"{_eq(36, 1)} || {_eq(36, 2)}"), lambda i1, i2: True, 36, {1, 2})
I1_OVER_5_ON_36 = (_guarded(1, 5, 36, 3), lambda i1, i2: i1 > 5, 36, {3})

CASES = {
    "three overlapping guards": [ONLY_7, I1_OVER_5, I1_OVER_8],
    "the same guards, the other order": [ONLY_7, I1_OVER_8, I1_OVER_5],
    "a guard on i2 over guards on i1": [ONLY_7, I1_OVER_5, I2_OVER_8],
    "a guard over a disjunction unit": [ONE_OR_TWO, I1_OVER_5_ON_36],
}

# Each side of every guard above: i1 at or under 5, between 5 and 8, over 8; i2 both sides.
SAMPLES = [(i1, i2) for i1 in (2, 6, 9) for i2 in (3, 9)]


def _num(value):
    """The evaluator's output as an integer, whatever notation it prints."""
    if value is None:
        return None
    s = str(value)
    m = re.search(r"#x([0-9a-fA-F]+)", s)
    if m:
        return int(m.group(1), 16)
    m = re.search(r"#b([01]+)", s)
    if m:
        return int(m.group(1), 2)
    m = re.search(r"\d+", s)
    return int(m.group(0)) if m else None


def _record(rules):
    """Take the rules in a worker, sample its outputs, and replay its journal in the view."""
    import tau_allocator
    import tau_authority
    import tau_reconstruction
    import tau_session

    texts = [r[0] for r in rules]
    baseline = tau_authority.program_baseline()
    plan = tau_reconstruction.plan_representation(history_rules=[baseline] + texts)
    session = tau_session.WorkerSession.spawn(
        baseline, plan=plan,
        allocation=tau_reconstruction.ReplayAllocator(tau_allocator.DbMappingSnapshot()))
    try:
        for text in texts:
            session.apply_rule(text)
        rows = [dataclasses.asdict(e) for e in session.journal.entries()]
        spec = session.current_spec()
        outputs = {}
        for i1, i2 in SAMPLES:
            step = session.evaluate({1: "{ %d }:bv[24]" % i1, 2: "{ %d }:bv[24]" % i2},
                                    multi=True, record=False)
            outputs[(i1, i2)] = {o: _num(v) for o, v in step.items()}
    finally:
        session.dispose()
    commit = {"journal_head": rows[-1]["link"], "plan_json": plan.to_json(),
              "plan_id": plan.plan_id, "spec_revision": spec["spec_revision"], "time_point": 0}
    out = rules_view._replay(rows, commit, baseline=baseline, rules_only=True)
    seqs = [r["seq"] for r in rows if r["kind"] == tau_journal.REVISION]
    status = [rules_view._status(q, out["introduced"], out["owner"], out["slice_start"],
                                 None, out["shares"]) for q in seqs]
    implied = [(out["implied"].get(rules_view._norm(t)) or {}).get("value") for t in texts]
    return {"out": out, "seqs": seqs, "status": status, "implied": implied,
            "outputs": outputs, "spec": spec, "rows": rows, "commit": commit,
            "baseline": baseline}


@pytest.fixture(scope="module")
def recorded():
    return {name: _record(rules) for name, rules in CASES.items()}


def _table(rec, rules):
    """What the failure message shows: the view's answer beside the evaluator's."""
    return {"status": rec["status"], "implied": rec["implied"],
            "outputs": {f"i1={a},i2={b}": {o: v for o, v in outs.items()
                                           if o in {r[2] for r in rules}}
                        for (a, b), outs in rec["outputs"].items()},
            "spec": rec["out"]["running_spec"]["text"]}


def _holds(rule, outs):
    _, _, o, allowed = rule
    return outs.get(o) in allowed


@pytest.mark.parametrize("name", list(CASES))
def test_every_rule_taken_and_the_last_one_holds_where_its_guard_does(recorded, name):
    rec, rules = recorded[name], CASES[name]
    assert len(rec["seqs"]) == len(rules), _table(rec, rules)
    assert rec["status"][-1] == "in_force", _table(rec, rules)
    last = rules[-1]
    for (i1, i2), outs in rec["outputs"].items():
        if last[1](i1, i2):
            assert _holds(last, outs), ((i1, i2), _table(rec, rules))


@pytest.mark.parametrize("name", list(CASES))
def test_a_rule_read_in_force_holds_at_every_step_its_guard_allows(recorded, name):
    rec, rules = recorded[name], CASES[name]
    for rule, status in zip(rules, rec["status"]):
        if status != "in_force":
            continue
        for (i1, i2), outs in rec["outputs"].items():
            if rule[1](i1, i2):
                assert _holds(rule, outs), (rule[0], (i1, i2), _table(rec, rules))


@pytest.mark.parametrize("name", list(CASES))
def test_a_rule_the_engine_says_is_implied_holds_at_every_step_its_guard_allows(recorded, name):
    rec, rules = recorded[name], CASES[name]
    for rule, implied in zip(rules, rec["implied"]):
        if implied is not True:
            continue
        for (i1, i2), outs in rec["outputs"].items():
            if rule[1](i1, i2):
                assert _holds(rule, outs), (rule[0], (i1, i2), _table(rec, rules))


@pytest.mark.parametrize("name", list(CASES))
def test_where_no_later_guard_applies_a_rule_that_keeps_a_part_gives_its_value(recorded, name):
    rec, rules = recorded[name], CASES[name]
    for k, (rule, status) in enumerate(zip(rules, rec["status"])):
        if status == "displaced":
            continue
        later = [r for r in rules[k + 1:] if r[2] == rule[2]]
        for (i1, i2), outs in rec["outputs"].items():
            if rule[1](i1, i2) and not any(r[1](i1, i2) for r in later):
                assert _holds(rule, outs), (rule[0], status, (i1, i2), _table(rec, rules))


@pytest.mark.parametrize("name", list(CASES))
def test_a_rule_read_displaced_does_not_decide_any_sampled_step_alone(recorded, name):
    """Displaced means a later rule took every part it added: at each step where it
    applies, a later rule on the same output applies too, or the value it asks
    for is still given (it holds, as the engine may keep it implied)."""
    rec, rules = recorded[name], CASES[name]
    for k, (rule, status) in enumerate(zip(rules, rec["status"])):
        if status != "displaced":
            continue
        later = [r for r in rules[k + 1:] if r[2] == rule[2]]
        for (i1, i2), outs in rec["outputs"].items():
            if rule[1](i1, i2):
                assert any(r[1](i1, i2) for r in later) or _holds(rule, outs), \
                    (rule[0], (i1, i2), _table(rec, rules))


@pytest.mark.parametrize("name", list(CASES))
def test_every_unit_is_owned_by_a_rule_the_journal_took(recorded, name):
    rec = recorded[name]
    # 0 is the program baseline the worker starts from; any other owner is an entry.
    taken = {0} | {r["seq"] for r in rec["rows"] if r["kind"] in (tau_journal.RESET, tau_journal.REVISION)}
    for unit in rec["out"]["units"]:
        assert unit.get("owner_seq") is None or unit["owner_seq"] in taken, unit
        for kept in unit.get("kept_inside") or []:
            assert kept["owner_seq"] in taken, unit
    assert rec["out"]["running_spec"]["text"] == rules_view._norm(rec["spec"]["text"]) \
        or rec["out"]["running_spec"]["text"] == rec["spec"]["text"]


@pytest.mark.parametrize("name", list(CASES))
def test_the_full_replay_gives_the_same_answer(recorded, name):
    rec = recorded[name]
    slow = rules_view._replay(rec["rows"], rec["commit"], baseline=rec["baseline"])
    assert slow["running_spec"]["text"] == rec["out"]["running_spec"]["text"]
    assert slow["owner"] == rec["out"]["owner"] and slow["introduced"] == rec["out"]["introduced"]


def _decides(rules, k, i1, i2, outs):
    """Rule k decides the step: its guard holds, no later rule on its output has
    its guard on, and the evaluator gives the value it asks for."""
    rule = rules[k]
    later = [r for r in rules[k + 1:] if r[2] == rule[2]]
    return rule[1](i1, i2) and not any(r[1](i1, i2) for r in later) and _holds(rule, outs)


@pytest.mark.parametrize("name", list(CASES))
def test_a_rule_decides_some_sampled_step_exactly_when_it_keeps_a_part(recorded, name):
    """`displaced` and decides no step; `in_force` or `partially_displaced` and
    decides at least one. The view's word against the evaluator's outputs."""
    rec, rules = recorded[name], CASES[name]
    for k, status in enumerate(rec["status"]):
        decides = [x for x, outs in rec["outputs"].items() if _decides(rules, k, *x, outs)]
        if status == "displaced":
            assert not decides, (rules[k][0], decides, _table(rec, rules))
        else:
            assert decides, (rules[k][0], status, _table(rec, rules))


EXPECTED = {
    "three overlapping guards": ["partially_displaced", "partially_displaced", "in_force"],
    "the same guards, the other order": ["partially_displaced", "displaced", "in_force"],
    "a guard on i2 over guards on i1": ["partially_displaced", "partially_displaced", "in_force"],
    "a guard over a disjunction unit": ["partially_displaced", "in_force"],
}


@pytest.mark.parametrize("name", list(CASES))
def test_what_each_guarded_rule_reads(recorded, name):
    rec, rules = recorded[name], CASES[name]
    assert rec["status"] == EXPECTED[name], _table(rec, rules)


def test_a_guard_whose_alternative_can_never_let_it_bind_is_named(recorded):
    """The other order: `i1 > 8 -> o26 = 1` is printed inside an alternative that
    cannot hold where i1 > 8. The engine says so, and the answer names it."""
    rec = recorded["the same guards, the other order"]
    assert [d["owner_seq"] for d in rec["out"]["dead_inside"]] == [rec["seqs"][1]]
    first = recorded["three overlapping guards"]
    assert first["out"]["dead_inside"] == []


def test_the_order_of_two_overlapping_guards_changes_the_view_and_the_evaluator_together(recorded):
    """i1 > 5 -> 3 and i1 > 8 -> 1, both orders. Where both apply (i1 = 9) the later
    one decides; the earlier one is read partly or wholly displaced, never in force."""
    a, b = recorded["three overlapping guards"], recorded["the same guards, the other order"]
    assert a["outputs"][(9, 3)][26] == 1 and b["outputs"][(9, 3)][26] == 3, \
        (_table(a, CASES["three overlapping guards"]),
         _table(b, CASES["the same guards, the other order"]))
    assert a["outputs"][(6, 3)][26] == 3 and b["outputs"][(6, 3)][26] == 3
    assert a["status"][1] != "in_force" and a["status"][2] == "in_force"
    assert b["status"][2] == "in_force"


if __name__ == "__main__":
    # The table §3 of the design quotes: per case, the view's answer beside the
    # evaluator's outputs on each side of every guard.
    import json
    for case, case_rules in CASES.items():
        rec = _record(case_rules)
        units = [{"conjunct": u["conjunct"], "owner_seq": u.get("owner_seq"),
                  "kept_inside": u.get("kept_inside")} for u in rec["out"]["units"]
                 if u.get("owner_seq") in rec["seqs"]]
        print(json.dumps({"case": case, "rules": [r[0] for r in case_rules],
                          "seqs": rec["seqs"], "units": units,
                          "dead_inside": rec["out"]["dead_inside"], **_table(rec, case_rules)},
                         indent=1, default=str))
