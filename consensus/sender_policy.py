"""The sender's own o5 clause as a second, independent block condition.

Every call site (apply, admission, approval preview) goes through here so the
inputs, the failure mapping and the evaluator choice cannot drift apart.
"""
from __future__ import annotations

import atexit
import threading
from typing import NamedTuple

import tau_defs
import tau_manager
import tau_policy
from consensus.policy_mock import MockPolicyEvaluator
from tau_policy import PolicyBuildError, PolicyStepError
from tau_session import WorkerSession
from tau_speculation import _SESSION_DEFAULT

_lock = threading.Lock()
_overrides: dict = {}
_mocks: dict = {}
_atexit_registered = False


def set_evaluator(pool: str, evaluator) -> None:
    """Install `evaluator` for `pool`; None restores the default."""
    with _lock:
        if evaluator is None:
            _overrides.pop(pool, None)
        else:
            _overrides[pool] = evaluator


def evaluator(pool: str):
    global _atexit_registered
    with _lock:
        override = _overrides.get(pool)
        if override is not None:
            return override
        if tau_manager.is_force_test_enabled():
            if pool not in _mocks:
                _mocks[pool] = MockPolicyEvaluator(pool=pool)
            return _mocks[pool]
        if not _atexit_registered:
            atexit.register(tau_policy.close_policy_evaluators)
            _atexit_registered = True
    return tau_policy.get_policy_evaluator(pool)


def clause_inputs(values: dict) -> dict:
    """Per-transfer input map -> the bare, one-value-per-stream map the policy
    worker takes, keyed `iN`."""
    out = {}
    for key, value in (values or {}).items():
        name = key if isinstance(key, str) and key.startswith("i") else f"i{key}"
        out[name] = WorkerSession._bare(WorkerSession._single(value))
    return out


def change_inputs(kind: int, timestamp: int, slot_values: dict = None, *,
                  part: int) -> dict:
    """Input map for a rule-change guard: i1 = change kind, i2 = the policy part
    for kinds 1..3 (0 otherwise), i5 = block timestamp (as the transfer path
    feeds it), i18..i25 = approval slots, 0 when empty."""
    values = {1: str(kind)}
    names_part = tau_defs.kind_target(kind)[0] == 0
    values[tau_defs.RULE_CHANGE_PART_INPUT_INDEX] = str(part if names_part else 0)
    values.update({idx: "0" for idx in tau_defs.approval_slot_indices()})
    for slot, value in (slot_values or {}).items():
        values[slot] = value
    values[5] = str(timestamp)
    return clause_inputs(values)


def slot_literals(voted: dict) -> dict:
    """slot -> approver pubkey, as the `{ #x.. }:bv[384]` literal the transfer path feeds."""
    return {
        int(slot): "{ #x" + str(pubkey) + " }:bv[%d]" % tau_defs.APPROVAL_SLOT_BV_WIDTH
        for slot, pubkey in (voted or {}).items()
    }


class JudgeChoice(NamedTuple):
    """Who judges a rule change: no judge (allow), a judge (level, body), or an
    invalid change (reason)."""

    status: str                       # "none" | "judge" | "invalid"
    level: int = 0
    body: str = ""
    reason: str = ""


JUDGE_NONE = "none"
JUDGE_PRESENT = "judge"
JUDGE_INVALID = "invalid"


def authority_top(clause_for, sender: str) -> int:
    """Highest present authority level; levels are contiguous, so the scan
    stops at the first missing one."""
    top = 0
    for level in range(1, tau_defs.MAX_AUTHORITY_LEVELS + 1):
        body = clause_for(sender, tau_defs.authority_index(level))
        if not isinstance(body, str) or not body:
            break
        top = level
    return top


def rule_change_judge(clause_for, sender: str, kind: int) -> JudgeChoice:
    """Select the authority rule that judges `kind`, after checking the
    change is valid against the present chain. Never evaluates a body."""
    try:
        target, op = tau_defs.kind_target(kind)
    except ValueError as exc:
        return JudgeChoice(JUDGE_INVALID, reason=str(exc))
    top = authority_top(clause_for, sender)
    if target > 0:
        if op == "set" and target > top + 1:
            return JudgeChoice(
                JUDGE_INVALID, reason=f"R{target} needs R{target - 1} first")
        if op == "revoke" and target != top:
            return JudgeChoice(
                JUDGE_INVALID, reason=f"only the top rule R{top} can be revoked")
    if top == 0:
        return JudgeChoice(JUDGE_NONE)
    level = min(target + 1, top)
    return JudgeChoice(
        JUDGE_PRESENT, level, clause_for(sender, tau_defs.authority_index(level)))


def rule_change_state_error(clause_for, sender: str, kind: int, part: int):
    """Why the sender's present rules cannot take this change, or None. Offer
    acceptance (kind 3) has its own checks against the offer book."""
    target, op = tau_defs.kind_target(kind)
    if target == 0:
        try:
            index = tau_defs.any_part_index(part)
        except ValueError as exc:
            return str(exc)
        if op == "revoke" and not clause_for(sender, index):
            return f"there is no registered policy part {part} to revoke"
        return None
    if op == "revoke" and not clause_for(sender, tau_defs.authority_index(target)):
        name = "rule-change guard" if target == 1 else f"R{target} authority rule"
        return f"there is no registered {name} to revoke"
    choice = rule_change_judge(clause_for, sender, kind)
    return choice.reason if choice.status == JUDGE_INVALID else None


def rule_change_blocked(clause_for, sender: str, kind: int, timestamp: int, *,
                        part: int, pool: str, timeout=_SESSION_DEFAULT,
                        voted: dict = None) -> tuple[bool, str]:
    """(blocked, detail) from the authority rule judging the change; (False, "")
    when none applies. `voted` is slot -> approver pubkey for filled slots."""
    choice = rule_change_judge(clause_for, sender, kind)
    if choice.status == JUDGE_NONE:
        return False, ""
    if choice.status == JUDGE_INVALID:
        return True, choice.reason
    return clause_blocks(
        choice.body,
        change_inputs(kind, timestamp, slot_literals(voted), part=part),
        pool=pool, timeout=timeout,
    )


def policy_parts(clause_for, sender: str) -> list:
    """The sender's registered policy parts as ascending (part, body) pairs;
    at most MAX_POLICY_PARTS direct lookups."""
    parts = []
    for part in range(tau_defs.DEFAULT_POLICY_PART, tau_defs.MAX_POLICY_PARTS + 1):
        body = clause_for(sender, tau_defs.policy_part_index(part))
        if isinstance(body, str) and body:
            parts.append((part, body))
    return parts


def policy_blocks(parts, values: dict, *, pool: str,
                  timeout=_SESSION_DEFAULT) -> tuple[bool, str]:
    """(blocked, detail) over every part, ascending, stopping at the first block."""
    for part, body in parts:
        blocked, detail = clause_blocks(body, values, pool=pool, timeout=timeout)
        if blocked:
            if part != tau_defs.DEFAULT_POLICY_PART:
                detail = f"{detail} in policy part {part}"
            return True, detail
    return False, ""


def clause_blocks(body, values: dict, *, pool: str,
                  timeout=_SESSION_DEFAULT) -> tuple[bool, str]:
    """(blocked, detail) for `body` against one transfer's inputs.

    A clause that does not build, or that the engine refuses to step, blocks:
    every node reaches the same result.
    Loss of the evaluator propagates, because it says nothing about the transfer.
    """
    if not body:
        return False, ""
    try:
        verdict = evaluator(pool).verdict(
            body, clause_inputs(values), timeout=timeout
        )
    except (PolicyBuildError, PolicyStepError) as exc:
        return True, str(exc)
    return verdict.blocked, str(verdict.o5)


def clause_builds(body, *, pool: str, timeout=_SESSION_DEFAULT) -> tuple[bool, str]:
    """(ok, engine_error) for building `always ( body ).` in the pool's evaluator.

    Loss or timeout of the evaluator propagates: it says nothing about the clause.
    """
    result = evaluator(pool).validate(body, timeout=timeout)
    return result.ok, result.error


def clause_unsat_core(body, *, pool: str, timeout=_SESSION_DEFAULT):
    """The unrealizable core of `always ( body ).` from the pool's evaluator,
    as a `tau_policy.PolicyCore`. Loss or timeout of the evaluator propagates."""
    return evaluator(pool).unsat_core(body, timeout=timeout)


def retire_evaluator(pool: str) -> None:
    """Drop the worker of the pool's evaluator; the next request spawns a fresh one."""
    evaluator(pool).retire()


# --- Receive parts (bounty 03) ------------------------------------------------

RECIPIENT_POLICY_BLOCK = "RECIPIENT_POLICY_BLOCK"
RECIPIENT_MAX_HOLD = "RECIPIENT_MAX_HOLD"
RECEIVE_CHECKS_OVER_LIMIT = "RECEIVE_CHECKS_OVER_LIMIT"
# Bisection steps to find a hold cap: 2^26 s is about two years, beyond any
# release window main admits.
MAX_HOLD_CAP_STEPS = 26


class ReceiveRefusal(NamedTuple):
    """A receive part that blocked one payment."""

    recipient: str
    part: int
    part_sha256: str
    detail: str


def receive_parts(clause_for, recipient: str) -> list:
    """The recipient's registered receive parts as ascending (part, body) pairs;
    at most four direct lookups, none when receive parts are off."""
    if not tau_defs.RECEIVE_PARTS_ACTIVE:
        return []
    parts = []
    for part in range(tau_defs.RECEIVE_PART_FIRST, tau_defs.RECEIVE_PART_LAST + 1):
        body = clause_for(recipient, tau_defs.receive_part_index(part))
        if isinstance(body, str) and body:
            parts.append((part, body))
    return parts


def receive_record(kind: int, timestamp: int, *, hold_seconds: int = 0,
                   hold_blocks: int = 0, recall: int = 0) -> dict:
    """The receive record i460..i479 of one payment. Facts this node has no
    source for yet (bounty 01's origin, text and registers) are fed as 0."""
    record = {idx: "0" for idx in tau_defs.receive_record_indices()}
    record[tau_defs.RECEIVE_KIND_INPUT] = str(int(kind))
    record[tau_defs.RECEIVE_TIME_INPUT] = str(max(0, int(timestamp)))
    record[tau_defs.RECEIVE_HOLD_SECONDS_INPUT] = str(max(0, int(hold_seconds)))
    record[tau_defs.RECEIVE_HOLD_BLOCKS_INPUT] = str(max(0, int(hold_blocks)))
    record[tau_defs.RECEIVE_RECALL_INPUT] = str(1 if recall else 0)
    return record


def park_record(release_kind: int, release_at: int, height: int,
                timestamp: int) -> dict:
    """Record of a retractable park: held to its release, recallable."""
    from consensus.retractable import KIND_HEIGHT
    if release_kind == KIND_HEIGHT:
        return receive_record(tau_defs.RECEIVE_KIND_PARK, timestamp,
                              hold_blocks=int(release_at) - int(height), recall=1)
    return receive_record(tau_defs.RECEIVE_KIND_PARK, timestamp,
                          hold_seconds=int(release_at) - int(timestamp), recall=1)


def request_record(expire_at_height: int, height: int, timestamp: int) -> dict:
    """Record of an approval request: it may land at any block up to its expiry."""
    return receive_record(tau_defs.RECEIVE_KIND_REQUEST, timestamp,
                          hold_blocks=int(expire_at_height) - int(height))


def receive_values(transfer_values: dict, record: dict) -> dict:
    """What a receive part is fed: the amount, payer and payee from the
    transfer's own input map, then the record. Nothing the sender chooses
    (custom inputs, approval slots) and nothing that differs between admission
    and apply (i2) is passed, whatever the part's text names."""
    values = {idx: transfer_values[idx]
              for idx in tau_defs.RECEIVE_TRANSFER_INPUTS if idx in transfer_values}
    values.update(record)
    return values


def _body_sha256(body: str) -> str:
    import hashlib
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def receive_blocks(parts, recipient: str, values: dict, *, pool: str,
                   timeout=_SESSION_DEFAULT):
    """The first receive part that blocks, as a ReceiveRefusal, or None.
    Ascending, stopping at the first block, as policy_blocks does."""
    for part, body in parts:
        blocked, detail = clause_blocks(body, values, pool=pool, timeout=timeout)
        if blocked:
            return ReceiveRefusal(recipient, part, _body_sha256(body), detail)
    return None


def hold_cap(body: str, values: dict, field: int, refused: int, *, pool: str,
             timeout=_SESSION_DEFAULT):
    """The longest hold in `field` (seconds or blocks) that `body` allows for
    this payment, or None when it refuses even no hold at all.

    Asks the engine, never the text: first the same record with no hold, then
    a bisection between 0 and the refused hold. Assumes the part allows a hold
    whenever it allows a longer one, which a cap is; a part that is not
    monotonic in the hold gets a cap that is allowed but not necessarily the
    largest. At most MAX_HOLD_CAP_STEPS + 1 steps.
    """
    def allows(hold):
        probe = dict(values)
        probe[field] = str(hold)
        return not clause_blocks(body, probe, pool=pool, timeout=timeout)[0]

    if not allows(0):
        return None
    lo, hi = 0, int(refused)
    steps = 0
    while hi - lo > 1 and steps < MAX_HOLD_CAP_STEPS:
        mid = (lo + hi) // 2
        if allows(mid):
            lo = mid
        else:
            hi = mid
        steps += 1
    return lo


def refusal_details(refusal: ReceiveRefusal, transfer_index: int) -> dict:
    return {
        "recipient": refusal.recipient,
        "part": refusal.part,
        "part_sha256": refusal.part_sha256,
        "transfer": transfer_index,
    }
