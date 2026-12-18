"""`getrules` on the node's own block path, with the real engine (bounty 02, #42).

Blocks are built as another builder would build them -- with transactions that
apply rejects left inside -- and go through `process_new_block`, the commit
protocol and a rebuild from genesis. The harness is main's own
(tests/test_replay_verdict.py). Skipped when the native module is absent.
"""
import threading
import time

import pytest

import chain_state
import db
import rules_view
from bls_keys import SK_ALICE, SK_BOB, sign_tx
from test_replay_verdict import ALICE, BOB, _commit, _native_available, node  # noqa: F401

pytestmark = pytest.mark.skipif(not _native_available(), reason="native tau module not built")

U1 = "always ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] )."
U2 = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
U3 = "always ( o28[t]:bv[24] = { 1 }:bv[24] )."
REFUSED = "always ( o29[t]:bv[24] = { 4 }:bv[24] && o29[t]:bv[24] = { 5 }:bv[24] )."
O26_7, O26_3 = "o26[t]:bv[24] = { 7 }:bv[24]", "o26[t]:bv[24] = { 3 }:bv[24]"


def _rule(text, sender, sk, sequence, **fields):
    return sign_tx({"tx_type": "user_tx", "sender_pubkey": sender, "sequence_number": sequence,
                    "expire_at_height": 5000, "fee_limit": "100000",
                    "operations": {"0": text}, **fields}, sk)


@pytest.fixture
def chain(node):
    if node != "native":
        pytest.skip("the view needs worker-backed authority")
    rules_view.clear_cache()
    ts = int(time.time()) - 1000
    first, s1 = _commit([_rule(U1, ALICE, SK_ALICE, 0)], ts)
    # A block of another builder: two transactions apply rejects stay inside.
    txs = [
        _rule(REFUSED, BOB, SK_BOB, 0),            # the engine is asked and refuses it
        _rule(U3, ALICE, SK_ALICE, 7),             # wrong sequence: never reaches the engine
        _rule(U2, BOB, SK_BOB, 0),                 # accepted (BOB's sequence is still 0)
    ]
    second, s2 = _commit(txs, ts + 10)
    yield {"first": first, "second": second, "statuses": (s1, s2), "txs": txs}
    rules_view.clear_cache()


def _by_text(answer):
    return {r.get("rule_text"): r for r in answer["revisions"] if r.get("origin") == "transaction"}


def test_a_block_of_another_builder_with_rejected_rule_transactions(chain):
    assert chain["statuses"][0] == ["applied"]
    assert chain["statuses"][1] == ["invalid", "invalid", "applied"]
    ids = chain["second"].tx_ids
    tip = rules_view.rules_at()
    assert tip["status"] == "ok" and tip["block_hash"] == chain["second"].block_hash
    text = tip["running_spec"]["text"]
    assert O26_3 in text and O26_7 not in text and "o28" not in text and "o29" not in text
    rules = _by_text(tip)
    # accepted, and tied to the right transaction although two rejected ones sit before it
    assert (rules[U2]["status"], rules[U2]["submitter"], rules[U2]["tx_hash"],
            rules[U2]["attribution"]) == ("in_force", BOB, ids[2], "block_position")
    assert rules[U1]["status"] == "partially_displaced" and rules[U1]["submitter"] == ALICE
    assert [d["tx_hash"] for d in rules[U1]["displaced_by"]] == [ids[2]]
    # Neither rejected transaction left an entry in the committed journal: not
    # the one the engine was asked about and refused, nor the one apply rejected
    # before asking. Both sit in the canonical block, so both are listed.
    assert REFUSED not in rules and U3 not in rules
    assert [(x["tx_hash"], x["submitter"], x["rule_text"], x["status"]) for x in tip["not_taken"]] == [
        (ids[0], BOB, REFUSED, "not_taken"), (ids[1], ALICE, U3, "not_taken")]
    # the account views split the same facts
    bob, alice = rules_view.rules_at(address=BOB), rules_view.rules_at(address=ALICE)
    assert [r["rule_text"] for r in bob["revisions"]] == [U2]
    assert [x["tx_hash"] for x in bob["not_taken"]] == [ids[0]]
    assert [x["tx_hash"] for x in alice["not_taken"]] == [ids[1]]
    # The engine's verdict on each rule against the spec it now runs: U2 as
    # sent; U1 in part (its o27 = 9 stands, its o26 = 7 does not); and neither
    # rule that left no journal entry.
    assert (rules[U2]["implied"], rules[U2]["enforced"]) == ({"value": True}, "yes")
    assert (rules[U1]["implied"], rules[U1]["enforced"]) == ({"value": False}, "in_part")
    assert [(x["implied"], x["enforced"]) for x in tip["not_taken"]] == [
        ({"value": False}, "no"), ({"value": False}, "no")]


def test_the_block_before_it_still_answers_and_both_replays_agree(chain):
    at1 = rules_view.rules_at(chain["first"].block_hash)
    assert O26_7 in at1["running_spec"]["text"] and _by_text(at1)[U1]["status"] == "in_force"
    assert at1["not_taken"] == []
    fast, slow = rules_view.rules_at(), rules_view.rules_at(full=True)
    assert slow["running_spec"]["mode"] == "full"
    assert slow["running_spec"]["text_sha256"] == fast["running_spec"]["text_sha256"]


def test_a_query_while_the_node_rebuilds_from_genesis(chain, monkeypatch):
    """Asked from another thread in the middle of a rebuild: the last committed
    head keeps the answer computed before; afterwards every answer is the same."""
    before = rules_view.rules_at()
    at1 = rules_view.rules_at(chain["first"].block_hash)
    during, real = {}, db.commit_prepared_block

    def commit_then_ask(**kw):
        out = real(**kw)
        if "tip" not in during:                       # after the FIRST replayed block
            def ask():
                during["tip"] = rules_view.rules_at()
                during["second"] = rules_view.rules_at(chain["second"].block_hash)
                during["genesis"] = rules_view.rules_at(0)
            worker = threading.Thread(target=ask)
            worker.start()
            worker.join(60)
            during["answered"] = not worker.is_alive()
        return out
    monkeypatch.setattr(db, "commit_prepared_block", commit_then_ask)
    result = chain_state.rebuild_state_from_blockchain(0)
    monkeypatch.undo()
    assert result.ok, result.reason
    assert during["answered"], "the query blocked behind the rebuild"
    held = during["tip"]
    assert held["status"] == "ok" and held["block_hash"] == chain["second"].block_hash
    assert held["held"]["during"] == "rebuild"
    assert held["running_spec"]["text_sha256"] == before["running_spec"]["text_sha256"]
    assert during["second"].get("held", {}).get("during") == "rebuild"
    assert during["genesis"]["status"] in ("ok", rules_view.VIEW_UNAVAILABLE)
    rules_view.clear_cache()
    after, after1 = rules_view.rules_at(), rules_view.rules_at(chain["first"].block_hash)
    assert "held" not in after
    for a, b in ((after, before), (after1, at1)):
        assert a["running_spec"]["text_sha256"] == b["running_spec"]["text_sha256"]
        assert {k: (v["status"], v["tx_hash"]) for k, v in _by_text(a).items()} == \
               {k: (v["status"], v["tx_hash"]) for k, v in _by_text(b).items()}
    assert [x["tx_hash"] for x in after["not_taken"]] == [x["tx_hash"] for x in before["not_taken"]]

