#!/usr/bin/env python3
"""Cost of `getrules` as the committed journal grows (bounty 02, #42).

One real node with the NATIVE engine and worker-backed authority. Main caps
the shared user rules at 10 (the consensus rule budget), so the journal does
not grow with rules. Empty blocks add nothing either (measured: 100 empty
blocks, 0 entries). It grows with the transactions the engine steps. So: 9 user
rules (rule k writes `o(26 + k mod 5) = k`, so later rules displace earlier
ones), then ordinary transfers, three per block. At each checkpoint (60, 180,
360 transfers) it measures, over RPC:

  * the first answer at the tip. At the first checkpoint that is a replay of
    the rule entries and the engine's verdict on each rule; at the later ones
    no rule was added, so it is the link check of the entries added since and
    the replay already made,
  * the same answer again,
  * a replay of every entry (`full`),
  * the answer at a block halfway down the chain,

and at the end, after a restart of the node, the first answer of a node that
remembers nothing: the link check of the whole journal, a replay, the questions.
It checks that the newest rule of every stream is the one in force.

USAGE
    python scripts/scale_rules_at_block.py provision --dir .local/rab-scale
    TAU_NATIVE_PATH=<dir> python scripts/scale_rules_at_block.py run --dir .local/rab-scale
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import e2e_retractable as h  # noqa: E402
import e2e_rules_at_block as rab  # noqa: E402  (ports, Producer, Rules, rules())

say, check, ok, produce = h.say, h.check, h.ok, h.produce
AUTHORS = ("author", "pad1", "pad2")
CHECKPOINTS = (60, 180, 360)
STREAMS = 5
RULES = 9


def retry(fn, tries=20):
    """ADMISSION_UNAVAILABLE is transient (authority warming up): resubmit."""
    for _ in range(tries):
        res = fn()
        if (res.get("error") or {}).get("code") != "ADMISSION_UNAVAILABLE":
            return res
        time.sleep(2.0)
    return res


def rule(k):
    return "always ( o%d[t]:bv[24] = { %d }:bv[24] )." % (26 + k % STREAMS, k)


# What the view stores per block, read from the node's own database (read-only):
# the state parts the header check reads, the texts they point to (each once),
# and the blocks recorded as carrying a rule transaction.
VIEW_TABLES = {
    "rule_state_parts_v1": "length(block_hash) + 8 + length(cons_sha256) + length(app_sha256)"
                           " + length(accounts_hash) + length(meta_sha256)",
    "rule_state_texts_v1": "length(sha256) + length(text)",
    "rule_carriers_v1": "length(block_hash) + 16",
}


def storage(node):
    import sqlite3
    con = sqlite3.connect(f"file:{node.db_path}?mode=ro", uri=True, timeout=10)
    try:
        blocks = con.execute("SELECT COUNT(*) FROM blocks").fetchone()[0]
        out = {"blocks": blocks}
        for table, size in VIEW_TABLES.items():
            rows, total = con.execute(f"SELECT COUNT(*), COALESCE(SUM({size}), 0) FROM {table}").fetchone()
            out[table] = {"rows": rows, "payload_bytes": total}
        try:
            pages = dict(con.execute("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name").fetchall())
            out["on_disk_bytes"] = {n: pages.get(n) for n in list(VIEW_TABLES) + ["idx_rule_carriers_height", "blocks"]}
        except sqlite3.Error as exc:     # dbstat is a compile-time option
            out["on_disk_bytes"] = f"dbstat not available: {exc}"
        parts = out["rule_state_parts_v1"]
        out["parts_bytes_per_block"] = round(parts["payload_bytes"] / max(parts["rows"], 1), 1)
        check("every block after genesis has its state parts recorded", parts["rows"] >= blocks - 1, (parts["rows"], blocks))
        return out
    finally:
        con.close()


def run(base, log_dir, deadline):
    base = os.path.abspath(base)
    h.DEADLINE[0] = time.time() + deadline
    keys = json.load(open(os.path.join(base, "keys.json")))
    node = rab.Producer("node1", base, keys, os.path.join(log_dir, "rab-scale-node1.log"),
                        mining=False)
    rab.assert_isolated(base, node.paths())
    if os.path.exists(node.db_path):
        raise SystemExit(f"REFUSING: {node.db_path} exists; re-provision")
    import atexit
    atexit.register(h.stop_all)
    sg = rab.Rules(keys, node.tree)
    results, heads = [], {}
    try:
        node.start()
        if not node.wait_ready():
            return 2
        k = 0
        while k < RULES:
            for name in AUTHORS:
                if k >= RULES:
                    break
                res = retry(lambda: sg.rule(node, name, rule(k)))
                if not ok(res):
                    check(f"rule {k} admitted", False, json.dumps(res)[:300])
                    return 1
                k += 1
            if not produce(node, node.height() + 1):
                check(f"block after rule {k} mined", False)
                return 1
        newest = {26 + j % STREAMS: j for j in range(RULES)}
        t0 = time.time()
        sent = 0
        for cp in CHECKPOINTS:
            while sent < cp:
                for name in AUTHORS:
                    res = retry(lambda: sg.transfer(node, name, "miner", 1))
                    if not ok(res):
                        check(f"transfer {sent} admitted", False, json.dumps(res)[:300])
                        return 1
                    sent += 1
                if not produce(node, node.height() + 1):
                    check(f"block after transfer {sent} mined", False)
                    return 1
                heads[sent] = node.head()
            tip = rab.rules(node)
            again = rab.rules(node)
            slow = rab.rules(node, None, "full")
            check(f"{cp} transfers: the full replay gives the same text",
                  rab.spec_of(slow).get("mode") == "full"
                  and rab.spec_of(slow).get("text_sha256") == rab.spec_of(tip).get("text_sha256"))
            mid_h = min(heads, key=lambda x: abs(x - cp // 2))
            mid = rab.rules(node, heads[mid_h]["block_hash"])
            text = rab.spec_of(tip).get("text", "")
            check(f"{cp} transfers: the newest rule of every stream is in force",
                  all("o%d[t]:bv[24] = { %d }:bv[24]" % (o, j) in text for o, j in newest.items()))
            d = tip.get("data") or {}
            mine = {rule(j) for j in range(RULES)}
            in_force = sum(1 for r in d.get("revisions") or []
                           if r.get("rule_text") in mine and r.get("status") == "in_force")
            check(f"{cp} transfers: exactly {STREAMS} of the 9 user rules in force",
                  in_force == STREAMS, in_force)
            said = [(r.get("status"), (r.get("implied") or {}).get("value"))
                    for r in d.get("revisions") or [] if r.get("rule_text") in mine]
            check(f"{cp} transfers: the engine says the spec implies the {STREAMS} in force "
                  f"and none of the {RULES - STREAMS} overridden",
                  sorted(said, key=str) == sorted([("in_force", True)] * STREAMS
                                                  + [("displaced", False)] * (RULES - STREAMS), key=str),
                  said)
            row = {
                "transfers": cp,
                "height": node.height(),
                "journal_entries": d.get("journal_sequence"),
                "replayed_entries": rab.spec_of(tip).get("replayed_entries"),
                "units": len(d.get("units") or []),
                "tip_replay_made_now": not d.get("cached"),
                "links_checked": ((d.get("verified") or {}).get("links") or {}).get("entries_checked_now"),
                "links_s": ((d.get("verified") or {}).get("links") or {}).get("seconds"),
                "tip_first_s": tip["_seconds"],
                "tip_replay_s": rab.spec_of(tip).get("replay_seconds"),
                "implied_questions": rab.spec_of(tip).get("implied_questions"),
                "implied_s": rab.spec_of(tip).get("implied_seconds"),
                "tip_cached_s": again["_seconds"],
                "full_replayed_entries": rab.spec_of(slow).get("replayed_entries"),
                "full_first_s": slow["_seconds"],
                "mid_transfers": mid_h,
                "mid_replayed_entries": rab.spec_of(mid).get("replayed_entries"),
                "mid_first_s": mid["_seconds"],
                "wall_s_since_rules": round(time.time() - t0, 1),
            }
            results.append(row)
            say(f"  {row}")
        results.append({"storage": storage(node)})
        say(f"  storage: {results[-1]['storage']}")
        # A node that remembers nothing: the whole journal is link-checked, the
        # rule entries are replayed and every question is asked again.
        before = rab.answer_key(tip)
        node.stop()
        node.start()
        check("node restarted", node.wait_ready())
        cold = rab.rules(node)
        cd = cold.get("data") or {}
        check("after a restart: the same block, text sha256 and spec_revision",
              rab.answer_key(cold) == before, (rab.answer_key(cold), before))
        row = {
            "after_restart": True,
            "journal_entries": cd.get("journal_sequence"),
            "replayed_entries": rab.spec_of(cold).get("replayed_entries"),
            "links_checked": ((cd.get("verified") or {}).get("links") or {}).get("entries_checked_now"),
            "links_s": ((cd.get("verified") or {}).get("links") or {}).get("seconds"),
            "replay_s": rab.spec_of(cold).get("replay_seconds"),
            "implied_questions": rab.spec_of(cold).get("implied_questions"),
            "implied_s": rab.spec_of(cold).get("implied_seconds"),
            "first_s": cold["_seconds"],
            "again_s": rab.rules(node)["_seconds"],
        }
        results.append(row)
        say(f"  {row}")
    finally:
        h.stop_all()
        json.dump({"failed": h.FAILED, "results": results},
                  open(os.path.join(base, "scale.json"), "w"), indent=2)
    return 1 if h.FAILED else 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("mode", choices=["provision", "run"])
    p.add_argument("--dir", default=os.path.join(h.REPO, ".local", "rab-scale"))
    p.add_argument("--log-dir", default=os.path.join(h.REPO, ".local"))
    p.add_argument("--deadline", type=int, default=3000)
    a = p.parse_args(argv)
    os.makedirs(a.log_dir, exist_ok=True)
    if a.mode == "provision":
        return rab.provision(a.dir, False)
    h.require_native()
    return run(a.dir, a.log_dir, a.deadline)


if __name__ == "__main__":
    raise SystemExit(main())
