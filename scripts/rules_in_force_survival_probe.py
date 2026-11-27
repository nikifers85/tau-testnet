import json, os, re, sys
sys.path.insert(0, "/home/claude/tau-testnet")
os.environ["TAU_ENV"] = "test"
import tau_native
g = json.load(open("/home/claude/tau-testnet/data/genesis.json"))["application_rules"].strip()
U = ["always ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] ).",
     "always ( o26[t]:bv[24] = { 3 }:bv[24] ).",
     "always ( o28[t]:bv[24] = { 5 }:bv[24] ).",
     "always ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] )."]   # resend of U1
def parts(spec):
    body = spec.strip().rstrip(".")
    body = re.sub(r"^always\s*", "", body)
    out, depth, cur = [], 0, ""
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "(": depth += 1
        if ch == ")": depth -= 1
        if depth == 0 and body.startswith("&&", i):
            out.append(cur.strip()); cur = ""; i += 2; continue
        cur += ch; i += 1
    out.append(cur.strip())
    return set(p for p in out if p)
specs = []
for k in range(len(U) + 1):
    r = tau_native.TauInterface.running_spec_isolated("\n".join([g] + U[:k]))
    specs.append(parts(r["text"]))
final = specs[-1]
owner = {}
for k in range(1, len(specs)):
    for frag in specs[k] - specs[k-1]:
        owner[frag] = k            # the latest step that introduced it owns it
for k, u in enumerate(U, start=1):
    added = specs[k] - specs[k-1]
    owned = {f for f in final if owner.get(f) == k}
    status = ("no_change" if not added else "in_force" if owned == added
              else "partially_displaced" if owned else "displaced")
    print(k, status, "introduced:", sorted(added), "owns now:", sorted(owned))
