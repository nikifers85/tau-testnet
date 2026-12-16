"""The web wallet must sign the same preimage that the node verifies.

The test runs the canonicalize function of web-wallet/app.js in node.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from consensus.tx_signing import signing_message_bytes

APP_JS = Path(__file__).resolve().parent.parent / "web-wallet/app.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _function_source(src: str, name: str) -> str:
    m = re.search(rf"^function {name}\(.*?^\}}\n", src, re.S | re.M)
    assert m, f"function {name} not found in app.js"
    return m.group(0)


def _js_canonicalize(value) -> bytes:
    src = APP_JS.read_text(encoding="utf-8")
    script = (
        _function_source(src, "asciiJson")
        + _function_source(src, "canonicalize")
        + "const fs = require('fs');\n"
        + "const v = JSON.parse(fs.readFileSync(0, 'utf8'));\n"
        + "const s = canonicalize(v);\n"
        + "process.stdout.write(Buffer.from(new TextEncoder().encode(s)));\n"
    )
    res = subprocess.run(
        ["node", "-e", script],
        input=json.dumps(value).encode(),
        capture_output=True,
        check=True,
        timeout=60,
    )
    return res.stdout


ENVELOPE = {
    "sender_pubkey": "a" * 96,
    "sequence_number": 4,
    "expiration_time": 1_900_000_000,
    "expire_at_height": 77,
    "fee_limit": "0",
}

PAYLOADS = [
    pytest.param(
        {"tx_type": "user_tx", "operations": {"1": [["a" * 96, "b" * 96, "5"]], "13": "7"}},
        id="transfer",
    ),
    pytest.param(
        {"tx_type": "user_tx", "operations": {"0": "always (o13[t] = i13[t]). # café \U0001F600 \x7f \x01"}},
        id="non-ascii",
    ),
    pytest.param(
        {
            "tx_type": "consensus_rule_update",
            "rule_revisions": ["always (o9[t] = { #x01 }:bv[24])."],
            "activate_at_height": 10,
            "host_contract_patch": {"z": [{"b": 1, "a": "é"}], "a": None},
        },
        id="rule-update-nested",
    ),
    pytest.param(
        {"tx_type": "consensus_rule_vote", "update_id": "f" * 64, "approve": True},
        id="rule-vote",
    ),
    pytest.param(
        {
            "tx_type": "rule_change_request",
            "kind": 4,
            "rule_text": "always ( o5[t]:bv[24] = { #x000001 }:bv[24] ). # caf\u00e9",
            "offer_id": "",
            "approvers": {"18": "b" * 96, "19": "c" * 96},
        },
        id="rule-change-request",
    ),
    pytest.param(
        {
            "tx_type": "rule_change_request",
            "kind": 2,
            "rule_text": "",
            "offer_id": "",
            "approvers": {},
        },
        id="rule-change-request-revoke",
    ),
    pytest.param(
        {"tx_type": "rule_change_cancel", "request_id": "e" * 64},
        id="rule-change-cancel",
    ),
    # Payment rules (bounty 01 slice): the three types, through the same function.
    pytest.param(
        {
            "tx_type": "payment_order_set", "network": "5e" * 32, "slot": 1,
            "text": "(i400[t]:bv[64] = { 3 }:bv[64]) ? (o400[t]:bv[64] = i420[t]:bv[64]) : (o400[t]:bv[64] = { 0 }:bv[64]) # caf\u00e9",
            "under_texts": ["(o400[t]:bv[64] = { 0 }:bv[64])"],
            "registers": [500, 1, 5, 0, 9999999999, 0, 0, 0, "b" * 96, "", "c" * 64, ""],
            "wake": 1_900_000_000, "arrival": False, "clock_fee_limit": None,
        },
        id="payment-order-set",
    ),
    pytest.param(
        {"tx_type": "payment_order_cancel", "network": "5e" * 32, "slot": 15},
        id="payment-order-cancel",
    ),
    pytest.param(
        {"tx_type": "payment_request", "network": "5e" * 32,
         "instance": "b" * 96 + "/1", "amount": 3000, "key": "c" * 96},
        id="payment-request",
    ),
]


@pytest.mark.parametrize("body", PAYLOADS)
def test_web_wallet_preimage_is_the_node_preimage(body):
    # The wallet signs exactly the envelope plus the body, so its keys are the node allowlist.
    payload = {**ENVELOPE, **body}
    assert _js_canonicalize(payload) == signing_message_bytes(payload)


def _js_policy_preimage(builder: str, arg) -> bytes:
    src = APP_JS.read_text(encoding="utf-8")
    kinds = re.search(r"^const RULE_CHANGE_KINDS = \{.*?^\};\n", src, re.S | re.M).group(0)
    script = (
        _function_source(src, "asciiJson")
        + _function_source(src, "canonicalize")
        + kinds
        + _function_source(src, "buildRuleChangeRequestBody")
        + _function_source(src, "buildRuleChangeCancelBody")
        + "const fs = require('fs');\n"
        + "const input = JSON.parse(fs.readFileSync(0, 'utf8'));\n"
        + f"const body = {builder}(input.arg);\n"
        + "const s = canonicalize({...input.envelope, ...body});\n"
        + "process.stdout.write(Buffer.from(new TextEncoder().encode(s)));\n"
    )
    res = subprocess.run(
        ["node", "-e", script],
        input=json.dumps({"arg": arg, "envelope": ENVELOPE}).encode(),
        capture_output=True,
        check=True,
        timeout=60,
    )
    return res.stdout


@pytest.mark.parametrize("draft", [
    pytest.param({"kind": 4, "rule_text": "always ( o5[t] = 1 ).", "approvers": {"18": "b" * 96}},
                 id="set-guard"),
    pytest.param({"kind": 2, "approvers": {}}, id="revoke-policy"),
    pytest.param({"kind": 3, "rule_text": "always ( o5[t] = 1 ).", "offer_id": "A" * 64,
                  "approvers": {"19": "c" * 96}}, id="accept-offer"),
])
def test_wallet_rule_change_request_builder_matches_the_node_preimage(draft):
    wire = _js_policy_preimage("buildRuleChangeRequestBody", draft)
    body = json.loads(wire)
    payload = {**ENVELOPE, **{k: v for k, v in body.items() if k not in ENVELOPE}}
    assert wire == signing_message_bytes(payload)
    assert body["tx_type"] == "rule_change_request"


def test_wallet_rule_change_cancel_builder_matches_the_node_preimage():
    wire = _js_policy_preimage("buildRuleChangeCancelBody", "E" * 64)
    payload = {**ENVELOPE, **{k: v for k, v in json.loads(wire).items() if k not in ENVELOPE}}
    assert wire == signing_message_bytes(payload)
    assert payload["request_id"] == "e" * 64


# --- payment rules (bounty 01 slice): the wallet's builders of the three bodies ---------
def _js_payment_preimage(builder: str, arg) -> bytes:
    src = APP_JS.read_text(encoding="utf-8")
    script = (
        _function_source(src, "asciiJson")
        + _function_source(src, "canonicalize")
        + _function_source(src, "buildPaymentOrderSetBody")
        + _function_source(src, "buildPaymentOrderCancelBody")
        + _function_source(src, "buildPaymentRequestBody")
        + "const fs = require('fs');\n"
        + "const input = JSON.parse(fs.readFileSync(0, 'utf8'));\n"
        + f"const body = {builder}(input.arg);\n"
        + "const s = canonicalize({...input.envelope, ...body});\n"
        + "process.stdout.write(Buffer.from(new TextEncoder().encode(s)));\n"
    )
    res = subprocess.run(
        ["node", "-e", script],
        input=json.dumps({"arg": arg, "envelope": ENVELOPE}).encode(),
        capture_output=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr.decode()[-400:]
    return res.stdout


def _wire_payload(wire: bytes) -> dict:
    return {**ENVELOPE, **{k: v for k, v in json.loads(wire).items() if k not in ENVELOPE}}


def test_wallet_payment_order_set_builder_matches_the_node_preimage_and_parser():
    from consensus import payments
    from payments_ref import form, texts

    lock = form.screen(texts.TIMELOCK).text_hash
    wire = _js_payment_preimage("buildPaymentOrderSetBody", {
        "network": "5E" * 32, "slot": 1, "text": texts.RENT, "under_texts": [texts.TIMELOCK],
        "s": [500, 1, 5, 0, 9999999999], "k": ["B" * 96], "h": [lock],
        "wake": 1_900_000_000, "clock_fee_limit": 40,
    })
    payload = _wire_payload(wire)
    assert wire == signing_message_bytes(payload)
    order = payments.parse_order_set(payload)
    assert (order.slot, order.wake, order.arrival, order.clock_fee_limit) == (1, 1_900_000_000, False, 40)
    assert order.text == texts.RENT and order.under_texts == (texts.TIMELOCK,)
    assert order.registers[:5] == (500, 1, 5, 0, 9999999999)
    assert order.registers[8] == int("b" * 96, 16) and order.registers[10] == int(lock, 16)
    assert payload["network"] == "5e" * 32

    # the defaults are written out, as the node signs them
    bare = _wire_payload(_js_payment_preimage(
        "buildPaymentOrderSetBody", {"network": "5e" * 32, "slot": 0, "text": texts.ROUTE,
                                     "arrival": True}))
    assert bare["registers"] == [0] * 8 + [""] * 4 and bare["under_texts"] == []
    assert (bare["wake"], bare["arrival"], bare["clock_fee_limit"]) == (0, True, None)
    assert payments.parse_order_set(bare).arrival is True


def test_wallet_payment_cancel_and_request_builders_match_the_node_preimage_and_parser():
    from consensus import payments

    wire = _js_payment_preimage("buildPaymentOrderCancelBody", {"network": "5e" * 32, "slot": "7"})
    payload = _wire_payload(wire)
    assert wire == signing_message_bytes(payload)
    assert payments.parse_order_cancel(payload) == payments.OrderCancel("a" * 96, 7)

    instance = "b" * 96 + "/1"
    wire = _js_payment_preimage("buildPaymentRequestBody", {
        "network": "5e" * 32, "instance": instance, "amount": 3000, "key": "C" * 96})
    payload = _wire_payload(wire)
    assert wire == signing_message_bytes(payload)
    assert payments.parse_request(payload) == payments.Request("a" * 96, instance, 3000, "c" * 96)
    bare = _wire_payload(_js_payment_preimage(
        "buildPaymentRequestBody", {"network": "5e" * 32, "instance": instance}))
    assert (bare["amount"], bare["key"]) == (0, "")


@pytest.mark.parametrize("builder,draft", [
    pytest.param("buildPaymentOrderSetBody", {"network": "5e", "slot": 0, "text": "x"}, id="network"),
    pytest.param("buildPaymentOrderSetBody", {"network": "5e" * 32, "slot": 16, "text": "x"}, id="slot"),
    pytest.param("buildPaymentOrderSetBody", {"network": "5e" * 32, "slot": 0, "text": " "}, id="text"),
    pytest.param("buildPaymentOrderSetBody",
                 {"network": "5e" * 32, "slot": 0, "text": "x", "s": [2 ** 53]}, id="register-too-large"),
    pytest.param("buildPaymentRequestBody", {"network": "5e" * 32, "instance": ""}, id="instance"),
])
def test_wallet_payment_builders_refuse_what_the_node_would_not_parse(builder, draft):
    src = APP_JS.read_text(encoding="utf-8")
    script = (_function_source(src, builder)
              + "const fs = require('fs');\n"
              + f"try {{ {builder}(JSON.parse(fs.readFileSync(0, 'utf8'))); process.exit(0); }}"
              + " catch (e) { process.exit(3); }\n")
    res = subprocess.run(["node", "-e", script], input=json.dumps(draft).encode(),
                         capture_output=True, timeout=60)
    assert res.returncode == 3, res.stderr.decode()[-300:]
