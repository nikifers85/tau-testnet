"""Stepping a payment rule: its parts, on main's policy evaluator and the real engine.

The node never hands the engine the whole text.  It builds one small spec per
guard and one per leaf (`form.guard_part`, `form.leaf_part`), steps the guards
in order until one answers 1, and steps that case's leaf; if none does, the
last leaf.  Each part is `always ( part ).`, a pure function of the facts, kept
built by the hash of its body exactly as main keeps an o5 clause.

Because a guard reads inputs only and the leaves write the same outputs, the
result is the one result the whole text has as a Tau formula
(`whole_text_outputs` steps the whole text, for the tests that compare them).
"""
from __future__ import annotations

import os
import re
import time
from typing import Dict, Optional, Tuple

import tau_policy
from payments_ref import band, form

_WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "part_worker.py")
_VALUE = re.compile(r"^\{?\s*(?:#x([0-9a-fA-F]+)|#b([01]+)|(\d+))\s*\}?(?::bv\[\d+\])?$")


class PartFailure(RuntimeError):
    """The engine or its worker failed.  Never a rule's answer: a node that
    cannot evaluate a part gives no verdict on the block, as on main."""


def parse_value(raw) -> int:
    m = _VALUE.match(str(raw).strip())
    if m is None:
        raise PartFailure("unreadable engine value %r" % (raw,))
    if m.group(1) is not None:
        return int(m.group(1), 16)
    if m.group(2) is not None:
        return int(m.group(2), 2)
    return int(m.group(3))


class PartEvaluator:
    """Parts on one policy worker of main (`tau_policy.PolicyEvaluator`)."""

    def __init__(self, *, cache_size: int = 256, timeout: Optional[float] = 120.0, **kwargs):
        self._ev = tau_policy.PolicyEvaluator(
            pool="apply", cache_size=cache_size, worker=_WORKER, timeout=timeout, **kwargs)
        self.calls = 0            # engine steps asked
        self.builds = 0           # parts built (not found built)
        self.build_seconds = 0.0
        self.step_seconds = 0.0
        self._screened: Dict[str, form.Rule] = {}

    # --- one part --------------------------------------------------------------

    def part(self, body: str, facts: Dict[str, str], salt: str = "") -> Dict[str, int]:
        """One part stepped.  `salt` names a second built copy of the same body
        (measurements build a part more than once)."""
        started = time.monotonic()
        resp = self._ev._run(
            {"op": "step", "key": tau_policy.clause_key(body) + salt, "text": body, "inputs": facts},
            tau_policy._SESSION_DEFAULT)
        elapsed = time.monotonic() - started
        self.calls += 1
        if resp.get("built"):
            self.builds += 1
            self.build_seconds += float(resp.get("build_seconds") or 0.0)
            elapsed -= float(resp.get("build_seconds") or 0.0)
        self.step_seconds += max(elapsed, 0.0)
        if not resp.get("ok"):
            raise PartFailure("%s: %s" % (resp.get("phase"), str(resp.get("error"))[:300]))
        return {name: parse_value(value) for name, value in (resp.get("outputs") or {}).items()}

    def build(self, body: str, salt: str = "") -> float:
        """Build one part without stepping it; seconds spent (0 if it was built)."""
        resp = self._ev._run(
            {"op": "build", "key": tau_policy.clause_key(body) + salt, "text": body, "probe": False},
            tau_policy._SESSION_DEFAULT)
        if not resp.get("ok"):
            raise PartFailure("%s: %s" % (resp.get("phase"), str(resp.get("error"))[:300]))
        if resp.get("built"):
            self.builds += 1
            self.build_seconds += float(resp.get("build_seconds") or 0.0)
        return float(resp.get("build_seconds") or 0.0)

    def build_text(self, text: str) -> float:
        """Every part of a text built (a cold step does this); seconds spent."""
        return sum(self.build(part) for part in self.rule(text).parts)

    # --- one rule --------------------------------------------------------------

    def rule(self, text: str) -> form.Rule:
        if text not in self._screened:
            self._screened[text] = form.screen(text)
        return self._screened[text]

    def step(self, text: str, facts: Dict[int, int]) -> Tuple[Dict[int, int], int]:
        """(outputs by number, index of the leaf taken).  One result, always.

        One request to the worker: it steps the guard parts in order until one
        answers 1 and then that case's leaf part."""
        rule = self.rule(text)
        fed = {"i%d" % n: str(int(facts.get(n, 0))) for n in band.INPUTS}
        started = time.monotonic()
        resp = self._ev._run(
            {"op": "rule", "inputs": fed,
             "guards": [[tau_policy.clause_key(p), p] for p in rule.guard_parts],
             "leaves": [[tau_policy.clause_key(p), p] for p in rule.leaf_parts]},
            tau_policy._SESSION_DEFAULT)
        elapsed = time.monotonic() - started
        self.calls += int(resp.get("calls") or 0)
        self.builds += int(resp.get("built_parts") or 0)
        self.build_seconds += float(resp.get("build_seconds") or 0.0)
        self.step_seconds += max(elapsed - float(resp.get("build_seconds") or 0.0), 0.0)
        if not resp.get("ok"):
            raise PartFailure("%s: %s" % (resp.get("phase"), str(resp.get("error"))[:300]))
        outs = {name: parse_value(value) for name, value in resp["outputs"].items()}
        result = {}
        for n in rule.outputs:
            if "o%d" % n not in outs:
                raise PartFailure("the leaf left o%d without a value" % n)
            result[n] = outs["o%d" % n]
        return result, int(resp["taken"])

    def whole_text_outputs(self, text: str, facts: Dict[int, int]) -> Dict[int, int]:
        """The same step asked of the engine as ONE spec: the whole text."""
        rule = self.rule(text)
        fed = {"i%d" % n: str(int(facts.get(n, 0))) for n in band.INPUTS}
        outs = self.part(form.leaf_part(rule.text) if not rule.guards else
                         "(%s) && %s = %s" % (rule.text, band.o(band.ECHO), band.i(400)), fed)
        return {n: outs["o%d" % n] for n in rule.outputs}

    def stats(self) -> dict:
        return self._ev.stats()

    def spawns(self) -> int:
        """Worker processes started so far (a new one starts with nothing built)."""
        return self._ev.spawns

    def close(self) -> None:
        self._ev.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
