#!/usr/bin/env python3
"""End-to-end: the rules in force at any block, from the committed journal (#42).

Two real, disposable nodes with the NATIVE Tau engine and worker-backed
authority (the default on main). One account sends ordinary rule transactions;
`getrules [block]` must answer from a replay of the committed journal in a
separate worker, never from stored text:

  1. tip and EARLIER blocks: after `o26 = 7 && o27 = 9` (block h1) and
     `o26 = 3` (block h2), the tip runs o26 = 3 and o27 = 9; block h1 still
     answers o26 = 7; the block before h1 answers neither;
     An account with an account-wide authority rule and one of its own on policy
     part 2 shows, for every part and rule, who must approve a change and after
     how many blocks it runs without them, as main's own RPCs say;
  2. restart: the same block hashes give the same text, sha256 and
     spec_revision after the node is stopped and started again;
  3. reorganisation over real p2p delivery: node1 commits `o26 = 5` in block A
     at h3; node2, offline, builds a longer branch B (h3: `o28 = 1`, h4 empty).
     When node1 reconnects it switches to B: block A answers NOT_CANONICAL, the
     tip runs o26 = 3, o27 = 9 and o28 = 1 (never o26 = 5), the answer at h2 is
     unchanged, and both nodes return the same text at the same block;
  4. governance activation: `o26 = 7 && o27 = 9` is sent AGAIN (A, B, A), then
     a consensus rule update is voted and activated. Main re-initializes the
     evaluator from the stored units, each text once in first-sent order (A, B),
     so o26 = 3 is in force again. The view must say exactly that, list the
     RESET with the units it re-initialized from, replay from that RESET, keep
     the answer before the activation (o26 = 7), and agree across both nodes
     and a restart.

Reuses the isolation, provisioning and node harness of scripts/e2e_retractable.py.

USAGE
    python scripts/e2e_rules_at_block.py provision --dir .local/rab-e2e
    TAU_NATIVE_PATH=<dir with the tau module> \\
        python scripts/e2e_rules_at_block.py run --dir .local/rab-e2e
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import e2e_retractable as h  # noqa: E402  (the shared harness)

h.NETWORK_ID = "tau-rab-e2e"
h.RPC_PORTS = {"node1": 64752, "node2": 64762}
h.P2P_PORTS = {"node1": 64772, "node2": 64782}
h.ACTORS = ("miner", "author", "pad1", "pad2")

say, check, ok, produce, wait_until = h.say, h.check, h.ok, h.produce, h.wait_until

# --- where there is no git checkout (main's docker image) ----------------------
# Top-level names a node tree does not take from this one.
SKIP_IN_TREE = {".git", "data", "data_local", "logs", ".local", "__pycache__", ".venv", "venv",
                "node_modules", ".pytest_cache"}
# What main's standalone image sets for its one node; a harness node takes none
# of it, so two nodes never share a data directory or a key file.
IMAGE_ONLY_ENV = ("TAU_DATA_DIR", "TAU_PROGRAM_FILE", "TAU_MINER_PRIVKEY_PATH",
                  "TAU_MINER_PUBKEY_PATH", "TAU_HOST")


def _is_git_checkout() -> bool:
    import subprocess
    try:
        probe = subprocess.run(["git", "-C", h.REPO, "rev-parse", "--is-inside-work-tree"],
                               capture_output=True, text=True)
    except OSError:                       # no git at all, as in main's image
        return False
    return probe.returncode == 0 and probe.stdout.strip() == "true"


def assert_isolated(root, paths):
    """main's isolation check in a git checkout; without one, every node path
    must still lie under the harness directory and outside this tree."""
    if _is_git_checkout():
        return h.assert_isolated(root, paths)
    root, repo = os.path.realpath(root), os.path.realpath(h.REPO)
    for label, path in paths:
        rp = os.path.realpath(path)
        say(f"[isolation] {label}: {rp}")
        if not rp.startswith(root + os.sep) or rp.startswith(repo + os.sep):
            raise SystemExit(f"REFUSING: {label} resolves to {rp}, outside {root} or inside {repo}")


def provision(root, overlay=False):
    """main's provisioning in a git checkout (the committed code); where there is
    none, the files as they are, with the same keys and the same genesis."""
    import shutil
    import subprocess
    if _is_git_checkout():
        return h.provision(root, overlay)
    root = os.path.abspath(root)
    os.makedirs(root, exist_ok=True)
    # tau_native looks for the engine in a tau-lang checkout beside the tree.
    sibling, link = os.path.join(os.path.dirname(h.REPO), "tau-lang"), os.path.join(root, "tau-lang")
    if os.path.isdir(sibling) and not os.path.lexists(link):
        os.symlink(sibling, link)
    keys = h.make_keys()
    json.dump(keys, open(os.path.join(root, "keys.json"), "w"), indent=2)
    for node in ("node1", "node2"):
        tree = h.tree_of(root, node)
        os.makedirs(tree, exist_ok=True)
        say(f"Copying the tree into {tree} (not a git checkout)")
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
           "--base-fee", str(h.BASE_FEE), "--network-id", h.NETWORK_ID, "--approval-slots", "--out", "data/genesis.json"]
    for name, k in keys.items():
        if name != "miner":
            cmd += ["--account", f"{k['pk']}:{h.FUNDS}"]
    subprocess.run(cmd, cwd=h.tree_of(root, "node1"), check=True)
    shutil.copy(os.path.join(h.tree_of(root, "node1"), "data", "genesis.json"),
                os.path.join(h.tree_of(root, "node2"), "data", "genesis.json"))
    say(f"Provisioned {root}")
    return 0

U1 = "always ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] )."
U2 = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
UA = "always ( o26[t]:bv[24] = { 5 }:bv[24] )."
UB = "always ( o28[t]:bv[24] = { 1 }:bv[24] )."
# Keeps the genesis outputs the activation would otherwise drop (o6 eligibility
# input echo, o7 miner eligibility, o9 base fee), so the chain goes on after it.
UX = "always ( o29[t]:bv[24] = { 4 }:bv[24] && o29[t]:bv[24] = { 5 }:bv[24] )."
GOV = ("always ( o6[t]:bv[16] = i10[t]:bv[16] && o7[t]:bv[16] = { 1 }:bv[16] && "
       "o9[t]:bv[24] = { 10 }:bv[24] && o30[t]:bv[24] = { 2 }:bv[24] ).")
EVIDENCE = {}
# Whole conjuncts as the engine prints them, not bare numbers (genesis has { 1 }).
O26_7, O26_3, O26_5 = ("o26[t]:bv[24] = { %d }:bv[24]" % v for v in (7, 3, 5))
O27_9 = "o27[t]:bv[24] = { 9 }:bv[24]"
O28_1 = "o28[t]:bv[24] = { 1 }:bv[24]"


class Producer(h.Node):
    """A node that may also produce blocks (both hold the validator key)."""

    def env(self):
        env = super().env()
        for name in IMAGE_ONLY_ENV:
            env.pop(name, None)
        env["TAU_MINER_PRIVKEY"] = self.keys["miner"]["sk"]
        return env


class Rules(h.Signer):
    def gov(self, node, payload_extra, tx_type):
        seq, tip = self._envelope(node, "miner")
        payload = {"tx_type": tx_type, "sender_pubkey": self.pk("miner"),
                   "sequence_number": seq, "expiration_time": int(time.time()) + 3600,
                   "expire_at_height": tip + 1000, "fee_limit": "0", **payload_extra}
        return payload

    def rule(self, node, name, text):
        seq, tip = self._envelope(node, name)
        payload = {"tx_type": "user_tx", "sender_pubkey": self.pk(name), "sequence_number": seq,
                   "expiration_time": int(time.time()) + 3600, "expire_at_height": tip + 1000,
                   "fee_limit": "100000", "operations": {"0": text}}
        return self.submit(node, self.sign(name, payload))

    def policy_part(self, node, name, text, part):
        """Set one policy part through a rule-change request that names it."""
        seq, tip = self._envelope(node, name)
        payload = {"tx_type": "rule_change_request", "sender_pubkey": self.pk(name),
                   "sequence_number": seq, "expiration_time": int(time.time()) + 3600,
                   "expire_at_height": tip + 1000, "fee_limit": "100000",
                   "kind": 1, "part": part, "approvers": {}, "rule_text": text}
        return self.submit(node, self.sign(name, payload))


    def rule_change(self, node, name, kind, text, approvers, *, escape=None, **scope):
        """A rule change with approvers: `part=` for a policy part, `chain=` for
        an authority rule. Returns the answer and the request's id."""
        from consensus.approvals import parse_rule_change_request
        seq, tip = self._envelope(node, name)
        payload = self.tx.build_rule_change_request_tx(
            sender_pubkey=self.pk(name), sequence_number=seq,
            expiration_time=int(time.time()) + 3600, expire_at_height=tip + 1000,
            kind=kind, rule_text=text, fee_limit="100000", escape_blocks=escape,
            approvers={slot: self.pk(who) for slot, who in approvers.items()}, **scope)
        res = self.submit(node, self.sign(name, payload))
        return res, parse_rule_change_request(payload).request_id.hex()

    def vote(self, node, name, rid):
        seq, tip = self._envelope(node, name)
        return self.submit(node, self.sign(name, self.tx.build_transfer_vote_tx(
            sender_pubkey=self.pk(name), sequence_number=seq, request_id=rid,
            expiration_time=int(time.time()) + 3600, expire_at_height=tip + 1000,
            approve=True)))


def approver_rule(slot, key):
    return (f"always ( (i{slot}[t]:bv[384] = {{ #x{key} }}:bv[384]) ? "
            "(o5[t]:bv[24] = { #x000001 }:bv[24]) : (o5[t]:bv[24] = { #x000000 }:bv[24]) ).")


def needed(change):
    return (change.get("needs"), [j.get("name") for j in change.get("judged_by") or []],
            change.get("releases_after_blocks"))


def registry_of(node, address, ref=None):
    return (rules(node, ref, address).get("data") or {}).get("registry") or {}


def scenario_approver_rules(node, sg, seen, pad1):
    """An account with an account-wide R1 and an R1 of its own on part 2 (main
    #334): the view names every judge of every change, as main's own
    `getapprovalslots` and `getruleoffers` do, and an earlier block still
    answers with the rules it had."""
    say("1b. authority chains per part")
    seen["before_chains"] = node.head()["block_hash"]
    res, _ = sg.rule_change(node, "pad1", 4, approver_rule(19, sg.pk("pad2")), {})
    check("pad1: an account-wide R1", ok(res), json.dumps(res)[:300])
    check("mined", produce(node, node.height() + 1))
    res, rid = sg.rule_change(node, "pad1", 4, approver_rule(18, sg.pk("miner")),
                              {19: "pad2"}, chain=2, escape="never")
    check("pad1: an R1 of part 2, delay never", ok(res), json.dumps(res)[:300])
    check("mined", produce(node, node.height() + 1))
    waiting = registry_of(node, pad1)
    check("while it waits for pad2, the view lists the request with its chain and no R1 of part 2",
          [(r["part"], r["chain"], r["status"]) for r in waiting.get("rule_change_requests") or []
           if r["request_id"] == rid] == [(None, 2, 0)]
          and [c["chain"] for c in waiting.get("authority_chains") or []] == [0],
          waiting.get("rule_change_requests"))
    check("pad2 approves", ok(sg.vote(node, "pad2", rid)))
    check("mined", produce(node, node.height() + 1))
    reg = registry_of(node, pad1)
    parts = {p["part"]: needed(p["change"]) for p in reg.get("policy_parts") or []}
    check("part 1 needs the account-wide R1; part 2 needs its own R1 and the account-wide R1",
          parts == {1: ("approval", ["account-wide R1"], 1000),
                    2: ("approval", ["part 2 R1", "account-wide R1"], 1000)}, parts)
    chains = {(c["chain"], r["level"]): needed(r["change"])
              for c in reg.get("authority_chains") or [] for r in c["rules"]}
    check("each authority rule with its judges and its delay",
          chains == {(0, 1): ("approval", ["account-wide R1"], 1000),
                     (2, 1): ("approval", ["part 2 R1", "account-wide R1"], "never")}, chains)
    empty = reg.get("empty_parts") or {}
    check("an empty part can be filled with the account-wide R1's approval only",
          empty.get("parts") == [3, 4, 5, 6, 7, 8]
          and needed(empty["change"]) == ("approval", ["account-wide R1"], 1000), empty)
    mains = {}
    for kind, flag, scope, mine in (
            [(1, "--part", p, v) for p, v in parts.items()]
            + [(2 + 2 * level, "--chain", chain, v) for (chain, level), v in chains.items()]):
        told = node.rpc(f"getapprovalslots {pad1} --kind {kind} {flag} {scope}").get("data") or {}
        mains[f"{kind} {flag} {scope}"] = ([j.get("name") for j in told.get("judges") or []], mine[1])
    check("the judges are the ones main's own getapprovalslots names, for each change",
          mains and all(a == b for a, b in mains.values()), mains)
    offers = node.rpc(f"getruleoffers {pad1} all").get("data") or {}
    check("bodies and delays are the ones main's own getruleoffers lists",
          {(r["chain"], r["level"]): (r["body"], r["escape_blocks"])
           for r in offers.get("authority_rules") or []}
          == {(c["chain"], r["level"]): (r["body"], r["change"]["releases_after_blocks"])
              for c in reg["authority_chains"] for r in c["rules"]}
          and {p["part"]: (p["body"], p["escape_blocks"]) for p in offers.get("policy_parts") or []}
          == {p["part"]: (p["body"], p["change"]["releases_after_blocks"])
              for p in reg["policy_parts"]}, offers.get("authority_rules"))
    check("the stored delay is not listed as a rule", reg.get("other_clauses") == [], reg.get("other_clauses"))
    seen["chains_block"] = node.head()["block_hash"]
    SEEN_REG["chains"] = (parts, chains)
    old = registry_of(node, pad1, seen["before_chains"])
    check("at the block before them: two parts, no authority rule, a change is immediate",
          old.get("source") == "folded" and old.get("authority_chains") == []
          and [needed(p["change"]) for p in old["policy_parts"]] == [("immediate", [], None)] * 2, old)


def rules(node, ref=None, *extra):
    t0 = time.time()
    args = [str(a) for a in extra] + ([str(ref)] if ref is not None else [])
    res = node.rpc(" ".join(["getrules"] + args), timeout=600)
    res["_seconds"] = round(time.time() - t0, 3)
    return res


def spec_of(res):
    return ((res.get("data") or {}).get("running_spec") or {})


def has(res, *needles, absent=()):
    text = spec_of(res).get("text", "")
    return all(n in text for n in needles) and not any(a in text for a in absent)


TX = {}


def send_rule(node, sg, text, label, who="author"):
    res = sg.rule(node, who, text)
    check(f"{label}: admitted", ok(res), json.dumps(res)[:400])
    TX[label] = (res.get("data") or {}).get("tx_hash")
    target = node.height() + 1
    check(f"{label}: mined", produce(node, target))
    return node.head()


def scenario_blocks(node, sg):
    say("1. tip and earlier blocks")
    g = rules(node)
    check("genesis tip: answered from the journal", ok(g), g)
    h0 = node.head()
    b1 = send_rule(node, sg, U1, "unit 1 (o26=7, o27=9)")
    b2 = send_rule(node, sg, U2, "unit 2 (o26=3)")
    tip = rules(node)
    d = tip.get("data") or {}
    check("tip: o26 = 3 and o27 = 9, never o26 = 7",
          has(tip, O26_3, O27_9, absent=(O26_7,)), spec_of(tip))
    check("tip: read at the head block", d.get("block_hash") == b2["block_hash"], d.get("block_hash"))
    revs = [r for r in d.get("revisions") or [] if r.get("rule_text") in (U1, U2)]
    check("tip: both rules in the journal, with the block that committed each",
          [(r["rule_text"], r["block_hash"]) for r in revs]
          == [(U1, b1["block_hash"]), (U2, b2["block_hash"])], revs)
    check("tip: the engine's outcome for each", all(r.get("outcome") for r in revs),
          [r.get("outcome") for r in revs])
    st = {r["rule_text"]: (r.get("status"), r.get("owns")) for r in revs}
    check("per rule: U1 partially displaced, owns only o27 = 9",
          st.get(U1, (None,))[0] == "partially_displaced" and st[U1][1] == [O27_9], st.get(U1))
    check("per rule: U2 in force, owns o26 = 3",
          st.get(U2, (None,))[0] == "in_force" and st[U2][1] == [O26_3], st.get(U2))
    said = {r["rule_text"]: ((r.get("implied") or {}).get("value"), r.get("enforced")) for r in revs}
    check("the engine's verdict at the tip: it implies U2 as sent, and U1 only in part",
          said.get(U2) == (True, "yes") and said.get(U1) == (False, "in_part"), said)
    said1 = {r["rule_text"]: ((r.get("implied") or {}).get("value"), r.get("enforced")) for r in
             (rules(node, b1["block_hash"]).get("data") or {}).get("revisions") or []}
    check("the engine's verdict at h1: it implies U1 as sent", said1.get(U1) == (True, "yes"),
          said1.get(U1))
    at1_revs = {r["rule_text"]: r.get("status") for r in
                (rules(node, b1["block_hash"]).get("data") or {}).get("revisions") or []}
    check("per rule at h1: U1 fully in force", at1_revs.get(U1) == "in_force", at1_revs.get(U1))
    stored = (node.rpc("getgovernance").get("data") or {}).get("application_rules", "")
    check("stored application_rules still hold o26 = 7 (why stored text is not the answer)",
          "o26[t]:bv[24] = { 7 }" in stored)
    at1 = rules(node, b1["block_hash"])
    check("block h1 by hash: o26 = 7 and o27 = 9", has(at1, O26_7, O27_9), spec_of(at1))
    at1n = rules(node, int(b1["header"]["block_number"]))
    check("block h1 by height: same answer", spec_of(at1n).get("text_sha256")
          == spec_of(at1).get("text_sha256"))
    check("h1 runs an earlier spec_revision than the tip",
          (spec_of(at1).get("spec_revision") or 0) < (spec_of(tip).get("spec_revision") or 0),
          (spec_of(at1).get("spec_revision"), spec_of(tip).get("spec_revision")))
    at0 = rules(node, h0["block_hash"])
    check("block before h1: neither rule", ok(at0) and has(at0, absent=(O26_7, O27_9, O26_3)),
          spec_of(at0))
    EVIDENCE["timings"] = {"tip_first": tip["_seconds"], "h1_first": at1["_seconds"],
                           "h1_cached": at1n["_seconds"],
                           "replay_seconds_h1": spec_of(at1).get("replay_seconds"),
                           "replayed_entries_h1": spec_of(at1).get("replayed_entries"),
                           "replay_seconds_tip": spec_of(tip).get("replay_seconds"),
                           "replayed_entries_tip": spec_of(tip).get("replayed_entries")}
    say(f"  timings: {EVIDENCE['timings']}")
    return {"b0": h0, "b1": b1, "b2": b2, "tip": tip, "at1": at1}


PART_TWO = ("always ( (i1[t]:bv[24] > { #x0003e8 }:bv[24]) ? "
            "( o5[t]:bv[24] = { #x000000 }:bv[24] ) : "
            "( o5[t]:bv[24] = { #x000001 }:bv[24] ) ).")
SPEND_LIMIT = ("always ( (i1[t]:bv[24] > { #x0001f4 }:bv[24]) ? "
               "( o5[t]:bv[24] = { #x000000 }:bv[24] ) : "
               "( o5[t]:bv[24] = { #x000001 }:bv[24] ) ).")


def scenario_account(node, sg, seen):
    say("1b. who sent each rule, the account view, and the two replays")
    author, pad1 = sg.pk("author"), sg.pk("pad1")
    tip = rules(node)
    d = tip.get("data") or {}
    revs = {r["rule_text"]: r for r in d.get("revisions") or [] if r.get("rule_text") in (U1, U2)}
    check("each rule is tied to its transaction and sender by block position",
          all(revs.get(u, {}).get("attribution") == "block_position"
              and revs[u].get("submitter") == author for u in (U1, U2))
          and revs[U1].get("tx_hash") == TX["unit 1 (o26=7, o27=9)"]
          and revs[U2].get("tx_hash") == TX["unit 2 (o26=3)"],
          {u: (r.get("attribution"), r.get("tx_hash")) for u, r in revs.items()})
    check("U1 names the transaction that displaced its o26 = 7",
          [x.get("tx_hash") for x in revs.get(U1, {}).get("displaced_by") or []]
          == [TX["unit 2 (o26=3)"]], revs.get(U1, {}).get("displaced_by"))
    origins = {r.get("origin") for r in d.get("revisions") or []}
    check("genesis rules are listed as genesis, not as anyone's", "genesis" in origins, origins)
    text = spec_of(tip).get("text", "")
    check("the text is canonical: address streams at bv[384], none interned",
          "bv[384]" in text and "bv[8]" not in text
          and spec_of(tip).get("representation") == "canonical", text[:300])
    check("the default answer came from the rules-only replay, with no fallback",
          spec_of(tip).get("mode") == "rules_only" and "rules_only_failed" not in spec_of(tip),
          spec_of(tip))
    for label, ref in (("tip", seen["b2"]["block_hash"]), ("h1", seen["b1"]["block_hash"])):
        fast, slow = rules(node, ref), rules(node, ref, "full")
        check(f"{label}: replaying every entry gives the same text as replaying the rules only",
              spec_of(slow).get("mode") == "full"
              and spec_of(slow).get("text_sha256") == spec_of(fast).get("text_sha256")
              and spec_of(slow).get("replayed_entries", 0) > spec_of(fast).get("replayed_entries", 0),
              (spec_of(slow).get("mode"), spec_of(slow).get("replayed_entries"),
               spec_of(fast).get("replayed_entries")))
    send_rule(node, sg, SPEND_LIMIT, "pad1 o5 policy", who="pad1")
    after = rules(node)
    check("an o5 policy does not enter the shared spec or the journal's rules",
          spec_of(after).get("text_sha256") == spec_of(tip).get("text_sha256")
          and SPEND_LIMIT not in [r.get("rule_text") for r in (after.get("data") or {}).get("revisions") or []])
    mine = rules(node, None, author).get("data") or {}
    check("getrules <author>: exactly the author's two rules, no registry rule",
          [r.get("rule_text") for r in mine.get("revisions") or []] == [U1, U2]
          and (mine.get("registry") or {}).get("available") is True
          and mine["registry"].get("policy_parts") == []
          and mine["registry"].get("authority_chains") == [], mine.get("registry"))
    theirs = rules(node, None, pad1).get("data") or {}
    r0 = ((theirs.get("registry") or {}).get("policy_parts") or [{}])[0]
    check("getrules <pad1>: no shared-spec rule; its o5 policy is part 1, changed at once",
          theirs.get("revisions") == [] and r0.get("part") == 1 and (r0.get("body") or "").strip()
          and needed(r0.get("change") or {}) == ("immediate", [], None), theirs.get("registry"))
    EVIDENCE["pad1_registry"] = theirs.get("registry")
    old = (rules(node, seen["b1"]["block_hash"], pad1).get("data") or {}).get("registry") or {}
    check("at a block before the policy: the registry is folded, checked against the root "
          "recorded for that block, and pad1 has no policy yet",
          old.get("available") is True and old.get("source") == "folded"
          and old.get("policy_parts") == [], old)
    seen["policy_block"] = node.head()
    SEEN_REG["pad1"], SEEN_REG["r0"] = pad1, r0.get("sha256")
    # A second policy part (main e01457b), set through a request that names it.
    res = sg.policy_part(node, "pad1", PART_TWO, 2)
    check("pad1 policy part 2: admitted", ok(res), json.dumps(res)[:400])
    check("pad1 policy part 2: mined", produce(node, node.height() + 1))
    reg = (rules(node, None, pad1).get("data") or {}).get("registry") or {}
    mains = {p.get("part"): p.get("body") for p in
             (node.rpc(f"getruleoffers {pad1} all").get("data") or {}).get("policy_parts") or []}
    check("getrules <pad1>: policy parts 1 and 2, the same bodies main's own getruleoffers "
          "lists at the tip; a transfer passes when every part allows it",
          [p.get("part") for p in reg.get("policy_parts") or []] == [1, 2]
          and {p["part"]: p["body"] for p in reg["policy_parts"]} == mains
          and reg.get("transfer_passes_when") == "every policy part allows it",
          (reg.get("policy_parts"), mains))
    one = (rules(node, seen["policy_block"]["block_hash"], pad1).get("data") or {}).get("registry") or {}
    check("at the block before part 2: one part, folded and checked against that block's root",
          one.get("available") is True and one.get("source") == "folded"
          and [p.get("part") for p in one.get("policy_parts") or []] == [1], one.get("policy_parts"))
    scenario_approver_rules(node, sg, seen, pad1)
    everything = rules(node).get("data") or {}
    genesis = [(r.get("status"), (r.get("implied") or {}).get("value"), r.get("enforced"),
                (r.get("implied") or {}).get("reason"))
               for r in everything.get("revisions") or [] if r.get("origin") == "genesis"]
    check("every genesis rule in force is implied by the spec, on the engine's word",
          genesis and all(v is True and e == "yes" for st, v, e, _ in genesis if st == "in_force")
          and sum(1 for st, *_ in genesis if st == "in_force") >= 5, genesis)
    check("a rule the engine gives no verdict on says so in the engine's words, and reads unknown",
          all(e == "unknown" and str(why or "").startswith("the engine gave no verdict: ")
              for _, v, e, why in genesis if v is None), genesis)
    EVIDENCE["genesis_rules"] = genesis
    EVIDENCE["units_at_tip"] = len(everything.get("units") or [])
    # Two answers as a wallet gets them, kept with the evidence.
    EVIDENCE["sample_author"] = (rules(node, None, author).get("data") or {})
    EVIDENCE["sample_pad1"] = (rules(node, None, pad1).get("data") or {})
    EVIDENCE["sample_pad1_registry"] = EVIDENCE["sample_pad1"].get("registry")
    wallet_reads(EVIDENCE["sample_author"], EVIDENCE["sample_pad1"])
    seen["b2"], seen["tip"] = node.head(), rules(node)


def wallet_reads(author_answer, parts_answer):
    """The web wallet's own code reads the live answers: what it would show a
    user is what the node said (bounty 02: any wallet can show its user which
    rules protect the account)."""
    import shutil
    import subprocess
    node_bin = shutil.which("node") or shutil.which("nodejs")
    usable = False
    if node_bin:
        try:
            usable = subprocess.run([node_bin, "--version"], capture_output=True, timeout=30).returncode == 0
        except Exception:
            usable = False
    if not usable:
        say("  (node.js is not available here: the web wallet check is skipped)")
        EVIDENCE["wallet_shows"] = "skipped: no node.js"
        return
    app_js = os.path.join(h.REPO, "web-wallet", "app.js")
    if not os.path.exists(app_js):
        say("  (the web wallet is not in this tree: the web wallet check is skipped)")
        EVIDENCE["wallet_shows"] = "skipped: no web-wallet/app.js"
        return
    src = open(app_js, encoding="utf-8").read()
    import re as _re
    pick = lambda name: _re.search(rf"^function {name}\(.*?^\}}\n", src, _re.S | _re.M).group(0)
    script = (pick("rulesViewSummary")
              + "const v = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
              + "process.stdout.write(JSON.stringify(v.map(rulesViewSummary)));\n")
    res = subprocess.run([node_bin, "-e", script], input=json.dumps([author_answer, parts_answer]).encode(),
                         capture_output=True, timeout=60)
    check("the web wallet's code reads the live answers", res.returncode == 0, res.stderr[-300:])
    if res.returncode != 0:
        return
    shown_author, shown_parts = json.loads(res.stdout)
    want = {"yes": "Enforced", "in_part": "Partly enforced", "no": "Not enforced", "unknown": "Unknown"}
    check("the wallet shows each rule of the account with the node's verdict",
          [r["label"] for r in shown_author["rules"]]
          == [want.get(r.get("enforced"), "Unknown") for r in author_answer.get("revisions") or []
              if r.get("outcome") != "RESET"]
          and len(shown_author["rules"]) == 2, [r["label"] for r in shown_author["rules"]])
    check("the wallet shows another account's two policy parts and that a transfer must pass both",
          [p["body"] for p in shown_parts["parts"]]
          == [p["body"] for p in (parts_answer.get("registry") or {}).get("policy_parts") or []]
          and len(shown_parts["parts"]) == 2 and "every one of its 2 policy parts" in shown_parts["partsRule"],
          shown_parts["partsRule"])
    check("the wallet says who must approve a change to each part",
          [p["change"] for p in shown_parts["parts"]] == [
              "A change needs the approval of account-wide R1; without it, it takes effect "
              "after 1000 blocks.",
              "A change needs the approval of part 2 R1 and account-wide R1; without it, it "
              "takes effect after 1000 blocks."], [p["change"] for p in shown_parts["parts"]])
    EVIDENCE["wallet_shows"] = {"author": [(r["label"], r["status"]) for r in shown_author["rules"]],
                                "parts": shown_parts["partsRule"],
                                "changes": [p["change"] for p in shown_parts["parts"]]}


SEEN_REG = {}


def check_registry_history(node, seen, label):
    """The policy block is an earlier block by now: part 1 must come from the fold."""
    reg = (rules(node, seen["policy_block"]["block_hash"], SEEN_REG["pad1"]).get("data")
           or {}).get("registry") or {}
    check(f"{label}: pad1's part 1 at the block that set it, folded and root-checked",
          reg.get("available") is True and reg.get("source") == "folded"
          and [p.get("sha256") for p in reg.get("policy_parts") or []] == [SEEN_REG["r0"]]
          and str(reg.get("checked_against", "")).startswith("the block header's state_hash "),
          reg)
    before = (rules(node, seen["b1"]["block_hash"], SEEN_REG["pad1"]).get("data")
              or {}).get("registry") or {}
    check(f"{label}: and no policy at the block before it",
          before.get("available") is True and before.get("policy_parts") == [], before)
    chained = registry_of(node, SEEN_REG["pad1"], seen["chains_block"])
    check(f"{label}: at the block that set its authority rules, the same judges and delays",
          chained.get("available") is True and chained.get("source") == "folded"
          and ({p["part"]: needed(p["change"]) for p in chained["policy_parts"]},
               {(c["chain"], r["level"]): needed(r["change"])
                for c in chained["authority_chains"] for r in c["rules"]}) == SEEN_REG["chains"],
          chained)


def answer_key(res):
    d = res.get("data") or {}
    return d.get("block_hash"), spec_of(res).get("text_sha256"), spec_of(res).get("spec_revision")


def scenario_restart(node, seen):
    say("2. restart")
    node.stop()
    node.start()
    check("node1 restarted", node.wait_ready())
    for label, ref, before in (("h1", seen["b1"]["block_hash"], seen["at1"]),
                               ("tip", seen["b2"]["block_hash"], seen["tip"])):
        again = rules(node, ref)
        check(f"restart: {label} same block, sha256 and spec_revision",
              answer_key(again) == answer_key(before), (answer_key(again), answer_key(before)))


def scenario_reorg(node1, node2, sg, seen):
    say("3. reorganisation over p2p")
    node1.peer_id = node1.peer_id or node1._peer_id()
    node2.bootstrap = [{"peer_id": node1.peer_id,
                        "addrs": [f"/ip4/127.0.0.1/tcp/{node1.p2p_port}"]}]
    node2.start()
    check("node2 ready", node2.wait_ready())
    check("node2 syncs to h2", wait_until(
        lambda: node2.head().get("block_hash") == seen["b2"]["block_hash"], "node2 at h2", 300))
    follower = rules(node2, seen["b2"]["block_hash"])
    check("node2: same answer at h2 as node1", answer_key(follower) == answer_key(seen["tip"]),
          (answer_key(follower), answer_key(seen["tip"])))
    node2.stop()

    a3 = send_rule(node1, sg, UA, "branch A: o26=5 at h3")
    at_a = rules(node1, a3["block_hash"])
    check("branch A tip: o26 = 5", has(at_a, O26_5), spec_of(at_a))
    node1.stop()

    node2.bootstrap = []
    node2.start()
    check("node2 restarted alone", node2.wait_ready())
    b3 = send_rule(node2, sg, UB, "branch B: o28=1 at h3")
    check("branch B: h4 (empty)", produce(node2, node2.height() + 1, allow_empty=True))
    b4 = node2.head()
    check("branch B is longer", int(b4["header"]["block_number"]) > int(a3["header"]["block_number"]))
    on_b = rules(node2)
    node2.peer_id = node2._peer_id()

    node1.bootstrap = [{"peer_id": node2.peer_id,
                        "addrs": [f"/ip4/127.0.0.1/tcp/{node2.p2p_port}"]}]
    node1.start()
    check("node1 restarted, connected to node2", node1.wait_ready())
    check("node1 reorganises onto branch B", wait_until(
        lambda: node1.head().get("block_hash") == b4["block_hash"], "node1 on B", 420, 3.0),
        node1.head().get("block_hash"))
    orphan = rules(node1, a3["block_hash"])
    code = (orphan.get("error") or {}).get("code")
    check("orphaned block A answers NOT_CANONICAL", code == "NOT_CANONICAL", orphan)
    tip = rules(node1)
    check("node1 tip: o26 = 3, o27 = 9, o28 = 1, never o26 = 5",
          has(tip, O26_3, O27_9, O28_1, absent=(O26_5, O26_7)), spec_of(tip))
    check("node1 and node2 agree at the new tip", answer_key(tip) == answer_key(on_b),
          (answer_key(tip), answer_key(on_b)))
    revs = [r.get("rule_text") for r in (tip.get("data") or {}).get("revisions") or []]
    check("journal after the reorg: UB recorded, UA gone", UB in revs and UA not in revs)
    back = rules(node1, seen["b2"]["block_hash"])
    check("answer at h2 unchanged by the reorg", answer_key(back) == answer_key(seen["tip"]),
          (answer_key(back), answer_key(seen["tip"])))
    check_registry_history(node1, seen, "after the reorg (rebuilt from genesis) on node1")
    check_registry_history(node2, seen, "on node2, which followed over p2p")
    b3x = rules(node1, b3["block_hash"])
    check("block B at h3 by hash on node1: o28 = 1", has(b3x, O28_1), spec_of(b3x))


def scenario_noop_and_refused(node, sg):
    say("4a. a rule that changes nothing, and a rule the engine refuses")
    tip0 = rules(node)
    nb = send_rule(node, sg, U2, "U2 again (already in force)")
    after = rules(node)
    revs = [r for r in (after.get("data") or {}).get("revisions") or []
            if r.get("rule_text") == U2]
    # The engine's revision outcome is ACCEPTED_CHANGED here (spec_revision
    # advances) although the spec it runs is the same text: the status comes
    # from the spec the engine runs, not from the outcome.
    check("U2 again: recorded at its block, status no_change, owns nothing",
          revs and revs[-1].get("block_hash") == nb["block_hash"]
          and revs[-1].get("status") == "no_change" and revs[-1].get("owns") == [],
          revs[-1:] if revs else after)
    EVIDENCE["resend_outcome"] = revs[-1].get("outcome") if revs else None
    check("U2 again: the spec text is unchanged", spec_of(after).get("text_sha256")
          == spec_of(tip0).get("text_sha256"))
    res = sg.rule(node, "author", UX)
    tx = (res.get("data") or {}).get("tx_hash")
    produce(node, node.height() + 1, allow_empty=True)
    st = node.txstatus(tx) if tx else {"admission": res}
    EVIDENCE["refused_rule"] = {"admission": res.get("status"), "status": st.get("status"),
                                "reason": st.get("reason") or (res.get("error") or {})}
    say(f"  refused rule: {EVIDENCE['refused_rule']}")
    check("a refused rule never reaches a canonical block (dropped or not admitted)",
          not ok(res) or st.get("status") != "confirmed", st)
    final = rules(node)
    check("and the rules in force are unchanged by it",
          spec_of(final).get("text_sha256") == spec_of(after).get("text_sha256"))


def scenario_activation(node1, node2, sg):
    say("4. governance activation re-initializes the evaluator")
    a2 = send_rule(node1, sg, U1, "A again (o26=7, o27=9)")
    before = rules(node1)
    check("A again: o26 = 7 in force", has(before, O26_7, O27_9), spec_of(before))
    bst = [(r.get("rule_text"), r.get("status")) for r in
           (before.get("data") or {}).get("revisions") or [] if r.get("rule_text") in (U1, U2)]
    check("per rule before the activation: U1, U2, U2, U1 = partially displaced, displaced, "
          "no_change, in force",
          [x[1] for x in bst] == ["partially_displaced", "displaced", "no_change", "in_force"], bst)
    brs = [r for r in (before.get("data") or {}).get("revisions") or []
           if r.get("rule_text") in (U1, U2)]
    check("before the activation: the second sendings of A and B point to the first",
          len(brs) == 4 and (brs[2].get("same_text_as") or {}).get("journal_seq") == brs[1]["journal_seq"]
          and (brs[3].get("same_text_as") or {}).get("journal_seq") == brs[0]["journal_seq"],
          [(r.get("status"), r.get("same_text_as")) for r in brs])
    gov = (node1.rpc("getgovernance").get("data") or {})
    activate_at = int(gov.get("min_activation_height_for_next_update") or node1.height() + 2) + 3
    upd = sg.gov(node1, {"rule_revisions": [GOV], "activate_at_height": activate_at},
                 "consensus_rule_update")
    from consensus.serialization import compute_update_id
    uid = compute_update_id([GOV], activate_at, None).hex()
    res = sg.submit(node1, sg.sign("miner", upd))
    check("governance update admitted", ok(res), json.dumps(res)[:300])
    check("update mined", produce(node1, node1.height() + 1))
    vote = sg.gov(node1, {"update_id": uid, "approve": True}, "consensus_rule_vote")
    res = sg.submit(node1, sg.sign("miner", vote))
    check("vote admitted", ok(res), json.dumps(res)[:300])
    check("vote mined", produce(node1, node1.height() + 1))
    check("chain reaches the activation height",
          produce(node1, activate_at + 1, allow_empty=True), (node1.height(), activate_at))
    after = rules(node1)
    d = after.get("data") or {}
    resets = [r for r in d.get("revisions") or [] if r.get("outcome") == "RESET"]
    check("a RESET is in the journal, with the units it re-initialized from",
          bool(resets) and resets[-1].get("reinitialized_from"), resets[-1:] if resets else after)
    if resets:
        units = resets[-1]["reinitialized_from"]
        EVIDENCE["reset_units"] = units
        idx = [i for i, t in enumerate(units) if "o26" in t]
        say(f"  RESET units with o26, in order: {[units[i] for i in idx]}")
    mine = [r for r in d.get("revisions") or [] if r.get("rule_text") in (U1, U2)]
    ast = [(r.get("rule_text"), r.get("status"), bool(r.get("held_since_reset")),
            (r.get("same_text_as") or {}).get("journal_seq")) for r in mine]
    EVIDENCE["after_activation_per_rule"] = ast
    # A, B, A, then the activation re-applies A and B once each, in first-sent
    # order. The first A holds A: o26 = 7 is gone (B's unit took o26), o27 = 9
    # stays. The first B holds B, in force again. The second sendings point to
    # the first.
    check("per rule after the activation: each unit held by its first sender, the later "
          "sendings point to it",
          len(mine) == 4 and [x[1] for x in ast[:2]] == ["partially_displaced", "in_force"]
          and ast[0][2] and ast[1][2]
          and ast[2][3] == mine[1]["journal_seq"] and ast[3][3] == mine[0]["journal_seq"], ast)
    check("the first A owns o27 = 9 after the activation and names B's unit as what took o26",
          mine and mine[0].get("owns") == [O27_9]
          and any(x.get("in_reset") for x in mine[0].get("displaced_by") or []),
          mine[0] if mine else None)
    check("the RESET's units are the rules the activation block's state hash commits to",
          ((d.get("verified") or {}).get("reset_units") or {}).get("ok") is True,
          (d.get("verified") or {}).get("reset_units"))
    by_unit = {u["conjunct"]: u.get("reinitialized_from") for u in d.get("units") or []}
    check("the unit o26 = 3 is attributed to U2 inside the RESET", by_unit.get(O26_3) == U2,
          by_unit.get(O26_3))
    check("the view replayed from that RESET",
          spec_of(after).get("replay_started_at_reset") is True, spec_of(after))
    EVIDENCE["after_activation_o26"] = [c for c in ("{ 3 }", "{ 7 }")
                                        if "o26[t]:bv[24] = " + c in spec_of(after).get("text", "")]
    check("after the activation: o26 = 3 in force again, not 7 (A, B, A became A, B)",
          has(after, O26_3, O27_9, absent=(O26_7,)), spec_of(after))
    old = rules(node1, a2["block_hash"])
    check("block before the activation still answers o26 = 7", has(old, O26_7), spec_of(old))
    check("node2 reaches the same head", wait_until(
        lambda: node2.head().get("block_hash") == d.get("block_hash"), "node2 head", 300))
    other = rules(node2, d.get("block_hash"))
    check("node2: same answer after the activation", answer_key(other) == answer_key(after),
          (answer_key(other), answer_key(after)))
    node1.stop()
    node1.start()
    check("node1 restarted after the activation", node1.wait_ready())
    again = rules(node1, d.get("block_hash"))
    check("restart after the activation: same answer", answer_key(again) == answer_key(after),
          (answer_key(again), answer_key(after)))
    EVIDENCE["activation_timing"] = {"first": after["_seconds"],
                                     "replayed_entries": spec_of(after).get("replayed_entries"),
                                     "journal_sequence": d.get("journal_sequence")}


def scenario_steps_only(node, sg):
    say("5. a block that adds steps and no rule")
    before = rules(node)
    res = None
    for _ in range(20):                      # ADMISSION_UNAVAILABLE is transient
        res = sg.transfer(node, "author", "miner", 1)
        if (res.get("error") or {}).get("code") != "ADMISSION_UNAVAILABLE":
            break
        time.sleep(2.0)
    check("a transfer is admitted", ok(res), json.dumps(res)[:300])
    check("its block is mined", produce(node, node.height() + 1))
    tip = node.head()
    after = rules(node)
    b, d = before.get("data") or {}, after.get("data") or {}
    links = (d.get("verified") or {}).get("links") or {}
    check("the new tip has more journal entries and the same rule entries",
          d.get("block_hash") == tip.get("block_hash")
          and int(d.get("journal_sequence") or 0) > int(b.get("journal_sequence") or 0)
          and [r.get("journal_seq") for r in d.get("revisions") or []]
          == [r.get("journal_seq") for r in b.get("revisions") or []],
          (d.get("block_hash"), d.get("journal_sequence"), b.get("journal_sequence")))
    check("it is answered from the replay already made, once the new entries are link-checked",
          d.get("cached") is True and int(links.get("entries_checked_now") or 0) >= 1
          and spec_of(after).get("text_sha256") == spec_of(before).get("text_sha256")
          and spec_of(after).get("spec_revision") == spec_of(before).get("spec_revision"),
          (d.get("cached"), links, spec_of(after).get("spec_revision")))
    slow = rules(node, None, "full")
    check("replaying every entry, the new step included, gives the same text",
          spec_of(slow).get("mode") == "full"
          and spec_of(slow).get("text_sha256") == spec_of(after).get("text_sha256")
          and spec_of(slow).get("replayed_entries", 0) > spec_of(after).get("replayed_entries", 0),
          (spec_of(slow).get("mode"), spec_of(slow).get("replayed_entries")))
    EVIDENCE["steps_only_block"] = {"answer_seconds": after["_seconds"], "links": links,
                                    "full_seconds": slow["_seconds"]}
    say(f"  steps-only block: {EVIDENCE['steps_only_block']}")


def run(base, log_dir, deadline):
    base = os.path.abspath(base)
    h.DEADLINE[0] = time.time() + deadline
    keys = json.load(open(os.path.join(base, "keys.json")))
    node1 = Producer("node1", base, keys, os.path.join(log_dir, "rab-e2e-node1.log"), mining=False)
    node2 = Producer("node2", base, keys, os.path.join(log_dir, "rab-e2e-node2.log"), mining=False)
    assert_isolated(base, node1.paths() + node2.paths())
    for node in (node1, node2):
        if os.path.exists(node.db_path):
            raise SystemExit(f"REFUSING: {node.db_path} already exists; re-provision for a clean run")
    import atexit
    atexit.register(h.stop_all)
    sg = Rules(keys, node1.tree)
    try:
        node1.start()
        if not node1.wait_ready():
            say("node1 did not become ready")
            return 2
        seen = scenario_blocks(node1, sg)
        scenario_account(node1, sg, seen)
        scenario_restart(node1, seen)
        scenario_reorg(node1, node2, sg, seen)
        scenario_noop_and_refused(node1, sg)
        scenario_activation(node1, node2, sg)
        scenario_steps_only(node1, sg)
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
    parser.add_argument("--dir", default=os.path.join(h.REPO, ".local", "rab-e2e"))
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
