"""The rules-in-force view (bounty 02, #42): everything that does not need the
engine. The replay itself is covered on the real engine by
tests/test_rules_view_native.py and scripts/e2e_rules_at_block.py."""
import json

import pytest

import db
import rules_view
import tau_journal
from commands import getrules

A, B = "aa" * 48, "bb" * 48


# --- the engine's text, split into conjuncts ----------------------------------

def test_conjuncts_split_only_at_the_top_level():
    text = ("always ((i0[t]:tau = 0 || o0[t]:tau = 0 && u[t]:tau = i0[t]:tau) && "
            "o27[t]:bv[24] = { 9 }:bv[24] && (o2[t]:bv[24] = 0 && i2[t]:bv[24] < i1[t]:bv[24] "
            "|| o2[t]:bv[24] = { 1 }:bv[24]) && o26[t]:bv[24] = { 3 }:bv[24]).")
    assert rules_view.conjuncts(text) == [
        "i0[t]:tau = 0 || o0[t]:tau = 0 && u[t]:tau = i0[t]:tau",
        "o27[t]:bv[24] = { 9 }:bv[24]",
        "o2[t]:bv[24] = 0 && i2[t]:bv[24] < i1[t]:bv[24] || o2[t]:bv[24] = { 1 }:bv[24]",
        "o26[t]:bv[24] = { 3 }:bv[24]",
    ]


def test_a_disjunction_is_one_unit_because_and_binds_tighter():
    assert rules_view.conjuncts("always (a = 0 || b = 0 && c = 0).") == ["a = 0 || b = 0 && c = 0"]
    assert rules_view.conjuncts("") == []


def test_the_shape_the_engine_prints_once_a_guard_meets_an_earlier_rule():
    """always (c1 && c2) && (always (A) || always (B)): the first group is
    opened, the alternatives stay one unit, and each alternative can be read."""
    alt = ("always (o26[t]:bv[24] = { 7 }:bv[24] && { 5 }:bv[24] !< i1[t]:bv[24]) || "
           "always (o26[t]:bv[24] = { 3 }:bv[24] || { 5 }:bv[24] !< i1[t]:bv[24])")
    text = ("always ((i0[t]:tau = 0 || o0[t]:tau = 0 && u[t]:tau = i0[t]:tau) && "
            "o27[t]:bv[24] = { 9 }:bv[24]) && (" + alt + ")")
    assert rules_view.conjuncts(text) == [
        "i0[t]:tau = 0 || o0[t]:tau = 0 && u[t]:tau = i0[t]:tau",
        "o27[t]:bv[24] = { 9 }:bv[24]", alt]
    assert rules_view.alternatives(alt) == [
        ["o26[t]:bv[24] = { 7 }:bv[24]", "{ 5 }:bv[24] !< i1[t]:bv[24]"],
        ["o26[t]:bv[24] = { 3 }:bv[24] || { 5 }:bv[24] !< i1[t]:bv[24]"]]
    assert rules_view.alternatives("a = 0 || b = 0") == []
    assert rules_view.alternatives("o27[t]:bv[24] = { 9 }:bv[24]") == []


def test_a_conjunct_kept_inside_an_alternative_makes_the_rule_partly_displaced():
    introduced, owner = {10: ["a"], 11: ["ALT"]}, {"ALT": 11}
    assert rules_view._status(10, introduced, owner, 5) == "displaced"
    shares = {"ALT": {"a": 10}}
    assert rules_view._status(10, introduced, owner, 5, None, shares) == "partially_displaced"
    assert rules_view._kept_inside(10, shares) == [{"conjunct": "a", "inside": "ALT"}]
    assert rules_view._status(11, introduced, owner, 5, None, shares) == "in_force"


# --- a status per rule ---------------------------------------------------------

@pytest.mark.parametrize("seq,want", [
    (3, "reinitialized"),        # before the slice: a RESET decided
    (10, "in_force"),
    (11, "partially_displaced"),
    (12, "displaced"),
    (13, "no_change"),
    (14, None),                  # not replayed
])
def test_status_comes_from_what_the_rule_still_owns(seq, want):
    introduced = {10: ["a"], 11: ["b", "c"], 12: ["d"], 13: []}
    owner = {"a": 10, "b": 11, "c": 20}
    assert rules_view._status(seq, introduced, owner, slice_start=5) == want
    assert rules_view._status(seq, introduced, owner, 5, "ACCEPTED_CHANGED") == want


@pytest.mark.parametrize("outcome", ["REJECTED_RULE", "REJECTED_NOT_ROUTED"])
def test_a_rule_the_engine_refused_reads_refused_whatever_else(outcome):
    assert rules_view._status(13, {13: []}, {}, 5, outcome) == "refused"
    assert rules_view._status(3, {}, {}, 5, outcome) == "refused"


# --- the canonical representation ---------------------------------------------

def test_the_view_replays_with_nothing_interned():
    import tau_reconstruction
    stored = tau_reconstruction.RepresentationPlan(width=8, interned=frozenset({3, 4}),
                                                   plain=frozenset({0}))
    plan = rules_view.canonical_plan({"plan_json": stored.to_json(), "plan_id": stored.plan_id})
    assert plan.interned == frozenset() and plan.plain == frozenset({0, 3, 4})
    assert plan.width == 8


def test_a_stored_plan_that_does_not_hash_to_its_id_is_refused():
    import tau_reconstruction
    stored = tau_reconstruction.RepresentationPlan(width=8, interned=frozenset({3}))
    with pytest.raises(RuntimeError):
        rules_view.canonical_plan({"plan_json": stored.to_json(), "plan_id": "0" * 16})


# --- who sent a rule: position in the canonical block ------------------------------

def _rev(seq, text, tip, accumulate=True):
    return {"journal_seq": seq, "block_hash": tip, "rule_text": text, "outcome": "ACCEPTED_CHANGED",
            "_accumulate": accumulate}


def _blocks(monkeypatch, blocks):
    monkeypatch.setattr(db, "get_block_by_hash", lambda h: blocks.get(h))
    import consensus.admission as admission
    monkeypatch.setattr(admission, "counts_toward_shared_budget", lambda text: "o5[" not in text)


def test_rules_are_tied_to_transactions_in_block_order(monkeypatch):
    _blocks(monkeypatch, {"b1": {"tx_ids": ["t0", "t1", "t2", "t3"], "transactions": [
        {"sender_pubkey": A, "operations": {"1": "transfer"}},
        {"sender_pubkey": A, "operations": {"0": "always ( o26[t] = 1 )."}},
        {"sender_pubkey": B, "operations": {"0": "always ( o5[t] = 1 )."}},     # a clause, not shared
        {"sender_pubkey": B, "operations": {"0": "always  ( o27[t] = 2 )."}},
    ]}})
    revs = [_rev(1, "genesis rule", "g"), _rev(7, "always ( o26[t] = 1 ).", "b1"),
            _rev(8, "always ( o27[t] = 2 ).", "b1"), _rev(9, "activated", "b1", accumulate=False),
            {"journal_seq": 10, "block_hash": "b1", "outcome": "RESET"}]
    rules_view._attribute(revs, "g")
    assert [r["origin"] for r in revs] == ["genesis", "transaction", "transaction",
                                           "governance_activation", "governance_activation"]
    assert (revs[1]["submitter"], revs[1]["tx_hash"], revs[1]["tx_index"]) == (A, "t1", 1)
    assert (revs[2]["submitter"], revs[2]["tx_hash"], revs[2]["tx_index"]) == (B, "t3", 3)
    assert all("_accumulate" not in r for r in revs)


def test_an_entry_with_no_carrier_is_unmatched_not_guessed(monkeypatch):
    _blocks(monkeypatch, {"b1": {"tx_ids": ["t0"], "transactions": [
        {"sender_pubkey": A, "operations": {"0": "always ( o26[t] = 9 )."}}]}})
    revs = [_rev(7, "always ( o26[t] = 1 ).", "b1")]
    left = rules_view._attribute(revs, "g")
    assert revs[0]["attribution"] == "unmatched" and revs[0]["submitter"] is None
    assert [(x["tx_hash"], x["status"]) for x in left] == [("t0", "not_taken")]


def test_a_rule_transaction_apply_rejected_stays_in_the_block_and_is_listed(monkeypatch):
    """Apply rejects a transaction and goes on, so another builder's block can
    carry a rule with no journal entry. The rules around it keep their senders."""
    _blocks(monkeypatch, {"b1": {"tx_ids": ["t0", "t1", "t2"], "transactions": [
        {"sender_pubkey": A, "operations": {"0": "always ( o26[t] = 1 )."}},
        {"sender_pubkey": B, "operations": {"0": "always ( o28[t] = 8 )."}},   # rejected: fee
        {"sender_pubkey": A, "operations": {"0": "always ( o27[t] = 2 )."}},
    ]}})
    revs = [_rev(7, "always ( o26[t] = 1 ).", "b1"), _rev(8, "always ( o27[t] = 2 ).", "b1")]
    left = rules_view._attribute(revs, "g")
    assert [(r["tx_hash"], r["attribution"]) for r in revs] == [
        ("t0", "block_position"), ("t2", "block_position")]
    assert [(x["tx_hash"], x["submitter"], x["status"], x["attribution"]) for x in left] == [
        ("t1", B, "not_taken", "block_position")]


def test_the_same_text_twice_with_one_entry_is_ambiguous(monkeypatch):
    text = "always ( o26[t] = 1 )."
    _blocks(monkeypatch, {"b1": {"tx_ids": ["t0", "t1"], "transactions": [
        {"sender_pubkey": A, "operations": {"0": text}},
        {"sender_pubkey": B, "operations": {"0": text}}]}})
    revs = [_rev(7, text, "b1")]
    left = rules_view._attribute(revs, "g")
    assert revs[0]["attribution"] == "ambiguous" and left[0]["attribution"] == "ambiguous"


# --- the account's own rules: R0 and the authority chain ----------------------------

def _registry(monkeypatch, clauses, head="tip", requests=()):
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": head})
    monkeypatch.setattr(db, "load_rule_clauses", lambda: clauses)
    monkeypatch.setattr(db, "load_rule_change_requests", lambda: list(requests))


def test_the_chain_names_the_judge_of_each_level(monkeypatch):
    import tau_defs
    _registry(monkeypatch, [
        {"acceptor_pubkey": A, "target_stream": 5, "clause_body": "policy"},
        {"acceptor_pubkey": A, "target_stream": tau_defs.authority_index(1), "clause_body": "guard"},
        {"acceptor_pubkey": A, "target_stream": tau_defs.authority_index(2), "clause_body": "r2"},
        {"acceptor_pubkey": B, "target_stream": 5, "clause_body": "other account"},
    ], requests=[{"sender_pubkey": A, "request_id": "r", "kind": 4, "status": 0,
                  "failure_reason": ""}, {"sender_pubkey": B, "request_id": "x"}])
    reg = rules_view._registry(A, "tip")
    assert reg["available"] and reg["top"] == 2
    assert [(c["name"], c["rule"]["body"], c["judged_by"]) for c in reg["chain"]] == [
        ("R0", "policy", "R1"), ("R1", "guard", "R2"), ("R2", "r2", "R2")]
    assert [r["request_id"] for r in reg["rule_change_requests"]] == ["r"]


def test_no_authority_rule_means_nothing_judges(monkeypatch):
    _registry(monkeypatch, [{"acceptor_pubkey": A, "target_stream": 5, "clause_body": "policy"}])
    reg = rules_view._registry(A, "tip")
    assert reg["top"] == 0 and reg["chain"][0]["judged_by"] is None


def test_an_earlier_block_without_a_recorded_root_says_so(monkeypatch):
    _registry(monkeypatch, [])
    monkeypatch.setattr(db, "clause_registry_at", lambda h, n: ({}, None, None))
    out = rules_view._registry(A, "an earlier block", 3)
    assert out["available"] is False and "no registry root" in out["reason"]


# --- the registry at an earlier block: recorded changes, folded and checked -------

def _save(head, height, registry):
    """What a block commit does for the registry, in one transaction."""
    plan = registry.storage_plan()
    with db._db_lock, db._db_conn:
        db._record_clause_history(head, height, plan)
        db._write_rule_clauses(plan)
    plan.confirm()


@pytest.fixture
def history(temp_database):
    from consensus.clause_registry import ClauseRegistry
    reg = ClauseRegistry()
    _save("b0", 0, reg)
    reg[(A, 5)] = "policy v1"
    _save("b1", 1, reg)
    _save("b2", 2, reg)                                   # a block that changes nothing
    reg[(A, 5)] = "policy v2"
    reg[(A, 0xFFFFFFFF)] = "guard"
    reg[(B, 5)] = "other"
    _save("b3", 3, reg)
    del reg[(B, 5)]
    _save("b4", 4, reg)
    db.set_chain_state_value("canonical_head_hash", "b4")
    return reg


def test_each_commit_records_its_changes_and_the_root_after_it(history):
    from consensus.clause_registry import ClauseRegistry
    for head, height, want in (("b0", 0, {}), ("b1", 1, {(A, 5): "policy v1"}),
                               ("b2", 2, {(A, 5): "policy v1"}),
                               ("b3", 3, {(A, 5): "policy v2", (A, 0xFFFFFFFF): "guard",
                                          (B, 5): "other"}),
                               ("b4", 4, {(A, 5): "policy v2", (A, 0xFFFFFFFF): "guard"})):
        clauses, root, gap = db.clause_registry_at(head, height)
        assert clauses == want and gap is None, head
        assert root == ClauseRegistry(want).root().hex(), head
    assert db.clause_registry_at("b4", 4)[1] == history.root().hex()


def test_the_account_view_at_an_earlier_block_is_the_fold_checked_against_the_root(
        history, monkeypatch):
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b4"})
    at1 = rules_view._registry(A, "b1", 1)
    assert at1["available"] and at1["source"] == "folded" and at1["top"] == 0
    assert at1["chain"][0]["rule"]["body"] == "policy v1" and at1["chain"][0]["judged_by"] is None
    at3 = rules_view._registry(A, "b3", 3)
    assert [(c["name"], c["rule"]["body"], c["judged_by"]) for c in at3["chain"]] == [
        ("R0", "policy v2", "R1"), ("R1", "guard", "R1")]
    assert rules_view._registry(B, "b3", 3)["chain"][0]["rule"]["body"] == "other"
    assert rules_view._registry(A, "b0", 0)["chain"][0]["rule"] is None


def test_a_fold_that_does_not_reproduce_the_recorded_root_is_not_an_answer(history, monkeypatch):
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b4"})
    with db._db_lock, db._db_conn:
        db._db_conn.execute("UPDATE rule_clause_changes_v1 SET clause_body = 'forged' "
                            "WHERE height = 1")
    out = rules_view._registry(A, "b2", 2)
    assert out["available"] is False and "do not fold" in out["reason"]
    # b3 replaced that clause, so its fold is whole again and its root agrees
    assert rules_view._registry(A, "b3", 3)["available"] is True


def test_a_fault_in_the_record_leaves_the_commit_whole_and_marks_the_gap(history, monkeypatch):
    """The history write runs under its own savepoint: it can fail without
    failing or changing the commit it rides in."""
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b6"})
    history[(B, 5)] = "back"
    plan = history.storage_plan()
    real = plan._view.root
    monkeypatch.setattr(type(plan._view), "root", lambda self: 1 / 0)
    with db._db_lock, db._db_conn:
        db._record_clause_history("b5", 5, plan)           # faults inside
        db._write_rule_clauses(plan)                         # the commit's own write
    plan.confirm()
    monkeypatch.undo()
    rows = {(r["acceptor_pubkey"], r["target_stream"]): r["clause_body"]
            for r in db.load_rule_clauses()}
    assert rows[(B, 5)] == "back"                            # the commit landed whole
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b6"})
    out = rules_view._registry(A, "b5", 5)
    assert out["available"] is False
    assert rules_view._registry(A, "b3", 3)["available"] is True    # before the gap: still good
    assert db.clause_registry_at("b4", 4)[2] == 5


def test_a_rebuild_records_each_replayed_block_and_its_final_save_adds_nothing(temp_database):
    """A rebuild commits blocks journal-only and saves the canonical rows once.
    The history is written per replayed block; the final save finds the head
    already recorded and records nothing more."""
    import chain_state
    from consensus.clause_registry import ClauseRegistry

    class Offers:
        def __init__(self, reg):
            self._accepted_clauses = reg

    class Manager:
        def __init__(self, reg):
            self.rule_offers = Offers(reg)
    chain_state._clause_history_prev.clear()
    reg = ClauseRegistry()
    chain_state._note_rebuilt_clauses("b0", 0, Manager(reg))
    reg[(A, 5)] = "policy v1"
    chain_state._note_rebuilt_clauses("b1", 1, Manager(reg))
    reg[(A, 5)] = "policy v2"
    reg[(B, 5)] = "other"
    chain_state._note_rebuilt_clauses("b2", 2, Manager(reg))
    del reg[(B, 5)]
    chain_state._note_rebuilt_clauses("b3", 3, Manager(reg))
    _save("b3", 3, reg)                                   # the rebuild's one canonical save
    for head, height, want in (("b1", 1, {(A, 5): "policy v1"}),
                               ("b2", 2, {(A, 5): "policy v2", (B, 5): "other"}),
                               ("b3", 3, {(A, 5): "policy v2"})):
        clauses, root, gap = db.clause_registry_at(head, height)
        assert clauses == want and root == ClauseRegistry(want).root().hex() and gap is None
    with db._db_lock:
        count = db._db_conn.execute("SELECT COUNT(*) FROM rule_clause_changes_v1").fetchone()[0]
    assert count == 4                                     # v1, v2, other, other removed


def test_a_rebuild_empties_the_history_with_the_journal(history):
    db.reset_committed_journal()
    assert db.clause_registry_at("b3", 3) == ({}, None, None)


# --- one read of committed storage --------------------------------------------

def _entry(seq, kind="revision", rule="r", units=()):
    prev = f"L{seq - 1}" if seq > 1 else None
    return {"seq": seq, "kind": kind, "phase": "apply", "rule_text": rule if kind == "revision" else None,
            "inputs": {}, "target": 0, "accumulate": True, "units": list(units),
            "outcome": "ACCEPTED_CHANGED", "result_fingerprint": "fp", "identity": None,
            "prev": prev, "link": f"L{seq}"}


def _block(number, parent):
    h = f"h{number}"
    with db._db_lock, db._db_conn:
        db._db_conn.execute("INSERT INTO blocks VALUES (?,?,?,?,?)",
                            (h, number, parent, 0, json.dumps({"block_hash": h})))
    return h


def _commit(tip, parent, entries, base, **kw):
    out = db.commit_prepared_block(
        execution_id=f"x-{tip}", tip=tip, parent=parent, journal_entries=entries,
        expected_journal_seq=base, allocation_delta={}, expected_epoch=db.shrink_mapping_epoch(),
        journal_head=entries[-1]["link"] if entries else kw.pop("head"),
        allocator_digest="d", plan_id="p", spec_revision=kw.get("spec_revision", 1), time_point=0)
    assert out["committed"]


@pytest.fixture
def chain(temp_database):
    h0 = _block(0, "")
    _commit(h0, "", [_entry(1), _entry(2, "step")], 0)
    h1 = _block(1, h0)
    _commit(h1, h0, [_entry(3, rule="A")], 2)
    h2 = _block(2, h1)
    _commit(h2, h1, [_entry(4, "reset", units=[("A", True)]), _entry(5, rule="B")], 3)
    h3 = _block(3, h2)
    _commit(h3, h2, [], 5, head="L5")          # an empty block shares the journal head
    db.set_chain_state_value("canonical_head_hash", h3)
    db.set_chain_state_value("canonical_head_number", "3")
    orphan = "h2x"
    with db._db_lock, db._db_conn:
        db._db_conn.execute("INSERT INTO blocks VALUES (?,?,?,?,?)", (orphan, 2, h1, 0, "{}"))
    return {"h0": h0, "h1": h1, "h2": h2, "h3": h3, "orphan": orphan}


def test_an_earlier_block_gets_its_own_journal_slice(chain):
    view = db.committed_view_at(chain["h1"])
    assert view["status"] == "ok" and view["height"] == 1 and view["head_seq"] == 3
    assert [r["seq"] for r in view["rows"]] == [1, 2, 3] and not view["starts_at_reset"]
    assert view["commit"]["journal_head"] == "L3"


def test_the_slice_starts_at_the_last_reset_before_the_block(chain):
    for ref in (chain["h2"], 2, "2", chain["h3"]):
        view = db.committed_view_at(ref)
        assert [r["seq"] for r in view["rows"]] == [4, 5] and view["starts_at_reset"], ref
    assert db.committed_view_at(3)["block_hash"] == chain["h3"]


def test_blocks_off_the_chain_and_unknown_blocks(chain):
    assert db.committed_view_at(chain["orphan"])["status"] == "not_canonical"
    assert db.committed_view_at("nope")["status"] == "unknown_block"
    assert db.committed_view_at(9)["status"] == "unknown_block"


def test_a_rebuild_leaves_nothing_to_answer_from(chain):
    db.reset_committed_journal()
    assert db.committed_view_at(chain["h1"])["status"] == "not_committed"
    assert db.committed_view_at(1)["status"] == "not_committed"


def test_the_revision_list_is_bound_to_the_journal_head(chain):
    rows = db.journal_revisions_through(5, "L5")
    assert [(r["seq"], r["kind"]) for r in rows] == [(1, "revision"), (3, "revision"),
                                                     (4, "reset"), (5, "revision")]
    assert rows[2]["units"] == [("A", True)]
    assert db.journal_revisions_through(5, "another head") is None


def test_without_worker_authority_there_is_no_answer(chain, monkeypatch):
    import tau_authority
    monkeypatch.setattr(tau_authority.owner(), "_enabled", False, raising=False)
    if tau_authority.owner().enabled:
        pytest.skip("authority enabled in this environment")
    assert rules_view.rules_at(chain["h1"])["status"] == rules_view.VIEW_UNAVAILABLE


def test_a_lost_worker_is_unavailable_not_an_answer(chain, monkeypatch):
    import tau_authority
    import tau_speculation

    class On:
        enabled = True
    monkeypatch.setattr(tau_authority, "owner", lambda: On())
    monkeypatch.setattr(tau_authority, "program_baseline", lambda: "baseline")

    def lost(*a, **k):
        raise tau_speculation.WorkerLost("killed")
    monkeypatch.setattr(rules_view, "_replay", lost)
    rules_view.clear_cache()
    out = rules_view.rules_at(chain["h1"])
    assert out["status"] == rules_view.VIEW_UNAVAILABLE and "lost" in out["reason"]


def test_a_failed_fast_replay_falls_back_to_every_entry(chain, monkeypatch):
    import tau_authority

    class On:
        enabled = True
    monkeypatch.setattr(tau_authority, "owner", lambda: On())
    monkeypatch.setattr(tau_authority, "program_baseline", lambda: "baseline")
    monkeypatch.setattr(db, "get_genesis_hash", lambda: "h0")
    calls = []

    def replay(rows, commit, *, rules_only=False, **kw):
        calls.append(rules_only)
        if rules_only:
            raise tau_journal.DivergenceError("replay diverged at entry 3")
        return {"running_spec": {"text": "always (a).", "mode": "full", "replayed_entries": 3},
                "units": [], "introduced": {}, "lost": {}, "owner": {}, "slice_start": 1}
    monkeypatch.setattr(rules_view, "_replay", replay)
    rules_view.clear_cache()
    out = rules_view.rules_at(chain["h1"])
    assert calls == [True, False] and out["status"] == "ok"
    assert "diverged" in out["running_spec"]["rules_only_failed"]
    assert rules_view.rules_at(chain["h1"])["cached"] is True and calls == [True, False]


def _fake_replay(monkeypatch, calls=None):
    import tau_authority

    class On:
        enabled = True
    monkeypatch.setattr(tau_authority, "owner", lambda: On())
    monkeypatch.setattr(tau_authority, "program_baseline", lambda: "baseline")
    monkeypatch.setattr(db, "get_genesis_hash", lambda: "h0")

    def replay(rows, commit, *, rules_only=False, **kw):
        if calls is not None:
            calls.append((rules_only, len(rows)))
        return {"running_spec": {"text": "always (a).", "replayed_entries": len(rows),
                                 "mode": "rules_only" if rules_only else "full"},
                "units": [], "introduced": {}, "lost": {}, "owner": {}, "slice_start": 1}
    monkeypatch.setattr(rules_view, "_replay", replay)
    rules_view.clear_cache()


def test_a_full_replay_over_the_bound_is_refused_not_run(chain, monkeypatch):
    calls = []
    _fake_replay(monkeypatch, calls)
    monkeypatch.setattr(rules_view, "FULL_REPLAY_MAX_ENTRIES", 2)
    out = rules_view.rules_at(chain["h1"], full=True)            # 3 entries
    assert out["status"] == rules_view.VIEW_UNAVAILABLE and "bound" in out["reason"]
    assert calls == []
    assert rules_view.rules_at(chain["h1"])["status"] == "ok"    # rules only still answers


def test_a_failed_fast_replay_over_the_bound_does_not_fall_back(chain, monkeypatch):
    _fake_replay(monkeypatch)
    monkeypatch.setattr(rules_view, "FULL_REPLAY_MAX_ENTRIES", 2)
    calls = []

    def replay(rows, commit, *, rules_only=False, **kw):
        calls.append(rules_only)
        raise tau_journal.DivergenceError("replay diverged at entry 3")
    monkeypatch.setattr(rules_view, "_replay", replay)
    out = rules_view.rules_at(chain["h1"])
    assert out["status"] == rules_view.VIEW_UNAVAILABLE and calls == [True]
    assert "diverged" in out["reason"] and "bound" in out["reason"]


def test_during_a_rebuild_the_last_committed_head_keeps_its_answer(chain, monkeypatch):
    """Main answers its reads for the last committed head while a rebuild runs.
    The view returns what it last computed for that head; it never replays a
    half-rebuilt journal, and a head it never answered is unavailable."""
    _fake_replay(monkeypatch)
    monkeypatch.setattr(rules_view, "_committed_head", lambda: chain["h3"])
    before = rules_view.rules_at()
    assert before["status"] == "ok" and before["block_hash"] == chain["h3"]
    db.reset_committed_journal()                                  # the rebuild begins
    during = rules_view.rules_at()
    assert during["status"] == "ok" and during["block_hash"] == chain["h3"]
    assert during["held"]["during"] == "rebuild" and during["running_spec"] == before["running_spec"]
    assert rules_view.rules_at(chain["h3"])["held"]["during"] == "rebuild"
    assert rules_view.rules_at(chain["h1"])["status"] == rules_view.VIEW_UNAVAILABLE
    rules_view.clear_cache()
    assert rules_view.rules_at()["status"] == rules_view.VIEW_UNAVAILABLE


# --- the command --------------------------------------------------------------

@pytest.mark.parametrize("line,want", [
    ("getrules", (None, None, False)),
    ("getrules all 12 full", (12 and "12", "all", True)),
    ("getrules " + A.upper(), (None, A, False)),
    ("getrules " + "c" * 64 + " " + A, ("c" * 64, A, False)),
])
def test_getrules_reads_its_arguments_by_shape(monkeypatch, line, want):
    seen = {}

    def fake(ref=None, *, address=None, full=False):
        seen["args"] = (ref, address, full)
        return {"status": "ok"}
    monkeypatch.setattr(rules_view, "rules_at", fake)
    assert json.loads(getrules.execute(line, None))["status"] == "ok"
    assert seen["args"] == want


@pytest.mark.parametrize("line", ["getrules nonsense", "getrules 1 2", "getrules full full"])
def test_getrules_refuses_what_it_cannot_read(line):
    assert json.loads(getrules.execute(line, None))["error"]["code"] == "INVALID_PARAMS"


@pytest.mark.parametrize("status,code", [("unknown_block", "NOT_FOUND"),
                                         ("not_canonical", "NOT_CANONICAL"),
                                         ("VIEW_UNAVAILABLE", "VIEW_UNAVAILABLE")])
def test_getrules_maps_each_refusal_to_a_code(monkeypatch, status, code):
    monkeypatch.setattr(rules_view, "rules_at", lambda *a, **k: {"status": status})
    assert json.loads(getrules.execute("getrules", None))["error"]["code"] == code


# --- the engine's verdict per rule: bounds, and what a wallet can say ---------


class _Asked:
    """A worker that answers `valid` from a table, or is lost on a given text."""

    def __init__(self, answers, lost_on=None):
        self.answers, self.lost_on, self.calls = answers, lost_on, []

    def valid(self, formula, *, timeout=None):
        import tau_speculation
        self.calls.append((formula, timeout))
        if self.lost_on and self.lost_on in formula:
            raise tau_speculation.WorkerLost("timed out")
        return {"ok": True, "value": next(v for k, v in self.answers.items() if k in formula)}


def test_the_question_is_the_spec_implying_the_rule_as_sent():
    assert rules_view.implication("always (a) && always (b)", "always ( c ).") == \
        "(always (a) && always (b)) -> (always ( c ))"


def test_verdicts_are_the_engines_and_a_verdict_is_kept():
    rules_view.clear_cache()
    worker = _Asked({"r1": True, "r2": False, "r3": None})
    out = rules_view._ask_implied(worker, "always (s)", ["always (r1).", "always (r2).", "always (r3)."])
    assert [out[rules_view._norm(t)].get("value") for t in ("always (r1).", "always (r2).", "always (r3).")] \
        == [True, False, None]
    assert out["always (r3)."]["reason"] == "the engine gave no verdict"
    assert all(timeout == rules_view.IMPLIED_TIMEOUT_S for _, timeout in worker.calls)
    again = _Asked({"r1": False, "r2": True, "r3": True})          # would answer otherwise
    out = rules_view._ask_implied(again, "always (s)", ["always (r1).", "always (r2).", "always (r3)."])
    assert out["always (r1)."] == {"value": True} and out["always (r2)."] == {"value": False}
    assert len(again.calls) == 1 and "r3" in again.calls[0][0]     # only the one with no verdict
    assert rules_view._ask_implied(again, "always (other)", ["always (r1)."])["always (r1)."] == {"value": False}
    rules_view.clear_cache()


def test_a_question_with_no_verdict_in_time_ends_the_asking(monkeypatch):
    rules_view.clear_cache()
    worker = _Asked({"r1": True, "r2": True, "r3": True}, lost_on="r2")
    out = rules_view._ask_implied(worker, "always (s)", ["always (r1).", "always (r2).", "always (r3)."])
    assert out["always (r1)."] == {"value": True}
    assert out["always (r2)."]["value"] is None and "no verdict within" in out["always (r2)."]["reason"]
    assert "worker was lost" in out["always (r3)."]["reason"] and len(worker.calls) == 2
    # the question that cost the worker is not asked again for a while; the one
    # that was never asked is
    again = _Asked({"r1": True, "r2": True, "r3": True})
    out = rules_view._ask_implied(again, "always (s)", ["always (r2).", "always (r3)."])
    assert out["always (r2)."]["value"] is None and out["always (r3)."] == {"value": True}
    assert [("r3" in f) for f, _ in again.calls] == [True]
    monkeypatch.setattr(rules_view, "IMPLIED_RETRY_S", -1)         # ... and then it is
    rules_view.clear_cache()
    lost = _Asked({"r2": True}, lost_on="r2")
    rules_view._ask_implied(lost, "always (s)", ["always (r2)."])
    assert rules_view._ask_implied(again, "always (s)", ["always (r2)."])["always (r2)."] == {"value": True}
    rules_view.clear_cache()
    # all the questions of one pass share a time budget
    monkeypatch.setattr(rules_view, "IMPLIED_BUDGET_S", 0)
    spent = rules_view._ask_implied(_Asked({"q": True}), "always (s)", ["always (q9)."])
    assert spent["always (q9)."]["value"] is None and "were spent" in spent["always (q9)."]["reason"]
    monkeypatch.setattr(rules_view, "IMPLIED_BUDGET_S", 10)
    # and an answer asks a bounded number of questions
    monkeypatch.setattr(rules_view, "IMPLIED_MAX_QUESTIONS", 2)
    worker = _Asked({"q": True})
    out = rules_view._ask_implied(worker, "always (s)", [f"always (q{n})." for n in range(4)])
    assert [out[f"always (q{n})."]["value"] for n in range(4)] == [True, True, None, None]
    assert "at most 2 questions" in out["always (q3)."]["reason"] and len(worker.calls) == 2
    # a worker that cannot be asked, and no specification, are said so
    assert rules_view._ask_implied(object(), "always (s)", ["always (z)."])["always (z)."]["value"] is None
    assert "no specification" in rules_view._ask_implied(worker, "", ["always (z)."])["always (z)."]["reason"]
    rules_view.clear_cache()


def test_what_a_wallet_can_say_of_a_rule():
    said = rules_view._enforced
    assert said({"implied": {"value": True}, "owns": []}) == "yes"
    assert said({"implied": {"value": False}, "owns": ["c"]}) == "in_part"
    assert said({"implied": {"value": False}, "kept_inside": [{"conjunct": "c"}]}) == "in_part"
    assert said({"implied": {"value": False}, "owns": [], "kept_inside": []}) == "no"
    assert said({"implied": {"value": None, "reason": "x"}, "owns": ["c"]}) == "unknown"
    assert said({}) == "unknown"


def test_the_policy_parts_of_an_account_and_who_judges_a_change():
    import tau_defs
    if not hasattr(tau_defs, "policy_part_index"):
        pytest.skip("this main has no policy parts")
    me, other = "aa" * 48, "bb" * 48
    clauses = {
        (me, tau_defs.USER_POLICY_STREAM_INDEX): "p1",
        (me, tau_defs.policy_part_index(3)): "p3",
        (other, tau_defs.policy_part_index(2)): "theirs",
    }
    plain = rules_view._chain_of(me, clauses)
    assert [(p["part"], p["body"], p["judged_by"]) for p in plain["policy_parts"]] == [
        (1, "p1", None), (3, "p3", None)]
    assert plain["top"] == 0 and plain["other_clauses"] == []
    assert plain["chain"][0]["rule"]["body"] == "p1"               # part 1 is R0
    assert plain["transfer_passes_when"] == "every policy part allows it"
    guarded = rules_view._chain_of(me, {**clauses, (me, tau_defs.RULE_CHANGE_GUARD_INDEX): "g"})
    assert guarded["top"] == 1
    assert [(p["part"], p["judged_by"], p["judge_reads_part_on"]) for p in guarded["policy_parts"]] == [
        (1, "R1", "i2"), (3, "R1", "i2")]
    assert [p["part"] for p in rules_view._chain_of(other, clauses)["policy_parts"]] == [2]

