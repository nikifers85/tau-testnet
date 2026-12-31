"""The web wallet's "Rules on an Account" panel (bounty 02, #42).

The tests run the panel's own functions from web-wallet/app.js in node, on two
answers a node gave in the two-node run (scripts/e2e_rules_at_block.py) and on
small variants of them. The render runs against a minimal stand-in for the
DOM, so a missing field or a thrown error shows up here, not in a user's
browser.
"""
import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "web-wallet/app.js"
INDEX = ROOT / "web-wallet/index.html"
FIXTURES = ROOT / "tests/fixtures/getrules"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

# A stand-in for the few DOM calls the panel makes. Text goes in as text only.
FAKE_DOM = r"""
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.className = ''; this._text = ''; }
  appendChild(c) { this.children.push(c); return c; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join('\n'); }
  set innerHTML(v) { throw new Error('innerHTML used'); }
}
const box = new El('div');
globalThis.document = {
  createElement: (t) => new El(t),
  getElementById: (id) => (id === 'rv-result' ? box : null),
};
const tags = (e, out = []) => { out.push(e.tag + (e.className ? '.' + e.className.split(' ').join('.') : '')); e.children.forEach((c) => tags(c, out)); return out; };
"""


def _function_source(src: str, name: str) -> str:
    m = re.search(rf"^function {name}\(.*?^\}}\n", src, re.S | re.M)
    assert m, f"function {name} not found in app.js"
    return m.group(0)


def _node(names, body, payload):
    src = APP_JS.read_text(encoding="utf-8")
    script = (FAKE_DOM + "".join(_function_source(src, n) for n in names)
              + "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" + body)
    res = subprocess.run(["node", "-e", script], input=json.dumps(payload).encode(),
                         capture_output=True, timeout=60)
    assert res.returncode == 0, res.stderr.decode()[-2000:]
    return json.loads(res.stdout)


def summary(answer):
    return _node(["rulesViewSummary"], "process.stdout.write(JSON.stringify(rulesViewSummary(input)));", answer)


def rendered(answer):
    return _node(["rulesViewSummary", "renderRulesView"],
                 "renderRulesView(input); process.stdout.write(JSON.stringify({text: box.textContent, tags: tags(box)}));",
                 answer)


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_the_command_is_built_only_for_a_key_and_a_block():
    got = _node(["rulesViewCommand"], "process.stdout.write(JSON.stringify(input.map((a) => rulesViewCommand(a[0], a[1]))));",
                [["AB" * 48, ""], ["ab" * 48, " 12 "], ["ab" * 48, "CD" * 32], ["ab" * 47, ""],
                 ["ab" * 48, "12a"], ["ab" * 48, "1; getbalance"], ["", ""]])
    assert got[0] == {"command": "getrules " + "ab" * 48}
    assert got[1] == {"command": "getrules " + "ab" * 48 + " 12"}
    assert got[2] == {"command": "getrules " + "ab" * 48 + " " + "cd" * 32}
    for bad in got[3:]:
        assert "error" in bad and "command" not in bad


def test_an_account_with_two_rules_shows_the_nodes_verdict_on_each():
    answer = fixture("author_two_rules.json")
    s = summary(answer)
    assert s["account"] == answer["address"] and s["block"]["height"] == answer["height"]
    assert [r["label"] for r in s["rules"]] == ["Partly enforced", "Enforced"]
    assert [r["enforced"] for r in s["rules"]] == [r["enforced"] for r in answer["revisions"]]
    first, second = s["rules"]
    assert first["status"] == "partly replaced" and first["replacedBy"] == [second["txShort"]]
    assert first["keeps"] == answer["revisions"][0]["owns"]
    assert second["status"] == "still in force as it added it" and second["replacedBy"] == []
    assert s["partsRule"].startswith("This account has no policy of its own")
    assert s["authorityNote"] == "No authority rule: the account changes its policy alone."
    assert s["sharedRules"]["text"] == answer["running_spec"]["text"]
    assert s["sharedRules"]["revision"] == answer["running_spec"]["spec_revision"]
    assert len(s["limits"]) == len(answer["limits"]) and not any("`" in l for l in s["limits"])


def test_another_account_shows_what_a_transfer_from_it_must_pass():
    answer = fixture("account_two_policy_parts.json")
    s = summary(answer)
    assert [p["title"] for p in s["parts"]] == ["Policy part 1", "Policy part 2"]
    assert [p["body"] for p in s["parts"]] == [p["body"] for p in answer["registry"]["policy_parts"]]
    assert [p["sha256"] for p in s["parts"]] == [p["sha256"] for p in answer["registry"]["policy_parts"]]
    assert "every one of its 2 policy parts" in s["partsRule"]
    assert s["rules"] == [] and s["notTaken"] == []


def test_each_part_and_each_authority_rule_says_who_must_approve_a_change():
    s = summary(fixture("account_two_policy_parts.json"))
    after = "; without it, it takes effect after 1000 blocks."
    assert [p["change"] for p in s["parts"]] == [
        "A change needs the approval of account-wide R1" + after,
        "A change needs the approval of part 2 R1 and account-wide R1" + after]
    assert [(a["title"], a["change"]) for a in s["authority"]] == [
        ("Authority rule: account-wide R1",
         "A change needs the approval of account-wide R1 itself" + after),
        ("Authority rule: part 2 R1",
         "A change needs the approval of part 2 R1 itself and account-wide R1; "
         "without it, it never takes effect.")]
    assert s["authorityNote"].startswith("A change to a policy part needs its own authority rule")
    assert s["emptyNote"] == ("Empty policy parts (3 to 8): A change needs the approval of "
                              "account-wide R1" + after)


def test_a_change_nothing_judges_says_that_it_waits_and_one_with_no_chain_that_it_runs_at_once():
    answer = fixture("account_two_policy_parts.json")
    reg = answer["registry"]
    reg["authority_chains"] = [c for c in reg["authority_chains"] if c["chain"] == 2]
    reg["policy_parts"][0]["change"] = {"needs": "wait", "judged_by": [],
                                        "releases_after_blocks": 1000}
    reg["empty_parts"] = {"parts": [3, 5, 6, 8], "change": reg["policy_parts"][0]["change"]}
    s = summary(answer)
    waits = ("No authority rule judges a change to it: it takes effect after 1000 blocks, "
             "and can be cancelled before.")
    assert s["parts"][0]["change"] == waits
    assert s["emptyNote"] == "Empty policy parts (3, 5 to 6, 8): " + waits
    reg["authority_chains"] = []
    for part in reg["policy_parts"]:
        part["change"] = {"needs": "immediate", "judged_by": [], "releases_after_blocks": None}
    s = summary(answer)
    assert all(p["change"] == "The account can change it alone, at once: it has no authority rule."
               for p in s["parts"])
    assert s["authority"] == [] and s["emptyNote"] == ""
    assert s["authorityNote"] == "No authority rule: the account changes its policy alone."


def test_no_verdict_says_why_and_a_rule_not_taken_is_listed_apart():
    answer = fixture("author_two_rules.json")
    rev = answer["revisions"][1]
    rev["enforced"], rev["implied"] = "unknown", {"value": None, "reason": "no verdict within 5 s"}
    answer["not_taken"] = [dict(copy.deepcopy(answer["revisions"][0]), enforced="no",
                                implied={"value": False}, status="not_taken")]
    s = summary(answer)
    assert s["rules"][1]["label"] == "Unknown" and "no verdict within 5 s" in s["rules"][1]["meaning"]
    assert [r["label"] for r in s["notTaken"]] == ["Not enforced"]
    assert s["notTaken"][0]["status"] == "in a block, but not taken by the network"


def test_an_account_part_the_node_cannot_give_says_so():
    answer = fixture("account_two_policy_parts.json")
    answer["registry"] = {"available": False, "reason": "no root was recorded for this block"}
    s = summary(answer)
    assert s["registryNote"] == ("The account's own rules are not available at this block: "
                                 "no root was recorded for this block.")
    assert s["parts"] == [] and s["authority"] == []


def test_the_panel_renders_the_live_answers_as_text():
    for name in ("author_two_rules.json", "account_two_policy_parts.json"):
        answer = fixture(name)
        out = rendered(answer)
        assert "What a transfer from this account must pass" in out["text"]
        assert "Who can change the policy" in out["text"]
        assert "What this answer does not establish" in out["text"]
        assert answer["running_spec"]["text"] in out["text"]
    out = rendered(fixture("author_two_rules.json"))
    assert "Partly enforced" in out["text"] and "div.rv-item.rv-in_part" in out["tags"]
    assert "div.rv-item.rv-yes" in out["tags"]


def test_text_from_the_chain_is_shown_as_text_never_as_markup():
    answer = fixture("author_two_rules.json")
    answer["revisions"][0]["rule_text"] = "<img src=x onerror=alert(1)> always (o26 = 1)."
    out = rendered(answer)                 # the stand-in throws if innerHTML is touched
    assert "<img src=x onerror=alert(1)>" in out["text"]
    src = APP_JS.read_text(encoding="utf-8")
    for name in ("rulesViewSummary", "renderRulesView", "renderRulesViewError", "requestRulesView"):
        assert "innerHTML" not in _function_source(src, name), name


def test_the_page_has_the_panel_and_the_recipient_shortcut():
    html = INDEX.read_text(encoding="utf-8")
    for element in ('id="rules-panel"', 'id="rv-address"', 'id="rv-block"', 'id="btn-rv-show"',
                    'id="btn-rv-mine"', 'id="rv-result"', 'id="btn-rv-recipient"'):
        assert element in html, element
    src = APP_JS.read_text(encoding="utf-8")
    assert "rules: document.getElementById('rules-panel')" in src
    assert re.search(r"case 'getrules':\s*if \(ok\) renderRulesView\(data\);", src)
