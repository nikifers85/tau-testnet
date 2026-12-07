"""The rules in force at a block, from the committed journal (bounty 02, #42).

The answer is computed, never read back from a node-local record:

1. ``db.committed_view_at(block)`` reads by key, under one lock, the block's
   commit record and the committed journal from the last RESET at or before the
   record's ``journal_head`` to that head.
2. The slice's hash links are verified up to ``journal_head``.
3. The slice is replayed into a SEPARATE worker process at the program
   baseline, in the CANONICAL representation (no stream interned, so the text
   does not depend on any node's id allocation). Every replayed entry's semantic
   result fingerprint is compared with the committed one, and the replayed
   ``spec_revision`` with the commit record's. A divergence is an error, not an
   answer.
4. After every rule the worker's own ``current_spec()`` is read, so each
   conjunct of the final spec is attributed to the journal entry after which it
   last appeared. The worker is disposed. The live evaluator is never queried.

By default only RESET and REVISION entries are replayed (main refuses rule text
that reads another step); ``full=True`` replays every entry, and the full replay
also runs if the rules-only one fails any check.

Each rule is tied to the transaction that carried it by position in its block,
read from the canonical block itself.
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
                "_accumulate": bool(e.get("accumulate", True)),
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


def canonical_plan(commit, entries=()):
    """The representation the view replays in: the block's stored plan with
    every interned stream made plain. Nothing is interned, so the engine prints
    full-width (canonical) text and no id allocation enters the answer. The
    semantic fingerprints are representation-independent, so they still verify."""
    import json
    import tau_journal
    import tau_reconstruction
    if commit.get("plan_json"):
        stored = tau_reconstruction.RepresentationPlan.from_json(commit["plan_json"])
        if commit.get("plan_id") and stored.plan_id != commit["plan_id"]:
            raise RuntimeError("the stored representation plan does not hash to its id")
    else:
        stored = tau_reconstruction.plan_representation(
            history_rules=[e.rule_text for e in entries
                           if e.kind == tau_journal.REVISION and e.rule_text])
    return tau_reconstruction.RepresentationPlan(
        width=stored.width, interned=frozenset(),
        plain=frozenset(stored.interned) | frozenset(stored.plain))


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
    plan = canonical_plan(commit, entries)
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
    lost = {}           # journal seq -> seqs of the rules that removed its conjuncts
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
                for c in prev - now:
                    was = owner.pop(c, None)
                    if was:
                        lost.setdefault(was, set()).add(entry.seq)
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
            "representation": "canonical",
            "spec_revision": spec.get("spec_revision"),
            "time_point": commit.get("time_point"),
            "replayed_entries": len(entries) if not rules_only else sum(
                1 for e in entries if e.kind != tau_journal.STEP),
            "mode": "rules_only" if rules_only else "full",
            "replay_seconds": round(elapsed, 3),
        },
        "units": [{"conjunct": c, "owner_seq": owner.get(c),
                   **({"reinitialized_from": unit_owner[c]} if c in unit_owner else {})}
                  for c in final],
        "introduced": introduced,
        "lost": {k: sorted(v) for k, v in lost.items()},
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


def _norm(text) -> str:
    return " ".join(str(text or "").split())


def _attribute(revisions, genesis_hash) -> None:
    """Tie each journal REVISION to the transaction that carried it.

    By position, from canonical data only: the k-th accumulating REVISION the
    journal records for a block is the k-th transaction of that block whose
    operation 0 is a shared-spec rule (an o5 clause never enters the shared
    spec). The text must also be equal; a block where the counts or a text
    differ is reported ``unmatched`` rather than guessed.
    """
    import db
    try:
        from consensus.admission import counts_toward_shared_budget
    except Exception:  # pragma: no cover
        counts_toward_shared_budget = lambda text: True
    by_tip = {}
    for r in revisions:
        if r.get("outcome") == "RESET":
            r["origin"] = "governance_activation"
            continue
        if r.get("block_hash") == genesis_hash or not r.get("block_hash"):
            r["origin"] = "genesis"
        elif not r.pop("_accumulate", True):
            r["origin"] = "governance_activation"
        else:
            r["origin"] = "transaction"
            by_tip.setdefault(r["block_hash"], []).append(r)
        r.pop("_accumulate", None)
    for tip, revs in by_tip.items():
        block = db.get_block_by_hash(tip) or {}
        txs, ids = block.get("transactions") or [], block.get("tx_ids") or []
        carriers = []
        for index, tx in enumerate(txs):
            ops = tx.get("operations") if isinstance(tx, dict) else None
            text = ops.get("0") if isinstance(ops, dict) else None
            if isinstance(text, str) and text.strip():
                try:
                    shared = counts_toward_shared_budget(text)
                except Exception:
                    shared = True
                if shared:
                    carriers.append((index, tx, text))
        ok = len(carriers) == len(revs) and all(
            _norm(c[2]) == _norm(r["rule_text"]) for c, r in zip(carriers, revs))
        for k, r in enumerate(revs):
            if not ok:
                r.update({"submitter": None, "tx_hash": None, "attribution": "unmatched"})
                continue
            index, tx, _ = carriers[k]
            r.update({"submitter": tx.get("sender_pubkey"), "tx_index": index,
                      "tx_hash": ids[index] if index < len(ids) else None,
                      "attribution": "block_position"})


def _registry(address, block_hash) -> dict:
    """The account's own rules outside the shared spec: its o5 policy (R0) and
    its authority chain R1..R4, with the rule that judges a change to each.

    The clause registry is committed state (its root is in the state hash) but
    is stored for the canonical tip only, so this part is answered at the tip
    and says so for any earlier block.
    """
    import db
    import tau_defs
    head = (db.get_canonical_head_block() or {}).get("block_hash")
    if head != block_hash:
        return {"available": False,
                "reason": "the clause registry is stored at the canonical tip only"}
    levels, other = {}, []
    for row in db.load_rule_clauses():
        if row.get("acceptor_pubkey") != address:
            continue
        stream, body = int(row["target_stream"]), row.get("clause_body") or ""
        item = {"stream": stream, "body": body, "sha256": _sha(body)}
        if stream == tau_defs.USER_POLICY_STREAM_INDEX:
            levels[0] = item
        elif tau_defs.authority_level(stream) is not None:
            levels[tau_defs.authority_level(stream)] = item
        else:
            other.append(item)
    if (db.get_canonical_head_block() or {}).get("block_hash") != head:
        return {"available": False, "reason": "the tip moved during the read; retry"}
    top = max([lv for lv in levels if lv > 0], default=0)
    chain = []
    for level in range(0, top + 1):
        judge = min(level + 1, top) if top else None
        chain.append({"level": level, "name": f"R{level}",
                      "rule": levels.get(level),
                      "judged_by": f"R{judge}" if judge else None})
    requests = []
    try:
        for req in db.load_rule_change_requests():
            if req.get("sender_pubkey") == address:
                requests.append({k: req.get(k) for k in (
                    "request_id", "kind", "ready", "created_height", "expire_at_height",
                    "status", "failure_reason")})
    except Exception:
        requests = None
    return {"available": True, "as_of_block": head, "top": top, "chain": chain,
            "other_clauses": other, "rule_change_requests": requests,
            "note": "failure_reason of a request is node-local"}


def rules_at(ref=None, *, address=None, full=False, baseline=None, cwd=None, env=None) -> dict:
    """The rules in force after block `ref` (hash or height; None = tip).

    `address` narrows the per-rule list to the rules that account submitted and
    adds its registry clauses. `full` replays every journal entry instead of the
    rules only.
    """
    import db
    import tau_authority
    import tau_speculation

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
    # The head link names the journal content up to it; the head entry's own
    # block is added because a rebuilt journal can repeat content under new blocks.
    key = (commit["journal_head"], view["head_seq"],
           view["rows"][-1].get("tip") if view["rows"] else None, bool(full))
    with _cache_lock:
        replayed = _cache.get(key)
        if replayed is not None:
            _cache.move_to_end(key)
    cached = replayed is not None
    if replayed is None:
        baseline = baseline or tau_authority.program_baseline()
        try:
            with _replay_lock:
                if full:
                    replayed = _replay(view["rows"], commit, baseline=baseline, cwd=cwd, env=env)
                else:
                    try:
                        replayed = _replay(view["rows"], commit, baseline=baseline, cwd=cwd,
                                           env=env, rules_only=True)
                    except Exception as fast_exc:
                        replayed = _replay(view["rows"], commit, baseline=baseline,
                                           cwd=cwd, env=env)
                        replayed["running_spec"]["rules_only_failed"] = str(fast_exc)[:200]
        except tau_speculation.WorkerLost as exc:
            # Node-local and operational: the view's own worker died or timed
            # out. It says nothing about the rules, so it is not an answer.
            return {"status": VIEW_UNAVAILABLE,
                    "reason": f"the view's worker was lost: {exc}",
                    "block_hash": view["block_hash"], "height": view["height"]}
        except Exception as exc:
            return {"status": VIEW_UNAVAILABLE,
                    "reason": f"replay of the committed journal failed: {exc}",
                    "block_hash": view["block_hash"], "height": view["height"]}
        replayed["running_spec"]["replay_started_at_reset"] = bool(view.get("starts_at_reset"))
        with _cache_lock:
            _cache[key] = replayed
            while len(_cache) > _CACHE_MAX:
                _cache.popitem(last=False)

    history = db.journal_revisions_through(view["head_seq"], commit["journal_head"])
    if history is None:
        return {"status": VIEW_UNAVAILABLE,
                "reason": "the committed journal changed during the read; retry",
                "block_hash": view["block_hash"], "height": view["height"]}
    revisions = _revisions(history)
    _attribute(revisions, db.get_genesis_hash() or None)
    by_seq = {r["journal_seq"]: r for r in revisions}
    for r in revisions:
        if r.get("outcome") == "RESET":
            continue
        seq = r["journal_seq"]
        r["status"] = _status(seq, replayed["introduced"], replayed["owner"],
                              replayed["slice_start"])
        r["owns"] = [c for c, o in replayed["owner"].items() if o == seq]
        r["displaced_by"] = [
            {"journal_seq": s, "tx_hash": (by_seq.get(s) or {}).get("tx_hash"),
             "block_hash": (by_seq.get(s) or {}).get("block_hash")}
            for s in replayed["lost"].get(seq, [])]
    result = {
        "status": "ok",
        "block_hash": view["block_hash"],
        "height": view["height"],
        "head_height": view["head_height"],
        "journal_head": commit["journal_head"],
        "journal_sequence": view["head_seq"],
        "verified": {
            "mode": replayed["running_spec"]["mode"],
            "entries_replayed": replayed["running_spec"]["replayed_entries"],
            "checks": "hash links to the block's journal head; the semantic result "
                      "fingerprint of every replayed entry; spec_revision against "
                      "the block's commit record",
        },
        "cached": cached,
        "running_spec": dict(replayed["running_spec"]),
        "units": replayed["units"],
    }
    if address and address != "all":
        result["address"] = address
        result["revisions"] = [r for r in revisions if r.get("submitter") == address]
        result["registry"] = _registry(address, view["block_hash"])
    else:
        result["revisions"] = revisions
    result["limits"] = [
        "a conjunct is a top-level conjunct as the engine prints it; if the engine "
        "merges two rules into one conjunct, the later rule owns it",
        "a rule the engine refuses never reaches a canonical block, so it is not "
        "listed here; admission and gettxstatus report it, node-locally",
        "the registry part is answered at the canonical tip only",
    ]
    return result
