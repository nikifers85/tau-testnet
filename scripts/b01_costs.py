#!/usr/bin/env python3
"""Bounty 01 (#34): what the seven rule texts cost on the engine, part by part.

For each text: the build of every part (what a cold step costs), a warm step on
the test vectors, the engine calls of a step, and for comparison the build and
the step of the same text handed to the engine whole.  Then what a new worker
process costs before its first build, the worker's memory with a full hot list
of parts at the limits, the memory after many steps, and one block at the
budget.

    PYTHONPATH=<tau-lang>/build-Release/bindings/python/nanobind python scripts/b01_costs.py
"""
from __future__ import annotations

import json
import os
import random
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tests"))
sys.path.insert(0, HERE)
os.environ.setdefault("TAU_ENV", "test")

from payments_ref import band, form, machine, texts  # noqa: E402
from payments_ref.evaluator import PartEvaluator  # noqa: E402
import b01_part_search as search  # noqa: E402
import test_b01_design_native as cases  # noqa: E402

NEVER = dict(pin_build_seconds=1e9, recycle_builds=10 ** 9, recycle_steps=10 ** 9)
BLOCK_STEPS = machine.TX_STEPS_PER_BLOCK + machine.CLOCK_STEPS_PER_BLOCK


def fed(facts):
    return {"i%d" % n: str(int(facts.get(n, 0))) for n in band.INPUTS}


def rss_mb(ev):
    """The worker's resident memory now (not its peak), from /proc."""
    with open("/proc/%d/status" % ev._ev.worker_pid()) as status:
        for line in status:
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    return None


def warm(ev):
    ev.build(search.WARM, "warm")


def main():
    # --- a new worker process, before anything of a payment is built ---------
    starts = []
    for _ in range(3):
        with PartEvaluator(**NEVER) as ev:
            started = time.monotonic()
            first = ev.build(search.WARM, "first") * 1000
            wall = (time.monotonic() - started) * 1000
            second = ev.build(search.WARM, "second") * 1000
            starts.append((wall, first, second))
    print("WORKER " + json.dumps({
        "start_and_first_build_ms": round(statistics.median(s[0] for s in starts), 1),
        "of_which_the_first_build_ms": round(statistics.median(s[1] for s in starts), 1),
        "the_same_build_again_ms": round(statistics.median(s[2] for s in starts), 1),
    }), flush=True)

    # --- the seven texts -------------------------------------------------------
    for name, text in texts.ALL.items():
        rule = form.screen(text)
        with PartEvaluator(**NEVER) as ev:
            warm(ev)
            builds = [ev.build(part) * 1000 for part in rule.parts]
            steps, calls = [], []
            for _ in range(3):
                for named in cases.VECTORS:
                    facts = cases._facts(named)
                    before = ev.calls
                    started = time.monotonic()
                    ev.step(text, facts)
                    steps.append((time.monotonic() - started) * 1000)
                    calls.append(ev.calls - before)
            started = time.monotonic()
            for n in range(BLOCK_STEPS):
                ev.step(text, cases._facts(cases.VECTORS[n % len(cases.VECTORS)]))
            block = time.monotonic() - started
        with PartEvaluator(**NEVER) as ev:               # the same text as one spec
            warm(ev)
            whole = "(%s) && %s = %s" % (rule.text, band.o(band.ECHO), band.i(400)) if rule.guards \
                else form.leaf_part(rule.text)
            whole_build = ev.build(whole) * 1000
            whole_steps = []
            for named in cases.VECTORS:
                started = time.monotonic()
                ev.part(whole, fed(cases._facts(named)))
                whole_steps.append((time.monotonic() - started) * 1000)
        print(json.dumps({
            "text": name, "bytes": len(rule.text.encode()), "guards": len(rule.guards), "parts": len(rule.parts),
            "cold_step_builds_all_parts_ms": round(sum(builds), 1), "dearest_part_ms": round(max(builds), 1),
            "step_ms_median": round(statistics.median(steps), 1), "step_ms_max": round(max(steps), 1),
            "engine_calls_max": max(calls), "steps_of_a_block_s": round(block, 2),
            "whole_text_build_ms": round(whole_build, 1),
            "whole_text_step_ms_median": round(statistics.median(whole_steps), 1),
        }), flush=True)

    # --- memory: a full hot list of the dearest kind of part ----------------------
    full = machine.HOT_PARTS
    with PartEvaluator(cache_size=full + 64, **NEVER) as ev:
        warm(ev)
        idle = rss_mb(ev)
        count = 0
        for text in texts.ALL.values():
            for part in form.screen(text).parts:
                ev.build(part)
                count += 1
        mine = rss_mb(ev)
        rng = random.Random(7)
        started = time.monotonic()
        for extra in range(full):
            kind = "guard" if extra % 17 < 8 else "leaf"       # 8 guards and 9 leaves a text
            comparisons, assignments = form.MAX_GUARD_COMPARISONS, form.MAX_LEAF_ASSIGNMENTS
            struct = search.guard(rng, comparisons, hostile=True) if kind == "guard" \
                else search.leaf(rng, assignments, heavy=True)
            ev.build(search.part_of(kind, search.render(kind, struct)))
        seconds = time.monotonic() - started
        after = rss_mb(ev)
        live = ev.stats().get("live")
        print("MEMORY " + json.dumps({
            "worker_before_any_part_mb": idle,
            "parts_of_the_seven_texts": count, "with_the_seven_texts_built_mb": mine,
            "a_full_hot_list_at_the_limits": "%d parts, 8 guards to 9 leaves, every guard of %d comparisons, every leaf of %d outputs"
                                             % (full, form.MAX_GUARD_COMPARISONS, form.MAX_LEAF_ASSIGNMENTS),
            "with_a_full_hot_list_built_mb": after,
            "mb_per_part": round((after - mine) / full, 3),
            "seconds_to_build_them": round(seconds, 1), "live_interpreters": live,
        }), flush=True)

    # --- memory over steps: does a built part grow as it is stepped -----------------
    with PartEvaluator(**NEVER) as ev:
        warm(ev)
        ev.build_text(texts.ROUTE)
        facts = [cases._facts(named) for named in cases.VECTORS]
        for n in range(200):
            ev.step(texts.ROUTE, facts[n % len(facts)])
        before, calls = rss_mb(ev), ev.calls
        started = time.monotonic()
        for n in range(6000):
            ev.step(texts.ROUTE, facts[n % len(facts)])
        print("STEPS " + json.dumps({
            "text": "ROUTE", "rule_steps": 6000, "engine_steps": ev.calls - calls,
            "seconds": round(time.monotonic() - started, 1),
            "worker_mb_before": before, "worker_mb_after": rss_mb(ev),
        }), flush=True)

    # --- one block at the budget ----------------------------------------------------
    # 16 + 16 steps; two of them cold (the two texts that cost most to build), the rest hot.
    steps = BLOCK_STEPS
    cold = ["RENT", "ESCROW"][:machine.COLD_TX_STEPS_PER_BLOCK + machine.COLD_CLOCK_STEPS_PER_BLOCK]
    hot = [n for n in texts.ALL if n not in cold]
    with PartEvaluator(**NEVER) as ev:
        warm(ev)
        for name in hot:
            ev.build_text(texts.ALL[name])
        started = time.monotonic()
        for name in cold:
            ev.build_text(texts.ALL[name])
        built = time.monotonic() - started
        for n in range(steps):
            name = cold[n] if n < len(cold) else list(texts.ALL)[n % len(texts.ALL)]
            ev.step(texts.ALL[name], cases._facts(cases.VECTORS[n % len(cases.VECTORS)]))
        total = time.monotonic() - started
        started = time.monotonic()
        for n in range(steps):
            ev.step(texts.RENT, cases._facts(cases.VECTORS[n % len(cases.VECTORS)]))
        rent = time.monotonic() - started
    print("BLOCK " + json.dumps({
        "steps": steps, "cold_texts": cold, "their_builds_s": round(built, 2),
        "the_block_s": round(total, 2), "a_block_of_hot_steps_of_RENT_s": round(rent, 2),
    }), flush=True)

if __name__ == "__main__":
    main()
