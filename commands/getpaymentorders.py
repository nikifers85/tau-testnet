"""The payment orders of an account: `getpaymentorders <address>`."""
import api_response
import chain_state
from consensus import payments

_CMD = "getpaymentorders"


def execute(raw_command: str, container):
    parts = raw_command.split()
    if len(parts) != 2:
        return api_response.error_response(_CMD, f"Usage: {_CMD} <address>", "INVALID_PARAMS")
    address = parts[1].strip().lower()
    if len(address) != 96 or any(c not in "0123456789abcdef" for c in address):
        return api_response.error_response(
            _CMD, "address must be 96 hex characters.", "INVALID_PARAMS")
    lm = chain_state.get_committed_lifecycle_manager()
    if lm is None or getattr(lm, "payment_rules_active", False) is not True:
        return api_response.error_response(
            _CMD, "Payment rules are not active on this chain.", "PAYMENTS_INACTIVE")
    book = lm.payments
    orders = [payments.instance_view(book, order)
              for key, order in sorted(book.orders.items()) if order.owner == address]
    return api_response.success_response(_CMD, {
        "address": address,
        "orders": orders,
        "arrival_order": book.arrival.get(address),
    })
