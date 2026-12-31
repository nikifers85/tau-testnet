#!/usr/bin/env python3
"""End-to-end: receive parts (bounty 03, #47 and #76) on two real node processes.

Two disposable nodes with the NATIVE Tau engine, receive parts switched on
(TAU_RECEIVE_PARTS=1, the prototype's switch). Receivers set parts 129..132 through
rule_change_request; payers send through RPC; blocks are sealed by the node.

  1. #47: R takes only A's payments (C's refused with the recipient, the part
     and its hash); an account without parts takes anything; a batch to R and S
     where S refuses is refused whole; A's own outbound part binds beside R's.
  2. #76: X takes only instant payments (a transfer lands, a park and an
     approval request are refused); T takes parks up to 10 minutes or 5 blocks:
     a 40 s park parks and releases to T without a second ask; a 1 h park and a
     20-block park are refused with RECIPIENT_MAX_HOLD and the cap (600 s, 5).
  3. approvers: T gives its whole account an approver (PAD2) and its receive
     part 129 another (PAD1). A looser part 129 stays parked with one vote
     and lands with both; PAD1 alone cannot move T's send part 1, which
     is judged by the account-wide rule only.
  4. restart: node1 stopped and started: the same parts, the same verdicts.
  5. replay: node2 starts empty and follows node1 over p2p, applying every
     block from genesis: the same head, the same parts, the same balances.
  6. reorganisation: on branch A (node1 alone) U sets a refuse-all part; on
     branch B (node2 alone, longer) A pays U. node1 switches to B: U has no
     part, U holds A's payment, both nodes agree, and C's payment to U is
     admitted on node1.

Reuses main's node harness (scripts/e2e_retractable.py).

USAGE
    python scripts/e2e_receive_parts.py provision --dir .local/recv-e2e
    TAU_NATIVE_PATH=<dir with the tau module> \\
        python scripts/e2e_receive_parts.py run --dir .local/recv-e2e
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["TAU_RECEIVE_PARTS"] = "1"  # this process reads request ids of receive parts
import e2e_retractable as h  # noqa: E402  (the shared harness)

h.NETWORK_ID = "tau-recv-e2e"
h.RPC_PORTS = {"node1": 64714, "node2": 64724}
h.P2P_PORTS = {"node1": 64734, "node2": 64744}
h.ACTORS = ("miner", "a", "c", "r", "s", "t", "u", "x", "pad1", "pad2")

say, check, ok, produce, wait_until = h.say, h.check, h.ok, h.produce, h.wait_until
err_code = h.err_code

SKIP_IN_TREE = {".git", "data", "data_local", "logs", ".local", "__pycache__", ".venv", "venv",
                "node_modules", ".pytest_cache"}
IMAGE_ONLY_ENV = ("TAU_DATA_DIR", "TAU_PROGRAM_FILE", "TAU_MINER_PRIVKEY_PATH",
                  "TAU_MINER_PUBKEY_PATH", "TAU_HOST")

ALLOW, BLOCK = "{ #x000001 }:bv[24]", "{ #x000000 }:bv[24]"
EVIDENCE = {}


def u64(i):
    return f"i{i}[t]:bv[64]"


def lit(n, w=64):
    return f"{{ {n} }}:bv[{w}]"


def gate(cond):
    return f"always ( ( {cond} ) ? ( o5[t]:bv[24] = {ALLOW} ) : ( o5[t]:bv[24] = {BLOCK} ) )."


def senders(*keys):
    return gate(" || ".join(f"i3[t]:bv[384] = {{ #x{k} }}:bv[384]" for k in keys))


def hold_cap(seconds, blocks):
    return gate(
        f"( !( {u64(460)} = {lit(2)} ) && !( {u64(460)} = {lit(3)} ) )"
        f" || ( {u64(460)} = {lit(2)} && {u64(462)} <= {lit(seconds)} && {u64(463)} <= {lit(blocks)} )"
        f" || ( {u64(460)} = {lit(3)} && {u64(463)} <= {lit(blocks)} )")


# A clause must read an input; no payment has kind 0, so this refuses all.
REFUSE_ALL = gate(u64(460) + " = " + lit(0))
OUTBOUND_CAP_100 = ("always ( (i1[t]:bv[24] > { #x000064 }:bv[24]) ? "
                    "(o5[t]:bv[24] = { #x000000 }:bv[24]) : (o5[t]:bv[24] = { #x000001 }:bv[24]) ).")


# --- provisioning where there is no git checkout (main's docker image) ------------

def _is_git_checkout() -> bool:
    import subprocess
    try:
        probe = subprocess.run(["git", "-C", h.REPO, "rev-parse", "--is-inside-work-tree"],
                               capture_output=True, text=True)
    except OSError:
        return False
    return probe.returncode == 0 and probe.stdout.strip() == "true"


def assert_isolated(root, paths):
    if _is_git_checkout():
        return h.assert_isolated(root, paths)
    root, repo = os.path.realpath(root), os.path.realpath(h.REPO)
    for label, path in paths:
        rp = os.path.realpath(path)
        say(f"[isolation] {label}: {rp}")
        if not rp.startswith(root + os.sep) or rp.startswith(repo + os.sep):
            raise SystemExit(f"REFUSING: {label} resolves to {rp}, outside {root} or inside {repo}")


def provision(root, overlay=False):
    import shutil
    import subprocess
    if _is_git_checkout():
        return h.provision(root, overlay)
    root = os.path.abspath(root)
    os.makedirs(root, exist_ok=True)
    sibling, link = os.path.join(os.path.dirname(h.REPO), "tau-lang"), os.path.join(root, "tau-lang")
    if os.path.isdir(sibling) and not os.path.lexists(link):
        os.symlink(sibling, link)
    keys = h.make_keys()
    json.dump(keys, open(os.path.join(root, "keys.json"), "w"), indent=2)
    for node in ("node1", "node2"):
        tree = h.tree_of(root, node)
        os.makedirs(tree, exist_ok=True)
        for name in sorted(os.listdir(h.REPO)):
            if name in SKIP_IN_TREE:
                continue
            src, dst = os.path.join(h.REPO, name), os.path.join(tree, name)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
            else:
                shutil.copy2(src, dst)
        os.makedirs(os.path.join(tree, "data"), exist_ok=True)
    cmd = [h.PYTHON, "scripts/gen_genesis.py", "--validator-privkey", keys["miner"]["sk"],
           "--base-fee", str(h.BASE_FEE), "--network-id", h.NETWORK_ID, "--approval-slots",
           "--out", "data/genesis.json"]
    for name, k in keys.items():
        if name != "miner":
            cmd += ["--account", f"{k['pk']}:{h.FUNDS}"]
    subprocess.run(cmd, cwd=h.tree_of(root, "node1"), check=True)
    shutil.copy(os.path.join(h.tree_of(root, "node1"), "data", "genesis.json"),
                os.path.join(h.tree_of(root, "node2"), "data", "genesis.json"))
    say(f"Provisioned {root}")
    return 0


class Producer(h.Node):
    def env(self):
        env = super().env()
        for name in IMAGE_ONLY_ENV:
            env.pop(name, None)
        env["TAU_MINER_PRIVKEY"] = self.keys["miner"]["sk"]
        env["TAU_RECEIVE_PARTS"] = "1"
        return env


class Payer(h.Signer):
    def part(self, node, name, part, text, *, expire=1000):
        seq, tip = self._envelope(node, name)
        payload = {"tx_type": "rule_change_request", "sender_pubkey": self.pk(name),
                   "sequence_number": seq, "expiration_time": int(time.time()) + 3600,
                   "expire_at_height": tip + expire, "fee_limit": "100000",
                   "kind": 1, "part": part, "approvers": {}, "rule_text": text}
        return self.submit(node, self.sign(name, payload))

    def change(self, node, name, kind, scope, text, approvers, *, expire=1000):
        """A rule change with approvers; `scope` is {"part": n} or {"chain": n}."""
        from consensus.approvals import parse_rule_change_request_checked
        seq, tip = self._envelope(node, name)
        payload = self.tx.build_rule_change_request_tx(
            sender_pubkey=self.pk(name), sequence_number=seq,
            expiration_time=int(time.time()) + 3600, expire_at_height=tip + expire,
            kind=kind, rule_text=text, fee_limit="100000",
            approvers={slot: self.pk(who) for slot, who in approvers.items()}, **scope)
        res = self.submit(node, self.sign(name, payload))
        request, why = parse_rule_change_request_checked(payload)
        return res, (request.request_id.hex() if request else why)

    def vote(self, node, name, rid):
        seq, tip = self._envelope(node, name)
        return self.submit(node, self.sign(name, self.tx.build_transfer_vote_tx(
            sender_pubkey=self.pk(name), sequence_number=seq, request_id=rid,
            expiration_time=int(time.time()) + 3600, expire_at_height=tip + 1000,
            approve=True)))

    def pay(self, node, name, outputs, *, offset=0):
        seq, tip = self._envelope(node, name)
        payload = {"tx_type": "user_tx", "sender_pubkey": self.pk(name),
                   "sequence_number": seq + offset,
                   "expiration_time": int(time.time()) + 3600, "expire_at_height": tip + 1000,
                   "fee_limit": "10000",
                   "operations": {"1": [[self.pk(name), self.pk(to), str(amount)]
                                        for to, amount in outputs]}}
        return self.submit(node, self.sign(name, payload))

    def park_for(self, node, name, to, amount, *, seconds=None, blocks=None):
        seq, tip = self._envelope(node, name)
        now = int(time.time())
        payload = self.tx.build_retractable_transfer_tx(
            sender_pubkey=self.pk(name), sequence_number=seq,
            expiration_time=now + (seconds - 20 if seconds else 3600),
            expire_at_height=tip + (blocks if blocks else 1000),
            recipient_pubkey=self.pk(to), amount=amount,
            release_at_height=tip + blocks if blocks else None,
            release_at_time=now + seconds if seconds else None, fee_limit="10000")
        return self.submit(node, self.sign(name, payload))

    def request(self, node, name, to, amount, *, expire=30):
        seq, tip = self._envelope(node, name)
        payload = self.tx.build_approval_request_tx(
            sender_pubkey=self.pk(name), sequence_number=seq,
            expiration_time=int(time.time()) + 3600, recipient_pubkey=self.pk(to),
            amount=amount, expire_at_height=tip + expire, approvers={18: self.pk("pad1")},
            fee_limit="10000")
        return self.submit(node, self.sign(name, payload))


def details(res):
    return (res.get("error") or {}).get("details") or {}


def parts_of(node, sg, name):
    d = node.rpc(f"getruleoffers {sg.pk(name)} all").get("data") or {}
    return sorted((p["part"], p["body"]) for p in d.get("policy_parts") or [])


def seal(node):
    return produce(node, node.height() + 1, allow_empty=True)


def refused(label, res, code):
    return check(f"{label}: refused with {code}", err_code(res) == code, json.dumps(res)[:400])


# --- scenarios ---------------------------------------------------------------------

def scenario_parts(node, sg):
    say("0. receivers set their parts")
    gov = node.rpc("getgovernance").get("data") or {}
    check("getgovernance reports receive_parts_active", gov.get("receive_parts_active") is True)
    for name, part, text in (("r", 129, senders(sg.pk("a"))), ("s", 129, REFUSE_ALL),
                             ("t", 129, hold_cap(600, 5)), ("x", 129, hold_cap(0, 0)),
                             ("a", 1, OUTBOUND_CAP_100)):
        check(f"{name} sets part {part}", ok(sg.part(node, name, part, text)))
    bad = sg.part(node, "c", 130, gate("i2[t]:bv[24] > " + lit(1, 24)))
    check("a receive part reading i2 is refused with the stream",
          not ok(bad) and "found i2" in json.dumps(bad), json.dumps(bad)[:300])
    check("sealed", seal(node))
    got = {n: [p for p, _ in parts_of(node, sg, n)] for n in ("r", "s", "t", "x", "a", "c")}
    check("parts as set: r, s, t, x part 129; a part 1; c none",
          got == {"r": [129], "s": [129], "t": [129], "x": [129], "a": [1], "c": []}, got)
    return got


def scenario_47(node, sg):
    say("1. #47")
    before = {n: node.balance(sg.pk(n)) for n in ("a", "c", "r", "s", "u")}
    check("#47.1 a -> r admitted", ok(sg.pay(node, "a", [("r", 50)])))
    res = sg.pay(node, "c", [("r", 50)])
    refused("#47.1 c -> r", res, "RECIPIENT_POLICY_BLOCK")
    d = details(res)
    check("#47.1 the refusal names r, part 129, its hash and output 1",
          d.get("recipient") == sg.pk("r") and d.get("part") == 129
          and len(d.get("part_sha256") or "") == 64 and d.get("transfer") == 1, d)
    EVIDENCE["refusal_47_1"] = res.get("error")
    check("#47.2 c -> u (no parts) admitted", ok(sg.pay(node, "c", [("u", 70)])))
    res = sg.pay(node, "a", [("r", 10), ("s", 10)])
    refused("#47.3 a batch to r and s", res, "RECIPIENT_POLICY_BLOCK")
    check("#47.3 the refusal names s and output 2",
          details(res).get("recipient") == sg.pk("s") and details(res).get("transfer") == 2,
          details(res))
    res = sg.pay(node, "a", [("r", 500)])
    refused("#47.4 a's own outbound part (500 > 100)", res, "TX_REJECTED")
    check("sealed", seal(node))
    after = {n: node.balance(sg.pk(n)) for n in ("a", "c", "r", "s", "u")}
    check("#47: r +50, s +0, u +70 in the chain",
          (after["r"] - before["r"], after["s"] - before["s"], after["u"] - before["u"])
          == (50, 0, 70), (before, after))


def scenario_76(node, sg):
    say("2. #76")
    t0 = node.balance(sg.pk("t"))
    check("#76.1 c -> x transfer admitted", ok(sg.pay(node, "c", [("x", 30)])))
    check("sealed", seal(node))
    res = sg.park_for(node, "c", "x", 30, blocks=5)
    refused("#76.1 a park to x", res, "RECIPIENT_MAX_HOLD")
    check("#76.1 instant only is a cap of 0 blocks", details(res).get("max_hold_blocks") == 0,
          details(res))
    res = sg.request(node, "a", "x", 500)
    refused("#76.1 an approval request to x", res, "RECIPIENT_MAX_HOLD")
    check("#76.1 the request's refusal: 0 blocks", details(res).get("max_hold_blocks") == 0,
          details(res))
    res = sg.park_for(node, "c", "t", 40, seconds=40)
    check("#76.2 a 40 s park to t admitted", ok(res), json.dumps(res)[:300])
    check("sealed", seal(node))
    res = sg.park_for(node, "c", "t", 40, seconds=3600)
    refused("#76.5 a 1 h park to t", res, "RECIPIENT_MAX_HOLD")
    check("#76.5 the refusal carries 600 s and part 129",
          details(res).get("max_hold_seconds") == 600 and details(res).get("part") == 129, details(res))
    EVIDENCE["refusal_76_5_seconds"] = res.get("error")
    res = sg.park_for(node, "c", "t", 40, blocks=20)
    refused("#76.5 a 20-block park to t", res, "RECIPIENT_MAX_HOLD")
    check("#76.5 the refusal carries 5 blocks",
          details(res).get("max_hold_blocks") == 5, details(res))
    EVIDENCE["refusal_76_5_blocks"] = res.get("error")
    check("#76.4 the 40 s park releases to t (not asked again)", wait_until(
        lambda: (seal(node) or True) and node.balance(sg.pk("t")) == t0 + 40,
        "t credited", 240, 5.0), (t0, node.balance(sg.pk("t"))))


def guard_of(slot, key):
    return (f"always ( ( i{slot}[t]:bv[384] = {{ #x{key} }}:bv[384] ) ? "
            f"( o5[t]:bv[24] = {ALLOW} ) : ( o5[t]:bv[24] = {BLOCK} ) ).")


def rules_of(node, sg, name):
    d = node.rpc(f"getruleoffers {sg.pk(name)} all").get("data") or {}
    return sorted((r["chain"], r["level"], r["body"], str(r["escape_blocks"]))
                  for r in d.get("authority_rules") or [])


def request_of(node, sg, name, rid):
    d = node.rpc(f"getapprovalrequests {sg.pk(name)}").get("data") or {}
    rows = [r for side in ("incoming", "outgoing") for r in d.get(side) or []]
    return next((r for r in rows if r.get("request_id") == rid), {})


def scenario_approvers(node, sg):
    say("3. a receive part with its own approver")
    before = dict(parts_of(node, sg, "x"))
    res, _ = sg.change(node, "x", 4, {"chain": 129}, guard_of(18, sg.pk("pad1")), {})
    check("x: R1 of part 129 is pad1's", ok(res), json.dumps(res)[:300])
    check("sealed", seal(node))
    res, first = sg.change(node, "x", 4, {}, guard_of(19, sg.pk("pad2")), {19: "pad2"})
    check("x: an account-wide R1 (nothing judges it: it waits)", ok(res), json.dumps(res)[:300])
    check("sealed", seal(node))
    row = request_of(node, sg, "x", first)
    check("the account-wide R1 is parked with the 1,000-block wait",
          row.get("judge_status") == "wait" and 0 not in [c for c, *_ in rules_of(node, sg, "x")],
          json.dumps(row)[:400])
    # An account that starts with the account-wide R1 has both judges.
    res, _ = sg.change(node, "t", 4, {}, guard_of(19, sg.pk("pad2")), {})
    check("t: an account-wide R1, pad2's", ok(res), json.dumps(res)[:300])
    check("sealed", seal(node))
    both = {18: "pad1", 19: "pad2"}
    res, rid = sg.change(node, "t", 4, {"chain": 129}, guard_of(18, sg.pk("pad1")), both)
    check("t: R1 of part 129, pad1's, asked", ok(res), json.dumps(res)[:300])
    check("sealed", seal(node))
    check("pad2 votes", ok(sg.vote(node, "pad2", rid)))
    check("sealed", seal(node))
    check("t holds an account-wide R1 and an R1 of part 129",
          [(c, l) for c, l, *_ in rules_of(node, sg, "t")] == [(0, 1), (129, 1)],
          rules_of(node, sg, "t"))
    looser = hold_cap(3600, 50)
    old = dict(parts_of(node, sg, "t"))[129]
    res, rid = sg.change(node, "t", 1, {"part": 129}, looser, both)
    check("t: a longer hold in part 129 asked", ok(res), json.dumps(res)[:300])
    check("sealed", seal(node))
    row = request_of(node, sg, "t", rid)
    names = [j.get("name") for j in row.get("judges") or []]
    check("two rules judge it: part 129 R1 and account-wide R1",
          names == ["part 129 R1", "account-wide R1"], names)
    check("pad1 votes", ok(sg.vote(node, "pad1", rid)))
    check("sealed", seal(node))
    check("one approval is not enough", dict(parts_of(node, sg, "t"))[129] == old)
    refused("the old part still binds: a 1 h park to t",
            sg.park_for(node, "c", "t", 40, seconds=3500), "RECIPIENT_MAX_HOLD")
    check("pad2 votes", ok(sg.vote(node, "pad2", rid)))
    check("sealed", seal(node))
    check("both approvals write part 129", dict(parts_of(node, sg, "t"))[129] != old)
    res = sg.park_for(node, "c", "t", 40, seconds=3500)
    check("a 1 h park to t is now admitted", ok(res), json.dumps(res)[:300])
    check("sealed", seal(node))
    res, rid = sg.change(node, "t", 1, {"part": 1}, OUTBOUND_CAP_100, both)
    check("t: a send part 1 asked", ok(res), json.dumps(res)[:300])
    check("sealed", seal(node))
    names = [j.get("name") for j in request_of(node, sg, "t", rid).get("judges") or []]
    check("part 129's approver does not judge send part 1", names == ["account-wide R1"], names)
    check("pad1 votes", ok(sg.vote(node, "pad1", rid)))
    check("sealed", seal(node))
    check("pad1 alone does not write part 1", 1 not in dict(parts_of(node, sg, "t")))
    check("x's part 129 is as it was", dict(parts_of(node, sg, "x")) == before)
    EVIDENCE["approvers"] = {"judges": ["part 129 R1", "account-wide R1"]}


def verdicts(node, sg):
    ok_res = sg.pay(node, "a", [("r", 1)])
    no_res = sg.pay(node, "c", [("r", 1)])
    return ok(ok_res), err_code(no_res)


def scenario_restart(node, sg, seen):
    say("4. restart")
    node.stop()
    node.start()
    check("node1 restarted", node.wait_ready())
    got = {n: [p for p, _ in parts_of(node, sg, n)] for n in seen}
    check("restart: the same parts", got == seen, got)
    admitted, code = verdicts(node, sg)
    check("restart: a -> r admitted, c -> r refused", admitted and code == "RECIPIENT_POLICY_BLOCK",
          (admitted, code))
    check("sealed", seal(node))


def balances(node, sg):
    return {n: node.balance(sg.pk(n)) for n in ("a", "c", "r", "s", "t", "u", "x")}


def scenario_replay(node1, node2, sg, seen):
    say("5. replay: node2 follows from genesis")
    node1.peer_id = node1.peer_id or node1._peer_id()
    node2.bootstrap = [{"peer_id": node1.peer_id,
                        "addrs": [f"/ip4/127.0.0.1/tcp/{node1.p2p_port}"]}]
    node2.start()
    check("node2 ready", node2.wait_ready())
    target = node1.head()["block_hash"]
    check("node2 reaches node1's head", wait_until(
        lambda: node2.head().get("block_hash") == target, "node2 synced", 420, 3.0))
    got = {n: [p for p, _ in parts_of(node2, sg, n)] for n in seen}
    check("replay: node2 holds the same parts", got == seen, got)
    check("replay: node2 holds the same bodies",
          all(parts_of(node2, sg, n) == parts_of(node1, sg, n) for n in seen))
    check("replay: node2 holds the same approver rules",
          all(rules_of(node2, sg, n) == rules_of(node1, sg, n) for n in ("t", "x"))
          and len(rules_of(node2, sg, "t")) == 2)
    b1, b2 = balances(node1, sg), balances(node2, sg)
    check("replay: the same balances", b1 == b2, (b1, b2))
    node2.stop()
    return node1.head()


def scenario_reorg(node1, node2, sg, base_head):
    say("6. reorganisation")
    res = sg.part(node1, "u", 129, REFUSE_ALL, expire=2)
    check("branch A: u sets refuse-all", ok(res), json.dumps(res)[:300])
    check("branch A sealed", seal(node1))
    a_head = node1.head()
    check("branch A: u has part 129", [p for p, _ in parts_of(node1, sg, "u")] == [129])
    refused("branch A: a -> u", sg.pay(node1, "a", [("u", 5)]), "RECIPIENT_POLICY_BLOCK")
    node1.stop()

    node2.bootstrap = []
    node2.start()
    check("node2 restarted alone", node2.wait_ready())
    u0 = node2.balance(sg.pk("u"))
    check("branch B: a -> u admitted (u has no part here)", ok(sg.pay(node2, "a", [("u", 5)])))
    check("branch B: h+1", seal(node2))
    check("branch B: h+2 (empty)", seal(node2))
    b_head = node2.head()
    check("branch B is longer",
          int(b_head["header"]["block_number"]) > int(a_head["header"]["block_number"]))
    node2.peer_id = node2._peer_id()

    node1.bootstrap = [{"peer_id": node2.peer_id,
                        "addrs": [f"/ip4/127.0.0.1/tcp/{node2.p2p_port}"]}]
    node1.start()
    check("node1 restarted, connected to node2", node1.wait_ready())
    check("node1 reorganises onto branch B", wait_until(
        lambda: node1.head().get("block_hash") == b_head["block_hash"], "node1 on B", 420, 3.0),
        node1.head().get("block_hash"))
    check("after the reorg: u has no part on node1", parts_of(node1, sg, "u") == [])
    check("after the reorg: u holds a's payment", node1.balance(sg.pk("u")) == u0 + 5,
          (u0, node1.balance(sg.pk("u"))))
    b1, b2 = balances(node1, sg), balances(node2, sg)
    check("after the reorg: both nodes agree", b1 == b2, (b1, b2))
    check("after the reorg: c -> u admitted on node1", ok(sg.pay(node1, "c", [("u", 3)])))
    EVIDENCE["reorg"] = {"branch_a": a_head["block_hash"], "branch_b": b_head["block_hash"]}


def run(base, log_dir, deadline):
    base = os.path.abspath(base)
    h.DEADLINE[0] = time.time() + deadline
    keys = json.load(open(os.path.join(base, "keys.json")))
    node1 = Producer("node1", base, keys, os.path.join(log_dir, "recv-e2e-node1.log"), mining=False)
    node2 = Producer("node2", base, keys, os.path.join(log_dir, "recv-e2e-node2.log"), mining=False)
    assert_isolated(base, node1.paths() + node2.paths())
    for node in (node1, node2):
        if os.path.exists(node.db_path):
            raise SystemExit(f"REFUSING: {node.db_path} already exists; re-provision for a clean run")
    import atexit
    atexit.register(h.stop_all)
    sg = Payer(keys, node1.tree)
    try:
        node1.start()
        if not node1.wait_ready():
            say("node1 did not become ready")
            return 2
        seen = scenario_parts(node1, sg)
        scenario_47(node1, sg)
        scenario_76(node1, sg)
        scenario_approvers(node1, sg)
        rules = {n: rules_of(node1, sg, n) for n in ("t", "x")}
        scenario_restart(node1, sg, seen)
        check("restart: the same approver rules",
              {n: rules_of(node1, sg, n) for n in ("t", "x")} == rules)
        head = scenario_replay(node1, node2, sg, seen)
        scenario_reorg(node1, node2, sg, head)
    finally:
        h.stop_all()
        json.dump({"failed": h.FAILED, "evidence": EVIDENCE},
                  open(os.path.join(base, "report.json"), "w"), indent=2)
    say("")
    if h.FAILED:
        say(f"{len(h.FAILED)} check(s) FAILED:")
        for name in h.FAILED:
            say(f"  - {name}")
        return 1
    say("All checks passed.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=["provision", "run"])
    parser.add_argument("--dir", default=os.path.join(h.REPO, ".local", "recv-e2e"))
    parser.add_argument("--log-dir", default=os.path.join(h.REPO, ".local"))
    parser.add_argument("--overlay-worktree", action="store_true")
    parser.add_argument("--deadline", type=int, default=2400)
    args = parser.parse_args(argv)
    os.makedirs(args.log_dir, exist_ok=True)
    if args.mode == "provision":
        return provision(args.dir, args.overlay_worktree)
    h.require_native()
    return run(args.dir, args.log_dir, args.deadline)


if __name__ == "__main__":
    raise SystemExit(main())
