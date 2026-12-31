"""The rules in force at a block (bounty 02, #42).

Usage: ``getrules [<address>|all] [<block_hash>|<height>] [full]``

Defaults: every rule, the canonical tip, the rules-only replay. With an address
the per-rule list is narrowed to the rules that account submitted and its
own rules (policy parts, authority chains, escape delays) are added.

Computed from the committed journal, not read from a node-local record; see
``rules_view``. A block that is not on the canonical chain answers
``NOT_CANONICAL``; a node that cannot replay answers ``VIEW_UNAVAILABLE`` and
never falls back to stored text.
"""
import re

import api_response
import rules_view

_CMD = "getrules"
_USAGE = f"Usage: {_CMD} [<address>|all] [<block_hash>|<height>] [full]"
_ADDRESS = re.compile(r"^[0-9a-fA-F]{96}$")
_BLOCK = re.compile(r"^(?:[0-9a-fA-F]{64}|[0-9]{1,19})$")


def execute(raw_command: str, container):
    address = ref = None
    full = False
    for part in raw_command.split()[1:]:
        if part == "full" and not full:
            full = True
        elif part == "all" and address is None:
            address = "all"
        elif _ADDRESS.match(part) and address is None:
            address = part.lower()
        elif _BLOCK.match(part) and ref is None:
            ref = part
        else:
            return api_response.error_response(_CMD, _USAGE, "INVALID_PARAMS")
    result = rules_view.rules_at(ref, address=address, full=full)
    status = result.get("status")
    if status == "ok":
        return api_response.success_response(_CMD, result)
    code = {"unknown_block": "NOT_FOUND", "not_canonical": "NOT_CANONICAL"}.get(
        status, "VIEW_UNAVAILABLE")
    return api_response.error_response(_CMD, result.get("reason") or status, code,
                                       details={k: v for k, v in result.items() if k != "reason"})
