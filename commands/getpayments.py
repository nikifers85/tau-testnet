"""The payments a rule made to an address, in order, with the count and the
head the state commits to for it.

`getpayments <address> [from <count>]`

Every action that pays an address adds one to its count and moves its head:
head = H(head, record hash, action index). Both are a row of the payment book,
under the state hash. A reader recomputes the head over the records served
here; a list with one left out, changed or added does not reach it.
"""
import api_response
import chain_state
import db
from consensus import payments

_CMD = "getpayments"
MAX_RECORDS = 500


def _is_address(value: str) -> bool:
    return len(value) == 96 and all(c in "0123456789abcdef" for c in value)


def execute(raw_command: str, container):
    parts = raw_command.split()
    usage = f"Usage: {_CMD} <address> [from <count>]"
    if len(parts) not in (2, 4) or (len(parts) == 4 and parts[2].lower() != "from"):
        return api_response.error_response(_CMD, usage, "INVALID_PARAMS")
    address = parts[1].strip().lower()
    if not _is_address(address):
        return api_response.error_response(
            _CMD, "address must be 96 hex characters.", "INVALID_PARAMS")
    start = 0
    if len(parts) == 4:
        if not parts[3].isdigit():
            return api_response.error_response(_CMD, usage, "INVALID_PARAMS")
        start = int(parts[3])

    lm = chain_state.get_committed_lifecycle_manager()
    if lm is None or getattr(lm, "payment_rules_active", False) is not True:
        return api_response.error_response(
            _CMD, "Payment rules are not active on this chain.", "PAYMENTS_INACTIVE")
    count, head = lm.payments.paid_in.get(address, [0, payments.ZERO_HEAD])

    # The head as it stood before payment number `start`, then the records
    # that hold payments `start` and later, at most MAX_RECORDS of them.
    seen, running, head_before = 0, payments.ZERO_HEAD, payments.ZERO_HEAD
    served, next_from = [], None
    for record in db.get_canonical_payment_records(payee=address):
        indexes = [i for i, action in enumerate(record["actions"]) if action["to"] == address]
        if seen + len(indexes) <= start:
            for index in indexes:
                running = payments._h(running, record["hash"], index)
            seen += len(indexes)
            head_before = running
            continue
        if len(served) >= MAX_RECORDS:
            next_from = seen
            break
        if not served:
            head_before = running
            served_from = seen
        for index in indexes:
            running = payments._h(running, record["hash"], index)
        seen += len(indexes)
        served.append(record)
    return api_response.success_response(_CMD, {
        "address": address,
        "count": int(count),
        "head": head,
        "from": served_from if served else min(start, seen),
        "head_before": head_before,
        "records": served,
        "next_from": next_from,
    })
