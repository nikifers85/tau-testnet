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


def test_a_spec_that_is_one_conjunct_stays_one():
    assert rules_view.conjuncts("always (a = 0) || (b = 0).") == ["(a = 0) || (b = 0)"]
    assert rules_view.conjuncts("") == []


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


def test_a_block_that_does_not_line_up_is_unmatched_not_guessed(monkeypatch):
    _blocks(monkeypatch, {"b1": {"tx_ids": ["t0"], "transactions": [
        {"sender_pubkey": A, "operations": {"0": "always ( o26[t] = 9 )."}}]}})
    revs = [_rev(7, "always ( o26[t] = 1 ).", "b1")]
    rules_view._attribute(revs, "g")
    assert revs[0]["attribution"] == "unmatched" and revs[0]["submitter"] is None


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


def test_the_registry_is_not_answered_for_an_earlier_block(monkeypatch):
    _registry(monkeypatch, [])
    assert rules_view._registry(A, "an earlier block")["available"] is False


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
