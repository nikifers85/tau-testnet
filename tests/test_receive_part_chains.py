"""Receive parts under main's per-part rules: their own authority chain, the
account-wide R1 beside it, the wait, the escape delay, the comparison limit and
the separate numbering. The same machinery as for send parts, asked for 129..132."""
import pytest

import chain_state
import tau_defs
from consensus import sender_policy
from consensus.approvals import (
    STATUS_EXECUTED,
    STATUS_FAILED,
    STATUS_OPEN,
    parse_rule_change_request_checked,
)
from test_part_chains import (  # noqa: F401 (evaluators is a fixture)
    ACCOUNT,
    KIND_REVOKE,
    KIND_SET,
    SLOTS,
    Run,
    _account,
    _body,
    _revoke,
    _rule,
    _set,
    _sized,
    _text,
    evaluators,
)
from test_rule_change_release import D, LATE
from test_rule_change_requests import ALICE, BOB, CAROL, MALLORY, _admit, _request, _tx

RECV = tau_defs.RECEIVE_PART_FIRST


def _key(part):
    return (ALICE, tau_defs.any_part_index(part))


@pytest.fixture(autouse=True)
def active(monkeypatch):
    monkeypatch.setattr(tau_defs, "RECEIVE_PARTS_ACTIVE", True)


# --- the chain of a receive part ----------------------------------------------

@pytest.mark.parametrize("kind", [KIND_SET, _set(1), _set(2), _revoke(1)])
def test_the_receive_parts_own_approver_releases_its_change(kind):
    run = Run(_account((RECV, 1, BOB), (1, 1, CAROL)))
    req = run.request(kind, RECV, BOB)
    assert run.park(req).status == STATUS_OPEN
    assert run.approve(req, BOB).status == STATUS_EXECUTED


@pytest.mark.parametrize("held,asked", [(1, RECV), (RECV, 1), (RECV + 1, RECV)])
def test_the_approver_of_one_part_has_no_say_over_another(held, asked):
    run = Run(_account((held, 1, BOB), (asked, 1, CAROL)))
    before = dict(run.chain.lm.rule_offers.accepted_clauses.items())
    req = run.request(KIND_SET, asked, BOB)
    run.park(req)
    assert run.approve(req, BOB).status == STATUS_OPEN
    assert dict(run.chain.lm.rule_offers.accepted_clauses.items()) == before


@pytest.mark.parametrize("alone", [BOB, MALLORY])
def test_the_parts_chain_and_the_account_wide_r1_must_both_allow(alone):
    other = MALLORY if alone == BOB else BOB
    run = Run(_account((RECV, 1, BOB), (ACCOUNT, 1, MALLORY)))
    req = run.request(KIND_SET, RECV, BOB, MALLORY)
    run.park(req)
    assert run.approve(req, alone).status == STATUS_OPEN
    assert run.chain.clause(_key(RECV)) is None
    assert run.approve(req, other).status == STATUS_EXECUTED
    assert run.chain.clause(_key(RECV)) == req.body


def test_the_guard_is_fed_the_receive_part_number(evaluators):  # noqa: F811
    run = Run(_account((RECV, 1, BOB)))
    run.park(run.request(KIND_SET, RECV, BOB))
    calls = evaluators["apply"].verdict_calls
    assert calls and {inputs["i2"] for _b, inputs in calls} == {str(RECV)}


def test_a_level_eight_rule_fits_in_a_receive_chain():
    run = Run(_account(*[(RECV, level, BOB) for level in range(1, 8)]))
    req = run.request(_set(8), RECV, BOB)
    run.park(req)
    assert run.approve(req, BOB).status == STATUS_EXECUTED
    assert run.chain.clause(_rule(RECV, 8)) == _body(BOB, 2)


# --- the wait ------------------------------------------------------------------

@pytest.mark.parametrize("guarded,asked", [(1, RECV), (RECV, 1)])
def test_a_change_nothing_judges_waits_the_full_delay(guarded, asked):
    run = Run(_account((guarded, 1, BOB)))
    req = run.request(KIND_SET, asked, BOB, expire=LATE)
    assert run.park(req).status == STATUS_OPEN
    created = run.chain.entry(req).created_height
    run.chain.block(height=created + D - 1)
    assert run.chain.clause(_key(asked)) is None
    run.chain.block(height=created + D)
    assert run.chain.entry(req).status == STATUS_EXECUTED
    assert run.chain.clause(_key(asked)) == req.body


def test_without_any_chain_a_receive_part_is_written_at_once():
    run = Run(_account())
    req = run.request(KIND_SET, RECV)
    assert run.park(req).status == STATUS_EXECUTED


# --- the escape delay ----------------------------------------------------------

def _delayed(part, escape):
    lm = _account((part, 1, BOB))
    lm.rule_offers.accepted_clauses[
        (ALICE, tau_defs.escape_delay_index(part, 1))] = escape
    lm.rule_offers.accepted_clauses[
        (ALICE, tau_defs.escape_delay_index(part, 0))] = escape
    return Run(lm)


def test_a_receive_part_follows_its_own_escape_delay():
    run = _delayed(RECV, "5")
    req = run.request(KIND_SET, RECV, BOB, expire=LATE)
    run.park(req)
    created = run.chain.entry(req).created_height
    run.chain.block(height=created + 4)
    assert run.chain.entry(req).status == STATUS_OPEN
    run.chain.block(height=created + 5)
    assert run.chain.entry(req).status == STATUS_EXECUTED


def test_a_receive_part_set_to_never_releases_with_approvals_only():
    run = _delayed(RECV, tau_defs.ESCAPE_NEVER)
    req = run.request(KIND_SET, RECV, BOB, expire=LATE)
    run.park(req)
    created = run.chain.entry(req).created_height
    run.chain.block(height=created + D)
    assert run.chain.entry(req).status == STATUS_OPEN
    assert run.approve(req, BOB).status == STATUS_EXECUTED


# --- a write to one chain fails only that part's requests ------------------------

def test_a_write_to_a_receive_chain_leaves_the_send_parts_requests_open():
    run = Run(_account((RECV, 1, BOB), (RECV, 2, BOB), (1, 1, CAROL)))
    mine = run.request(KIND_SET, RECV, BOB)
    other = run.request(KIND_SET, 1, CAROL)
    run.park(mine)
    run.park(other)
    guard = run.request(_set(1), RECV, BOB, text=_text(BOB, 4))
    run.park(guard)
    assert run.approve(guard, BOB).status == STATUS_EXECUTED
    assert run.chain.entry(mine).status == STATUS_FAILED
    assert run.chain.entry(other).status == STATUS_OPEN


# --- the comparison limit, per direction -----------------------------------------

def test_send_and_receive_parts_have_a_comparison_limit_each():
    limit = tau_defs.MAX_ACCOUNT_POLICY_COMPARISONS
    from consensus.rule_offers import clause_body_v1
    from test_rule_change_requests import _lm

    size = limit // 4
    full = _lm()
    for part in range(1, 5):
        full.rule_offers.accepted_clauses[_key(part)] = clause_body_v1(_sized(size, part))
    lookup = full.rule_offers.clause_for
    small = clause_body_v1(_sized(3, 9))
    assert sender_policy.policy_budget_error(lookup, ALICE, 5, small)
    assert sender_policy.policy_budget_error(lookup, ALICE, RECV, small) is None
    for part in range(RECV, RECV + 4):
        full.rule_offers.accepted_clauses[_key(part)] = clause_body_v1(_sized(size, part - 100))
    lookup = full.rule_offers.clause_for
    grown = clause_body_v1(_sized(size + 1, 9))
    assert sender_policy.policy_budget_error(lookup, ALICE, RECV, grown)
    assert sender_policy.policy_budget_error(lookup, ALICE, RECV, small) is None


# --- numbering and parsing --------------------------------------------------------

def test_no_two_rules_of_an_account_share_a_registry_index():
    indices = chain_state._account_clause_indices()
    assert len(indices) == len(set(indices)) == 12 * 18 + 16
    for part in range(RECV, tau_defs.RECEIVE_PART_LAST + 1):
        assert tau_defs.policy_part(tau_defs.receive_part_index(part)) is None
        for level in range(1, tau_defs.MAX_AUTHORITY_LEVELS + 1):
            assert tau_defs.authority_slot(
                tau_defs.authority_index(level, part)) == (part, level)
            assert tau_defs.escape_delay_slot(
                tau_defs.escape_delay_index(part, level)) == (part, level)


@pytest.mark.parametrize("chain", [9, 128, 133])
def test_a_chain_between_the_two_bands_is_refused(chain):
    tx = dict(_tx(_request(_set(1), part=RECV, text=_text(BOB))), chain=chain)
    req, why = parse_rule_change_request_checked(tx)
    assert req is None and why == "chain must be an integer 0..8 or 129..132"


def test_before_activation_the_chain_of_a_receive_part_is_refused(monkeypatch):
    monkeypatch.setattr(tau_defs, "RECEIVE_PARTS_ACTIVE", False)
    tx = _tx(_request(_set(1), part=RECV, text=_text(BOB)))
    req, why = parse_rule_change_request_checked(tx)
    assert req is None and why == tau_defs.RECEIVE_PARTS_INACTIVE_REASON
    assert len(chain_state._account_clause_indices()) == 8 * 18 + 16


def test_revoking_a_receive_part_that_is_not_there_is_refused():
    admitted = _admit(_tx(_request(KIND_REVOKE, part=RECV, text="", approvers={})),
                      _account())
    assert not admitted.is_valid
    assert f"there is no registered policy part {RECV}" in admitted.error


def test_the_cli_builder_takes_a_receive_part_and_its_chain():
    from tau_testnet_cli import tx as cli_tx

    common = dict(sender_pubkey=ALICE, sequence_number=0, expiration_time=1,
                  expire_at_height=100, approvers={SLOTS[BOB]: BOB}, fee_limit="1000")
    built = cli_tx.build_rule_change_request_tx(
        kind=KIND_SET, part=RECV, rule_text=_sized(3), **common)
    assert built["part"] == RECV
    built = cli_tx.build_rule_change_request_tx(
        kind=_set(1), chain=RECV, rule_text=_text(BOB), **common)
    assert built["chain"] == RECV
    with pytest.raises(ValueError, match="129..132"):
        cli_tx.build_rule_change_request_tx(
            kind=KIND_SET, part=9, rule_text=_sized(3), **common)
