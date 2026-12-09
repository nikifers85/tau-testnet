"""Bounty 01 (#34): the slowest rule text registration admits, found by search,
and what the engine's own uniqueness question costs. Pinned engine.

Registration admits: at most 4,096 bytes as sent, references to [t] only, the
streams of the map, at most 64 comparisons, at most 8 `*` or `/`, and the case
form (`closed` in tests/test_amendment4_rules_native.py). The node builds the
text with its closing case added, so that is what is measured here.

Five hand-made families are pushed to those limits (the byte limit binds first
for the wide forms), then 12 random texts are generated at the limits (fixed
seed). For each: build plus first step, a cached step (median of 5), and the
question "is there an input with two results?", which the form makes
unnecessary and which is asked here to check the form against the engine.
"""
import os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO); sys.path.insert(0, os.path.join(REPO, "tests"))
os.environ["TAU_ENV"] = "test"
import tau_policy
import test_amendment4_rules_native as t

LIMIT = 60
QUESTION_LIMIT = 30
I, O, c = t.I, t.O, t.c


def measure(name, text, **inputs):
    """Build + first step, cached step, and the engine's uniqueness answer."""
    ev = tau_policy.PolicyEvaluator(pool="payout", cache_size=8)
    row = {"family": name, "bytes": len(text)}
    try:
        t0 = time.time(); ev.outputs(text, t._inputs(**inputs), timeout=LIMIT); row["build_s"] = round(time.time() - t0, 3)
        steps = []
        for k in range(5):
            t0 = time.time(); ev.outputs(text, t._inputs(**dict(inputs, i5=1 + k)), timeout=LIMIT); steps.append(time.time() - t0)
        row["step_ms"] = round(1000 * sorted(steps)[2], 1)
    except BaseException as e:
        row["over"] = type(e).__name__ + ": " + str(e)[:80]
    finally:
        try: ev.close()
        except BaseException: pass
    # The question asked once at registration: can one input have two results?
    ev = tau_policy.PolicyEvaluator(pool="payout", cache_size=2)
    try:
        t0 = time.time(); build = ev.validate(t.two_results(text), timeout=QUESTION_LIMIT)
        row["question_s"] = round(time.time() - t0, 2)
        row["one_result"] = (not build.ok) and any(m in build.error for m in ("specification is unsat", "no executable candidate", "reduces to false"))
    except BaseException as e:
        row["question_s"] = round(time.time() - t0, 2); row["one_result"] = "no answer in %ds (%s)" % (QUESTION_LIMIT, type(e).__name__)
    finally:
        try: ev.close()
        except BaseException: pass
    return row


def chain(parts):
    return " && ".join(parts)

MAX_BYTES, MAX_COMPARISONS, MAX_MULDIV = 4096, 64, 8
rows = []


def fits(text):
    return len(text.encode()) <= MAX_BYTES


def widest(make, n):
    """The largest n for which make(n) still fits the byte limit."""
    while n > 1 and not fits(make(n)):
        n -= 1
    return make(n), n


def run(name, cases, **inputs):
    assert fits(cases), (name, len(cases.encode()))
    row = measure(name, t.closed(cases), **inputs)
    row["sent_bytes"] = len(cases.encode())
    rows.append(row)
    print(row, flush=True)


REGS = ([f"{O(51 + k, 64)} = {I(40 + k, 64)}" for k in range(4)] + [f"{O(55 + k)} = {I(44 + k)}" for k in range(4)]
        + [f"{O(59, 64)} = {I(41, 64)}"])


# F1: comparisons of bv[384] keys (the widest stream), 4 actions written.
def f1(n):
    keys = " && ".join([f"({I(14, 384)} = {I(16, 384)} || {I(3, 384)} = {I(4, 384)} || {I(48, 384)} = {I(49, 384)})"] * (n // 3))
    acts = " && ".join(f"{O(10*k+1)} = {c(1)} && {O(10*k+2, 384)} = {I(14, 384)} && {O(10*k+3)} = {I(13)}" for k in (1, 2, 3, 4))
    return f"(({keys}) -> ({acts}))"
text, n = widest(f1, 63)
run(f"{(n // 3) * 3} key comparisons (bv[384]), 4 actions", text)
# F2: 8 multiplications/divisions on bv[24], no guard.
arith = " + ".join(f"{I(12)} * {I(44 + k % 4)} / {I(45 + k % 3)}" for k in range(4))
run("8 mul/div on bv[24]", f"{O(11)} = {c(1)} && {O(12, 384)} = {I(48, 384)} && {O(13)} = {arith}", i12=1000, i44=3, i45=10, i46=7, i47=5)
# F3: bv[64] comparisons with additions (time windows).
def f3(n):
    win = " || ".join(f"{I(5, 64)} >= {I(40 + k % 4, 64)} + {I(41 + k % 3, 64)}" for k in range(n))
    return f"(({win}) -> ({O(11)} = {c(1)}))"
text, n = widest(f3, 63)
run(f"{n} bv[64] comparisons with +", text)
# F4: every output of the map written (4 actions, 18 registers and wakes), under 8 guards.
outs = " && ".join([f"{O(10*k+1)} = {c(1)} && {O(10*k+2, 384)} = {I(14, 384)} && {O(10*k+3)} = {I(13)} && {O(10*k+4, 256)} = {I(50, 256)}" for k in (1, 2, 3, 4)]
                   + REGS + [f"{O(61 + k, 64)} = {I(40 + k, 64)}" for k in range(4)] + [f"{O(65 + k)} = {I(44 + k)}" for k in range(4)] + [f"{O(69, 64)} = {I(41, 64)}"])
guards = " && ".join([f"{I(15)} = {c(3)}"] + [f"{I(5, 64)} >= {I(40 + k % 4, 64)}" for k in range(7)])
run("all 34 outputs under 8 guards", f"(({guards}) -> ({outs}))", i15=3)
# F5: 8 multiplications on the widest register.
run("8 mul on bv[64]", f"{O(11)} = {c(1)} && {O(51, 64)} = " + " + ".join(f"{I(40 + k % 4, 64)} * {I(41 + k % 3, 64)}" for k in range(8)), i40=3, i41=5, i42=7, i43=9)
# The design's two texts.
run("ALLOWANCE (the design's rule)", t.ALLOWANCE_CASES, i15=3, i14=t.BOB, i13=10, i1=300, i40=t.DEC1, i41=t.DEADLINE, i42=t.WEEK, i44=100)
run("SPLIT (the design's rule)", t.SPLIT, i15=2, i12=1000, i44=3, i45=10, i46=100, i48=t.BOB)

# Random search: 12 texts in case form built to the limits.
import random
rng = random.Random(20261209)
CMP24 = lambda: f"{I(rng.choice([1, 12, 13, 44, 45, 46, 47]))} {rng.choice(['<', '<=', '=', '>='])} {I(rng.choice([1, 12, 13, 44, 45, 46, 47]))}"
CMP64 = lambda: f"{I(5, 64)} {rng.choice(['<', '>='])} {I(rng.choice([40, 41, 42, 43]), 64)} + {I(rng.choice([40, 41, 42, 43]), 64)}"
CMPK = lambda: f"{I(rng.choice([3, 4, 14, 16, 48, 49]), 384)} = {I(rng.choice([3, 4, 14, 16, 48, 49]), 384)}"


def body(muldiv):
    amount = I(13) if not muldiv else f"{I(12)} * {I(44)} / {I(45)}"
    return " && ".join([f"{O(11)} = {c(rng.choice([1, 2, 3]))}", f"{O(12, 384)} = {I(rng.choice([4, 14, 16, 48]), 384)}",
                        f"{O(13)} = {amount}", t.NO_MORE] + REGS)


def random_cases(per_guard):
    cases, left = [], MAX_MULDIV
    for trig in (1, 2, 3):
        cond = f" {rng.choice(['&&', '||'])} ".join(f"({rng.choice([CMP24, CMP64, CMPK])()})" for _ in range(per_guard))
        use = left >= 4 and rng.random() < 0.6
        left -= 4 if use else 0
        cases.append(f"(({I(15)} = {c(trig)} && ({cond})) -> ({body(use)}))")
        cases.append(f"(({I(15)} = {c(trig)} && !({cond})) -> ({body(False)}))")
    return " && ".join(cases)


for n in range(12):
    per = 9
    text = random_cases(per)
    while not fits(text):
        per -= 1
        text = random_cases(per)
    run(f"random {n + 1} ({6 * (per + 1)} comparisons as sent)", text, i15=1 + n % 3, i13=5, i1=50, i12=100, i44=3, i45=10)

done = [r for r in rows if "over" not in r]
print("texts measured: %d; build or step over %ds: %d" % (len(rows), LIMIT, len(rows) - len(done)))
print("slowest admitted build:", max(done, key=lambda r: r["build_s"]))
print("slowest admitted step:", max(done, key=lambda r: r["step_ms"]))
answered = [r for r in rows if isinstance(r["one_result"], bool)]
print("uniqueness question answered within %ds: %d of %d; every answer 'one result': %s" % (
    QUESTION_LIMIT, len(answered), len(rows), all(r["one_result"] for r in answered)))
print("slowest answered question:", max(answered, key=lambda r: r["question_s"]))
print("not answered:", [r["family"].split(" (")[0] for r in rows if not isinstance(r["one_result"], bool)])
