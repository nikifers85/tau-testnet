"""Bounty 01 (#34): engine time of the two register-driven rule texts, and what
the engine does with an output a rule leaves unconstrained. Pinned engine."""
import os, statistics, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO); sys.path.insert(0, os.path.join(REPO, "tests"))
os.environ["TAU_ENV"] = "test"
import tau_policy
from consensus.payouts import tau_amount
import test_amendment4_rules_native as t

ev = tau_policy.PolicyEvaluator(pool="payout", cache_size=256)
reg = dict(i40=t.DEC1, i41=t.DEADLINE, i42=t.WEEK, i43=0, i44=100, i45=0)
def allowance(k, **kw):
    args = dict(reg, i15=t.EXECUTE, i14=t.BOB, i13=10, i5=t.DEC1 + 60 + k, i1=300)
    args.update(kw)
    return ev.outputs(t.ALLOWANCE, t._inputs(**args), timeout=300)
t0 = time.time(); allowance(0); first_allow = time.time() - t0
t0 = time.time()
ev.outputs(t.SPLIT, t._inputs(i15=t.ARRIVAL, i12=1000, i44=3, i45=10, i46=100, i40=t.DEC1,
                              i41=t.DEADLINE, i42=t.WEEK, i48=t.BOB, i50=t.ALLOWANCE_ID), timeout=300)
first_split = time.time() - t0
steps = []
for k in range(64):
    t0 = time.time(); allowance(k + 1); steps.append(time.time() - t0)
splits = []
for k in range(32):
    t0 = time.time()
    ev.outputs(t.SPLIT, t._inputs(i15=t.ARRIVAL, i12=1000 + k, i44=3, i45=10, i46=100, i40=t.DEC1,
                                  i41=t.DEADLINE, i42=t.WEEK, i48=t.BOB, i50=t.ALLOWANCE_ID), timeout=300)
    splits.append(time.time() - t0)
print("build + first step: ALLOWANCE %.3fs, SPLIT %.3fs" % (first_allow, first_split))
print("cached ALLOWANCE step: median %.1f ms, max %.1f ms; 64 steps %.2fs" % (
    1000 * statistics.median(steps), 1000 * max(steps), sum(steps)))
print("cached SPLIT step: median %.1f ms, max %.1f ms" % (1000 * statistics.median(splits), 1000 * max(splits)))
# A refused draw leaves the register outputs unconstrained: what does the engine write?
outs = allowance(0, i14=t.CAROL)
print("refused draw: o11=%s; unconstrained o13=%s o56=%s o21=%s" % tuple(
    tau_amount(outs.get(n)) if outs.get(n) is not None else None for n in ("o11", "o13", "o56", "o21")))
ev.close()
