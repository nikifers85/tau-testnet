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


def conjuncts(spec_text: str) -> list:
    """The top-level conjuncts of an engine spec ``always (c1 && c2 && ...)``,
    each stripped of redundant outer parentheses. Text in the engine's own
    printing, from one worker, so equal conjuncts print equally."""
    text = (spec_text or "").strip()
    if text.endswith("."):
        text = text[:-1].strip()
    if text.startswith("always"):
        text = text[len("always"):].strip()
    text = _strip_parens(text)
    out, depth, cur, i = [], 0, [], 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if depth == 0 and text.startswith("&&", i):
            out.append("".join(cur).strip())
            cur = []
            i += 2
            continue
        cur.append(ch)
        i += 1
    if "".join(cur).strip():
        out.append("".join(cur).strip())
    return [_strip_parens(c) for c in out if c]


def _strip_parens(t: str) -> str:
    t = t.strip()
    while t.startswith("(") and t.endswith(")"):
        depth = 0
        for i, ch in enumerate(t):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(t) - 1:
                return t
        t = t[1:-1].strip()
    return t


def _replay(rows, commit, *, baseline, cwd=None, env=None, rules_only=False) -> dict:
    """Replay the slice in a fresh worker, verifying every entry replayed, and
    read the engine's spec after each rule so every conjunct of the final spec
    can be attributed to the rule after which it first appeared.

    ``rules_only`` replays the RESET and REVISION entries and skips the STEP
    entries. Main refuses any rule text, user or governance, that reads another
    step, so the spec a rule leaves does not depend on the steps between rules.
    Every replayed revision's semantic fingerprint is still compared with the
    committed one, so if that ever stops holding the replay diverges, and the
    caller falls back to the full replay instead of answering."""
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
            history_rules=[e.rule_text for e in entries
                           if e.kind == tau_journal.REVISION and e.rule_text])
    alloc = tau_reconstruction.ReplayAllocator(tau_allocator.DbMappingSnapshot())
    expected = journal.fingerprints()

    def spawn():
        return tau_session.WorkerSession.spawn(baseline, cwd=cwd, env=env,
                                               allocation=alloc, plan=plan)

    t0 = time.monotonic()
    session = None
    owner = {}          # conjunct -> journal seq of the rule after which it appeared
    introduced = {}     # journal seq -> conjuncts that rule introduced
    unit_owner = {}     # for a RESET: conjunct -> unit text
    try:
        if entries[0].kind != tau_journal.RESET:
            session = spawn()
            prev = set(conjuncts(session.current_spec().get("text", "")))
            for c in prev:
                owner[c] = 0
        else:
            prev = set()
        for index, entry in enumerate(entries):
            if entry.kind == tau_journal.RESET:
                fresh = spawn()
                if session is not None:
                    session.dispose()
                session = fresh
                owner, prev = {}, set(conjuncts(session.current_spec().get("text", "")))
                for c in prev:
                    owner[c] = 0
                for text, persist in entry.units:
                    session.apply_rule(text, record=False, accumulate=persist)
                    if not (session.last_receipt() or {}).get("accepted"):
                        raise tau_journal.DivergenceError(
                            f"reset at entry {entry.seq} could not re-apply a unit")
                    now = set(conjuncts(session.current_spec().get("text", "")))
                    for c in now - prev:
                        owner[c] = entry.seq
                        unit_owner[c] = text
                    prev = now
                observed, outcome = None, f"RESET:{len(entry.units)}"
            elif entry.kind == tau_journal.REVISION:
                session.apply_rule(entry.rule_text, record=False, accumulate=entry.accumulate)
                observed = (session.last_outcome or {}).get("outputs")
                outcome = (session.last_outcome or {}).get("outcome")
                now = set(conjuncts(session.current_spec().get("text", "")))
                introduced[entry.seq] = sorted(now - prev)
                for c in now - prev:
                    owner[c] = entry.seq
                prev = now
            else:
                if rules_only:
                    continue
                observed = session.evaluate(entry.inputs, multi=True, record=False)
                outcome = None
            seq, fingerprint = expected[index]
            tau_journal.compare(fingerprint, observed, seq=seq, outcome=outcome)
        spec = session.current_spec()
    finally:
        if session is not None:
            session.dispose()
    elapsed = time.monotonic() - t0
    if commit.get("spec_revision") is not None and \
            int(spec.get("spec_revision") or -1) != int(commit["spec_revision"]):
        raise RuntimeError(
            f"replayed spec_revision {spec.get('spec_revision')} != committed "
            f"{commit['spec_revision']}")
    text = spec.get("text") or ""
    final = conjuncts(text)
    return {
        "running_spec": {
            "text": text,
            "text_sha256": _sha(text),
            "representation": {"plan_id": plan.plan_id},
            "spec_revision": spec.get("spec_revision"),
            "time_point": spec.get("time_point"),
            "replayed_entries": len(entries) if not rules_only else sum(
                1 for e in entries if e.kind != tau_journal.STEP),
            "mode": "rules_only" if rules_only else "full",
            "replay_seconds": round(elapsed, 3),
        },
        "units": [{"conjunct": c, "owner_seq": owner.get(c),
                   **({"reinitialized_from": unit_owner[c]} if c in unit_owner else {})}
                  for c in final],
        "introduced": introduced,
        "owner": {c: owner.get(c) for c in final},
        "slice_start": entries[0].seq,
    }


def _status(seq, introduced, owner, slice_start):
    if seq < slice_start:
        return "reinitialized"   # before the last RESET: the RESET decides
    intro = introduced.get(seq)
    if intro is None:
        return None
    if not intro:
        return "no_change"
    kept = [c for c in intro if owner.get(c) == seq]
    if len(kept) == len(intro):
        return "in_force"
    return "partially_displaced" if kept else "displaced"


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
                try:
                    replayed = _replay(view["rows"], commit, baseline=baseline, cwd=cwd,
                                       env=env, rules_only=True)
                except Exception as fast_exc:  # divergence on the fast path
                    replayed = _replay(view["rows"], commit, baseline=baseline, cwd=cwd,
                                       env=env)
                    replayed["running_spec"]["rules_only_failed"] = str(fast_exc)[:200]
        except Exception as exc:
            return {"status": VIEW_UNAVAILABLE,
                    "reason": f"replay of the committed journal failed: {exc}",
                    "block_hash": view["block_hash"], "height": view["height"]}
        history = db.journal_revisions_through(view["head_seq"], commit["journal_head"])
        if history is None:
            return {"status": VIEW_UNAVAILABLE,
                    "reason": "the committed journal changed during the read; retry",
                    "block_hash": view["block_hash"], "height": view["height"]}
        running = replayed["running_spec"]
        running["replay_started_at_reset"] = bool(view.get("starts_at_reset"))
        revisions = _revisions(history)
        for r in revisions:
            if r.get("outcome") == "RESET":
                continue
            r["status"] = _status(r["journal_seq"], replayed["introduced"],
                                  replayed["owner"], replayed["slice_start"])
            r["owns"] = [c for c, o in replayed["owner"].items() if o == r["journal_seq"]]
        hit = {"running_spec": running, "units": replayed["units"], "revisions": revisions}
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
