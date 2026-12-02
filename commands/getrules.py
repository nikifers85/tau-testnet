"""The rules in force at a block (bounty 02, #42).

Usage: ``getrules [block_hash|height]`` (default: the canonical tip).

Computed from the committed journal, not read from a node-local record: the
journal up to that block's commit is verified, replayed into a separate worker
with every semantic result fingerprint checked, and the worker's own
``current_spec()`` is returned beside the engine's outcome for every rule the
journal records. A block that is not on the canonical chain answers
``not_canonical``; a node that cannot replay answers ``VIEW_UNAVAILABLE`` and
never falls back to stored text.
"""
import api_response
import rules_view

_CMD = "getrules"


def execute(raw_command: str, container):
    parts = raw_command.split()
    if len(parts) > 2:
        return api_response.error_response(_CMD, f"Usage: {_CMD} [block_hash|height]",
                                           "INVALID_PARAMS")
    ref = parts[1] if len(parts) == 2 else None
    result = rules_view.rules_at(ref)
    status = result.get("status")
    if status == "ok":
        return api_response.success_response(_CMD, result)
    code = {"unknown_block": "NOT_FOUND", "not_canonical": "NOT_CANONICAL"}.get(
        status, "VIEW_UNAVAILABLE")
    return api_response.error_response(_CMD, result.get("reason") or status, code,
                                       details={k: v for k, v in result.items() if k != "reason"})
