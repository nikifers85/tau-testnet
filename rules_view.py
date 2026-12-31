"""The rules in force at a block, from the committed journal (bounty 02, #42).

The answer is computed, never read back from a node-local record:

1. ``db.committed_view_at(block)`` reads by key, under one lock, the block's
   commit record and the bounds of its journal slice: from the last RESET at or
   before the record's ``journal_head`` to that head.
2. The slice's hash links are verified up to ``journal_head``, as a stream of
   bounded reads; the point reached is remembered, so a later answer checks only
   the entries added since.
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
import re
import time
from collections import OrderedDict

VIEW_UNAVAILABLE = "VIEW_UNAVAILABLE"

_CACHE_MAX = 16
def _setting(name, caster, default):
    """A TAU_RULES_VIEW_* value through main's own coercion: a bad value stops
    the node with one line that names it (config.env_value)."""
    import config
    return config.env_value(name, caster, default)


# A full replay costs about 14 ms an entry on the pinned engine: the bound keeps
# it near 15 s. Past it the view answers VIEW_UNAVAILABLE rather than run on.
FULL_REPLAY_MAX_ENTRIES = _setting("TAU_RULES_VIEW_FULL_MAX", int, 1000)
# The rules-only replay runs the rule entries since the last RESET; the same
# bound holds for it. Main's budget keeps the accumulating rules at 10, so only
# rules sent again and again can reach it.
RULES_REPLAY_MAX_ENTRIES = _setting("TAU_RULES_VIEW_RULES_MAX", int, 1000)
# The journal is link-checked as a stream: this many rows per hold of the db
# lock (about 6 us a row under the lock, 17 us a row in all).
LINK_CHUNK = _setting("TAU_RULES_VIEW_LINK_CHUNK", int, 5000)
_SLICES_MAX = 4
_CARRIERS_MAX = 1024
# The engine is asked whether the running spec implies each rule. An answer asks
# at most this many questions, and each may take at most this long: the engine
# cannot be stopped, so a question without a verdict in time costs the worker.
IMPLIED_MAX_QUESTIONS = _setting("TAU_RULES_VIEW_IMPLIED_MAX", int, 32)
IMPLIED_TIMEOUT_S = _setting("TAU_RULES_VIEW_IMPLIED_TIMEOUT", float, 5.0)
# All the questions of one pass together may take this long; the rest are not
# asked in that answer and are asked by a later one.
IMPLIED_BUDGET_S = _setting("TAU_RULES_VIEW_IMPLIED_BUDGET", float, 10.0)
# A question that got no verdict in time is not asked again on this node for
# this long: the same spec and rule would cost the same worker again.
IMPLIED_RETRY_S = _setting("TAU_RULES_VIEW_IMPLIED_RETRY", float, 600.0)
_IMPLIED_CACHE_MAX = 512
_cache: "OrderedDict[str, dict]" = OrderedDict()
_implied_cache: "OrderedDict[tuple, dict]" = OrderedDict()   # (spec sha, rule sha) -> verdict
_cache_lock = threading.Lock()
_replay_lock = threading.Lock()   # one replay worker at a time
_links_lock = threading.Lock()    # one link check at a time
# (first seq, link before it) -> the slice as far as it has been link-checked:
# the entry reached, its link, and the rule entries met on the way.
_slices: "OrderedDict[tuple, dict]" = OrderedDict()
_carriers_cache: "OrderedDict[str, list]" = OrderedDict()   # block hash -> its rule transactions


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
        _implied_cache.clear()
        _carriers_cache.clear()
    with _links_lock:
        _slices.clear()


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


def _split_top(text: str, op: str) -> list:
    """Split at `op` where no parenthesis is open."""
    out, depth, start, i = [], 0, 0, 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and text.startswith(op, i):
            out.append(text[start:i].strip())
            i += len(op)
            start = i
            continue
        i += 1
    out.append(text[start:].strip())
    return [part for part in out if part]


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


def conjuncts(spec_text: str) -> list:
    """The units of an engine spec, in the engine's own printing.

    The engine prints ``always (c1 && c2 && ...)`` and, once a rule under a
    guard meets an earlier rule, ``always (c1 && ...) && (always (A) || always (B))``.
    `&&` binds tighter than `||`, so: a text with `||` at its top level is one
    unit (a plain disjunction, or the engine's alternatives); otherwise it is
    split at `&&`, and an ``always (...)`` group is opened and split in turn.
    Text from one worker, so equal units print equally.
    """
    text = (spec_text or "").strip()
    if text.endswith("."):
        text = text[:-1].strip()
    return _flat(text)


def _flat(text: str) -> list:
    text = _strip_parens(text)
    if not text:
        return []
    if len(_split_top(text, "||")) > 1:
        return [text]
    parts = _split_top(text, "&&")
    if len(parts) > 1:
        return [c for part in parts for c in _flat(part)]
    if text.startswith("always"):
        inner = text[len("always"):].strip()
        return _flat(inner) if inner else []
    return [text]


def alternatives(unit: str) -> list:
    """For a unit the engine prints as ``always (A) || always (B)``: the
    conjuncts of each alternative. Empty for any other unit."""
    parts = _split_top(_strip_parens(unit), "||")
    if len(parts) < 2 or not all(p.startswith("always") for p in parts):
        return []
    return [_flat(p) for p in parts]


def canonical_plan(commit, entries=()):
    """The representation the view replays in: the block's stored plan with
    every interned stream made plain. Nothing is interned, so the engine prints
    full-width (canonical) text and no id allocation enters the answer. The
    semantic fingerprints are representation-independent, so they still verify."""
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


def _check_chunk(rows, prev, seq) -> None:
    """A run of committed rows continues the journal from (`seq`, `prev`): the
    sequence has no gap, each entry names the link before it, and each entry's
    own link is the digest of its content."""
    import tau_journal
    tau_journal.verify_entries(tau_journal.journal_from_rows(rows).entries(),
                               start_prev=prev, start_seq=seq)


def _linked(view):
    """Link-check the committed journal from the start of the block's slice to
    the head its commit record names, and return the slice's rule entries (RESET
    and REVISION rows) up to that head, with what the check cost.

    The journal is read as a stream, LINK_CHUNK rows per hold of the db lock,
    and nothing of a STEP is kept: the memory used does not grow with the
    journal. The entry reached is remembered with its link. Before a remembered
    point is used again its link is read back from the journal, so a journal
    rebuilt since is checked again from the start, and an answer for a later
    head checks only the entries added since the last one."""
    import db
    key = (view["first_seq"], view["first_prev"])
    head_seq, head_link = int(view["head_seq"]), view["commit"]["journal_head"]
    began, checked = time.monotonic(), 0
    with _links_lock:
        got = _slices.get(key)
        if got is not None and got["seq"] >= view["first_seq"] and \
                db.journal_link_at(got["seq"]) != got["link"]:
            got = None
        if got is None:
            got = {"seq": view["first_seq"] - 1, "link": view["first_prev"],
                   "rules": [], "over": None}
        while got["seq"] < head_seq:
            rows = db.journal_rows(got["seq"], head_seq, LINK_CHUNK)
            if not rows:
                _slices.pop(key, None)
                raise RuntimeError("the committed journal changed during the read; retry")
            try:
                _check_chunk(rows, got["link"], got["seq"])
            except Exception:
                _slices.pop(key, None)
                raise
            for row in rows:
                if row["kind"] == "step":
                    continue
                if len(got["rules"]) > RULES_REPLAY_MAX_ENTRIES:
                    got["over"] = got["over"] or row["seq"]
                else:
                    got["rules"].append(row)
            got["seq"], got["link"] = rows[-1]["seq"], rows[-1]["link"]
            checked += len(rows)
            _slices[key] = got
            _slices.move_to_end(key)
            while len(_slices) > _SLICES_MAX:
                _slices.popitem(last=False)
        at_head = got["link"] if got["seq"] == head_seq else db.journal_link_at(head_seq)
        if at_head != head_link:
            raise RuntimeError("the slice does not end at the block's journal head")
        rules = [r for r in got["rules"] if r["seq"] <= head_seq]
        over = got["over"] is not None and got["over"] <= head_seq
    return rules, {"entries_checked_now": checked, "through_seq": head_seq,
                   "seconds": round(time.monotonic() - began, 4), "over": over}


def _body(text) -> str:
    t = str(text or "").strip()
    return t[:-1].strip() if t.endswith(".") else t


def implication(spec_text, rule_text) -> str:
    """`(spec) -> (rule)`. Its validity on the engine says that the running
    specification, read as a formula, implies the rule as it was sent."""
    return f"({_body(spec_text)}) -> ({_body(rule_text)})"


def _cached_verdict(spec_sha, key):
    with _cache_lock:
        hit = _implied_cache.get((spec_sha, _sha(key)))
        if hit is not None and hit.get("until") is not None and time.monotonic() > hit["until"]:
            _implied_cache.pop((spec_sha, _sha(key)), None)
            hit = None
    return None if hit is None else {k: v for k, v in hit.items() if k != "until"}


def _remember_verdict(spec_sha, key, verdict, *, seconds=None) -> None:
    with _cache_lock:
        _implied_cache[(spec_sha, _sha(key))] = dict(
            verdict, **({"until": time.monotonic() + seconds} if seconds else {}))
        while len(_implied_cache) > _IMPLIED_CACHE_MAX:
            _implied_cache.popitem(last=False)


def _ask_implied(session, spec_text, texts) -> dict:
    """Ask the engine, in `session`'s own process, whether the spec implies each
    text. Returns norm(text) -> {"value": True | False | None[, "reason"]}.

    The verdict is the engine's (`valid`), never a comparison of texts. The work
    is bounded three ways: at most IMPLIED_MAX_QUESTIONS questions,
    IMPLIED_TIMEOUT_S each, IMPLIED_BUDGET_S together. A question with no
    verdict in time ends the asking, because the engine cannot be stopped and
    the worker goes with it; it is not asked again for IMPLIED_RETRY_S. A
    verdict is kept by the spec and the rule it was given for."""
    import tau_speculation
    out, asked, stopped = {}, 0, None
    spec_sha = _sha(spec_text)
    ask = getattr(session, "valid", None)
    started = time.monotonic()
    for text in texts:
        key = _norm(text)
        if not key or key in out:
            continue
        hit = _cached_verdict(spec_sha, key)
        left = IMPLIED_BUDGET_S - (time.monotonic() - started)
        if hit is not None:
            out[key] = hit
        elif not _body(spec_text):
            out[key] = {"value": None, "reason": "no specification to ask about"}
        elif ask is None:
            out[key] = {"value": None, "reason": "this worker does not answer validity"}
        elif stopped:
            out[key] = {"value": None, "reason": stopped}
        elif asked >= IMPLIED_MAX_QUESTIONS:
            out[key] = {"value": None, "reason": f"not asked: an answer asks at most "
                                                 f"{IMPLIED_MAX_QUESTIONS} questions"}
        elif left <= 0:
            out[key] = {"value": None, "reason": f"not asked: the {IMPLIED_BUDGET_S:g} s an "
                                                 f"answer has for its questions were spent"}
        else:
            asked += 1
            try:
                said = ask(implication(spec_text, text),
                           timeout=min(IMPLIED_TIMEOUT_S, left)) or {}
                value = said.get("value")
            except tau_speculation.WorkerLost:
                stopped = f"no verdict within {min(IMPLIED_TIMEOUT_S, left):g} s"
                out[key] = {"value": None, "reason": stopped}
                _remember_verdict(spec_sha, key, out[key], seconds=IMPLIED_RETRY_S)
                stopped = "not asked: the worker was lost to the question before it"
                continue
            except Exception as exc:
                out[key] = {"value": None,
                            "reason": f"the engine gave no verdict: {str(exc)[:120]}"}
                continue
            if isinstance(value, bool):
                out[key] = {"value": value}
            else:
                # The engine read the question and gave no verdict: its own
                # words say why (a rule sent untyped can leave an implication
                # the engine cannot type). The same question gets the same reply.
                why = "; ".join(str(e) for e in ((said.get("report") or {}).get("errors") or [])[:2])
                out[key] = {"value": None,
                            "reason": "the engine gave no verdict" + (f": {why[:160]}" if why else "")}
            _remember_verdict(spec_sha, key, out[key])
    return out


def _implied_extra(spec_text, texts, *, baseline=None, cwd=None, env=None) -> dict:
    """Verdicts for rules the replay did not hold (a rule transaction in a block
    that left no journal entry). From the cache; a worker of its own is started
    only when a question has no verdict yet, and disposed after."""
    import tau_authority
    import tau_session
    import tau_speculation
    spec_sha = _sha(spec_text)
    out, todo = {}, []
    for text in texts:
        key = _norm(text)
        hit = _cached_verdict(spec_sha, key)
        if hit is not None:
            out[key] = hit
        elif key and key not in todo:
            todo.append(key)
    if not todo:
        return out
    session = None
    try:
        with _replay_lock:
            session = tau_session.WorkerSession.spawn(
                baseline or tau_authority.program_baseline(), cwd=cwd, env=env)
            out.update(_ask_implied(session, spec_text, todo))
    except tau_speculation.WorkerLost as exc:
        for key in todo:
            out.setdefault(key, {"value": None,
                                 "reason": f"the view's worker was lost: {str(exc)[:80]}"})
    except Exception as exc:
        for key in todo:
            out.setdefault(key, {"value": None,
                                 "reason": f"no worker for the question: {str(exc)[:80]}"})
    finally:
        if session is not None:
            session.dispose()
    return out


_OUTPUT_REF = re.compile(r"\bo\d+\[")
DEAD_MAX_QUESTIONS = 8


def _guard_off(piece: str) -> list:
    """The disjuncts of a kept conjunct that read no output: where all of them
    are false, the conjunct binds. `o26 = 3 || 5 !< i1` gives `5 !< i1`."""
    parts = _split_top(_strip_parens(piece), "||")
    if len(parts) < 2:
        return []
    off = [p for p in parts if not _OUTPUT_REF.search(p)]
    return off if len(off) < len(parts) else []


def _live_shares(session, shares) -> tuple:
    """Drop a kept conjunct the engine says can never bind in the alternative it
    is printed in. Taken in the other order, `i1 > 5 -> o26 = 3` after
    `i1 > 8 -> o26 = 1` leaves `o26 = 1 || 8 !< i1` inside an alternative that
    also asks `o26 = 3 || 5 !< i1`: where i1 > 8 that alternative is
    unsatisfiable, so the earlier rule decides nothing. The question is
    `(alternative) -> always (the conjunct's guard is off)`, asked of the engine
    (`valid`); valid means never binds. Bounded like the verdicts; with no
    verdict the conjunct is kept, and says nothing more than the text does."""
    import tau_speculation
    ask = getattr(session, "valid", None) if session is not None else None
    kept, dead, asked = {}, {}, 0
    for unit, inside in shares.items():
        alts = alternatives(unit)
        kept[unit] = {}
        for piece, holder in inside.items():
            off = _guard_off(piece)
            home = next((a for a in _split_top(_strip_parens(unit), "||")
                         if piece in _flat(a)), None) if off else None
            if not off or home is None or ask is None or asked >= DEAD_MAX_QUESTIONS or not alts:
                kept[unit][piece] = holder
                continue
            question = f"({home}) -> (always ({' || '.join(off)}))"
            hit = _cached_verdict("dead", question)
            if hit is None:
                asked += 1
                try:
                    said = ask(question, timeout=IMPLIED_TIMEOUT_S) or {}
                    hit = {"value": said.get("value")}
                except tau_speculation.WorkerLost:
                    hit = {"value": None}
                    _remember_verdict("dead", question, hit, seconds=IMPLIED_RETRY_S)
                    ask = None
                except Exception:
                    hit = {"value": None}
                else:
                    _remember_verdict("dead", question, hit)
            if hit.get("value") is True:
                dead[piece] = holder
            else:
                kept[unit][piece] = holder
    return {u: k for u, k in kept.items() if k}, dead


def _enforced(rule) -> str:
    """What a wallet can say of one rule. The engine's verdict comes first:
    `yes` when the running spec implies the rule as sent. Otherwise `in_part`
    when the rule still owns a conjunct or the engine keeps one of its conjuncts
    inside an alternative, `no` when nothing of it is left, and `unknown` when
    the engine gave no verdict."""
    value = (rule.get("implied") or {}).get("value")
    if value is True:
        return "yes"
    if value is None:
        return "unknown"
    return "in_part" if rule.get("owns") or rule.get("kept_inside") else "no"


class _Replayer:
    """A verified replay of the committed journal in a worker of its own.

    Each fed entry is held to the semantic result fingerprint the node
    committed for it; after every rule the worker's own `current_spec()` is
    read, so every conjunct of the final spec can be attributed to the rule
    after which it first appeared. `result()` reads the spec and asks the
    engine its verdicts in the same worker. A replayer can be fed again: the
    full replay kept for a long chain (`_LIVE_FULL`) is fed only the entries
    committed since, so its cost per block does not grow with the chain."""

    def __init__(self, commit, entries, *, baseline, cwd=None, env=None):
        import tau_allocator
        import tau_reconstruction
        import tau_session
        self.plan = canonical_plan(commit, entries)
        self.plan_id = commit.get("plan_id")
        alloc = tau_reconstruction.ReplayAllocator(tau_allocator.DbMappingSnapshot())
        self._spawn = lambda: tau_session.WorkerSession.spawn(
            baseline, cwd=cwd, env=env, allocation=alloc, plan=self.plan)
        self.session = None
        self.started = False
        self.owner = {}          # conjunct -> journal seq of the rule after which it appeared
        self.introduced = {}     # journal seq -> conjuncts that rule introduced
        self.unit_owner = {}     # for a RESET: conjunct -> unit text
        self.lost = {}           # journal seq -> seqs of the rules that removed its conjuncts
        self.shares = {}         # an alternatives unit -> {conjunct kept inside it: owning seq}
        self.removed_by = {}     # conjunct -> seq of the rule whose step removed it
        self.unit_intro = {}     # for the last RESET: unit text -> conjuncts that unit introduced
        self.removed_unit = {}   # conjunct -> the RESET unit whose re-application removed it
        self.applying = None     # the RESET unit being re-applied, if any
        self.prev = set()
        self.texts = []          # every rule and RESET unit fed, for the verdicts
        self.first_seq = None
        self.first_prev = None
        self.last_seq = None
        self.last_link = None
        self.replayed = 0
        self.seconds = 0.0

    def _take(self, prev, now, seq):
        """Move ownership from `prev` to `now` for the rule at `seq`. A conjunct
        that leaves the top level but is kept by the engine inside an
        alternative of a unit added in the same step stays with its owner, as a
        share of that unit: the engine still applies it where the guard is off."""
        owner, shares, lost = self.owner, self.shares, self.lost
        added = now - prev
        homes = {u: {c for alt in alternatives(u) for c in alt} for u in added}
        for gone in prev - now:
            self.removed_by[gone] = seq
            if self.applying is not None:
                self.removed_unit[gone] = self.applying
            was = owner.pop(gone, None)
            carried = dict(shares.pop(gone, {}))
            if not alternatives(gone) and was is not None:
                carried[gone] = was
            elif was is not None:
                # The rule that owned a unit of alternatives added the
                # alternatives that hold nothing kept from an earlier rule: what
                # they hold is its own, and the engine may print it again inside
                # an alternative of the unit that replaces this one.
                for alt in alternatives(gone):
                    if not any(c in carried for c in alt):
                        for piece in alt:
                            carried.setdefault(piece, was)
            homed = set()
            for conjunct, holder in carried.items():
                home = next((u for u, inside in homes.items() if conjunct in inside), None)
                if home is not None:
                    shares.setdefault(home, {})[conjunct] = holder
                    homed.add(holder)
                elif holder:
                    lost.setdefault(holder, set()).add(seq)
            if was and alternatives(gone) and was not in homed:
                lost.setdefault(was, set()).add(seq)
        for conjunct in added:
            owner[conjunct] = seq
        return sorted(added)

    def _spec_conjuncts(self):
        return set(conjuncts(self.session.current_spec().get("text", "")))

    def feed(self, entries, fingerprints, *, rules_only=False):
        import tau_journal
        t0 = time.monotonic()
        if not self.started:
            self.started = True
            if entries:
                self.first_seq = entries[0].seq
            if not entries or entries[0].kind != tau_journal.RESET:
                self.session = self._spawn()
                self.prev = self._spec_conjuncts()
                for c in self.prev:
                    self.owner[c] = 0
        for entry, (seq, fingerprint) in zip(entries, fingerprints):
            if entry.kind == tau_journal.RESET:
                fresh = self._spawn()
                if self.session is not None:
                    self.session.dispose()
                self.session = fresh
                for kept in (self.owner, self.shares, self.unit_intro, self.removed_by,
                             self.removed_unit):
                    kept.clear()
                self.texts = []
                self.prev = self._spec_conjuncts()
                for c in self.prev:
                    self.owner[c] = 0
                for text, persist in entry.units:
                    self.applying = _norm(text)
                    self.session.apply_rule(text, record=False, accumulate=persist)
                    if not (self.session.last_receipt() or {}).get("accepted"):
                        raise tau_journal.DivergenceError(
                            f"reset at entry {entry.seq} could not re-apply a unit")
                    now = self._spec_conjuncts()
                    for c in now - self.prev:
                        self.unit_owner[c] = text
                    self.unit_intro[_norm(text)] = self._take(self.prev, now, entry.seq)
                    self.prev = now
                    self.texts.append(text)
                self.applying = None
                observed, outcome = None, f"RESET:{len(entry.units)}"
            elif entry.kind == tau_journal.REVISION:
                self.session.apply_rule(entry.rule_text, record=False,
                                        accumulate=entry.accumulate)
                observed = (self.session.last_outcome or {}).get("outputs")
                outcome = (self.session.last_outcome or {}).get("outcome")
                now = self._spec_conjuncts()
                self.introduced[entry.seq] = self._take(self.prev, now, entry.seq)
                self.prev = now
                self.texts.append(entry.rule_text)
            else:
                if rules_only:
                    self.last_seq, self.last_link = entry.seq, entry.link
                    continue
                observed = self.session.evaluate(entry.inputs, multi=True, record=False)
                outcome = None
            tau_journal.compare(fingerprint, observed, seq=seq, outcome=outcome)
            self.replayed += 1
            self.last_seq, self.last_link = entry.seq, entry.link
        self.seconds += time.monotonic() - t0

    def result(self, commit, *, rules_only=False, first_seq=None) -> dict:
        spec = self.session.current_spec()
        asking = time.monotonic()
        implied = _ask_implied(self.session, spec.get("text") or "", list(self.texts))
        asking = time.monotonic() - asking
        if commit.get("spec_revision") is not None and \
                int(spec.get("spec_revision") or -1) != int(commit["spec_revision"]):
            raise RuntimeError(
                f"replayed spec_revision {spec.get('spec_revision')} != committed "
                f"{commit['spec_revision']}")
        text = spec.get("text") or ""
        final = conjuncts(text)
        owner, unit_owner = self.owner, self.unit_owner
        shares, dead = _live_shares(self.session, self.shares)
        return {
            "running_spec": {
                "text": text,
                "text_sha256": _sha(text),
                "representation": "canonical",
                "spec_revision": spec.get("spec_revision"),
                "time_point": commit.get("time_point"),
                "replayed_entries": self.replayed,
                "mode": "rules_only" if rules_only else "full",
                "replay_seconds": round(self.seconds, 3),
                "implied_questions": len(implied),
                "implied_seconds": round(asking, 3),
            },
            "units": [{"conjunct": c, "owner_seq": owner.get(c),
                       **({"reinitialized_from": unit_owner[c]} if c in unit_owner else {}),
                       **({"alternatives": alternatives(c),
                           "kept_inside": [{"conjunct": k, "owner_seq": v}
                                           for k, v in sorted(shares.get(c, {}).items())]}
                          if alternatives(c) else {})}
                      for c in final],
            "shares": {u: dict(inside) for u, inside in shares.items() if u in owner},
            "introduced": dict(self.introduced),
            "lost": {k: sorted(v) for k, v in self.lost.items()},
            "owner": {c: owner.get(c) for c in final},
            "unit_intro": dict(self.unit_intro),
            "unit_of": {c: _norm(unit_owner[c]) for c in final if c in unit_owner},
            "removed_by": dict(self.removed_by),
            "removed_unit": dict(self.removed_unit),
            "slice_start": first_seq if first_seq is not None else self.first_seq,
            "implied": implied,
            "dead_inside": [{"conjunct": c, "owner_seq": h} for c, h in sorted(dead.items())],
        }

    def dispose(self):
        if self.session is not None:
            self.session.dispose()
            self.session = None


class LiveFullPending(RuntimeError):
    def __init__(self, message, progress=None):
        super().__init__(message)
        self.progress = progress or {}


# The full replay kept for a long chain: one per node, keyed by the slice it
# replays (its first entry and the link before it, and the representation plan).
# Built once in the background, then fed only the entries committed since, so an
# answer costs the new entries, not the chain. Disposed when the slice changes
# (an activation, a rebuilt journal).
_live = {"key": None, "replayer": None, "thread": None, "error": None, "fed": 0, "of": 0}
_live_lock = threading.RLock()


def _live_feed(replayer, through_seq, commit_head) -> None:
    """Feed `replayer` the committed entries after the last one it took, up to
    `through_seq`, link-checked from the link it reached, in bounded reads."""
    import db
    import tau_journal
    while replayer.last_seq is None or replayer.last_seq < through_seq:
        after = replayer.last_seq if replayer.last_seq is not None else replayer.first_seq - 1
        rows = db.journal_rows(after, through_seq, limit=LINK_CHUNK)
        if not rows:
            raise RuntimeError("the committed journal ended before the block's head")
        _check_chunk(rows, replayer.last_link if replayer.last_link is not None
                     else replayer.first_prev, after)
        journal = tau_journal.journal_from_rows(rows)
        entries = journal.entries()
        replayer.feed(entries, journal.fingerprints())
        with _live_lock:
            _live["fed"] = replayer.replayed
    if replayer.last_link != commit_head:
        raise RuntimeError("the kept replay does not end at the block's journal head")


def _live_full(view, commit, *, baseline, cwd=None, env=None, rules=()) -> dict:
    import tau_journal
    key = (view["first_seq"], view["first_prev"], commit.get("plan_id"))
    head_seq = int(view["head_seq"])
    with _live_lock:
        if _live["key"] != key:
            old = _live["replayer"]
            if old is not None and (_live["thread"] is None or not _live["thread"].is_alive()):
                old.dispose()
            _live.update(key=key, replayer=None, thread=None, error=None, fed=0,
                         of=head_seq - int(view["first_seq"]) + 1)
        thread, replayer, error = _live["thread"], _live["replayer"], _live["error"]
        if error is not None:
            _live.update(key=None, error=None)
            raise RuntimeError(f"the kept full replay failed: {error}")
        if replayer is None and thread is None:
            entries = tau_journal.journal_from_rows(list(rules)).entries() if rules else []

            def build():
                r = None
                try:
                    r = _Replayer(commit, entries, baseline=baseline, cwd=cwd, env=env)
                    r.first_seq = int(view["first_seq"])
                    r.first_prev = view["first_prev"]
                    _live_feed(r, head_seq, commit["journal_head"])
                    with _live_lock:
                        if _live["key"] == key:
                            _live["replayer"] = r
                            r = None
                except Exception as exc:  # noqa: BLE001
                    with _live_lock:
                        if _live["key"] == key:
                            _live["error"] = str(exc)[:200]
                finally:
                    if r is not None:
                        r.dispose()
            thread = threading.Thread(target=build, name="rules-view-full", daemon=True)
            _live["thread"] = thread
            thread.start()
    if replayer is None:
        with _live_lock:
            progress = {"entries_replayed": _live["fed"], "of": _live["of"]}
        raise LiveFullPending(
            f"a full replay of {progress['of']} entries is running in the background; "
            f"it is kept and fed each block's new entries after it; retry", progress)
    with _live_lock:
        if replayer.last_seq is not None and replayer.last_seq > head_seq:
            raise RuntimeError("the kept full replay is past this block; a block this far "
                               "down a long chain is answered by the rules-only replay only")
        _live_feed(replayer, head_seq, commit["journal_head"])
        got = replayer.result(commit, rules_only=False, first_seq=int(view["first_seq"]))
    got["running_spec"]["kept_full_replay"] = True
    return got


def _replay(rows, commit, *, baseline, cwd=None, env=None, rules_only=False,
            checked=False, first_seq=None, keep=False) -> dict:
    """Replay the slice in a fresh worker, verifying every entry replayed (see
    `_Replayer`).

    ``rules_only`` replays the RESET and REVISION entries and skips the STEP
    entries. Main refuses any rule text, user or governance, that reads another
    step, so the spec a rule leaves does not depend on the steps between rules.
    Every replayed revision's semantic fingerprint is still compared with the
    committed one, so if that ever stops holding the replay diverges, and the
    caller falls back to the full replay instead of answering.

    ``checked`` says `rows` came out of the link check (`_linked`): the rule
    entries alone, already tied to the block's journal head. Otherwise `rows` is
    the whole slice and its links are checked here. ``keep`` returns the live
    replayer with the answer instead of disposing it."""
    import tau_journal

    journal = tau_journal.journal_from_rows(rows)
    entries = journal.entries()
    if not checked:
        if not entries:
            raise RuntimeError("empty journal slice")
        # The slice starts at the last RESET (or at entry 1); its links are
        # checked from there to the head the block's commit record names.
        tau_journal.verify_entries(entries, start_prev=entries[0].prev,
                                   start_seq=entries[0].seq - 1)
        if entries[-1].link != commit["journal_head"]:
            raise RuntimeError("the slice does not end at the block's journal head")
    replayer = _Replayer(commit, entries, baseline=baseline, cwd=cwd, env=env)
    try:
        replayer.feed(entries, journal.fingerprints(), rules_only=rules_only)
        got = replayer.result(commit, rules_only=rules_only, first_seq=first_seq)
    except BaseException:
        replayer.dispose()
        raise
    if keep:
        return got, replayer
    replayer.dispose()
    return got


_ACCEPTED = ("ACCEPTED_CHANGED", "ACCEPTED_NOOP")


def _kept_inside(seq, shares) -> list:
    return [{"conjunct": c, "inside": unit}
            for unit, inside in sorted((shares or {}).items())
            for c, holder in sorted(inside.items()) if holder == seq]


def _status(seq, introduced, owner, slice_start, outcome=None, shares=None):
    if outcome is not None and outcome not in _ACCEPTED:
        return "refused"         # the engine's own verdict, recorded in the journal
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
    # A conjunct the engine keeps inside an alternative still applies where the
    # later rule's guard is off: the rule is partly displaced, not displaced.
    return "partially_displaced" if kept or _kept_inside(seq, shares) else "displaced"


def _norm(text) -> str:
    return " ".join(str(text or "").split())


def _credit_same_text(revisions, replayed) -> None:
    """One exact text, sent more than once, and the units a RESET re-applied.

    Main stores each exact text once, at its first position, and a governance
    activation re-initializes the evaluator from those units, in first-sent
    order, with no sender. So the earliest accepted rule with a text holds it:
    every later rule with the same text, from any account, reads
    `same_text_as` that rule, and the holder lists them under `also_sent_by`.
    After the last RESET, the holder of each unit it re-applied reads the
    status of that unit (`in_force`, `partially_displaced`, `displaced`,
    `no_change`), with what the unit owns now and what removed the rest, and
    `held_since_reset` names the RESET. Nothing is matched by streams."""
    first = {}
    for r in sorted((r for r in revisions if r.get("rule_text") and r.get("outcome") in _ACCEPTED),
                    key=lambda r: r["journal_seq"]):
        key = _norm(r["rule_text"])
        holder = first.get(key)
        if holder is None:
            first[key] = r
            continue
        r["same_text_as"] = {"journal_seq": holder["journal_seq"],
                             "submitter": holder.get("submitter"),
                             "tx_hash": holder.get("tx_hash")}
        holder.setdefault("also_sent_by", []).append(
            {"journal_seq": r["journal_seq"], "submitter": r.get("submitter"),
             "tx_hash": r.get("tx_hash")})
    start = replayed.get("slice_start")
    reset = next((r for r in revisions if r.get("outcome") == "RESET"
                  and r["journal_seq"] == start), None)
    if reset is None:
        return
    owner, shares = replayed.get("owner") or {}, replayed.get("shares") or {}
    unit_of, removed_by = replayed.get("unit_of") or {}, replayed.get("removed_by") or {}
    by_seq = {r["journal_seq"]: r for r in revisions}
    for text, intro in (replayed.get("unit_intro") or {}).items():
        holder = first.get(text)
        if holder is None or holder["journal_seq"] >= start:
            continue
        owns = [c for c in intro if owner.get(c) == start and unit_of.get(c) == text]
        inside = [{"conjunct": c, "inside": unit} for unit, kept in sorted(shares.items())
                  for c, h in sorted(kept.items()) if h == start and c in intro]
        if not intro:
            status = "no_change"
        elif len(owns) == len(intro):
            status = "in_force"
        else:
            status = "partially_displaced" if owns or inside else "displaced"
        gone = sorted({removed_by[c] for c in intro if c not in owns and c in removed_by
                       and removed_by[c] != start})
        by_unit = sorted({(replayed.get("removed_unit") or {}).get(c) for c in intro
                          if c not in owns and removed_by.get(c) == start} - {None})
        holder.update({
            "status": status, "owns": owns, "kept_inside": inside,
            "displaced_by": [{"journal_seq": s, "tx_hash": (by_seq.get(s) or {}).get("tx_hash"),
                              "block_hash": (by_seq.get(s) or {}).get("block_hash")}
                             for s in gone] + [
                {"journal_seq": first[u]["journal_seq"], "tx_hash": first[u].get("tx_hash"),
                 "block_hash": first[u].get("block_hash"), "in_reset": start}
                for u in by_unit if u in first and u != text],
            "held_since_reset": {"journal_seq": start, "block_hash": reset.get("block_hash")},
        })


def _carriers(tip) -> list:
    """The transactions of one block whose operation 0 is a shared-spec rule (an
    o5 clause never enters the shared spec), in block order. A block does not
    change under its hash, so the list is kept and the block is parsed once."""
    import db
    try:
        from consensus.admission import counts_toward_shared_budget
    except Exception:  # pragma: no cover
        counts_toward_shared_budget = lambda text: True
    with _cache_lock:
        kept = _carriers_cache.get(tip)
        if kept is not None:
            _carriers_cache.move_to_end(tip)
            return kept
    block = db.get_block_by_hash(tip) or {}
    carriers = carriers_of(block, counts_toward_shared_budget)
    if block:
        with _cache_lock:
            _carriers_cache[tip] = carriers
            while len(_carriers_cache) > _CARRIERS_MAX:
                _carriers_cache.popitem(last=False)
    return carriers


def carriers_of(block, counts_toward_shared_budget=None) -> list:
    """A block's transactions whose operation 0 is a shared-spec rule, in block
    order, from the block itself (a dict as `Block.to_dict` gives it)."""
    if counts_toward_shared_budget is None:
        try:
            from consensus.admission import counts_toward_shared_budget
        except Exception:  # pragma: no cover
            counts_toward_shared_budget = lambda text: True
    txs, ids = (block or {}).get("transactions") or [], (block or {}).get("tx_ids") or []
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
                carriers.append({"index": index, "text": _norm(text), "raw": text,
                                 "sender": tx.get("sender_pubkey"),
                                 "tx_hash": ids[index] if index < len(ids) else None})
    return carriers


def _attribute(revisions, genesis_hash, carrier_blocks=()) -> list:
    """Tie each journal REVISION to the transaction that carried it, and return
    the rule transactions of those blocks that have no journal entry.
    `carrier_blocks` adds the canonical blocks recorded as carrying a rule
    transaction, so a block in which no rule was taken is read too.

    From canonical data only. A block's transactions whose operation 0 is a
    shared-spec rule are its carriers (an o5 clause never enters the shared
    spec). The journal's REVISIONs for the block are aligned with the carriers
    in order, text for text. A carrier may have no entry: apply rejects a
    transaction and goes on, so a block of another builder can carry a rule that
    was rejected before the engine was asked (fee, sequence, budget, a text the
    engine cannot read). Those are returned as ``not_taken``.

    An entry with no carrier is ``unmatched``. Where a carrier without an entry
    has the same text as a matched one of the same block, which of the two the
    engine took cannot be told from the block alone: both are ``ambiguous``.
    """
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
    not_taken = []
    for tip in (carrier_blocks or ()):
        by_tip.setdefault(tip, [])
    for tip, revs in by_tip.items():
        carriers = _carriers(tip)
        pos, matched = 0, {}
        for r in revs:
            want = _norm(r["rule_text"])
            at = next((k for k in range(pos, len(carriers)) if carriers[k]["text"] == want), None)
            if at is None:
                r.update({"submitter": None, "tx_hash": None, "attribution": "unmatched"})
                continue
            matched[at] = r
            pos = at + 1
        left = [k for k in range(len(carriers)) if k not in matched]
        doubtful = {carriers[k]["text"] for k in left} & {carriers[k]["text"] for k in matched}
        for k, r in matched.items():
            c = carriers[k]
            r.update({"submitter": c["sender"], "tx_index": c["index"],
                      "tx_hash": c["tx_hash"],
                      "attribution": "ambiguous" if c["text"] in doubtful else "block_position"})
        for k in left:
            c = carriers[k]
            not_taken.append({
                "block_hash": tip, "tx_index": c["index"], "tx_hash": c["tx_hash"],
                "submitter": c["sender"],
                "rule_text": c["raw"], "rule_sha256": _sha(c["raw"]),
                "status": "not_taken",
                "attribution": "ambiguous" if c["text"] in doubtful else "block_position",
            })
    return not_taken


def _change(clause_for, address, kind, scope) -> dict:
    """What a change of `kind` to `scope` (the part, or the chain for kinds 4+)
    needs, from main's own `rule_change_judges` and `escape_delay`, so the view
    never re-states main's rules:

    - ``approval``: every rule in ``judged_by`` must allow it;
    - ``wait``: nothing judges it, it runs after the delay and can be cancelled;
    - ``immediate``: the account has no authority rule at all.

    ``releases_after_blocks`` is when it runs without approvals ("never", or
    null when it runs at once)."""
    import tau_defs
    from consensus import sender_policy
    choice = sender_policy.rule_change_judges(clause_for, address, kind, scope)
    needs = {sender_policy.JUDGE_PRESENT: "approval", sender_policy.JUDGE_WAIT: "wait",
             sender_policy.JUDGE_NONE: "immediate"}.get(choice.status, "invalid")
    after = None
    if needs in ("approval", "wait"):
        blocks = sender_policy.escape_delay(clause_for, address, kind, scope)
        after = tau_defs.ESCAPE_NEVER if blocks is None else int(blocks)
    return {"needs": needs,
            "judged_by": [{"chain": j.chain, "level": j.level, "name": j.name}
                          for j in choice.judges],
            "releases_after_blocks": after}


def _account_rules(address, clauses) -> dict:
    """The account's own rules, from the registry at one block: its policy
    parts, the authority chain of the account and of each part, each with what a
    change to it needs, and what filling an empty part needs."""
    import tau_defs
    from consensus import sender_policy
    from consensus.rule_offers import clause_comparison_count
    mine = {int(stream): body or "" for (acceptor, stream), body in clauses.items()
            if acceptor == address}

    def clause_for(who, stream):
        return mine.get(int(stream)) if who == address else None

    def item(stream):
        return {"stream": stream, "body": mine[stream], "sha256": _sha(mine[stream])}

    set_policy = tau_defs.RULE_CHANGE_KIND_SET_POLICY
    parts, chains, other = {}, {}, []
    for stream in sorted(mine):
        part, slot = tau_defs.policy_part(stream), tau_defs.authority_slot(stream)
        if part is not None:
            parts[part] = {"part": part, **item(stream),
                           "change": _change(clause_for, address, set_policy, part)}
        elif slot is not None:
            chain, level = slot
            chains.setdefault(chain, {})[level] = {
                "level": level, "name": sender_policy.rule_name(chain, level), **item(stream),
                "change": _change(clause_for, address, tau_defs.authority_kind("set", level),
                                  chain)}
        elif not tau_defs.is_setting_index(stream):
            other.append(item(stream))
    # Every part with neither a rule nor a chain answers alike.
    empty = [p for p in range(tau_defs.DEFAULT_POLICY_PART, tau_defs.MAX_POLICY_PARTS + 1)
             if p not in parts and p not in chains]
    return {
        "policy_parts": [parts[p] for p in sorted(parts)],
        "authority_chains": [
            {"chain": chain, "judges": ("every policy part, beside its own chain"
                                        if chain == tau_defs.ACCOUNT_CHAIN
                                        else f"policy part {chain}"),
             "rules": [chains[chain][level] for level in sorted(chains[chain])]}
            for chain in sorted(chains)],
        "empty_parts": ({"parts": empty,
                         "change": _change(clause_for, address, set_policy, empty[0])}
                        if empty else {"parts": [], "change": None}),
        "comparisons": {"used": sum(clause_comparison_count(p["body"]) for p in parts.values()),
                        "limit": tau_defs.MAX_ACCOUNT_POLICY_COMPARISONS},
        "transfer_passes_when": "every policy part allows it",
        "other_clauses": other}


def _request_scope(row) -> dict:
    """A stored request names its part (kinds 1 to 3) or its chain (kinds 4+)
    in one column; the answer names which."""
    import tau_defs
    names_part = tau_defs.kind_target(row["kind"])[0] == 0
    return {**row, "part": row["part"] if names_part else None,
            "chain": None if names_part else row["part"]}


def state_in_header(block_hash) -> dict:
    """The parts a block's state hash is computed from, recorded after its
    commit, checked against the state hash in the block's header: the one value
    of the block every node agreed on. Returns ``{"ok": True, "consensus_rules",
    "application_rules", "mechanism"}`` or ``{"ok": False, "reason"}``. A record
    that does not reproduce the header is never used."""
    import db
    from consensus.state import compute_consensus_meta_hash, compute_consensus_state_hash
    block = db.get_block_by_hash(block_hash) or {}
    want = ((block.get("header") or {}).get("state_hash")) or ""
    if not want or set(want) == {"0"}:
        return {"ok": False, "reason": "the block's header carries no state hash"}
    parts = db.state_parts_at(block_hash)
    if parts is None:
        return {"ok": False, "reason": "the state parts of this block were not recorded "
                                       "on this node (recorded from its first commit or "
                                       "rebuild after the upgrade)"}
    cons, app, acc, meta = parts
    try:
        got = compute_consensus_state_hash(cons.encode("utf-8"), app.encode("utf-8"), acc,
                                           compute_consensus_meta_hash(**meta))
    except Exception as exc:
        return {"ok": False, "reason": f"the recorded state parts do not compute: {exc}"}
    if got != want:
        return {"ok": False, "reason": "the recorded state parts do not reproduce the "
                                       "block header's state hash"}
    return {"ok": True, "state_hash": want, "consensus_rules": cons, "application_rules": app,
            "mechanism": dict(meta.get("mechanism_specific_metadata") or {})}


def _reset_against_header(revisions, slice_start) -> dict:
    """The units the last RESET re-applied, against the rules the activation
    block's header commits to. Main builds those units from the block's
    consensus and application rules (`restore_plan_for`), and both texts are
    parts of its state hash. So the RESET the replay starts from is checked
    against the header, not only against the journal's own links."""
    reset = next((r for r in revisions if r.get("outcome") == "RESET"
                  and r["journal_seq"] == slice_start), None)
    if reset is None:
        return {"checked": False, "why": "the slice does not start at a RESET"}
    header = state_in_header(reset.get("block_hash"))
    if not header["ok"]:
        return {"checked": False, "why": header["reason"]}
    import chain_state
    want = [u["text"] for u in chain_state.restore_plan_for(header["consensus_rules"],
                                                            header["application_rules"])]
    if want != list(reset.get("reinitialized_from") or []):
        return {"ok": False, "reason": "the RESET's units are not the ones the activation "
                                       "block's state hash commits to"}
    return {"ok": True, "checked": True, "block_hash": reset.get("block_hash"),
            "against": "the stored rules bound into the block header's state_hash "
            + header["state_hash"]}


def _registry(address, block_hash, height=None) -> dict:
    """The account's own rules outside the shared spec: its policy parts and its
    authority chains, with the rules that judge a change to each and its delay.

    At the tip: the committed registry itself, the account's clauses read by
    key, with the root recorded when the head was committed. At an earlier
    block: the changes recorded at each commit are folded up to that block, the
    root is recomputed with main's own ClauseRegistry, and it must equal the
    root recorded when that block was committed. No transaction is re-read and
    no rule of the registry is re-implemented; if the fold does not reproduce
    the root, or a commit could not record its changes, the part says it is not
    available.
    """
    import db
    from consensus.clause_registry import ClauseRegistry
    head = (db.get_canonical_head_block() or {}).get("block_hash")
    if head != block_hash:
        if height is None:
            return {"available": False, "reason": "no height for the block"}
        clauses, recorded, gap = db.clause_registry_at(block_hash, height)
        if recorded is None:
            return {"available": False,
                    "reason": "no registry root was recorded for this block"}
        if gap is not None and gap <= int(height):
            return {"available": False,
                    "reason": f"the registry changes of block {gap} were not recorded"}
        computed = ClauseRegistry(clauses).root().hex()
        if computed != recorded:
            return {"available": False,
                    "reason": "the recorded changes do not fold to the root recorded "
                              "for this block"}
        # The root is bound into the block's state hash (the consensus meta's
        # `rule_clauses_root`, present once the offer book is not empty). The
        # fold must reproduce the root the header commits to.
        header = state_in_header(block_hash)
        if not header["ok"]:
            return {"available": False, "reason": header["reason"]}
        bound = header["mechanism"].get("rule_clauses_root", "")
        if (bound or clauses) and computed != bound:
            return {"available": False,
                    "reason": "the folded registry is not the one the block's state hash "
                              "commits to"}
        return {"available": True, "as_of_block": block_hash, "source": "folded",
                "root": computed, "checked_against": "the block header's state_hash "
                + header["state_hash"],
                **_account_rules(address, clauses),
                "rule_change_requests": None,
                "note": "folded from the changes recorded at each commit; its root is the "
                        "rule_clauses_root bound into the block header's state hash; "
                        "rule-change requests are answered at the tip only"}
    # The account's rows, by key: the read does not grow with the registry.
    clauses, recorded = db.account_rule_clauses(address, head)
    if (db.get_canonical_head_block() or {}).get("block_hash") != head:
        return {"available": False, "reason": "the tip moved during the read; retry"}
    try:
        requests = [_request_scope(r) for r in db.account_rule_change_requests(address)]
    except Exception:
        requests = None
    return {"available": True, "as_of_block": head, "source": "committed registry",
            "root": recorded, **_account_rules(address, clauses),
            "rule_change_requests": requests,
            "note": "root is the registry root recorded when this block was committed "
                    "(null on a node that committed it before it recorded roots); "
                    "failure_reason of a request is node-local"}


def _committed_head():
    """The last committed head: main's own answer, which stays the same head
    while a rebuild runs."""
    try:
        import chain_state
        head = chain_state.get_committed_head_hash()
        if head:
            return head
    except Exception:
        pass
    import db
    return (db.get_canonical_head_block() or {}).get("block_hash")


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
    committed_head = _committed_head()
    ref_was_tip = ref is None or ref == committed_head
    if ref is None:
        ref = committed_head
        if not ref:
            return {"status": VIEW_UNAVAILABLE, "reason": "no committed head"}
    view = db.committed_view_at(ref)
    status = view.get("status")
    if status != "ok" and ref_was_tip:
        # A replay never deletes the stored records: they stay the last
        # committed head's until one transaction swaps the replay in. Between
        # that swap and main publishing the new head to memory, the head main
        # still names is off the new chain: ask again.
        return {"status": VIEW_UNAVAILABLE, "retry": True,
                "reason": "the last committed head has no commit record: the node is "
                          "switching to a replayed chain, or the records are absent",
                "block_hash": committed_head}
    if status in ("unknown_block", "not_canonical"):
        return {k: view[k] for k in ("status", "block_hash", "height", "head_height")
                if k in view}
    if status != "ok":
        return {"status": VIEW_UNAVAILABLE,
                "reason": view.get("reason") or "the block has no commit record",
                **{k: view[k] for k in ("block_hash", "height") if k in view}}
    commit = view["commit"]
    where = {"block_hash": view["block_hash"], "height": view["height"]}
    in_slice = int(view["head_seq"]) - int(view["first_seq"]) + 1
    try:
        rules, links = _linked(view)
    except Exception as exc:
        return {"status": VIEW_UNAVAILABLE,
                "reason": f"the committed journal did not verify: {str(exc)[:160]}", **where}
    if not full and (links["over"] or len(rules) > RULES_REPLAY_MAX_ENTRIES):
        return {"status": VIEW_UNAVAILABLE,
                "reason": f"more than {RULES_REPLAY_MAX_ENTRIES} rule entries since the last "
                          f"re-initialization: over the bound a replay runs", **where}

    # A rules-only replay is decided by the rule entries alone, so it is kept by
    # the last of them: a block that added steps and no rule is answered from
    # the replay already made, once its links are checked and its commit record
    # carries the spec revision that replay reached. A replay of every entry is
    # kept by the head it ran to; the head entry's own block is part of the key
    # because a rebuilt journal can repeat content under new blocks.
    last = rules[-1] if rules else {}
    by_rules = ("rules", view["first_seq"], view["first_prev"], last.get("seq"), last.get("link"))
    by_head = ("full" if full else "every", commit["journal_head"], view["head_seq"],
               view.get("head_tip"))

    def same_revision(got):
        want = commit.get("spec_revision")
        return want is None or got["running_spec"].get("spec_revision") is None or \
            int(got["running_spec"]["spec_revision"]) == int(want)

    basis_failed = None
    with _cache_lock:
        replayed = _cache.get(by_head)
        key = by_head
        if replayed is None and not full:
            replayed = _cache.get(by_rules)
            key = by_rules
            if replayed is not None and not same_revision(replayed):
                basis_failed = (f"the block's spec_revision {commit.get('spec_revision')} is not "
                                f"the one its rule entries alone give "
                                f"({replayed['running_spec'].get('spec_revision')})")
                replayed = None
        if replayed is not None:
            _cache.move_to_end(key)
    cached = replayed is not None
    if replayed is None:
        baseline = baseline or tau_authority.program_baseline()

        def every_entry(why=None):
            if in_slice > FULL_REPLAY_MAX_ENTRIES:
                # Too long to replay inside one answer: the kept full replay,
                # fed only the entries committed since it last ran.
                got = _live_full(view, commit, baseline=baseline, cwd=cwd, env=env,
                                 rules=rules)
                if why is not None:
                    got["running_spec"]["rules_only_failed"] = str(why)[:200]
                return got
            rows = db.journal_rows(int(view["first_seq"]) - 1, view["head_seq"])
            got = _replay(rows, commit, baseline=baseline, cwd=cwd, env=env)
            if why is not None:
                got["running_spec"]["rules_only_failed"] = str(why)[:200]
            return got
        try:
            with _replay_lock:
                key = by_head
                if full:
                    replayed = every_entry()
                elif basis_failed:
                    replayed = every_entry(basis_failed)
                else:
                    try:
                        replayed = _replay(rules, commit, baseline=baseline, cwd=cwd, env=env,
                                           rules_only=True, checked=True,
                                           first_seq=view["first_seq"])
                        key = by_rules
                    except Exception as fast_exc:
                        replayed = every_entry(fast_exc)
        except tau_speculation.WorkerLost as exc:
            # Node-local and operational: the view's own worker died or timed
            # out. It says nothing about the rules, so it is not an answer.
            return {"status": VIEW_UNAVAILABLE,
                    "reason": f"the view's worker was lost: {exc}", **where}
        except LiveFullPending as exc:
            return {"status": VIEW_UNAVAILABLE, "reason": str(exc), "retry": True,
                    "progress": exc.progress, **where}
        except Exception as exc:
            return {"status": VIEW_UNAVAILABLE,
                    "reason": f"replay of the committed journal failed: {exc}", **where}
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
    reset_check = _reset_against_header(revisions, replayed.get("slice_start"))
    if reset_check.get("ok") is False:
        return {"status": VIEW_UNAVAILABLE, "reason": reset_check["reason"], **where}
    carriers_scope = db.carrier_blocks_through(view["height"])
    not_taken = _attribute(revisions, db.get_genesis_hash() or None,
                           carriers_scope["blocks"])
    by_seq = {r["journal_seq"]: r for r in revisions}
    for r in revisions:
        if r.get("outcome") == "RESET":
            continue
        seq = r["journal_seq"]
        r["status"] = _status(seq, replayed["introduced"], replayed["owner"],
                              replayed["slice_start"], r.get("outcome"),
                              replayed.get("shares"))
        r["owns"] = [c for c, o in replayed["owner"].items() if o == seq]
        r["kept_inside"] = _kept_inside(seq, replayed.get("shares"))
        never = [d["conjunct"] for d in replayed.get("dead_inside") or [] if d["owner_seq"] == seq]
        if never:
            # Printed inside an alternative that the engine says never lets it bind.
            r["printed_but_never_binds"] = never
        r["displaced_by"] = [
            {"journal_seq": s, "tx_hash": (by_seq.get(s) or {}).get("tx_hash"),
             "block_hash": (by_seq.get(s) or {}).get("block_hash")}
            for s in replayed["lost"].get(seq, [])]
    _credit_same_text(revisions, replayed)
    # The engine's verdict per rule: does the running spec imply what it asked?
    spec_text = replayed["running_spec"].get("text") or ""
    implied = dict(replayed.get("implied") or {})
    listed = [r for r in list(revisions) + list(not_taken) if r.get("rule_text")]

    def unasked(text):
        said = implied.get(_norm(text))
        return said is None or (cached and said.get("value") is None
                                and str(said.get("reason", "")).startswith("not asked"))
    missing = [r["rule_text"] for r in listed if unasked(r["rule_text"])]
    if missing:
        implied.update(_implied_extra(spec_text, missing, baseline=baseline, cwd=cwd, env=env))
    for r in listed:
        r["implied"] = dict(implied.get(_norm(r["rule_text"]))
                            or {"value": None, "reason": "not asked"})
        r["enforced"] = _enforced(r)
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
            "links": {k: links[k] for k in ("entries_checked_now", "through_seq", "seconds")},
            "reset_units": reset_check,
            "not_taken_scope": {"blocks_read": len(carriers_scope["blocks"]),
                                "blocks_without_record": carriers_scope["unrecorded"]},
            "implied": "the engine's own verdict on `(running spec) -> (rule)` being "
                       "valid, asked in the worker that replayed; never a comparison "
                       "of texts",
        },
        "cached": cached,
        "running_spec": dict(replayed["running_spec"], time_point=commit.get("time_point")),
        "units": replayed["units"],
    }
    if address and address != "all":
        result["address"] = address
        result["revisions"] = [r for r in revisions if r.get("submitter") == address]
        result["not_taken"] = [r for r in not_taken if r.get("submitter") == address]
        result["registry"] = _registry(address, view["block_hash"], view["height"])
    else:
        result["revisions"] = revisions
        result["not_taken"] = not_taken
    result["limits"] = [
        "`status`, `owns` and `displaced_by` are read from the engine's text and say "
        "what became of the conjuncts a rule added; `implied` is the engine's verdict "
        "on whether the spec it runs implies the rule as sent. They differ: after "
        "o31 > 3 and o31 < 10, o31 = 5 leaves only o31 = 5, so the first two read "
        "`displaced` and `implied: true`",
        "`implied` is said of the formula the engine prints, not of what the "
        "evaluator does at one step: where the spec holds alternatives, a rule that "
        "follows from one of them only reads `implied: false`, with `kept_inside` "
        "naming where the engine keeps it",
        "`implied: null` carries its reason: no verdict from the engine, none within "
        f"{IMPLIED_TIMEOUT_S:g} s, or not asked in this answer (at most "
        f"{IMPLIED_MAX_QUESTIONS} questions and {IMPLIED_BUDGET_S:g} s together); a later "
        "answer asks what this one did not",
        "`refused` is the engine's recorded verdict on a rule it was asked to take; "
        "`not_taken` is a rule transaction in a canonical block with no journal entry "
        "(rejected before the engine was asked); the reason is in gettxstatus, node-locally",
        "a rule refused at admission never reaches a block and is not listed",
        "`kept_inside` names a rule's conjunct that the engine prints inside an "
        "alternative of a later unit; one the engine says can never bind there (its "
        "alternative never holds with its guard on) is named under "
        "`printed_but_never_binds` instead and keeps nothing of the rule",
        "the registry at an earlier block is folded from changes recorded at commit "
        "and checked against the rule-clause root that the block header's state_hash "
        "commits to; rule-change requests are answered at the tip only",
        "a rule whose normalized text an earlier accepted rule already sent holds no "
        "text of its own: it reads `same_text_as` the first sender, who carries "
        "`also_sent_by`; after a governance reset, each kept unit is credited to the "
        "account that sent it first",
        "`not_taken` reads every canonical block recorded as carrying a rule "
        "transaction; blocks committed before that record existed are counted in "
        "`verified.not_taken_scope.blocks_without_record`",
        "over the fast-replay bound, the full answer is served from a replay the node "
        "keeps and feeds only new entries; while it is first built the answer is "
        "VIEW_UNAVAILABLE with `retry: true` and its progress",
    ]
    return result


