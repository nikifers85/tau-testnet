"""Bounty 01 amendment 3, section 5 budget, measured on the pinned engine."""
import sys, os, time, statistics
HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO); sys.path.insert(0, os.path.join(REPO, "tests"))
os.environ["TAU_ENV"] = "test"
import tau_policy
from test_amendment3_rules_native import ALLOWANCE, _inputs, HOLDING, BOB, DEC1

texts = [ALLOWANCE.replace("i42[t]:bv[24]", "i42[t]:bv[24] + { %d }:bv[24]" % v) if v else ALLOWANCE
         for v in range(12)]
ev = tau_policy.PolicyEvaluator(pool="payout", cache_size=256)
inp = lambda k: _inputs(**dict(HOLDING, i15=3, i14=BOB, i1=300, i5=DEC1 + 60 + k, i13=10))
builds = []
for t in texts:
    t0 = time.time(); ev.outputs(t, inp(0), timeout=300); builds.append(time.time() - t0)
steps = []
t_all = time.time()
for k in range(256):
    t0 = time.time(); ev.outputs(texts[k % 8], inp(k + 1), timeout=300); steps.append(time.time() - t0)
t_256 = time.time() - t_all
wakes = []
for k in range(20):
    t0 = time.time(); ev.outputs(texts[k % 8], _inputs(**dict(HOLDING, i15=1, i1=120, i5=1798675200 + k)), timeout=300); wakes.append(time.time() - t0)
ev.close()
b8 = sum(builds[:8])
print("builds (build + first step), 12 distinct texts: median %.3fs max %.3fs; first 8 = %.2fs; 12 = %.2fs" % (statistics.median(builds), max(builds), b8, sum(builds)))
print("256 cached steps over 8 texts: %.2fs total, median %.1f ms, p99 %.1f ms, max %.1f ms" % (t_256, 1000*statistics.median(steps), 1000*sorted(steps)[252], 1000*max(steps)))
print("20 clock wakes (cached): %.2fs total, median %.1f ms" % (sum(wakes), 1000*statistics.median(wakes)))
print("worst block at the budget (8 builds + 256 steps): %.2fs" % (b8 + t_256))
