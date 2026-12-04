"""The rules in force at a block, from the committed journal (bounty 02, #42).

The answer is computed, never read back from a node-local record:

1. ``db.committed_view_at(block)`` reads, under one lock, whether the block is
   canonical, its commit record and the committed journal up to the head that
   record names.
2. The prefix's hash links are verified (``Journal.verify_chain``).
3. The prefix is replayed into a SEPARATE worker process at the program
   baseline, under the representation plan stored with that block's commit,
   with every entry's semantic result fingerprint compared to the committed one
   (``WorkerSession.reconstruct(verify=True)``). Any divergence is an error, not
   an answer.
4. The worker's own ``current_spec()`` and ``spec_revision`` are read, and the
   worker is disposed. The live authoritative evaluator is never queried.

What the engine did with each rule is the journal's REVISION entries: the
canonical text, the block that committed it and the engine's outcome.

Answers are cached by the block's journal head, which names the whole history
it covers. A reorganisation rebuilds the journal through the commit protocol;
a block it orphaned has no commit record and answers ``not_canonical``.
"""
from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict

VIEW_UNAVAILABLE = "VIEW_UNAVAILABLE"

_CACHE_MAX = 16
_cache: "OrderedDict[str, dict]" = OrderedDict()
_cache_lock = threading.Lock()
_replay_lock = threading.Lock()   # one replay worker at a time


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _revisions(entries) -> list:
    """The journal's REVISION entries, and each RESET with the units the
    evaluator was re-initialized from (in that order)."""
    import tau_journal
    out = []
    for e in entries:
        if e.get("kind") == tau_journal.REVISION and e.get("rule_text"):
            out.append({
                "journal_seq": e["seq"],
                "block_hash": e.get("tip"),
                "phase": e.get("phase"),
                "outcome": e.get("outcome"),
                "rule_sha256": _sha(e["rule_text"]),
                "rule_text": e["rule_text"],
            })
        elif e.get("kind") == tau_journal.RESET:
            out.append({"journal_seq": e["seq"], "block_hash": e.get("tip"),
                        "phase": e.get("phase"), "outcome": "RESET",
                        "reinitialized_from": [t for t, _ in e.get("units") or []]})
    return out


def _replay(rows, commit, *, baseline, cwd=None, env=None) -> dict:
    import tau_allocator
    import tau_journal
    import tau_reconstruction
    import tau_session

    journal = tau_journal.journal_from_rows(rows)
    entries = journal.entries()
    if not entries:
        raise RuntimeError("empty journal slice")
    # The slice starts at the last RESET (or at entry 1); its links are checked
    # from there to the head the block's commit record names.
    tau_journal.verify_entries(entries, start_prev=entries[0].prev,
                               start_seq=entries[0].seq - 1)
    if entries[-1].link != commit["journal_head"]:
        raise RuntimeError("the slice does not end at the block's journal head")
    if commit.get("plan_json"):
        plan = tau_reconstruction.RepresentationPlan.from_json(commit["plan_json"])
        if commit.get("plan_id") and plan.plan_id != commit["plan_id"]:
            raise RuntimeError("the stored representation plan does not hash to its id")
    else:
        plan = tau_reconstruction.plan_representation(
            history_rules=[e.rule_text for e in journal.entries()
                           if e.kind == tau_journal.REVISION and e.rule_text])
    t0 = time.monotonic()
    session = tau_session.WorkerSession.reconstruct(
        baseline, journal=journal, plan=plan,
        snapshot=tau_allocator.DbMappingSnapshot(), cwd=cwd, env=env, verify=True)
    try:
        spec = session.current_spec()
    finally:
        session.dispose()
    elapsed = time.monotonic() - t0
    if commit.get("spec_revision") is not None and \
            int(spec.get("spec_revision") or -1) != int(commit["spec_revision"]):
        raise RuntimeError(
            f"replayed spec_revision {spec.get('spec_revision')} != committed "
            f"{commit['spec_revision']}")
    text = spec.get("text") or ""
    return {
        "text": text,
        "text_sha256": _sha(text),
        "representation": {"plan_id": plan.plan_id},
        "spec_revision": spec.get("spec_revision"),
        "time_point": spec.get("time_point"),
        "replayed_entries": len(journal),
        "replay_seconds": round(elapsed, 3),
    }


def rules_at(ref=None, *, baseline=None, cwd=None, env=None) -> dict:
    """The rules in force after block `ref` (hash or height; None = tip)."""
    import db
    import tau_authority

    owner = tau_authority.owner()
    if not owner.enabled:
        return {"status": VIEW_UNAVAILABLE,
                "reason": "worker-backed authority is not enabled on this node"}
    if ref is None:
        head = db.get_canonical_head_block() or {}
        ref = head.get("block_hash")
        if not ref:
            return {"status": VIEW_UNAVAILABLE, "reason": "no canonical head"}
    view = db.committed_view_at(ref)
    status = view.get("status")
    if status in ("unknown_block", "not_canonical"):
        return {k: view[k] for k in ("status", "block_hash", "height", "head_height")
                if k in view}
    if status != "ok":
        return {"status": VIEW_UNAVAILABLE,
                "reason": view.get("reason") or
                "the block has no commit record (journal rebuilding or absent)",
                **{k: view[k] for k in ("block_hash", "height") if k in view}}

    commit = view["commit"]
    key = commit["journal_head"] or "empty"
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
    if hit is None:
        baseline = baseline or tau_authority.program_baseline()
        try:
            with _replay_lock:
                running = _replay(view["rows"], commit, baseline=baseline, cwd=cwd, env=env)
        except Exception as exc:
            return {"status": VIEW_UNAVAILABLE,
                    "reason": f"replay of the committed journal failed: {exc}",
                    "block_hash": view["block_hash"], "height": view["height"]}
        history = db.journal_revisions_through(view["head_seq"], commit["journal_head"])
        if history is None:
            return {"status": VIEW_UNAVAILABLE,
                    "reason": "the committed journal changed during the read; retry",
                    "block_hash": view["block_hash"], "height": view["height"]}
        running["replay_started_at_reset"] = bool(view.get("starts_at_reset"))
        hit = {"running_spec": running, "revisions": _revisions(history)}
        with _cache_lock:
            _cache[key] = hit
            while len(_cache) > _CACHE_MAX:
                _cache.popitem(last=False)
        cached = False
    else:
        cached = True
    return {
        "status": "ok",
        "block_hash": view["block_hash"],
        "height": view["height"],
        "head_height": view["head_height"],
        "journal_head": commit["journal_head"],
        "journal_sequence": view["head_seq"],
        "verified": "every entry replayed in a separate worker and its semantic "
                    "result fingerprint matched the committed journal",
        "cached": cached,
        **hit,
    }
