"""The verified replay behind `getrules`, on the real engine (bounty 02, #42).

A worker records a real journal (rules with a step between them); the view then
replays those rows in its own worker. Skipped when the native module is absent.
"""
import dataclasses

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

U1 = "always ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] )."
U2 = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
O26_7, O26_3 = "o26[t]:bv[24] = { 7 }:bv[24]", "o26[t]:bv[24] = { 3 }:bv[24]"
O27_9 = "o27[t]:bv[24] = { 9 }:bv[24]"
# Compares two address streams: the node's own worker interns them (bv[8] ids).
WIDE = ("always ( (i3[t]:bv[384] = i4[t]:bv[384]) ? o3[t]:bv[16] = { 0 }:bv[16] "
        ": o3[t]:bv[16] = { 1 }:bv[16] ).")


@pytest.fixture(scope="module")
def recorded():
    """Journal rows of: U1, a step, U2, U2 again, U1 again -- as a worker ran them."""
    import tau_allocator
    import tau_authority
    import tau_reconstruction
    import tau_session

    baseline = tau_authority.program_baseline()
    plan = tau_reconstruction.plan_representation(history_rules=[baseline, WIDE, U1, U2])
    session = tau_session.WorkerSession.spawn(
        baseline, plan=plan,
        allocation=tau_reconstruction.ReplayAllocator(tau_allocator.DbMappingSnapshot()))
    try:
        session.apply_rule(WIDE)
        runtime_text = session.current_spec()["text"]
        session.apply_rule(U1)
        session.evaluate({"i1": "5", "i2": "9"}, multi=True)
        session.apply_rule(U2)
        session.apply_rule(U2)
        session.apply_rule(U1)
        spec = session.current_spec()
        rows = [dataclasses.asdict(e) for e in session.journal.entries()]
    finally:
        session.dispose()
    commit = {"journal_head": rows[-1]["link"], "plan_json": plan.to_json(),
              "plan_id": plan.plan_id, "spec_revision": spec["spec_revision"], "time_point": 0}
    return {"rows": rows, "commit": commit, "baseline": baseline, "plan": plan,
            "runtime_text": runtime_text}


def _replay(recorded, rows=None, commit=None, **kw):
    return rules_view._replay(rows or recorded["rows"], commit or recorded["commit"],
                              baseline=recorded["baseline"], **kw)


def test_the_journal_was_recorded_with_a_step_between_rules(recorded):
    kinds = [r["kind"] for r in recorded["rows"]]
    assert kinds.count(tau_journal.REVISION) == 5 and tau_journal.STEP in kinds


def test_rules_only_and_full_replay_give_the_same_spec(recorded):
    fast, slow = _replay(recorded, rules_only=True), _replay(recorded)
    assert fast["running_spec"]["mode"] == "rules_only" and slow["running_spec"]["mode"] == "full"
    assert fast["running_spec"]["text"] == slow["running_spec"]["text"]
    assert fast["running_spec"]["replayed_entries"] < slow["running_spec"]["replayed_entries"]
    assert fast["owner"] == slow["owner"] and fast["introduced"] == slow["introduced"]
    text = fast["running_spec"]["text"]
    assert O26_7 in text and O27_9 in text and O26_3 not in text


def test_the_text_is_canonical_whatever_the_recording_worker_interned(recorded):
    assert recorded["plan"].interned, "the recording worker interned nothing"
    assert "bv[384]" not in recorded["runtime_text"]
    text = _replay(recorded, rules_only=True)["running_spec"]["text"]
    assert "i3[t]:bv[384]" in text and "i4[t]:bv[384]" in text


def test_each_conjunct_is_owned_by_the_rule_after_which_it_last_appeared(recorded):
    out = _replay(recorded, rules_only=True)
    seqs = [r["seq"] for r in recorded["rows"]
            if r["kind"] == tau_journal.REVISION and r["rule_text"] in (U1, U2)]
    first, second, resend, again = seqs
    status = lambda s: rules_view._status(s, out["introduced"], out["owner"], out["slice_start"])
    assert [status(s) for s in seqs] == ["partially_displaced", "displaced", "no_change", "in_force"]
    assert out["owner"][O27_9] == first and out["owner"][O26_7] == again
    assert out["lost"] == {first: [second], second: [again]}


def test_a_changed_fingerprint_is_a_divergence_not_an_answer(recorded):
    rows = [dict(r) for r in recorded["rows"]]
    target = next(r for r in rows if r["kind"] == tau_journal.REVISION)
    target["result_fingerprint"] = "0" * 16
    with pytest.raises(tau_journal.DivergenceError):
        _replay(recorded, rows=rows, rules_only=True)


def test_a_spec_revision_other_than_the_committed_one_is_refused(recorded):
    commit = dict(recorded["commit"], spec_revision=recorded["commit"]["spec_revision"] + 1)
    with pytest.raises(RuntimeError):
        _replay(recorded, commit=commit, rules_only=True)


def test_a_slice_that_does_not_end_at_the_blocks_head_is_refused(recorded):
    with pytest.raises(RuntimeError):
        _replay(recorded, commit=dict(recorded["commit"], journal_head="f" * 16), rules_only=True)


def test_a_broken_link_is_refused(recorded):
    rows = [dict(r) for r in recorded["rows"]]
    rows[1]["rule_text"] = (rows[1]["rule_text"] or "") + " "
    rows[1]["inputs"] = dict(rows[1]["inputs"], i1="6")
    with pytest.raises(Exception):
        _replay(recorded, rows=rows, rules_only=True)
