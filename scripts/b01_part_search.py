#!/usr/bin/env python3
"""Bounty 01 (#34): what a part of a payment rule can cost, searched at the limits.

The node never builds a whole payment text.  It builds its parts: one small spec
per guard, one per leaf (payments_ref/form.py).  So the cost of any admitted
text is a sum over its parts, and the question "what is the dearest admitted
text" becomes "what is the dearest guard, and the dearest leaf".  Those are
small objects, and this script searches them: hand-made hostile shapes at the
screen's limits, random parts, then a hill climb that keeps mutating the
dearest ones.  Every part is built and stepped on the real engine through
main's policy worker.

    PYTHONPATH=<tau-lang>/build-Release/bindings/python/nanobind \
        python scripts/b01_part_search.py [--seed N] [--random N] [--rounds N] [--out FILE] [--state FILE]

Prints one JSON line per measured part and a summary.  A part that does not
build or step inside LIMIT seconds is reported as `over`, never dropped.

A single reading on a shared host carries the host's noise, so the search ends
with a second pass: the dearest parts of each kind are built again five times
and stepped five times on each of their fact sets, and the summary gives both
the largest single reading of the whole search and the largest median of that
second pass.  `--state FILE` keeps every measured part with its body, so an
interrupted search goes on where it stopped and `--summary-only` reads it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TAU_ENV", "test")

from payments_ref import band, form  # noqa: E402
from payments_ref.evaluator import PartEvaluator, PartFailure  # noqa: E402

LIMIT = 60.0
SCALARS_IN = [n for n, (_, w) in band.INPUTS.items() if w == band.SCALAR]
KEYS_IN = [n for n, (_, w) in band.INPUTS.items() if w == band.KEY]
TEXTS_IN = [n for n, (_, w) in band.INPUTS.items() if w == band.TEXT]
SCALARS_OUT = [n for n, (_, w) in band.OUTPUTS.items() if w == band.SCALAR]
KEYS_OUT = [n for n, (_, w) in band.OUTPUTS.items() if w == band.KEY]
TEXTS_OUT = [n for n, (_, w) in band.OUTPUTS.items() if w == band.TEXT]
CONSTS = [0, 1, 2, 3, 86400, 10000, 9000, (1 << 24) - 1, 1 << 32, 1 << 63, (1 << 64) - 1]
CMPS = ["=", "!=", "<", "<=", ">", ">="]


def atom(rng, width=band.SCALAR):
    if width == band.SCALAR:
        return band.i(rng.choice(SCALARS_IN)) if rng.random() < 0.8 else band.c(rng.choice(CONSTS))
    pool = KEYS_IN if width == band.KEY else TEXTS_IN
    if rng.random() < 0.85:
        return band.i(rng.choice(pool))
    return band.c(rng.choice([0, 1, (1 << width) - 1, rng.getrandbits(width)]), width)


def guard_term(rng):
    if rng.random() < 0.5:
        return atom(rng)
    return "%s %s %s" % (atom(rng), rng.choice("+-"), atom(rng))


def literal(rng, hostile=False):
    roll = rng.random()
    if roll < 0.25:
        width = rng.choice([band.KEY, band.TEXT])
        a = atom(rng, width)
        b = a if hostile and rng.random() < 0.5 else atom(rng, width)
        text = "%s %s %s" % (a, rng.choice(["=", "!="]), b)
    else:
        a = guard_term(rng)
        b = a if hostile and rng.random() < 0.4 else guard_term(rng)
        text = "%s %s %s" % (a, rng.choice(CMPS), b)
    return ("!(%s)" if rng.random() < 0.3 else "(%s)") % text


def guard(rng, comparisons=None, hostile=False):
    """A guard as a structure: alternatives, each a list of literals."""
    total = comparisons or rng.randint(1, form.MAX_GUARD_COMPARISONS)
    alternatives, left = [], total
    while left:
        take = rng.randint(1, left)
        alternatives.append([literal(rng, hostile) for _ in range(take)])
        left -= take
    return alternatives


def render_guard(alternatives):
    joined = [" && ".join(a) for a in alternatives]
    return joined[0] if len(joined) == 1 else " || ".join("(%s)" % j for j in joined)


def expr(rng, ops):
    if ops == 0:
        return atom(rng)
    left = rng.randint(0, ops - 1)
    return "(%s %s %s)" % (expr(rng, left), rng.choice("+-*/"), expr(rng, ops - 1 - left))


def leaf(rng, assignments=None, heavy=False):
    """A leaf as a structure: a list of assignments."""
    count = assignments or rng.randint(1, form.MAX_LEAF_ASSIGNMENTS)
    outs = rng.sample(SCALARS_OUT + KEYS_OUT + TEXTS_OUT, count)
    parts, muldiv = [], 0
    for n in outs:
        width = band.OUTPUTS[n][1]
        if width != band.SCALAR:
            parts.append("%s = %s" % (band.o(n), atom(rng, width)))
            continue
        for _ in range(20):
            e = expr(rng, rng.randint(2 if heavy else 0, form.MAX_ASSIGN_OPS))
            cost = e.count("*") + e.count("/")
            if muldiv + cost <= form.MAX_LEAF_MULDIV:
                muldiv += cost
                break
        else:
            e = atom(rng)
        parts.append("%s = %s" % (band.o(n), e))
    return parts


def render(kind, struct):
    return render_guard(struct) if kind == "guard" else " && ".join(struct)


def hostile_guards():
    """Shapes aimed at the engine: the limits, tautologies, wide keys, chains."""
    i, c = band.i, band.c
    s = [i(n) for n in SCALARS_IN]
    k = [i(n) for n in KEYS_IN]
    lit = lambda a, op, b: "(%s %s %s)" % (a, op, b)
    return {
        "8 key equalities, all or": [[lit(k[n % 5], "=", k[(n + 1) % 5])] for n in range(8)],
        "8 key equalities, all and": [[lit(k[n % 5], "=", k[(n + 1) % 5]) for n in range(8)]],
        "8 key inequalities, 4 pairs": [[lit(k[n % 5], "!=", k[(n + 2) % 5]), lit(k[(n + 1) % 5], "!=", k[(n + 3) % 5])] for n in range(4)],
        "8 tautologies x != x, or": [[lit(s[n], "!=", s[n])] for n in range(8)],
        "8 tautologies x >= x, and": [[lit(s[n], ">=", s[n]) for n in range(8)]],
        "8 contradictions x > x, or": [[lit(s[n], ">", s[n])] for n in range(8)],
        "a chain a<b<c...": [[lit(s[n], "<", s[n + 1]) for n in range(8)]],
        "a cycle a<b<...<a": [[lit(s[n], "<", s[(n + 1) % 8]) for n in range(8)]],
        "16 additions": [[lit("%s + %s" % (s[n], s[n + 1]), "<=", "%s + %s" % (s[n + 2], s[n + 3])) for n in range(8)]],
        "16 subtractions, or": [[lit("%s - %s" % (s[n], s[n + 1]), ">", "%s - %s" % (s[n + 2], s[n + 3]))] for n in range(8)],
        "wrap: x + max < x": [[lit("%s + %s" % (s[n], c((1 << 64) - 1)), "<", s[n])] for n in range(8)],
        "one stream 8 times": [[lit(s[1], op, c(v)) for op, v in zip(CMPS + ["<", ">"], [5, 6, 7, 8, 9, 10, 1 << 63, 3])]],
        "negated, alternating": [["!" + lit(s[n], "=", s[n + 4]), "!" + lit(s[n + 1], "<", s[n + 5])] for n in range(4)],
        "4 pairs or, same streams": [[lit(s[0], "<", s[1]), lit(s[0], ">", s[1])] for _ in range(4)],
        "x - y = y - x": [[lit("%s - %s" % (s[n], s[n + 1]), "=", "%s - %s" % (s[n + 1], s[n])) for n in range(8)]],
        "x != x or y != y, tautologies with a pair": [[lit(s[n], "!=", s[n]), lit(s[n + 1], ">", s[n + 1])] for n in range(4)],
        "8 sums against sums, one shared stream": [[lit("%s + %s" % (s[0], s[n + 1]), "<=", "%s - %s" % (s[0], s[n + 2])) for n in range(8)]],
        "8 negated sums, all or": [["!" + lit("%s + %s" % (s[n], s[n + 1]), "<", "%s - %s" % (s[n + 2], s[n + 3]))] for n in range(8)],
        "3 keys, 2 texts, 3 sums": [[lit(k[0], "=", k[1]), lit(k[2], "!=", k[3]), lit(k[4], "=", k[0]),
                                     lit(band.i(430), "!=", band.i(431)), lit(band.i(431), "=", c(0, band.TEXT)),
                                     lit("%s + %s" % (s[0], s[1]), "<", s[2]), lit("%s - %s" % (s[3], s[4]), ">=", s[5]),
                                     lit("%s + %s" % (s[6], s[7]), "!=", "%s + %s" % (s[8], s[9]))]],
        "constants at the top of the width": [[lit("%s + %s" % (s[n], c((1 << 64) - 1)), "<=", "%s - %s" % (s[n + 1], c(1 << 63))) for n in range(8)]],
        "equalities of sums, 4 pairs or": [[lit("%s + %s" % (s[n], s[n + 4]), "=", "%s + %s" % (s[n + 4], s[n])),
                                            lit("%s - %s" % (s[n], s[n + 4]), "!=", "%s - %s" % (s[n + 4], s[n]))] for n in range(4)],
    }


def hostile_leaves():
    i, c, o = band.i, band.c, band.o
    s = [i(n) for n in SCALARS_IN]
    so = SCALARS_OUT
    return {
        "nested * / chains": ["%s = (((%s * %s) / %s) * %s)" % (o(so[n]), s[n], s[n + 1], s[n + 2], s[n + 3]) for n in range(2)]
                             + ["%s = ((%s * %s) / %s)" % (o(so[2]), s[0], s[4], s[5])],
        "8 products of two inputs": ["%s = (%s * %s)" % (o(so[n]), s[n], s[n + 1]) for n in range(8)],
        "8 divisions by an input": ["%s = (%s / %s)" % (o(so[n]), s[n], s[n + 1]) for n in range(8)],
        "8 divisions by zero": ["%s = (%s / %s)" % (o(so[n]), s[n], c(0)) for n in range(8)],
        "x * x four deep": ["%s = ((((%s * %s) * %s) * %s) * %s)" % (o(so[0]), s[0], s[0], s[0], s[0], s[0])],
        "(a*b)/(c*d) twice": ["%s = ((%s * %s) / (%s * %s))" % (o(so[n]), s[n], s[n + 1], s[n + 2], s[n + 3]) for n in range(2)],
        "16 outputs, 4 ops each, linear": [
            "%s = ((((%s + %s) - %s) + %s) - %s)" % (o(n), s[j % 10], s[(j + 1) % 10], s[(j + 2) % 10], s[(j + 3) % 10], s[(j + 4) % 10])
            for j, n in enumerate(so[:16])],
        "16 outputs with every key and text": (
            ["%s = %s" % (o(n), i(KEYS_IN[j % len(KEYS_IN)])) for j, n in enumerate(KEYS_OUT)]
            + ["%s = %s" % (o(n), i(TEXTS_IN[j % 2])) for j, n in enumerate(TEXTS_OUT)]
            + ["%s = (%s + %s)" % (o(n), s[j % 10], s[(j + 3) % 10]) for j, n in enumerate(so[:16 - len(KEYS_OUT) - len(TEXTS_OUT)])]),
        "one output = the same input 5 times": ["%s = ((((%s - %s) + %s) - %s) + %s)" % (o(so[0]), s[0], s[0], s[0], s[0], s[0])],
        "8 muldiv on max constants": ["%s = ((%s * %s) / %s)" % (o(so[n]), s[n], c((1 << 64) - 1), c((1 << 63) + 1)) for n in range(4)],
        "8 muldiv, each (a*b)/c, 4 outputs": ["%s = ((%s * %s) / %s)" % (o(so[n]), s[n], s[n + 1], s[n + 2]) for n in range(4)],
        "a/(b/(c/(d/e))) twice": ["%s = (%s / (%s / (%s / (%s / %s))))" % (o(so[n]), s[n], s[n + 1], s[n + 2], s[n + 3], s[n + 4]) for n in range(2)],
        "x/x and (a*b)/(a*b)": ["%s = (%s / %s)" % (o(so[0]), s[0], s[0]), "%s = ((%s * %s) / (%s * %s))" % (o(so[1]), s[1], s[2], s[1], s[2]),
                                "%s = ((%s * %s) / (%s * %s))" % (o(so[2]), s[3], s[4], s[4], s[3])],
        "the same product in 8 outputs": ["%s = (%s * %s)" % (o(so[n]), s[0], s[1]) for n in range(8)],
        "16 outputs: 8 with one * or /, 8 with 4 sums": (
            ["%s = (%s %s %s)" % (o(so[n]), s[n], "*/"[n % 2], s[n + 1]) for n in range(8)]
            + ["%s = ((((%s + %s) - %s) + %s) - %s)" % (o(so[8 + n]), s[n], s[n + 1], s[n + 2], s[n + 3], s[n + 4]) for n in range(8)]),
        "8 products by the largest constant": ["%s = (%s * %s)" % (o(so[n]), s[n], c((1 << 64) - 1)) for n in range(8)],
        "(a-b)*(a-b)/(a+b) four times": ["%s = (((%s - %s) * (%s - %s)) / %s)" % (o(so[n]), s[n], s[n + 1], s[n], s[n + 1], s[n + 2]) for n in range(4)],
        "16 outputs: 2 of four nested * and /, 14 of four sums": (
            ["%s = ((((%s * %s) / %s) * %s) / %s)" % (o(so[n]), s[n], s[n + 1], s[n + 2], s[n + 3], s[n + 4]) for n in range(2)]
            + ["%s = ((((%s + %s) - %s) + %s) - %s)" % (o(so[2 + n]), s[n], s[n + 1], s[n + 2], s[n + 3], s[n + 4]) for n in range(14)]),
        "16 outputs, the same four-operator expression": [
            "%s = ((((%s + %s) - %s) + %s) - %s)" % (o(n), s[0], s[1], s[2], s[3], s[4]) for n in so[:16]],
        "16 outputs, right-nested": [
            "%s = (%s - (%s + (%s - (%s + %s))))" % (o(n), s[j % 10], s[(j + 1) % 10], s[(j + 2) % 10], s[(j + 3) % 10], s[(j + 4) % 10])
            for j, n in enumerate(so[:16])],
        "16 outputs, balanced, 8 products": [
            "%s = ((%s %s %s) + (%s - %s))" % (o(n), s[j % 10], "*" if j < 8 else "+", s[(j + 1) % 10], s[(j + 2) % 10], s[(j + 3) % 10])
            for j, n in enumerate(so[:16])],
        "16 outputs on the largest constants": [
            "%s = ((((%s + %s) - %s) + %s) - %s)" % (o(n), s[j % 10], c((1 << 64) - 1), c(1 << 63), s[(j + 1) % 10], c((1 << 64) - 2))
            for j, n in enumerate(so[:16])],
    }


def facts_sets(rng):
    zeros = {n: 0 for n in band.INPUTS}
    tops = {n: (1 << w) - 1 for n, (_, w) in band.INPUTS.items()}
    rand = {n: rng.getrandbits(w) for n, (_, w) in band.INPUTS.items()}
    small = {n: rng.randint(0, 5) for n in band.INPUTS}
    return [zeros, tops, rand, small]


WARM = "o499[t]:bv[64] = i400[t]:bv[64]"


def part_of(kind, body):
    return form.guard_part(body) if kind == "guard" else form.leaf_part(body)


def timed_steps(ev, part, facts_seed, salt="", repeats=1):
    """Milliseconds of a step on each of the part's four fact sets, `repeats` times."""
    readings = []
    for facts in facts_sets(random.Random(facts_seed)):
        fed = {"i%d" % n: str(v) for n, v in facts.items()}
        row = []
        for _ in range(repeats):
            started = time.monotonic()
            ev.part(part, fed, salt)
            row.append((time.monotonic() - started) * 1000)
        readings.append(row)
    return readings


def measure(ev, kind, name, struct, rng, stream, state=None):
    """Build the part in the worker, then step it on four fact sets."""
    body = render(kind, struct)
    part = part_of(kind, body)
    facts_seed = rng.getrandbits(48)
    row = {"kind": kind, "name": name, "bytes": len(part), "sha": hashlib.sha256(part.encode()).hexdigest()[:16]}
    try:
        if kind == "guard":
            form.screen("(%s) ? (%s = %s) : (%s = %s)" % (body, band.o(400), band.c(1), band.o(400), band.c(0)))
        else:
            form.screen(body)
    except form.NotAPaymentRule as exc:
        row["screen"] = str(exc)
    else:
        try:
            salt = ""
            for attempt in range(3):
                spawned = ev.spawns()
                build = ev.build(part, salt) * 1000
                steps = [r[0] for r in timed_steps(ev, part, facts_seed, salt)]
                if ev.spawns() == spawned:
                    break
                # The worker was replaced under this part: the first build of a new
                # process also pays the process's own start.  Warm it and measure again.
                ev.build(WARM, "warm%d" % ev.spawns())
                salt = "again%d" % attempt
            row["build_ms"] = round(build, 2)
            row["step_ms"] = round(max(steps), 2)
            row["step_median_ms"] = round(statistics.median(steps), 2)
        except PartFailure as exc:
            row["over"] = str(exc)[:160]
        except BaseException as exc:  # a lost or timed-out worker
            if isinstance(exc, KeyboardInterrupt):
                raise
            row["over"] = "%s: %s" % (type(exc).__name__, str(exc)[:160])
    print(json.dumps(row), file=stream, flush=True)
    full = dict(row, body=body, struct=struct, facts_seed=facts_seed)
    if state is not None:
        print(json.dumps(full), file=state, flush=True)
    return full


def confirm(ev, rows, kind, top, repeats=5):
    """The dearest parts again: `repeats` builds and `repeats` steps on each fact set."""
    done = [r for r in rows if r["kind"] == kind and "build_ms" in r and "step_ms" in r]
    picks = {}
    for r in sorted(done, key=lambda r: -r["build_ms"])[:top] + sorted(done, key=lambda r: -r["step_ms"])[:top]:
        picks.setdefault(r["sha"], r)
    out = []
    for r in picks.values():
        part = part_of(kind, r["body"])
        try:
            builds = [ev.build(part, "confirm%d" % n) * 1000 for n in range(repeats)]
            steps = timed_steps(ev, part, r["facts_seed"], "confirm0", repeats)
        except BaseException as exc:
            if isinstance(exc, KeyboardInterrupt):
                raise
            out.append({"name": r["name"], "sha": r["sha"], "over": "%s: %s" % (type(exc).__name__, str(exc)[:160]), "body": r["body"]})
            continue
        out.append({
            "name": r["name"], "sha": r["sha"], "bytes": r["bytes"],
            "first_reading": {"build_ms": r["build_ms"], "step_ms": r["step_ms"]},
            "build_ms": {"min": round(min(builds), 2), "median": round(statistics.median(builds), 2), "max": round(max(builds), 2)},
            "step_ms": {"median": round(max(statistics.median(s) for s in steps), 2),
                        "max": round(max(max(s) for s in steps), 2)},
            "body": r["body"],
        })
    return out


def mutate(rng, kind, struct):
    if kind == "guard":
        pieces = [lit for alt in struct for lit in alt]
        pieces[rng.randrange(len(pieces))] = literal(rng, hostile=True)
        if len(pieces) < form.MAX_GUARD_COMPARISONS and rng.random() < 0.5:
            pieces.insert(rng.randrange(len(pieces) + 1), literal(rng, hostile=True))
        cuts = sorted(rng.sample(range(1, len(pieces)), min(len(pieces) - 1, rng.randint(0, 4)))) if len(pieces) > 1 else []
        groups, last = [], 0
        for cut in cuts + [len(pieces)]:
            groups.append(pieces[last:cut])
            last = cut
        return groups
    assigns = list(struct)
    index = rng.randrange(len(assigns))
    out = assigns[index].split(" = ")[0]
    width = int(out.split("bv[")[1].rstrip("]"))
    others = " && ".join(a for j, a in enumerate(assigns) if j != index)
    budget = form.MAX_LEAF_MULDIV - others.count("*") - others.count(" / ")
    if width == band.SCALAR:
        for _ in range(30):
            e = expr(rng, rng.randint(1, form.MAX_ASSIGN_OPS))
            if e.count("*") + e.count("/") <= budget:
                assigns[index] = "%s = %s" % (out, e)
                break
    else:
        assigns[index] = "%s = %s" % (out, atom(rng, width))
    return assigns


def load_state(path):
    rows = []
    if path and os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass                                # a line cut by an interruption
    return rows


def summarise(ev, rows, args, seconds):
    summary = {"seconds": seconds, "seed": args.seed, "parts": len(rows),
               "limits": {"guard_comparisons": form.MAX_GUARD_COMPARISONS, "leaf_assignments": form.MAX_LEAF_ASSIGNMENTS,
                          "assignment_operators": form.MAX_ASSIGN_OPS, "leaf_muldiv": form.MAX_LEAF_MULDIV,
                          "cases": form.MAX_CASES}}
    for kind in ("guard", "leaf"):
        mine = [r for r in rows if r["kind"] == kind]
        done = [r for r in mine if "build_ms" in r and "step_ms" in r]
        over = [r for r in mine if "over" in r]
        refused = [r for r in mine if "screen" in r]
        builds = sorted(r["build_ms"] for r in done)
        steps = sorted(r["step_ms"] for r in done)
        again = confirm(ev, rows, kind, args.confirm)
        good = [c for c in again if "over" not in c]
        summary[kind] = {
            "measured": len(done), "over_%ds" % LIMIT: len(over), "outside_the_screen": len(refused),
            "single_readings": {
                "build_ms": {"median": builds[len(builds) // 2], "p99": builds[int(len(builds) * 0.99)], "max": builds[-1]},
                "step_ms": {"median": steps[len(steps) // 2], "p99": steps[int(len(steps) * 0.99)], "max": steps[-1]},
            },
            "dearest_again": {
                "parts": len(again), "builds_each": 5, "steps_each_fact_set": 5,
                "build_ms_largest_median": max(c["build_ms"]["median"] for c in good),
                "build_ms_largest_reading": max(c["build_ms"]["max"] for c in good),
                "step_ms_largest_median": max(c["step_ms"]["median"] for c in good),
                "step_ms_largest_reading": max(c["step_ms"]["max"] for c in good),
            },
            # A part outside the second pass read no more than this, once, in the search.
            "the_rest_read_at_most": {
                "build_ms": sorted((r["build_ms"] for r in done), reverse=True)[args.confirm:args.confirm + 1],
                "step_ms": sorted((r["step_ms"] for r in done), reverse=True)[args.confirm:args.confirm + 1]},
            "dearest_builds": [c["sha"] for c in sorted(good, key=lambda c: -c["build_ms"]["median"])[:5]],
            "dearest_steps": [c["sha"] for c in sorted(good, key=lambda c: -c["step_ms"]["median"])[:5]],
            "again": sorted(good, key=lambda c: -c["build_ms"]["median"]),
            "over": [{"name": r["name"], "sha": r["sha"], "why": r["over"], "body": r["body"]} for r in over][:10]
                    + [c for c in again if "over" in c],
        }
    g, l = summary["guard"], summary["leaf"]
    cases = form.MAX_CASES

    summary["bound_of_a_text"] = {
        "reading": "%d guards and %d leaves at the dearest of each kind; a step asks at most %d guards and one leaf"
                   % (cases, cases + 1, cases),
        "from_the_largest_medians": {
            "build_ms": round(cases * g["dearest_again"]["build_ms_largest_median"]
                              + (cases + 1) * l["dearest_again"]["build_ms_largest_median"], 1),
            "step_ms": round(cases * g["dearest_again"]["step_ms_largest_median"]
                             + l["dearest_again"]["step_ms_largest_median"], 1)},
        "from_the_largest_single_readings": {
            "build_ms": round(cases * max(g["single_readings"]["build_ms"]["max"], g["dearest_again"]["build_ms_largest_reading"])
                              + (cases + 1) * max(l["single_readings"]["build_ms"]["max"], l["dearest_again"]["build_ms_largest_reading"]), 1),
            "step_ms": round(cases * max(g["single_readings"]["step_ms"]["max"], g["dearest_again"]["step_ms_largest_reading"])
                             + max(l["single_readings"]["step_ms"]["max"], l["dearest_again"]["step_ms_largest_reading"]), 1)},
    }
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261216)
    ap.add_argument("--random", type=int, default=400, help="random parts of each kind")
    ap.add_argument("--rounds", type=int, default=12, help="hill-climb rounds")
    ap.add_argument("--keep", type=int, default=12, help="dearest parts kept per round")
    ap.add_argument("--children", type=int, default=6, help="mutations of each kept part")
    ap.add_argument("--confirm", type=int, default=24, help="dearest parts of each kind measured again")
    ap.add_argument("--out", default="")
    ap.add_argument("--state", default="", help="every measured part with its body; a search goes on from it")
    ap.add_argument("--summary-only", action="store_true", help="no new parts: the summary of --state")
    ap.add_argument("--export-parts", default="", help="write every part of --state here, one line each, without its body")
    args = ap.parse_args()
    rows = load_state(args.state)
    rng = random.Random(args.seed + len(rows))
    resumed = len(rows)
    stream = open(args.out, "a" if resumed else "w") if args.out else sys.stdout
    state = open(args.state, "a") if args.state and not args.summary_only else None
    # One worker for the whole search: nothing pinned, no recycling by count, so a
    # reading is never the first build of a new process (measure() checks).
    ev = PartEvaluator(cache_size=32, timeout=LIMIT, pin_build_seconds=1e9,
                       recycle_builds=10 ** 9, recycle_steps=10 ** 9)
    ev.build(WARM, "warm")
    started = time.time()
    have = {(r["kind"], r["name"]) for r in rows}
    if not args.summary_only:
        for name, body in hostile_guards().items():
            if ("guard", name) not in have:
                rows.append(measure(ev, "guard", name, body, rng, stream, state))
        for name, body in hostile_leaves().items():
            if ("leaf", name) not in have:
                rows.append(measure(ev, "leaf", name, body, rng, stream, state))
        for n in range(args.random):
            if ("guard", "random %d" % n) not in have:
                rows.append(measure(ev, "guard", "random %d" % n, guard(rng, hostile=n % 2 == 1), rng, stream, state))
            if ("leaf", "random %d" % n) not in have:
                rows.append(measure(ev, "leaf", "random %d" % n, leaf(rng, heavy=n % 2 == 1), rng, stream, state))
        climbed = [int(r["name"].split()[1]) for r in rows if r["name"].startswith("climb ")]
        first_round = max(climbed) if climbed else 0     # an interrupted round is done again
        for round_no in range(first_round, args.rounds):
            for kind in ("guard", "leaf"):
                done = [r for r in rows if r["kind"] == kind and "build_ms" in r and "step_ms" in r]
                by_build = sorted(done, key=lambda r: -r["build_ms"])[:args.keep]
                by_step = sorted(done, key=lambda r: -r["step_ms"])[:args.keep]
                seen = set()
                for parent in by_build + by_step:
                    if parent["sha"] in seen:
                        continue
                    seen.add(parent["sha"])
                    for child in range(args.children):
                        rows.append(measure(ev, kind, "climb %d of %s" % (round_no, parent["sha"][:8]),
                                            mutate(rng, kind, parent["struct"]), rng, stream, state))
    if args.export_parts:
        with open(args.export_parts, "w") as parts:
            for r in rows:
                print(json.dumps({k: v for k, v in r.items() if k not in ("body", "struct", "facts_seed")}), file=parts)
    summary = summarise(ev, rows, args, round(time.time() - started))
    summary["worker"] = {k: v for k, v in ev.stats().items() if k in ("builds", "steps", "spawns", "recycles", "rss_bytes")}
    summary["resumed_with_parts"] = resumed
    ev.close()
    print("SUMMARY " + json.dumps(summary, indent=1), file=stream, flush=True)


if __name__ == "__main__":
    main()
