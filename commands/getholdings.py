"""The holdings an address has a part in: `getholdings <address> [owner|beneficiary|source|all]`."""
import api_response
import chain_state
from consensus import payments

_CMD = "getholdings"
_ROLES = ("owner", "beneficiary", "source", "all")


def execute(raw_command: str, container):
    parts = raw_command.split()
    if len(parts) not in (2, 3):
        return api_response.error_response(
            _CMD, f"Usage: {_CMD} <address> [{'|'.join(_ROLES)}]", "INVALID_PARAMS")
    address = parts[1].strip().lower()
    if len(address) != 96 or any(c not in "0123456789abcdef" for c in address):
        return api_response.error_response(
            _CMD, "address must be 96 hex characters.", "INVALID_PARAMS")
    role = parts[2].lower() if len(parts) == 3 else "all"
    if role not in _ROLES:
        return api_response.error_response(
            _CMD, f"role must be one of {', '.join(_ROLES)}", "INVALID_PARAMS")
    lm = chain_state.get_committed_lifecycle_manager()
    if lm is None or getattr(lm, "payment_rules_active", False) is not True:
        return api_response.error_response(
            _CMD, "Payment rules are not active on this chain.", "PAYMENTS_INACTIVE")
    book = lm.payments
    roles = (role,) if role != "all" else ("owner", "beneficiary", "source")
    holdings = [payments.instance_view(book, holding)
                for key, holding in sorted(book.holdings.items())
                if any(getattr(holding, r) == address for r in roles)]
    return api_response.success_response(_CMD, {
        "address": address, "role": role, "holdings": holdings,
        "held": sum(h["balance"] for h in holdings),
    })
