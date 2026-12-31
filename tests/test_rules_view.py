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
    rules_view.clear_cache()            # a block's rule transactions are kept by its hash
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


# --- the account's own rules: policy parts and authority chains ---------------------

def _registry(monkeypatch, clauses, head="tip", requests=()):
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": head})
    monkeypatch.setattr(db, "account_rule_clauses", lambda address, block=None: (
        {(c["acceptor_pubkey"], c["target_stream"]): c["clause_body"]
         for c in clauses if c["acceptor_pubkey"] == address}, "root-of-" + str(block)))
    monkeypatch.setattr(db, "account_rule_change_requests", lambda address: [
        {k: v for k, v in r.items() if k != "sender_pubkey"}
        for r in requests if r.get("sender_pubkey") == address])


def _names(change):
    return [judge["name"] for judge in change["judged_by"]]


def _chain(reg, chain):
    return next(c["rules"] for c in reg["authority_chains"] if c["chain"] == chain)


def test_the_account_wide_chain_names_the_judge_of_each_level(monkeypatch):
    import tau_defs
    _registry(monkeypatch, [
        {"acceptor_pubkey": A, "target_stream": 5, "clause_body": "policy"},
        {"acceptor_pubkey": A, "target_stream": tau_defs.authority_index(1), "clause_body": "guard"},
        {"acceptor_pubkey": A, "target_stream": tau_defs.authority_index(2), "clause_body": "r2"},
        {"acceptor_pubkey": B, "target_stream": 5, "clause_body": "other account"},
    ], requests=[{"sender_pubkey": A, "request_id": "r", "kind": 4, "part": 2, "status": 0,
                  "failure_reason": ""},
                 {"sender_pubkey": A, "request_id": "s", "kind": 1, "part": 2, "status": 0,
                  "failure_reason": ""}, {"sender_pubkey": B, "request_id": "x"}])
    reg = rules_view._registry(A, "tip")
    assert reg["available"]
    (policy,) = reg["policy_parts"]
    assert policy["body"] == "policy" and _names(policy["change"]) == ["account-wide R1"]
    assert [(r["name"], r["body"], _names(r["change"]), r["change"]["releases_after_blocks"])
            for r in _chain(reg, 0)] == [
        ("account-wide R1", "guard", ["account-wide R2"], 1000),
        ("account-wide R2", "r2", ["account-wide R2"], "never")]
    assert [(r["request_id"], r["part"], r["chain"]) for r in reg["rule_change_requests"]] == [
        ("r", None, 2), ("s", 2, None)]
    assert reg["root"] == "root-of-tip" and reg["source"] == "committed registry"


def test_no_authority_rule_means_nothing_judges(monkeypatch):
    _registry(monkeypatch, [{"acceptor_pubkey": A, "target_stream": 5, "clause_body": "policy"}])
    reg = rules_view._registry(A, "tip")
    assert reg["authority_chains"] == []
    at_once = {"needs": "immediate", "judged_by": [], "releases_after_blocks": None}
    assert reg["policy_parts"][0]["change"] == at_once
    assert reg["empty_parts"] == {"parts": [2, 3, 4, 5, 6, 7, 8], "change": at_once}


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


_HEADERS = {}


def _meta_args(clauses_root):
    mech = {"vote_quorum": "2/3"}
    if clauses_root:
        mech.update(rule_offers_root="ab" * 32, rule_clauses_root=clauses_root)
    return dict(host_contract={}, active_validators=[b"\x01" * 48], pending_updates=[],
                vote_records=[], activation_schedule=[], checkpoint_references=[],
                mechanism_specific_metadata=mech)


def _header(head, registry, record=True):
    """The block's header commits to the four state parts; the node records
    them after the commit."""
    from consensus.state import compute_consensus_meta_hash, compute_consensus_state_hash
    root = registry.root().hex() if len(registry) else ""
    meta, acc = _meta_args(root), b"\x07" * 32
    _HEADERS[head] = compute_consensus_state_hash(
        b"cons", b"app", acc, compute_consensus_meta_hash(**meta))
    if record:
        db.record_state_parts(head, int(head[1:]), "cons", "app", acc, meta)


@pytest.fixture
def history(temp_database, monkeypatch):
    from consensus.clause_registry import ClauseRegistry
    _HEADERS.clear()
    monkeypatch.setattr(db, "get_block_by_hash",
                        lambda h: {"header": {"state_hash": _HEADERS[h]}} if h in _HEADERS else None)
    reg = ClauseRegistry()
    _save("b0", 0, reg); _header("b0", reg)
    reg[(A, 5)] = "policy v1"
    _save("b1", 1, reg); _header("b1", reg)
    _save("b2", 2, reg); _header("b2", reg)              # a block that changes nothing
    reg[(A, 5)] = "policy v2"
    reg[(A, 0xFFFFFFFF)] = "guard"
    reg[(B, 5)] = "other"
    _save("b3", 3, reg); _header("b3", reg)
    del reg[(B, 5)]
    _save("b4", 4, reg); _header("b4", reg)
    db.set_chain_state_value("canonical_head_hash", "b4")
    return reg


def test_an_earlier_block_is_checked_against_its_header_not_a_record_of_this_node(
        history, monkeypatch):
    """Forge the history consistently: the changes and the root this node
    recorded for b2 agree with each other, so a check against the node's own
    record would pass. The header's state hash commits to another root."""
    from consensus.clause_registry import ClauseRegistry
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b4"})
    forged = ClauseRegistry({(A, 5): "forged"}).root().hex()
    with db._db_lock, db._db_conn:
        db._db_conn.execute("UPDATE rule_clause_changes_v1 SET clause_body = 'forged' "
                            "WHERE height = 1")
        db._db_conn.execute("UPDATE rule_clause_roots_v1 SET root = ? WHERE height IN (1, 2)",
                            (forged,))
    out = rules_view._registry(A, "b2", 2)
    assert out["available"] is False and "state hash commits to" in out["reason"]
    good = rules_view._registry(A, "b3", 3)
    assert good["available"] and good["checked_against"].endswith(_HEADERS["b3"])


def test_recorded_state_parts_that_do_not_reproduce_the_header_are_not_used(history, monkeypatch):
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b4"})
    assert rules_view.state_in_header("b3")["ok"]
    with db._db_lock, db._db_conn:
        db._db_conn.execute("UPDATE rule_state_parts_v1 SET accounts_hash = ? "
                            "WHERE block_hash = 'b3'", ("08" * 32,))
    got = rules_view.state_in_header("b3")
    assert got == {"ok": False, "reason": "the recorded state parts do not reproduce the "
                                          "block header's state hash"}
    assert rules_view._registry(A, "b3", 3)["available"] is False
    with db._db_lock, db._db_conn:
        db._db_conn.execute("DELETE FROM rule_state_parts_v1 WHERE block_hash = 'b1'")
    assert "not recorded" in rules_view._registry(A, "b1", 1)["reason"]


def test_the_state_parts_round_trip_and_a_swap_replaces_them(history):
    cons, app, acc, meta = db.state_parts_at("b4")
    assert (cons, app, acc) == ("cons", "app", b"\x07" * 32)
    assert meta["active_validators"] == [b"\x01" * 48]
    assert meta["mechanism_specific_metadata"]["rule_clauses_root"] == history.root().hex()
    # a replay of another branch keeps its parts for the swap: nothing is written yet
    rows = db.new_view_rows(0)
    db.record_state_parts("c4", 4, "cons2", "app2", b"\x09" * 32, _meta_args(""), carriers=[2],
                          sink=rows)
    assert db.state_parts_at("c4") is None and db.state_parts_at("b4") is not None
    with db._db_lock, db._db_conn:                       # the swap's transaction
        db._publish_view_rows(db._db_conn.cursor(), rows)
    assert db.state_parts_at("b4") is None
    assert db.state_parts_at("c4")[:3] == ("cons2", "app2", b"\x09" * 32)
    assert db.carrier_blocks_through(4)["blocks"] == ["c4"]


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


def test_at_the_tip_the_accounts_rows_are_read_by_key_with_the_root_of_the_head(history, monkeypatch):
    """The tip read does not grow with the registry: one account's clauses by
    the table's key, and the root recorded when the head was committed."""
    clauses, root = db.account_rule_clauses(A, "b4")
    assert clauses == {(A, 5): "policy v2", (A, 0xFFFFFFFF): "guard"}
    assert root == history.root().hex()
    assert db.account_rule_clauses(B, "b4")[0] == {}            # removed at b4
    assert db.account_rule_clauses(A, "never committed")[1] is None
    with db._db_lock:
        plans = [" ; ".join(r[3] for r in db._db_conn.execute("EXPLAIN QUERY PLAN " + sql, args))
                 for sql, args in (
                     ("SELECT target_stream, clause_body FROM rule_clauses_v1 "
                      "WHERE acceptor_pubkey = ? ORDER BY target_stream", (A,)),
                     ("SELECT root FROM rule_clause_roots_v1 WHERE block_hash = ?", ("b4",)),
                     ("SELECT request_id FROM rule_change_requests_v1 "
                      "WHERE sender_pubkey = ?", (A,)))]
    assert all("SCAN" not in plan for plan in plans), plans
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b4"})
    reg = rules_view._registry(A, "b4")
    assert reg["available"] and reg["source"] == "committed registry"
    assert reg["root"] == history.root().hex()
    assert [c["chain"] for c in reg["authority_chains"]] == [0]
    assert [p["part"] for p in reg["policy_parts"]] == [1]
    assert reg["rule_change_requests"] == []


def test_the_account_view_at_an_earlier_block_is_the_fold_checked_against_the_root(
        history, monkeypatch):
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b4"})
    at1 = rules_view._registry(A, "b1", 1)
    assert at1["available"] and at1["source"] == "folded" and at1["authority_chains"] == []
    assert [(p["body"], p["change"]["needs"]) for p in at1["policy_parts"]] == [
        ("policy v1", "immediate")]
    at3 = rules_view._registry(A, "b3", 3)
    assert [(p["body"], _names(p["change"])) for p in at3["policy_parts"]] == [
        ("policy v2", ["account-wide R1"])]
    assert [(r["body"], _names(r["change"])) for r in _chain(at3, 0)] == [
        ("guard", ["account-wide R1"])]
    assert rules_view._registry(B, "b3", 3)["policy_parts"][0]["body"] == "other"
    assert rules_view._registry(A, "b0", 0)["policy_parts"] == []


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
    monkeypatch.setattr(db, "get_block_by_hash",
                        lambda h: {"header": {"state_hash": _HEADERS[h]}} if h in _HEADERS else None)
    rows = {(r["acceptor_pubkey"], r["target_stream"]): r["clause_body"]
            for r in db.load_rule_clauses()}
    assert rows[(B, 5)] == "back"                            # the commit landed whole
    monkeypatch.setattr(db, "get_canonical_head_block", lambda: {"block_hash": "b6"})
    out = rules_view._registry(A, "b5", 5)
    assert out["available"] is False
    assert rules_view._registry(A, "b3", 3)["available"] is True    # before the gap: still good
    assert db.clause_registry_at("b4", 4)[2] == 5


class _Offers:
    def __init__(self, reg):
        self._accepted_clauses = reg


class _Manager:
    def __init__(self, reg):
        self.rule_offers = _Offers(reg)


def _replay_four_blocks(state):
    """What a replay records for four blocks: v1; then v2 and other; then other removed."""
    import chain_state
    from consensus.clause_registry import ClauseRegistry
    reg = ClauseRegistry()
    chain_state._note_rebuilt_clauses("b0", 0, _Manager(reg), state)
    reg[(A, 5)] = "policy v1"
    chain_state._note_rebuilt_clauses("b1", 1, _Manager(reg), state)
    reg[(A, 5)] = "policy v2"
    reg[(B, 5)] = "other"
    chain_state._note_rebuilt_clauses("b2", 2, _Manager(reg), state)
    del reg[(B, 5)]
    chain_state._note_rebuilt_clauses("b3", 3, _Manager(reg), state)
    return reg


def _assert_four_blocks():
    from consensus.clause_registry import ClauseRegistry
    for head, height, want in (("b1", 1, {(A, 5): "policy v1"}),
                               ("b2", 2, {(A, 5): "policy v2", (B, 5): "other"}),
                               ("b3", 3, {(A, 5): "policy v2"})):
        clauses, root, gap = db.clause_registry_at(head, height)
        assert clauses == want and root == ClauseRegistry(want).root().hex() and gap is None
    with db._db_lock:
        count = db._db_conn.execute("SELECT COUNT(*) FROM rule_clause_changes_v1").fetchone()[0]
    assert count == 4                                     # v1, v2, other, other removed


def test_a_replay_records_each_replayed_block_and_its_final_save_adds_nothing(temp_database):
    """A replay that is not staged writes the history per replayed block; its
    one canonical save finds the head already recorded and records nothing more."""
    import chain_state
    state = chain_state._ReplayState()
    reg = _replay_four_blocks(state)
    _save("b3", 3, reg)                                   # the replay's one canonical save
    _assert_four_blocks()


def test_a_staged_replay_writes_its_history_only_in_the_swap(temp_database):
    """A reorganisation, or a rebuild with worker-backed authority, replays on a
    staged store: the history waits on the store and is written in the swap's
    transaction, before the canonical rows, whose save then records nothing."""
    import chain_state
    import tau_staging
    state = chain_state._ReplayState()
    state.staged = tau_staging.StagedStore()
    reg = _replay_four_blocks(state)
    assert db.clause_registry_at("b3", 3) == ({}, None, None)      # nothing written yet
    plan = reg.storage_plan()
    with db._db_lock, db._db_conn:                                  # the swap's transaction
        db._publish_view_rows(db._db_conn.cursor(), state.staged.view_rows)
        db._record_clause_history("b3", 3, plan)                    # inside the canonical rows
        db._write_rule_clauses(plan)
    plan.confirm()
    _assert_four_blocks()


def test_the_swap_writes_the_view_rows_in_its_one_transaction(history, monkeypatch):
    """The swap writes the view's rows with the journal, the commit records and
    the canonical rows, in one transaction: a swap that fails writes none of
    them and the prior head's rows stay; a swap that commits replaces them."""
    import chain_state
    import tau_staging
    from consensus.clause_registry import ClauseRegistry

    def replay_another_branch():
        state = chain_state._ReplayState()
        state.staged = tau_staging.StagedStore()
        reg = ClauseRegistry()
        chain_state._note_rebuilt_clauses("c0", 0, _Manager(reg), state)
        reg[(A, 5)] = "the other branch"
        chain_state._note_rebuilt_clauses("c1", 1, _Manager(reg), state)
        db.record_state_parts("c1", 1, "cons", "app", b"\x07" * 32, _meta_args(reg.root().hex()),
                              carriers=[0], sink=chain_state._view_sink(state))
        return state.staged

    before = [db.clause_registry_at(f"b{n}", n) for n in range(5)]
    failing = replay_another_branch()

    def canonical_rows_fail(**kw):
        raise RuntimeError("the canonical rows could not be written")
    monkeypatch.setattr(db, "_write_canonical_state_rows", canonical_rows_fail)
    with pytest.raises(RuntimeError):
        failing.swap({}, has_owner=False)
    assert [db.clause_registry_at(f"b{n}", n) for n in range(5)] == before
    assert db.state_parts_at("b4") is not None and db.state_parts_at("c1") is None
    assert db.clause_registry_at("c1", 1)[1] is None                 # no root recorded for c1

    good = replay_another_branch()
    monkeypatch.setattr(db, "_write_canonical_state_rows", lambda **kw: None)
    good.swap({}, has_owner=False)
    assert all(db.clause_registry_at(f"b{n}", n)[1] is None for n in range(5))   # old roots gone
    assert db.clause_registry_at("c1", 3)[0] == {(A, 5): "the other branch"}       # the fold is c's
    clauses, root, gap = db.clause_registry_at("c1", 1)
    assert clauses == {(A, 5): "the other branch"} and gap is None
    assert root == ClauseRegistry(clauses).root().hex()
    assert db.state_parts_at("c1") is not None and db.state_parts_at("b4") is None
    assert db.carrier_blocks_through(4)["blocks"] == ["c1"]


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
def chain(temp_database, monkeypatch):
    # This chain's links are labels (L1, L2, ...), not digests: the link check
    # has its own tests below, on a journal with real links.
    monkeypatch.setattr(rules_view, "_check_chunk", lambda rows, prev, seq: None)
    rules_view.clear_cache()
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
    assert (view["first_seq"], view["first_prev"], view["head_tip"]) == (1, None, chain["h1"])
    assert not view["starts_at_reset"] and view["commit"]["journal_head"] == "L3"
    rows = db.journal_rows(view["first_seq"] - 1, view["head_seq"])
    assert [r["seq"] for r in rows] == [1, 2, 3]
    assert [r["seq"] for r in db.journal_rows(1, 3, 1)] == [2]            # a bounded run
    assert db.journal_link_at(2) == "L2" and db.journal_link_at(99) is None


def test_the_slice_starts_at_the_last_reset_before_the_block(chain):
    for ref in (chain["h2"], 2, "2", chain["h3"]):
        view = db.committed_view_at(ref)
        assert (view["first_seq"], view["first_prev"], view["head_seq"]) == (4, "L3", 5), ref
        assert view["starts_at_reset"], ref
    assert db.committed_view_at(3)["block_hash"] == chain["h3"]


def test_blocks_off_the_chain_and_unknown_blocks(chain):
    assert db.committed_view_at(chain["orphan"])["status"] == "not_canonical"
    assert db.committed_view_at("nope")["status"] == "unknown_block"
    assert db.committed_view_at(9)["status"] == "unknown_block"


def test_while_a_replay_runs_the_stored_records_still_answer(chain):
    """A replay keeps its journal and commit records on a staged store until
    the swap: the stored records stay the last committed head's all along."""
    import tau_staging
    staged = tau_staging.StagedStore()
    staged.commit_prepared_block(
        execution_id="x-g1", tip="g1", parent=chain["h0"], journal_entries=[_entry(1, rule="G")],
        expected_journal_seq=0, allocation_delta={}, expected_epoch=staged.shrink_mapping_epoch(),
        journal_head="L1", allocator_digest="d", plan_id="p", spec_revision=1, time_point=0)
    assert db.committed_view_at(chain["h1"])["status"] == "ok"
    assert db.committed_view_at(1)["block_hash"] == chain["h1"]
    assert db.committed_view_at(chain["h3"])["head_seq"] == 5
    assert db.committed_view_at("g1")["status"] == "unknown_block"


def test_every_read_of_a_block_is_by_key(chain):
    """No read the view makes of a block scans a table: the commit record is
    found by the block's hash, a height by the blocks index, the journal head
    by its link, the last RESET by kind and sequence."""
    def plan(sql, *args):
        with db._db_lock:
            return " ; ".join(r[3] for r in db._db_conn.execute("EXPLAIN QUERY PLAN " + sql, args))
    by_hash = plan("SELECT c.tip FROM block_commits_v1 c WHERE c.tip = ? "
                   "ORDER BY c.committed_at DESC, c.rowid DESC LIMIT 1", "h1")
    by_height = plan("SELECT b.block_hash FROM blocks b JOIN block_commits_v1 c ON c.tip = b.block_hash "
                     "WHERE b.block_number = ? ORDER BY c.committed_at DESC, c.rowid DESC LIMIT 1", 1)
    head = plan("SELECT seq FROM tau_journal_v1 WHERE link = ?", "L3")
    reset = plan("SELECT MAX(seq) FROM tau_journal_v1 WHERE kind = 'reset' AND seq <= ?", 5)
    rows = plan("SELECT seq FROM tau_journal_v1 WHERE seq > ? AND seq <= ? ORDER BY seq LIMIT ?", 0, 5, 2)
    for text in (by_hash, by_height, head, reset, rows):
        assert "SCAN" not in text, text
    assert "idx_block_commits_tip" in by_hash and "idx_block_commits_tip" in by_height
    assert "idx_tau_journal_link" in head and "idx_tau_journal_kind_seq" in reset


def test_a_block_without_a_record_is_explained_by_key(chain):
    # another block holds its height with a record: off the canonical chain
    assert db.committed_view_at(chain["orphan"])["status"] == "not_canonical"
    with db._db_lock, db._db_conn:          # a chain that predates the journal: no height has a record
        db._db_conn.execute("DELETE FROM block_commits_v1")
    assert db.committed_view_at(chain["orphan"])["status"] == "not_committed"
    assert db.committed_view_at(chain["h2"])["status"] == "not_committed"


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


class _FakeReplayer:
    made = []

    def __init__(self, commit, entries, **kw):
        self.fed, self.first_seq, self.first_prev = [], None, None
        self.last_seq = self.last_link = None
        self.started, self.replayed, self.disposed = False, 0, False
        _FakeReplayer.made.append(self)

    def feed(self, entries, fingerprints, rules_only=False):
        for e in entries:
            self.fed.append(e.seq)
            self.last_seq, self.last_link = e.seq, e.link
            self.replayed += 1

    def result(self, commit, rules_only=False, first_seq=None):
        return {"running_spec": {"text": "always (a).", "replayed_entries": self.replayed,
                                 "mode": "full"},
                "units": [], "introduced": {}, "lost": {}, "owner": {}, "slice_start": first_seq}

    def dispose(self):
        self.disposed = True


def _wait_live():
    t = rules_view._live["thread"]
    if t is not None:
        t.join(5)


def test_a_full_replay_over_the_bound_is_kept_and_fed_only_new_entries(chain, monkeypatch):
    """Past the bound a full replay does not run inside an answer: it is built
    once in the background and kept, and a later block feeds it only the
    entries committed since."""
    _fake_replay(monkeypatch)
    _FakeReplayer.made = []
    monkeypatch.setattr(rules_view, "_Replayer", _FakeReplayer)
    monkeypatch.setattr(rules_view, "FULL_REPLAY_MAX_ENTRIES", 1)
    rules_view._live.update(key=None, replayer=None, thread=None, error=None)
    first = rules_view.rules_at(chain["h1"], full=True)              # 3 entries
    assert first["status"] == rules_view.VIEW_UNAVAILABLE and first["retry"] is True
    assert "background" in first["reason"]
    _wait_live()
    again = rules_view.rules_at(chain["h1"], full=True)
    assert again["status"] == "ok" and again["running_spec"]["kept_full_replay"] is True
    built = _FakeReplayer.made[0]
    assert built.fed == [1, 2, 3]
    # another slice (after the activation of block 2): the kept replay is replaced
    h4 = _block(4, chain["h3"])
    _commit(h4, chain["h3"], [_entry(6, "step"), _entry(7, "step")], 5)
    db.set_chain_state_value("canonical_head_hash", h4)
    rules_view.clear_cache()
    assert rules_view.rules_at(chain["h3"], full=True)["status"] == rules_view.VIEW_UNAVAILABLE
    _wait_live()
    assert rules_view.rules_at(chain["h3"], full=True)["status"] == "ok"
    kept = _FakeReplayer.made[1]
    assert kept.fed == [4, 5] and built.disposed
    # a later block of the same slice: only the entries committed since are fed
    rules_view.clear_cache()
    out = rules_view.rules_at(h4, full=True)
    assert out["status"] == "ok" and kept.fed == [4, 5, 6, 7] and len(_FakeReplayer.made) == 2
    # a block before the point the kept replay reached is not answered from it
    rules_view.clear_cache()
    back = rules_view.rules_at(chain["h3"], full=True)
    assert back["status"] == rules_view.VIEW_UNAVAILABLE and "past this block" in back["reason"]


def test_a_failed_fast_replay_over_the_bound_goes_to_the_kept_full_replay(chain, monkeypatch):
    _fake_replay(monkeypatch)
    _FakeReplayer.made = []
    monkeypatch.setattr(rules_view, "_Replayer", _FakeReplayer)
    monkeypatch.setattr(rules_view, "FULL_REPLAY_MAX_ENTRIES", 1)
    rules_view._live.update(key=None, replayer=None, thread=None, error=None)
    calls = []

    def replay(rows, commit, *, rules_only=False, **kw):
        calls.append(rules_only)
        raise tau_journal.DivergenceError("replay diverged at entry 3")
    monkeypatch.setattr(rules_view, "_replay", replay)
    out = rules_view.rules_at(chain["h1"])
    assert out["status"] == rules_view.VIEW_UNAVAILABLE and calls == [True]
    assert "background" in out["reason"]
    _wait_live()
    out = rules_view.rules_at(chain["h1"])
    assert out["status"] == "ok"
    assert "diverged" in out["running_spec"]["rules_only_failed"]
    assert _FakeReplayer.made[0].fed == [1, 2, 3]


def test_during_a_replay_the_last_committed_head_answers_as_before(chain, monkeypatch):
    """Main answers its reads for the last committed head while a replay runs,
    and the stored records stay that head's until the swap: the view answers as
    usual, for the head and for earlier blocks. Between the swap and main
    publishing the new head, the head main still names has no record: the
    answer asks to retry."""
    import tau_staging
    _fake_replay(monkeypatch)
    monkeypatch.setattr(rules_view, "_committed_head", lambda: chain["h3"])
    before = rules_view.rules_at()
    assert before["status"] == "ok" and before["block_hash"] == chain["h3"]
    tau_staging.StagedStore()                                       # a replay begins
    rules_view.clear_cache()
    during = rules_view.rules_at()
    assert during["status"] == "ok" and during["running_spec"] == before["running_spec"]
    assert "held" not in during and during["cached"] is False      # computed again, from storage
    assert rules_view.rules_at(chain["h1"])["status"] == "ok"
    # The swap committed a branch with another block 3; main still names h3.
    with db._db_lock, db._db_conn:
        db._db_conn.execute("DELETE FROM block_commits_v1 WHERE tip = ?", (chain["h3"],))
        db._db_conn.execute("INSERT INTO blocks VALUES (?,?,?,?,?)",
                            ("h3y", 3, chain["h2"], 0, json.dumps({"block_hash": "h3y"})))
    _commit("h3y", chain["h2"], [], 5, head="L5")
    rules_view.clear_cache()
    for switching in (rules_view.rules_at(), rules_view.rules_at(chain["h3"])):
        assert switching["status"] == rules_view.VIEW_UNAVAILABLE and switching["retry"] is True
        assert "switching" in switching["reason"]
    assert rules_view.rules_at("h3y")["status"] == "ok"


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
    # the engine's reply to one question does not change: none of the three is asked again
    assert out["always (r3)."]["value"] is None and again.calls == []
    assert rules_view._ask_implied(again, "always (other)", ["always (r1)."])["always (r1)."] == {"value": False}
    assert len(again.calls) == 1                                    # another spec is another question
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


def test_a_question_the_engine_cannot_read_carries_the_engines_own_words():
    class Unread:
        calls = 0

        def valid(self, formula, *, timeout=None):
            Unread.calls += 1
            return {"ok": True, "value": None,
                    "report": {"errors": ["transformed formula has a semantic error",
                                          "spec failed to transform to tau tree", "a third"]}}
    rules_view.clear_cache()
    out = rules_view._ask_implied(Unread(), "always (a).", ["untyped rule"])
    said = out["untyped rule"]
    assert said["value"] is None and said["reason"] == (
        "the engine gave no verdict: transformed formula has a semantic error; "
        "spec failed to transform to tau tree")
    # the same question gets the same reply, so it is not asked twice
    assert rules_view._ask_implied(Unread(), "always (a).", ["untyped rule"]) == out
    assert Unread.calls == 1
    assert rules_view._enforced({"implied": said, "owns": ["x"]}) == "unknown"
    rules_view.clear_cache()


def test_what_a_wallet_can_say_of_a_rule():
    said = rules_view._enforced
    assert said({"implied": {"value": True}, "owns": []}) == "yes"
    assert said({"implied": {"value": False}, "owns": ["c"]}) == "in_part"
    assert said({"implied": {"value": False}, "kept_inside": [{"conjunct": "c"}]}) == "in_part"
    assert said({"implied": {"value": False}, "owns": [], "kept_inside": []}) == "no"
    assert said({"implied": {"value": None, "reason": "x"}, "owns": ["c"]}) == "unknown"
    assert said({}) == "unknown"


def test_each_part_shows_its_own_judges_and_its_own_delay():
    import tau_defs
    me, other = "aa" * 48, "bb" * 48
    clauses = {
        (me, tau_defs.policy_part_index(1)): "p1",
        (me, tau_defs.policy_part_index(8)): "p8",
        (me, tau_defs.authority_index(1, 8)): "g8",
        (me, tau_defs.authority_index(1, 3)): "g3",            # a chain on an empty part
        (me, tau_defs.escape_delay_index(8, 0)): "50",
        (me, tau_defs.escape_delay_index(8, 1)): "never",
        (other, tau_defs.policy_part_index(2)): "theirs",
    }
    alone = rules_view._account_rules(me, clauses)
    assert [(p["part"], p["body"], p["change"]["needs"], _names(p["change"]),
             p["change"]["releases_after_blocks"]) for p in alone["policy_parts"]] == [
        (1, "p1", "wait", [], 1000), (8, "p8", "approval", ["part 8 R1"], 50)]
    assert [(c["chain"], c["judges"]) for c in alone["authority_chains"]] == [
        (3, "policy part 3"), (8, "policy part 8")]
    assert _chain(alone, 8)[0]["change"]["releases_after_blocks"] == "never"
    # A stored delay is a setting: it is told as the delay, never listed as a rule.
    assert alone["other_clauses"] == []
    assert alone["empty_parts"]["parts"] == [2, 4, 5, 6, 7]
    assert alone["empty_parts"]["change"]["needs"] == "wait"
    assert alone["comparisons"] == {"used": 0, "limit": 128}
    assert alone["transfer_passes_when"] == "every policy part allows it"

    both = rules_view._account_rules(me, {**clauses, (me, tau_defs.authority_index(1)): "g"})
    assert [_names(p["change"]) for p in both["policy_parts"]] == [
        ["account-wide R1"], ["part 8 R1", "account-wide R1"]]
    assert _names(_chain(both, 8)[0]["change"]) == ["part 8 R1", "account-wide R1"]
    assert _names(_chain(both, 0)[0]["change"]) == ["account-wide R1"]
    assert _names(both["empty_parts"]["change"]) == ["account-wide R1"]
    assert [p["part"] for p in rules_view._account_rules(other, clauses)["policy_parts"]] == [2]


def test_what_a_change_needs_is_mains_own_answer_for_every_part_and_level():
    """The view asks main's functions; this holds it to them over a spread of
    accounts, so a later change of main's judging shows here."""
    import itertools
    import tau_defs
    from consensus import sender_policy
    me = "aa" * 48
    for account, first, second in itertools.product((0, 1, 2), (0, 1, 3), (0, 8)):
        clauses = {(me, tau_defs.policy_part_index(p)): f"p{p}" for p in (1, 2, 5)}
        for chain, top in ((0, account), (1, first), (2, second)):
            for level in range(1, top + 1):
                clauses[(me, tau_defs.authority_index(level, chain))] = f"{chain}.{level}"
        def look(who, stream):
            return clauses.get((who, stream))
        out = rules_view._account_rules(me, clauses)
        rows = [(1, p["part"], p["change"]) for p in out["policy_parts"]] + [
            (tau_defs.authority_kind("set", r["level"]), c["chain"], r["change"])
            for c in out["authority_chains"] for r in c["rules"]]
        assert len(rows) == 3 + account + first + second
        for kind, scope, change in rows:
            choice = sender_policy.rule_change_judges(look, me, kind, scope)
            assert _names(change) == [j.name for j in choice.judges]
            assert (change["needs"] == "approval") == (choice.status == "judge")
            assert (change["needs"] == "wait") == (choice.status == "wait")


def test_a_bad_view_setting_stops_with_one_line_that_names_it():
    """The TAU_RULES_VIEW_* values go through main's own coercion (#304)."""
    import os
    import subprocess
    import sys
    env = dict(os.environ, TAU_RULES_VIEW_LINK_CHUNK="many")
    out = subprocess.run([sys.executable, "-c", "import rules_view"], env=env,
                         capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert out.returncode != 0
    assert "TAU_RULES_VIEW_LINK_CHUNK" in out.stderr.strip().splitlines()[-1]


# --- the link check, as a stream, on a journal with real links -----------------

def _linked_chain(steps_per_block=(3, 0, 4), rules=("A", "B")):
    """Blocks whose journal entries are recorded by tau_journal itself, so every
    link is the digest of its entry: block 0 holds the rules and some steps,
    the later blocks hold steps only."""
    journal = tau_journal.Journal(authoritative=False)
    parent, base, heads = "", 0, []
    for number, steps in enumerate(steps_per_block):
        entries = []
        if number == 0:
            for text in rules:
                entries.append(journal.record(tau_journal.REVISION, phase="apply", rule_text=text,
                                              outcome="ACCEPTED_CHANGED", result={"o1": "1"}))
        for k in range(steps):
            entries.append(journal.record(tau_journal.STEP, phase="apply",
                                          inputs={"1": str(k)}, result={"1": "1"}))
        tip = _block(number, parent)
        rows = [e.to_dict() for e in entries]
        _commit(tip, parent, rows, base, **({} if rows else {"head": journal.entries()[-1].link}))
        base += len(rows)
        parent = tip
        heads.append(tip)
    db.set_chain_state_value("canonical_head_hash", heads[-1])
    db.set_chain_state_value("canonical_head_number", str(len(heads) - 1))
    return heads


@pytest.fixture
def linked(temp_database, monkeypatch):
    rules_view.clear_cache()
    monkeypatch.setattr(rules_view, "LINK_CHUNK", 2)
    reads = []
    real = db.journal_rows

    def counted(after, through, limit=None):
        rows = real(after, through, limit)
        reads.append(len(rows))
        return rows
    monkeypatch.setattr(db, "journal_rows", counted)
    return {"heads": _linked_chain(), "reads": reads}


def test_the_links_are_checked_as_a_stream_and_only_the_rule_entries_are_kept(linked):
    view = db.committed_view_at(linked["heads"][0])               # 2 rules + 3 steps
    rules, said = rules_view._linked(view)
    assert [r["rule_text"] for r in rules] == ["A", "B"]
    assert linked["reads"] == [2, 2, 1] and said["entries_checked_now"] == 5    # 2 rows a hold
    assert said["through_seq"] == 5 and not said["over"]


def test_a_later_answer_checks_only_the_entries_added_since(linked):
    rules_view._linked(db.committed_view_at(linked["heads"][0]))
    del linked["reads"][:]
    rules, said = rules_view._linked(db.committed_view_at(linked["heads"][0]))
    assert linked["reads"] == [] and said["entries_checked_now"] == 0           # nothing new
    rules, said = rules_view._linked(db.committed_view_at(linked["heads"][2]))  # 4 more steps
    assert linked["reads"] == [2, 2] and said["entries_checked_now"] == 4
    assert [r["rule_text"] for r in rules] == ["A", "B"]
    # an earlier block lies inside the run already checked: one link read back
    del linked["reads"][:]
    rules, said = rules_view._linked(db.committed_view_at(linked["heads"][0]))
    assert linked["reads"] == [] and [r["rule_text"] for r in rules] == ["A", "B"]


def test_an_altered_step_is_caught_although_no_step_is_replayed(linked):
    with db._db_lock, db._db_conn:
        db._db_conn.execute("UPDATE tau_journal_v1 SET inputs = ? WHERE seq = 4", ('{"1": "9"}',))
    with pytest.raises(tau_journal.DivergenceError, match="entry 4 was altered"):
        rules_view._linked(db.committed_view_at(linked["heads"][0]))
    out = rules_view.rules_at(linked["heads"][0])
    assert out["status"] in (rules_view.VIEW_UNAVAILABLE,) and (
        "did not verify" in out["reason"] or "authority" in out["reason"])


def test_a_journal_rebuilt_since_is_checked_again_from_its_start(linked):
    rules_view._linked(db.committed_view_at(linked["heads"][2]))
    with db._db_lock, db._db_conn:                                  # another journal, same length
        db._db_conn.execute("UPDATE tau_journal_v1 SET link = link || 'x' WHERE seq = 9")
    del linked["reads"][:]
    rules, said = rules_view._linked(db.committed_view_at(linked["heads"][0]))
    assert linked["reads"] == [2, 2, 1] and said["entries_checked_now"] == 5    # it started over
    assert [r["rule_text"] for r in rules] == ["A", "B"]
    # the head the block names is looked up by its link, so the changed entry is no head
    assert db.committed_view_at(linked["heads"][2])["status"] == "not_committed"


def test_more_rule_entries_than_a_replay_runs_is_refused_not_run(temp_database, monkeypatch):
    _fake_replay(monkeypatch)
    monkeypatch.setattr(rules_view, "RULES_REPLAY_MAX_ENTRIES", 2)
    heads = _linked_chain(steps_per_block=(1,), rules=("A", "B", "C"))
    out = rules_view.rules_at(heads[0])
    assert out["status"] == rules_view.VIEW_UNAVAILABLE and "rule entries" in out["reason"]
    monkeypatch.setattr(rules_view, "RULES_REPLAY_MAX_ENTRIES", 3)
    rules_view.clear_cache()
    assert rules_view.rules_at(heads[0])["status"] == "ok"


def test_a_block_that_added_no_rule_is_answered_from_the_replay_already_made(temp_database,
                                                                             monkeypatch):
    calls = []
    _fake_replay(monkeypatch, calls)
    heads = _linked_chain()
    first = rules_view.rules_at(heads[0])
    assert first["status"] == "ok" and not first["cached"] and calls == [(True, 2)]
    assert first["verified"]["links"]["entries_checked_now"] == 5
    later = rules_view.rules_at(heads[2])                          # steps only since
    assert later["status"] == "ok" and later["cached"] and calls == [(True, 2)]
    assert later["verified"]["links"]["entries_checked_now"] == 4
    assert later["block_hash"] == heads[2] and later["journal_sequence"] == 9


def test_a_block_whose_spec_revision_the_rules_alone_do_not_give_is_replayed_in_full(
        temp_database, monkeypatch):
    calls = []
    _fake_replay(monkeypatch, calls)
    real = rules_view._replay

    def replay(rows, commit, *, rules_only=False, **kw):
        got = real(rows, commit, rules_only=rules_only, **kw)
        got["running_spec"]["spec_revision"] = 1 if rules_only else commit["spec_revision"]
        return got
    monkeypatch.setattr(rules_view, "_replay", replay)
    heads = _linked_chain()
    assert rules_view.rules_at(heads[0])["status"] == "ok" and calls == [(True, 2)]
    with db._db_lock, db._db_conn:                 # a later block claims another revision
        db._db_conn.execute("UPDATE block_commits_v1 SET spec_revision = 7 WHERE tip = ?",
                            (heads[2],))
    out = rules_view.rules_at(heads[2])
    assert out["status"] == "ok" and calls == [(True, 2), (False, 9)]
    assert "spec_revision 7" in out["running_spec"]["rules_only_failed"]
    assert rules_view.rules_at(heads[2])["cached"] and len(calls) == 2


# --- one text sent more than once, and the units a RESET re-applied ------------

def _acc(seq, text, who, tx):
    return {"journal_seq": seq, "rule_text": text, "outcome": "ACCEPTED_CHANGED",
            "submitter": who, "tx_hash": tx, "block_hash": "b%d" % seq}


def test_the_earliest_sender_holds_a_text_and_later_senders_point_to_it():
    """Two accounts send one exact text: the engine's text does not change for
    the second, main stores the text once at its first position, so the first
    holds it and the second reads `same_text_as` (before any reset)."""
    revs = [_acc(7, "always ( o26[t] = 7 ).", A, "t7"), _acc(9, "always  ( o26[t] = 7 ).", B, "t9")]
    replayed = {"slice_start": 1, "owner": {}, "unit_intro": {}}
    rules_view._credit_same_text(revs, replayed)
    assert revs[1]["same_text_as"] == {"journal_seq": 7, "submitter": A, "tx_hash": "t7"}
    assert revs[0]["also_sent_by"] == [{"journal_seq": 9, "submitter": B, "tx_hash": "t9"}]
    assert "same_text_as" not in revs[0]


def test_after_an_activation_each_unit_is_credited_to_its_first_sender():
    """A, B, A, then an activation: main re-applies A and B once each, in
    first-sent order. B's part is in force again; A's first sender holds A, with
    what it owns now and the unit that removed the rest; A's second sending
    points to the first."""
    a, b = "always ( o26[t] = 7 && o27[t] = 9 ).", "always ( o26[t] = 3 )."
    revs = [_acc(7, a, A, "t7"), _acc(10, b, A, "t10"), _acc(12, a, B, "t12"),
            {"journal_seq": 20, "outcome": "RESET", "block_hash": "b20",
             "reinitialized_from": [a, b]}]
    replayed = {
        "slice_start": 20,
        "unit_intro": {rules_view._norm(a): ["o26 = 7", "o27 = 9"], rules_view._norm(b): ["o26 = 3"]},
        "owner": {"o27 = 9": 20, "o26 = 3": 20},
        "unit_of": {"o27 = 9": rules_view._norm(a), "o26 = 3": rules_view._norm(b)},
        "removed_by": {"o26 = 7": 20}, "removed_unit": {"o26 = 7": rules_view._norm(b)},
        "shares": {}}
    rules_view._credit_same_text(revs, replayed)
    first_a, first_b, second_a = revs[0], revs[1], revs[2]
    assert first_a["status"] == "partially_displaced" and first_a["owns"] == ["o27 = 9"]
    assert first_a["displaced_by"] == [{"journal_seq": 10, "tx_hash": "t10", "block_hash": "b10",
                                        "in_reset": 20}]
    assert first_a["held_since_reset"] == {"journal_seq": 20, "block_hash": "b20"}
    assert first_b["status"] == "in_force" and first_b["owns"] == ["o26 = 3"]
    assert second_a["same_text_as"]["journal_seq"] == 7 and "held_since_reset" not in second_a
    assert first_a["also_sent_by"][0]["submitter"] == B


def test_a_refused_rule_holds_no_text():
    revs = [dict(_acc(7, "always ( o29[t] = 4 && o29[t] = 5 ).", A, "t7"), outcome="REJECTED_RULE"),
            _acc(9, "always ( o29[t] = 4 && o29[t] = 5 ).", B, "t9")]
    rules_view._credit_same_text(revs, {"slice_start": 1})
    assert "same_text_as" not in revs[1] and "also_sent_by" not in revs[0]


def test_the_reset_is_checked_against_the_rules_its_block_commits_to(temp_database, monkeypatch):
    """Main re-initializes from restore_plan_for(consensus rules, application
    rules) of the activation block; both are parts of its state hash."""
    import chain_state
    from consensus.state import compute_consensus_meta_hash, compute_consensus_state_hash
    meta, acc = _meta_args(""), b"\x07" * 32
    state = compute_consensus_state_hash(b"always (o1[t] = 0).", b"always ( o26[t] = 7 ).", acc,
                                         compute_consensus_meta_hash(**meta))
    monkeypatch.setattr(db, "get_block_by_hash", lambda h: {"header": {"state_hash": state}})
    db.record_state_parts("b9", 9, "always (o1[t] = 0).", "always ( o26[t] = 7 ).", acc, meta)
    units = [u["text"] for u in chain_state.restore_plan_for("always (o1[t] = 0).",
                                                            "always ( o26[t] = 7 ).")]
    revs = [{"journal_seq": 30, "outcome": "RESET", "block_hash": "b9", "reinitialized_from": units}]
    assert rules_view._reset_against_header(revs, 30)["ok"] is True
    revs[0]["reinitialized_from"] = units[:-1]
    assert rules_view._reset_against_header(revs, 30)["ok"] is False
    assert rules_view._reset_against_header(revs, 31)["checked"] is False


def test_a_rejected_rule_in_a_block_where_no_rule_was_taken_is_listed(monkeypatch):
    """The block carries one rule transaction and the journal has no entry for
    it, so no revision points at that block: it is read because it is recorded
    as carrying a rule transaction."""
    _blocks(monkeypatch, {"b5": {"tx_ids": ["t0", "t1"], "transactions": [
        {"sender_pubkey": A, "operations": {"1": "transfer"}},
        {"sender_pubkey": B, "operations": {"0": "always ( o29[t] = 4 && o29[t] = 5 )."}}]}})
    assert rules_view._attribute([], None) == []
    got = rules_view._attribute([], None, ["b5"])
    assert [(r["tx_hash"], r["submitter"], r["status"]) for r in got] == [("t1", B, "not_taken")]


def test_blocks_with_rule_transactions_are_found_by_key(temp_database):
    db.record_state_parts("b1", 1, "", "", b"\x00" * 32, _meta_args(""), carriers=[])
    db.record_state_parts("b2", 2, "", "", b"\x00" * 32, _meta_args(""), carriers=[1, 3])
    db.record_state_parts("b4", 4, "", "", b"\x00" * 32, _meta_args(""), carriers=[0])
    assert db.carrier_blocks_through(3) == {"blocks": ["b2"], "unrecorded": 1}
    assert db.carrier_blocks_through(4) == {"blocks": ["b2", "b4"], "unrecorded": 1}
    with db._db_lock:
        plan = " ; ".join(r[3] for r in db._db_conn.execute(
            "EXPLAIN QUERY PLAN SELECT DISTINCT block_hash FROM rule_carriers_v1 "
            "WHERE height <= ? ORDER BY height", (4,)))
    assert "idx_rule_carriers_height" in plan, plan


# --- a guarded rule's own alternative, kept inside the unit that replaces it ---

_A7 = "o26[t]:bv[24] = { 7 }:bv[24]"
_P3 = "o26[t]:bv[24] = { 3 }:bv[24] || { 5 }:bv[24] !< i1[t]:bv[24]"
_P1 = "o26[t]:bv[24] = { 1 }:bv[24] || { 8 }:bv[24] !< i1[t]:bv[24]"
_G5, _G8 = "{ 5 }:bv[24] !< i1[t]:bv[24]", "{ 8 }:bv[24] !< i1[t]:bv[24]"


def test_the_guard_of_a_kept_conjunct_is_its_disjuncts_that_read_no_output():
    assert rules_view._guard_off(_P3) == [_G5]
    assert rules_view._guard_off(_A7) == []                       # no guard: binds where its alternative does
    assert rules_view._guard_off("o1[t]:bv[24] = 0 || o2[t]:bv[24] = 0") == []


def test_a_rule_whose_own_alternative_is_printed_again_keeps_it():
    """o26 = 7, then i1 > 5 -> 3 (seq 2), then i1 > 8 -> 1 (seq 3), as the engine
    prints them: seq 2's own alternative, `o26 = 3 || 5 !< i1`, is printed again
    inside an alternative of seq 3's unit. Seq 2 keeps it; nothing is lost."""
    r = rules_view._Replayer.__new__(rules_view._Replayer)
    r.owner, r.shares, r.lost, r.removed_by, r.removed_unit = {}, {}, {}, {}, {}
    r.applying = None
    u2 = f"always ({_A7} && {_G5}) || always ({_P3})"
    u3 = (f"always ({_A7} && {_G5} && {_G8}) || always (({_P3}) && ({_P1})) "
          f"|| always ({_P1})")
    r.owner = {_A7: 1}
    r._take({_A7}, {u2}, 2)
    assert r.shares == {u2: {_A7: 1}}
    r._take({u2}, {u3}, 3)
    assert r.shares[u3] == {_A7: 1, _P3: 2}
    assert r.lost.get(2) is None
    status = rules_view._status(2, {2: [u2]}, r.owner, 0, None, r.shares)
    assert status == "partially_displaced"


class _Says:
    """A worker that answers validity: True for the questions it is given."""
    def __init__(self, valid_when):
        self.valid_when, self.asked = valid_when, []

    def valid(self, question, timeout=None):
        self.asked.append(question)
        return {"value": any(w in question for w in self.valid_when)}


def test_a_kept_conjunct_the_engine_says_never_binds_is_dropped():
    """Taken in the other order, i1 > 8 -> 1 is printed inside an alternative that
    also asks o26 = 3 where i1 > 5: where i1 > 8 that alternative cannot hold.
    The engine is asked `(alternative) -> always (guard off)`; valid drops it."""
    rules_view.clear_cache()
    p3_first = f"always (({_P1}) && ({_P3}))"
    unit = f"always ({_A7} && {_G5} && {_G8}) || {p3_first} || always ({_P3})"
    worker = _Says([f"(always ({_G8}))"])
    kept, dead = rules_view._live_shares(worker, {unit: {_A7: 1, _P1: 2}})
    assert kept == {unit: {_A7: 1}} and dead == {_P1: 2}
    assert worker.asked == [f"({p3_first}) -> (always ({_G8}))"]   # one question; o26 = 7 has no guard
    worker = _Says([])                                             # not valid: it can bind, it stays
    rules_view.clear_cache()
    kept, dead = rules_view._live_shares(worker, {unit: {_A7: 1, _P1: 2}})
    assert kept == {unit: {_A7: 1, _P1: 2}} and dead == {}


def test_with_no_verdict_a_kept_conjunct_stays():
    rules_view.clear_cache()
    unit = f"always ({_A7} && {_G5}) || always (({_P1}) && ({_P3}))"
    kept, dead = rules_view._live_shares(None, {unit: {_P1: 2}})
    assert kept == {unit: {_P1: 2}} and dead == {}
