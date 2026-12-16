"""What the node owns of a payment rule: the version, the band, the limits,
the fee rule, which credits are arrivals and the calendar facts.

`getpaymentinterface`. A rule's own schedule and rounding are its text, which
a wallet knows by its hash; nothing of that is here.
"""
import api_response
import chain_state
from consensus import payments

_CMD = "getpaymentinterface"


def execute(raw_command: str, container):
    if len(raw_command.split()) != 1:
        return api_response.error_response(_CMD, f"Usage: {_CMD}", "INVALID_PARAMS")
    lm = chain_state.get_committed_lifecycle_manager()
    active = lm is not None and getattr(lm, "payment_rules_active", False) is True
    return api_response.success_response(_CMD, payments.describe_interface(
        lm.payments if active else None, active, payments.network_id()))
