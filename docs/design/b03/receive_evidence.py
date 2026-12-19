"""Bounty 03 design evidence: the stock receive parts, judged by main's own
clause evaluator on the pinned Tau engine, on receive records fed by hand.

Run from a tau-testnet checkout of main with the native bindings on PYTHONPATH:
    TAU_ENV=test python receive_evidence.py OUT_DIR
It screens each template with main's clause screen (comparisons, nesting) and
main's rule parser, builds it once in main's policy evaluator, steps every case
and checks the verdict against the one written next to the case.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.getcwd())
from consensus import sender_policy, rule_offers, rule_fragment  # noqa: E402

ALLOW, BLOCK = "{ #x000001 }:bv[24]", "{ #x000000 }:bv[24]"
TIMELOCK = "d38f75643b968bd8caaa4896140709870795fe45ff480c6f012e5a0177d6cee9"
ALLOWANCE = "36c981d938aaa9a6cbff2efcf56c447a5397f99662836aea730617923f22b9de"
ESCROW = "82e33b61b029042b8b8c262406a4bec26135e6beddca74507696f2a4c8c0f920"
KEY = {name: (c * 96) for name, c in (("A", "a"), ("B", "b"), ("C", "c"), ("R", "e"), ("S", "f"))}
DAY, WEEK, YEAR = 86400, 604800, 31536000
NOW = 1_800_000_000

# The receive record (inputs a receive part may read). Main's i1, i3, i4 and
# i12 as main feeds them for a transfer; the rest in the band bounty 01 reserves.
KIND, TIME, HOLD_S, HOLD_B, RECALL, ORIGIN, TEXT = 460, 461, 462, 463, 464, 465, 466
S = {n: 467 + n for n in range(8)}          # the holding's scalar registers s0..s7


def u64(i):
    return f"i{i}[t]:bv[64]"


def lit(n, w=64):
    return f"{{ {n} }}:bv[{w}]"


def key(i):
    return f"i{i}[t]:bv[384]"


def klit(k):
    return f"{{ #x{k} }}:bv[384]"


def gate(cond):
    return f"( {cond} ) ? ( o5[t]:bv[24] = {ALLOW} ) : ( o5[t]:bv[24] = {BLOCK} )"


def senders(keys, origins=()):
    """Part 5: only these payers; a routed share also passes on its origin."""
    any_of = " || ".join(f"{key(3)} = {klit(KEY[k])}" for k in keys)
    if origins:
        any_of += " || ( " + u64(KIND) + f" = {lit(5)} && ( " + \
            " || ".join(f"{key(ORIGIN)} = {klit(KEY[k])}" for k in origins) + " ) )"
    return gate(any_of)


def hold_cap(seconds, blocks):
    """Part 6: a payment parked for it lands within the cap; 0 and 0: instant only."""
    return gate(
        f"( !( {u64(KIND)} = {lit(2)} ) && !( {u64(KIND)} = {lit(3)} ) )"
        f" || ( {u64(KIND)} = {lit(2)} && {u64(HOLD_S)} <= {lit(seconds)} && {u64(HOLD_B)} <= {lit(blocks)} )"
        f" || ( {u64(KIND)} = {lit(3)} && {u64(HOLD_B)} <= {lit(blocks)} )")


def conditions(max_wait, min_return, need, window):
    """Part 7: a holding made for it only under the two named texts, and only on
    these terms; any other text is refused (an unknown condition)."""
    now, h = u64(TIME), f"i{TEXT}[t]:bv[256]"
    s = {n: u64(S[n]) for n in range(4)}
    waits = f"( {s[0]} <= {now} || {s[0]} - {now} <= {lit(max_wait)} )"
    returns = f"( {s[1]} >= {now} && {s[1]} - {now} >= {lit(min_return)} )"
    per_window = (f"{s[2]} >= {lit(1)} && {s[2]} <= {lit(YEAR)} && "
                  f"{s[3]} >= ( ( {s[2]} + {lit(window - 1)} ) / {lit(window)} ) * {lit(need)}")
    return gate(
        f"!( {u64(KIND)} = {lit(6)} )"
        f" || ( {h} = {{ #x{TIMELOCK} }}:bv[256] && {waits} && {returns} )"
        f" || ( {h} = {{ #x{ALLOWANCE} }}:bv[256] && {waits} && {returns} && {per_window} )")


def no_holdings():
    """Part 7, other form: no conditions at all (no refunds, no locks)."""
    return gate(f"!( {u64(KIND)} = {lit(6)} )")


def amounts(limit):
    """Part 8: above `limit` only a payment that lands at once and stays."""
    return gate(f"i1[t]:bv[24] <= {lit(limit, 24)} || {u64(KIND)} = {lit(1)} || {u64(KIND)} = {lit(4)}"
                f" || {u64(KIND)} = {lit(5)}")


def record(kind, payer="A", amount=100, hold_s=0, hold_b=0, recall=0, origin=None, text=None, regs=()):
    v = {1: str(amount), 3: klit(KEY[payer]), 4: klit(KEY["R"]), 12: klit(KEY[payer]),
         KIND: str(kind), TIME: str(NOW), HOLD_S: str(hold_s), HOLD_B: str(hold_b), RECALL: str(recall),
         ORIGIN: klit(KEY[origin]) if origin else klit("0" * 96),
         TEXT: f"{{ #x{text or '0' * 64} }}:bv[256]"}
    for n in range(8):
        v[S[n]] = str(regs[n]) if n < len(regs) else "0"
    return v


PARTS = {
    "senders A, B; routed shares from C": senders(["A", "B"], origins=["C"]),
    "instant only": hold_cap(0, 0),
    "held up to 10 minutes": hold_cap(600, 0),
    "conditions: wait 1 h, return after 7 d, 50 every 3 d": conditions(3600, 7 * DAY, 50, 3 * DAY),
    "conditions: wait 1 h, return after 7 d, 100 a week": conditions(3600, 7 * DAY, 100, WEEK),
    "no holdings": no_holdings(),
    "above 100 only at once": amounts(100),
}

TL = lambda unlock, ret: dict(kind=6, payer="B", origin="C", text=TIMELOCK, regs=(NOW + unlock, NOW + ret))
AL = lambda start, ret, window, cap: dict(kind=6, payer="B", origin="C", text=ALLOWANCE,
                                         regs=(NOW + start, NOW + ret, window, cap))
CASES = [
    # (part, case, record, allowed?)
    ("senders A, B; routed shares from C", "#47.1 A pays R", dict(kind=1, payer="A"), True),
    ("senders A, B; routed shares from C", "#47.1 C pays R", dict(kind=1, payer="C"), False),
    ("senders A, B; routed shares from C", "an order of C pays R (generated)", dict(kind=4, payer="C"), False),
    ("senders A, B; routed shares from C", "S routes a share of C's payment to R", dict(kind=5, payer="S", origin="C"), True),
    ("senders A, B; routed shares from C", "S routes a share of S's own payment", dict(kind=5, payer="S", origin="S"), False),
    ("instant only", "#76.1 a plain transfer", dict(kind=1), True),
    ("instant only", "#76.1 a park released in 60 s", dict(kind=2, hold_s=60, recall=1), False),
    ("instant only", "#76.1 a park released at a height 5 blocks on", dict(kind=2, hold_b=5, recall=1), False),
    ("instant only", "an approval request (may land up to its expiry)", dict(kind=3, hold_b=100), False),
    ("instant only", "a payment made by a rule", dict(kind=4), True),
    ("held up to 10 minutes", "#76.2 a park released in 10 minutes", dict(kind=2, hold_s=600, recall=1), True),
    ("held up to 10 minutes", "#76.2 a park released in 1 hour", dict(kind=2, hold_s=3600, recall=1), False),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "a plain transfer (no condition)", dict(kind=1), True),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "TIMELOCK: opens in 10 min, returns in 30 d", TL(600, 30 * DAY), True),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "TIMELOCK: opens in 2 days", TL(2 * DAY, 30 * DAY), False),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "TIMELOCK: already open, returns in 3 d", TL(-DAY, 3 * DAY), False),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "TIMELOCK: return time already past", TL(-2 * DAY, -DAY), False),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "ALLOWANCE 150 a week: 3 windows of 3 d fit a week", AL(0, 30 * DAY, WEEK, 150), True),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "ALLOWANCE 149 a week: one short", AL(0, 30 * DAY, WEEK, 149), False),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "ALLOWANCE 50 every 2 d: windows shorter than 3 d", AL(0, 30 * DAY, 2 * DAY, 50), True),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "ALLOWANCE with a window of 0 (malformed)", AL(0, 30 * DAY, 0, 1000), False),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "ALLOWANCE whose window would wrap the arithmetic", AL(0, 30 * DAY, 2 ** 64 - 1, 1000), False),
    ("conditions: wait 1 h, return after 7 d, 100 a week", "ALLOWANCE 500 per 30 d: ceil(30/7) = 5 weeks", AL(0, 60 * DAY, 30 * DAY, 500), True),
    ("conditions: wait 1 h, return after 7 d, 100 a week", "ALLOWANCE 499 per 30 d", AL(0, 60 * DAY, 30 * DAY, 499), False),
    ("conditions: wait 1 h, return after 7 d, 50 every 3 d", "an unknown condition: ESCROW", dict(kind=6, payer="B", origin="C", text=ESCROW), False),
    ("no holdings", "a TIMELOCK holding", TL(600, 30 * DAY), False),
    ("no holdings", "a park (judged by the hold part, not this one)", dict(kind=2, hold_s=60), True),
    ("above 100 only at once", "a park of 100", dict(kind=2, amount=100, hold_s=60), True),
    ("above 100 only at once", "a park of 101", dict(kind=2, amount=101, hold_s=60), False),
    ("above 100 only at once", "a plain transfer of 5000", dict(kind=1, amount=5000), True),
]


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    rows, screens, failures = [], {}, 0
    for name, body in PARTS.items():
        unit = f"always ( {body} )."
        shape = rule_fragment.parse_rule_unit(unit)
        screens[name] = {"comparisons": rule_offers.clause_comparison_count(body),
                         "depth": rule_offers.clause_paren_depth(body),
                         "screen": rule_offers.screen_clause_structure(body) or "within main's limits",
                         "parsed": type(shape).__name__, "bytes": len(body), "body": body}
        t = time.monotonic()
        sender_policy.clause_blocks(body, record(**dict(kind=1)), pool="admission")
        screens[name]["first_verdict_s"] = round(time.monotonic() - t, 3)
    steps = []
    for part, case, rec, allowed in CASES:
        t = time.monotonic()
        blocked, o5 = sender_policy.clause_blocks(PARTS[part], record(**rec), pool="admission")
        steps.append(time.monotonic() - t)
        ok = (not blocked) == allowed
        failures += not ok
        rows.append({"part": part, "case": case, "expected": "allows" if allowed else "refuses",
                     "engine": "allows" if not blocked else "refuses", "o5": o5, "ok": ok})
    report = {"screens": screens, "cases": rows, "failures": failures,
              "steps_ms": {"median": round(sorted(steps)[len(steps) // 2] * 1000, 2),
                           "max": round(max(steps) * 1000, 2)}}
    json.dump(report, open(os.path.join(out_dir, "receive_evidence.json"), "w"), indent=1)
    print(json.dumps({k: report[k] for k in ("failures", "steps_ms")}))
    for name, s in screens.items():
        print(f"{name}: {s['comparisons']} comparisons, depth {s['depth']}, {s['bytes']} bytes, "
              f"{s['screen']}, first verdict {s['first_verdict_s']} s")
    for r in rows:
        print(("OK  " if r["ok"] else "BAD ") + f"{r['part']} | {r['case']} | {r['engine']}")
    return failures


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1] if len(sys.argv) > 1 else ".") else 0)
