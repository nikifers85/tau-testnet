"""Receive parts (bounty 03, #47 and #76): an account's parts 129..132 are asked
when money lands on it -- ordinary transfers, retractable parks and approval
requests -- at admission and in the block, on the receive record only.

Mock evaluator here; tests/test_receive_parts_native.py runs the same parts on
the pinned engine.
"""
import json
from unittest.mock import patch

import pytest

import tau_defs
from consensus import sender_policy
from consensus.admission import _screen_clause_domains, _screen_receive_domains
from consensus.approvals import parse_rule_change_request_checked
from consensus.policy_mock import MockPolicyEvaluator
from consensus.retractable import KIND_HEIGHT, KIND_TIME

import test_approval_apply as ap
import test_retractable_apply as ra
import test_sender_policy as sp
import test_retractable_admission as radm
from test_sender_policy import admission  # noqa: F401  (fixture)
from test_retractable_admission import node  # noqa: F401  (fixture)
from test_rule_change_requests import _admit, _apply, _logs, _lm, _request, _tx

RECV = {p: tau_defs.receive_part_index(p) for p in (129, 130, 131, 132)}
_ALLOW = "(o5[t]:bv[24] = { #x000001 }:bv[24])"
_BLOCK = "(o5[t]:bv[24] = { #x000000 }:bv[24])"


def _part(name: str) -> str:
    """A distinct, screen-clean receive part body per name (the mock decides)."""
    tag = sum(name.encode()) % 2**24
    return (f"(i460[t]:bv[64] = {{ {tag} }}:bv[64]) ? {_ALLOW} : {_ALLOW}")


INSTANT = _part("instant only")          # kind 1 only
CAP600 = _part("held up to 600 s")       # hold <= 600 s, no blocks
FROM_ALICE = _part("senders: alice")     # i3 must be ALICE
NOBODY = _part("refuse all")
EVERYONE = _part("allow all")


def _decide(alice):
    def instant(inputs):
        return "1" if inputs["i460"] == "1" else "0"

    def cap600(inputs):
        return "1" if int(inputs["i462"]) <= 600 and inputs["i463"] == "0" else "0"

    def from_alice(inputs):
        return "1" if inputs["i3"] == "#x" + alice else "0"

    return {INSTANT: instant, CAP600: cap600, FROM_ALICE: from_alice,
            NOBODY: "0", EVERYONE: "1"}


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(tau_defs, "RECEIVE_PARTS_ACTIVE", True)
    evs = {}
    for pool in ("apply", "admission"):
        evs[pool] = MockPolicyEvaluator(pool=pool)
        sender_policy.set_evaluator(pool, evs[pool])
    yield evs
    for pool in evs:
        sender_policy.set_evaluator(pool, None)


def _script(evs, alice):
    for ev in evs.values():
        for body, decide in _decide(alice).items():
            ev.set_verdict(body, decide)


def _calls(ev, body):
    return [inputs for b, inputs in ev.verdict_calls if b == body]


# --- indices, parsing, activation --------------------------------------------

def test_receive_indices_sit_beside_the_send_parts():
    assert [tau_defs.receive_part_index(p) for p in (129, 130, 131, 132)] == [
        0xFFFF0081, 0xFFFF0082, 0xFFFF0083, 0xFFFF0084]
    assert [tau_defs.any_part(0xFFFF0000 + p) for p in (2, 8, 129, 132)] == [2, 8, 129, 132]
    assert tau_defs.any_part(0xFFFF0009) is None and tau_defs.any_part(0xFFFF0085) is None
    assert tau_defs.rule_parts() == (1, 2, 3, 4, 5, 6, 7, 8, 129, 130, 131, 132)
    assert set(tau_defs.receive_record_indices()).isdisjoint(
        set(tau_defs.approval_slot_indices()) | {1, 2, 3, 4, 5, 12, 16})


@pytest.mark.parametrize("part", [129, 130, 131, 132])
def test_a_request_may_name_a_receive_part_once_active(part):
    req, why = parse_rule_change_request_checked(_tx(_request(part=part)))
    assert req is not None and req.part == part, why


def test_part_nine_stays_out_of_range():
    req, why = parse_rule_change_request_checked(_tx(_request(part=9)))
    assert req is None and why == "part must be an integer 1..8 or 129..132"


def test_before_activation_a_receive_part_carries_the_reason(monkeypatch):
    monkeypatch.setattr(tau_defs, "RECEIVE_PARTS_ACTIVE", False)
    req, why = parse_rule_change_request_checked(_tx(_request(part=129)))
    assert req is None and why == "receive parts are not active on this network"
    assert sender_policy.receive_parts(lambda *a: "x", ap.BOB) == []


def test_activation_reserves_the_record_for_every_other_clause():
    body = "(i460[t]:bv[64] = { 1 }:bv[64]) ? " + _ALLOW + " : " + _BLOCK
    assert "i460" in (_screen_clause_domains(body) or "")
    assert _screen_receive_domains(body) is None


# --- the screen of a receive part --------------------------------------------

@pytest.mark.parametrize("body", [
    "(i3[t]:bv[384] = { #x" + "ab" * 48 + " }:bv[384]) ? " + _ALLOW + " : " + _BLOCK,
    "(i462[t]:bv[64] <= { 600 }:bv[64]) ? " + _ALLOW + " : " + _BLOCK,
    "(i1[t]:bv[24] > { 100 }:bv[24] && i464[t]:bv[64] = { 1 }:bv[64]) ? "
    + _BLOCK + " : " + _ALLOW,
])
def test_the_screen_accepts_the_record_amount_payer_and_payee(body):
    assert _screen_receive_domains(body) is None


@pytest.mark.parametrize("stream,why", [
    ("i2[t]:bv[24]", "found i2"),
    ("i16[t]:bv[64]", "found i16"),
    ("i18[t]:bv[384]", "found i18"),
    ("i26[t]:bv[64]", "found i26"),
    ("i12[t]:bv[384]", "found i12"),
    ("i5[t]:bv[64]", "found i5"),
    ("i480[t]:bv[64]", "found i480"),
])
def test_the_screen_names_what_a_receive_part_may_not_read(stream, why):
    body = f"({stream} = {{ 1 }}:{stream.split(':')[1]}) ? {_ALLOW} : {_BLOCK}"
    assert why in _screen_receive_domains(body)


def test_the_screen_refuses_another_output_and_a_wrong_width():
    assert "found o6" in _screen_receive_domains(
        "(o6[t]:bv[16] = { 1 }:bv[16]) && " + _ALLOW)
    assert "i460[t]:bv[64]" in _screen_receive_domains(
        "(i460[t]:bv[24] = { 1 }:bv[24]) ? " + _ALLOW + " : " + _BLOCK)
    assert "i465[t]:bv[384]" in _screen_receive_domains(
        "(i465[t]:bv[64] = { 1 }:bv[64]) ? " + _ALLOW + " : " + _BLOCK)
    assert "must write o5" in _screen_receive_domains("(i460[t]:bv[64] = { 1 }:bv[64])")


# --- setting a receive part ---------------------------------------------------

def _set_text(body):
    return "always (" + body + ")."


def test_setting_a_receive_part_writes_the_receive_index():
    tx = _tx(_request(part=129, text=_set_text(EVERYONE), approvers={}))
    assert _admit(tx, _lm()).is_valid
    result, post, _ = _apply(tx)
    assert tx["tx_id"] in result.accepted_tx_ids
    from test_rule_change_requests import ALICE
    assert post.rule_offers.clause_for(ALICE, 0xFFFF0081) == EVERYONE
    assert sender_policy.receive_parts(post.rule_offers.clause_for, ALICE) == [(129, EVERYONE)]
    assert sender_policy.policy_parts(post.rule_offers.clause_for, ALICE) == []


def test_a_receive_part_reading_i2_is_refused_with_the_same_text():
    body = "(i2[t]:bv[24] > { 1 }:bv[24]) ? " + _ALLOW + " : " + _BLOCK
    tx = _tx(_request(part=129, text=_set_text(body), approvers={}))
    admitted = _admit(tx, _lm())
    result, post, _ = _apply(tx)
    assert not admitted.is_valid and "found i2" in admitted.error
    assert "found i2" in _logs(result)
    assert tx["tx_id"] not in result.accepted_tx_ids


def test_a_send_part_cannot_read_the_record():
    body = "(i463[t]:bv[64] = { 0 }:bv[64]) ? " + _ALLOW + " : " + _BLOCK
    tx = _tx(_request(part=2, text=_set_text(body), approvers={}))
    admitted = _admit(tx, _lm())
    assert not admitted.is_valid and "i463" in admitted.error


# --- the block: ordinary transfers --------------------------------------------

def _recv_lm(parts_by_account, lm=None):
    lm = lm or ap._lm()
    for account, parts in parts_by_account.items():
        for part, body in parts.items():
            lm.rule_offers.accepted_clauses[(account, RECV[part])] = body
    return lm


def test_a_receive_part_refuses_a_transfer_in_the_block(on):
    _script(on, ap.ALICE)
    tx = sp._transfer_tx(500)
    result, _post, _ = ap._apply([tx], lm=_recv_lm({ap.BOB: {129: NOBODY}}))
    assert tx["tx_id"] in result.invalid_tx_ids
    assert sp._reason(result, tx) == "recipient_policy_block"
    assert ap._balances(result)[ap.ALICE] == 100000
    assert ap._balances(result).get(ap.BOB, 0) == 0
    assert "receive part 129" in ap._logs(result)


def test_the_receipt_names_recipient_part_hash_and_output(on):
    import hashlib
    _script(on, ap.ALICE)
    tx = sp._transfer_tx(500)
    result, _post, _ = ap._apply([tx], lm=_recv_lm({ap.BOB: {130: NOBODY}}))
    (outcome,) = [o for o in result.outcomes if o.tx_id == tx["tx_id"]]
    digest = hashlib.sha256(NOBODY.encode()).hexdigest()
    assert outcome.details == {"recipient": ap.BOB, "part": 130,
                               "part_sha256": digest, "transfer": 1}
    assert f"part_sha256={digest}" in ap._logs(result)


def test_a_receive_part_that_allows_lets_the_transfer_land(on):
    _script(on, ap.ALICE)
    tx = sp._transfer_tx(500)
    result, _post, _ = ap._apply([tx], lm=_recv_lm({ap.BOB: {129: FROM_ALICE}}))
    assert tx["tx_id"] in result.accepted_tx_ids
    assert ap._balances(result)[ap.BOB] == 500


def test_a_receive_part_is_fed_the_record_and_nothing_the_sender_chooses(on):
    _script(on, ap.ALICE)
    tx = sp._transfer_tx(500)
    ap._apply([tx], lm=_recv_lm({ap.BOB: {129: EVERYONE}}))
    (inputs,) = _calls(on["apply"], EVERYONE)
    assert set(inputs) == {"i1", "i3", "i4", *(f"i{i}" for i in range(460, 480))}
    assert inputs["i1"] == "500"
    assert inputs["i3"] == "#x" + ap.ALICE and inputs["i4"] == "#x" + ap.BOB
    assert (inputs["i460"], inputs["i461"]) == ("1", "1234567890")
    assert [inputs[f"i{i}"] for i in (462, 463, 464)] == ["0", "0", "0"]


def test_parts_are_asked_ascending_and_stop_at_the_first_block(on):
    _script(on, ap.ALICE)
    tx = sp._transfer_tx(500)
    lm = _recv_lm({ap.BOB: {129: EVERYONE, 130: NOBODY, 131: FROM_ALICE}})
    result, _post, _ = ap._apply([tx], lm=lm)
    assert tx["tx_id"] in result.invalid_tx_ids
    assert [b for b, _ in on["apply"].verdict_calls] == [EVERYONE, NOBODY]


def test_an_account_without_receive_parts_is_not_asked(on):
    tx = sp._transfer_tx(500)
    result, _post, _ = ap._apply([tx], lm=ap._lm())
    assert tx["tx_id"] in result.accepted_tx_ids
    assert on["apply"].verdict_calls == []


def _batch_tx(outputs, seq=0):
    return ap._sign({
        "tx_id": f"batch-{next(ap._TX_SEQ)}",
        "tx_type": "user_tx",
        "sender_pubkey": ap.ALICE,
        "sequence_number": seq,
        "expiration_time": 9999999999,
        "expire_at_height": 5000,
        "fee_limit": "100",
        "operations": {"1": [[ap.ALICE, to, str(amount)] for to, amount in outputs]},
    }, ap.SK_ALICE)


def test_a_batch_where_one_receiver_refuses_fails_whole(on):
    _script(on, ap.ALICE)
    tx = _batch_tx([(ap.BOB, 300), (ap.STRANGER, 200)])
    lm = _recv_lm({ap.BOB: {129: EVERYONE}, ap.STRANGER: {129: NOBODY}})
    result, _post, _ = ap._apply([tx], lm=lm)
    assert tx["tx_id"] in result.invalid_tx_ids
    assert sp._reason(result, tx) == "recipient_policy_block"
    bal = ap._balances(result)
    assert bal[ap.ALICE] == 100000 and bal.get(ap.BOB, 0) == 0
    assert bal.get(ap.STRANGER, 0) == 0


def test_a_transaction_needing_more_than_32_checks_is_refused_before_any_runs(on):
    _script(on, ap.ALICE)
    outputs = [(ap.BOB, 1)] * 9            # 9 outputs x 4 parts = 36
    lm = _recv_lm({ap.BOB: {129: EVERYONE, 130: EVERYONE, 131: EVERYONE, 132: EVERYONE}})
    tx = _batch_tx(outputs)
    result, _post, _ = ap._apply([tx], lm=lm)
    assert tx["tx_id"] in result.invalid_tx_ids
    assert sp._reason(result, tx) == "receive_checks_over_limit"
    assert on["apply"].verdict_calls == []
    tx8 = _batch_tx([(ap.BOB, 1)] * 8)     # 32: allowed
    result8, _post8, _ = ap._apply([tx8], lm=lm)
    assert tx8["tx_id"] in result8.accepted_tx_ids
    assert len(on["apply"].verdict_calls) == 32


# --- the block: parks and approval requests ------------------------------------

def _chain_with(parts_by_account):
    ch = ra.Chain(ra._balances())
    _recv_lm(parts_by_account, lm=ch.lm)
    return ch


def test_a_park_by_height_is_judged_with_its_hold_and_recall(on):
    _script(on, ra.ALICE)
    ch = _chain_with({ra.BOB: {129: INSTANT}})
    tx = ra.park_tx(at_height=ra.HEIGHT + 10)
    result = ch.block([tx])
    assert tx["tx_id"] in result.invalid_tx_ids
    (inputs,) = _calls(on["apply"], INSTANT)
    assert (inputs["i460"], inputs["i462"], inputs["i463"], inputs["i464"]) == (
        "2", "0", "10", "1")
    assert ch.book.open == {}


def test_a_park_by_time_under_the_cap_parks_and_over_it_is_refused(on):
    _script(on, ra.ALICE)
    ch = _chain_with({ra.BOB: {129: CAP600}})
    ok = ra.park_tx(at_time=ra.TS + 600)
    result = ch.block([ok])
    assert ok["tx_id"] in result.accepted_tx_ids and len(ch.book.open) == 1
    over = ra.park_tx(at_time=ra.TS + 3600, seq=1)
    result = ch.block([over], height=ra.HEIGHT + 1)
    assert over["tx_id"] in result.invalid_tx_ids and len(ch.book.open) == 1
    assert _calls(on["apply"], CAP600)[-1]["i462"] == "3600"


def test_a_release_and_a_retract_are_not_asked_again(on):
    _script(on, ra.ALICE)
    ch = _chain_with({ra.BOB: {129: CAP600}})
    first = ra.park_tx(at_height=None, at_time=ra.TS + 300)
    second = ra.park_tx(at_height=None, at_time=ra.TS + 300, seq=1, amount=50)
    ch.block([first, second])
    asked = len(on["apply"].verdict_calls)
    ch.block([ra.retract_tx(ra.rid_of(second), seq=2)], height=ra.HEIGHT + 1, ts=ra.TS + 10)
    ch.block([], height=ra.HEIGHT + 2, ts=ra.TS + 400)
    assert ch.bal[ra.BOB] == 100 and ch.book.open == {}
    assert len(on["apply"].verdict_calls) == asked


def test_an_approval_request_is_judged_with_the_blocks_to_its_expiry(on):
    _script(on, ap.ALICE)
    req = ap._request(amount=5000)
    result, lm, _ = ap._apply([ap.request_tx(req)], lm=_recv_lm({ap.BOB: {129: INSTANT}}))
    assert lm.approval_requests.get_request(req.request_id) is None
    assert "receive part 129" in ap._logs(result)
    (inputs,) = _calls(on["apply"], INSTANT)
    assert (inputs["i460"], inputs["i463"], inputs["i464"]) == (
        "3", str(ap.EXPIRE - ap.HEIGHT), "0")


def test_an_approval_request_a_receiver_allows_is_parked(on):
    _script(on, ap.ALICE)
    req = ap._request(amount=5000)
    result, lm, _ = ap._apply([ap.request_tx(req)], lm=_recv_lm({ap.BOB: {129: EVERYONE}}))
    assert lm.approval_requests.get_request(req.request_id) is not None


# --- the hold cap ---------------------------------------------------------------

def test_hold_cap_finds_the_largest_allowed_hold_by_asking_the_engine(on):
    _script(on, ap.ALICE)
    values = sender_policy.receive_values(
        {1: "5", 3: "{ #x" + ap.ALICE + " }:bv[384]", 4: "{ #x" + ap.BOB + " }:bv[384]"},
        sender_policy.receive_record(2, 1000, hold_seconds=3600, recall=1))
    cap = sender_policy.hold_cap(CAP600, values, tau_defs.RECEIVE_HOLD_SECONDS_INPUT,
                                 3600, pool="apply")
    assert cap == 600
    assert len(on["apply"].verdict_calls) <= sender_policy.MAX_HOLD_CAP_STEPS + 1


def test_hold_cap_is_none_when_no_hold_at_all_is_allowed(on):
    _script(on, ap.ALICE)
    values = sender_policy.receive_values(
        {1: "5", 3: "{ #x" + ap.BOB + " }:bv[384]", 4: "{ #x" + ap.BOB + " }:bv[384]"},
        sender_policy.receive_record(2, 1000, hold_seconds=60, recall=1))
    assert sender_policy.hold_cap(FROM_ALICE, values, 462, 60, pool="apply") is None


# --- admission ------------------------------------------------------------------

def _view(bodies_by_account):
    def clause_for(who, idx):
        return bodies_by_account.get((who, idx))
    return clause_for


def test_admission_refuses_with_the_recipient_the_part_and_its_hash(on, admission):
    import hashlib
    _script(on, sp.SENDER)
    view = _view({(sp.RECIPIENT, RECV[129]): NOBODY})
    with patch(sp.ADMISSION_CLAUSE_VIEW, side_effect=view):
        res = sp._queue()
    assert res["ok"] is False and res["code"] == "RECIPIENT_POLICY_BLOCK"
    assert res["details"] == {
        "recipient": sp.RECIPIENT, "part": 129, "transfer": 1,
        "part_sha256": hashlib.sha256(NOBODY.encode()).hexdigest()}


def test_admission_admits_what_the_receiver_allows(on, admission):
    _script(on, sp.SENDER)
    view = _view({(sp.RECIPIENT, RECV[129]): FROM_ALICE})
    with patch(sp.ADMISSION_CLAUSE_VIEW, side_effect=view):
        assert sp._queue()["ok"] is True


def test_admission_counts_every_check_before_running_one(on, admission):
    import time
    import chain_state
    from bls_keys import SK_ALICE, sign_payload
    from commands import sendtx
    _script(on, sp.SENDER)
    view = _view({(sp.RECIPIENT, RECV[p]): EVERYONE for p in (129, 130, 131, 132)})
    tx = {
        "sender_pubkey": sp.SENDER,
        "sequence_number": chain_state.get_sequence_number(sp.SENDER),
        "expiration_time": int(time.time()) + 1000,
        "expire_at_height": 5000,
        "operations": {"1": [[sp.SENDER, sp.RECIPIENT, "1"]] * 9},
        "fee_limit": "1000",
    }
    with patch(sp.ADMISSION_CLAUSE_VIEW, side_effect=view):
        res = sendtx.queue_transaction(json.dumps(sign_payload(tx, SK_ALICE)))
    assert res["ok"] is False and res["code"] == "RECEIVE_CHECKS_OVER_LIMIT"
    assert res["details"] == {"checks": 36, "limit": 32}
    assert on["admission"].verdict_calls == []


def test_admission_names_the_cap_for_a_park_over_it(on, node):  # noqa: F811
    sendtx, _script_tau = node
    _script(on, radm.SENDER)
    view = _view({(radm.RECIPIENT, RECV[129]): CAP600})
    payload = radm._park_payload(release_at_height=None,
                                 release_at_time=radm.TIP_TS + 3600,
                                 expiration_time=radm.TIP_TS + 100)
    with patch(sp.ADMISSION_CLAUSE_VIEW, side_effect=view), \
            patch("commands.sendtx.time.time", return_value=radm.TIP_TS):
        res = radm._queue(sendtx, payload)
    assert res["ok"] is False and res["code"] == "RECIPIENT_MAX_HOLD", res
    assert res["details"]["max_hold_seconds"] == 600
    assert res["details"]["part"] == 129 and res["details"]["recipient"] == radm.RECIPIENT


def test_admission_refuses_a_park_under_instant_only_without_a_cap(on, node):  # noqa: F811
    sendtx, _script_tau = node
    _script(on, radm.SENDER)
    view = _view({(radm.RECIPIENT, RECV[129]): INSTANT})
    with patch(sp.ADMISSION_CLAUSE_VIEW, side_effect=view):
        res = radm._queue(sendtx, radm._park_payload())
    # A hold of 0 is a transfer-shaped park still of kind 2: refused at every hold.
    assert res["ok"] is False and res["code"] == "RECIPIENT_POLICY_BLOCK", res


def test_admission_admits_a_park_within_the_cap(on, node):  # noqa: F811
    sendtx, _script_tau = node
    _script(on, radm.SENDER)
    view = _view({(radm.RECIPIENT, RECV[129]): CAP600})
    payload = radm._park_payload(release_at_height=None,
                                 release_at_time=radm.TIP_TS + 600,
                                 expiration_time=radm.TIP_TS + 100)
    with patch(sp.ADMISSION_CLAUSE_VIEW, side_effect=view), \
            patch("commands.sendtx.time.time", return_value=radm.TIP_TS):
        res = radm._queue(sendtx, payload)
    assert res["ok"] is True, res


def test_records_by_kind():
    park_h = sender_policy.park_record(KIND_HEIGHT, 130, 100, 5000)
    park_t = sender_policy.park_record(KIND_TIME, 5600, 100, 5000)
    req = sender_policy.request_record(400, 100, 5000)
    pick = lambda r: [r[i] for i in (460, 461, 462, 463, 464)]  # noqa: E731
    assert pick(park_h) == ["2", "5000", "0", "30", "1"]
    assert pick(park_t) == ["2", "5000", "600", "0", "1"]
    assert pick(req) == ["3", "5000", "0", "300", "0"]
    assert all(park_h[i] == "0" for i in range(465, 480))
