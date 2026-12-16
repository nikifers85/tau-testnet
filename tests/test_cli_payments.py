"""Tests for `tau-testnet payment ...` (bounty 01 slice), on the canned-response harness."""
from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

import pytest

from consensus import payments
from consensus.tx_signing import verify_tx_signature
from payments_ref import form, texts
from tau_testnet_cli import cli, keys as keys_mod, tx as tx_mod

NETWORK = "5e" * 32
OTHER = "bb" * 48
ESTIMATED_FEE = "13"


def _ok(data):
    return json.dumps({"status": "ok", "command": "x", "data": data})


def _run_cli(argv, *, send_responses=None, recorded=None):
    responses = list(send_responses or [])

    def fake_send(command, host, port, *, timeout=10.0, max_bytes=None):
        if recorded is not None:
            recorded.append(command)
        if command.startswith("checktx estimate "):
            return json.dumps({"status": "ok", "command": "checktx",
                               "data": {"estimated_fee": ESTIMATED_FEE}})
        if command == "getpaymentinterface":
            return _ok({"active": True, "network": NETWORK})
        if not responses:
            raise AssertionError(f"no canned response for command: {command!r}")
        return responses.pop(0)

    out, err = io.StringIO(), io.StringIO()
    with patch("tau_testnet_cli.rpc.send_command", side_effect=fake_send), \
         redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


@pytest.fixture
def alice(tmp_path, monkeypatch):
    monkeypatch.setattr(keys_mod, "KEY_DIR_DEFAULT", tmp_path)
    keys_mod.save_key("alice", tmp_path)
    return json.loads((tmp_path / "alice.json").read_text())["public_key_hex"]


def _sent(argv, seq=3, tip=7):
    recorded = []
    rc, out, err = _run_cli(
        argv,
        send_responses=[_ok({"sequence_number": seq, "tip_height": tip}), _ok({"tx_hash": "de"})],
        recorded=recorded,
    )
    assert rc == 0, (out, err)
    sendtx = next(c for c in recorded if c.startswith("sendtx "))
    blob = sendtx[len("sendtx "):].strip()
    if blob.startswith("'") and blob.endswith("'"):
        blob = blob[1:-1]
    return json.loads(blob), recorded


def test_set_builds_signs_and_sends_an_order_the_node_parses(alice, tmp_path):
    rent, lock = tmp_path / "rent.tau", tmp_path / "lock.tau"
    rent.write_text(texts.RENT)
    lock.write_text(texts.TIMELOCK)
    payload, recorded = _sent([
        "payment", "set", "--key", "alice", "--slot", "1", "--text-file", str(rent),
        "--under-file", str(lock), "--s", "500,1,5,0,9999999999", "--k", OTHER,
        "--h", form.screen(texts.TIMELOCK).text_hash, "--wake", "1800000000",
        "--clock-fee-limit", "40"])
    assert "getpaymentinterface" in recorded                    # the network is asked of the node
    assert payload["tx_type"] == "payment_order_set" and payload["network"] == NETWORK
    assert payload["sender_pubkey"] == alice and payload["sequence_number"] == 3
    assert payload["fee_limit"] == ESTIMATED_FEE
    assert verify_tx_signature(payload)[0]
    order = payments.parse_order_set(payload)
    assert (order.owner, order.slot, order.wake, order.arrival, order.clock_fee_limit) == (
        alice, 1, 1800000000, False, 40)
    assert order.text == texts.RENT and order.under_texts == (texts.TIMELOCK,)
    assert order.registers[:5] == (500, 1, 5, 0, 9999999999)
    assert order.registers[8] == int(OTHER, 16)
    assert order.registers[10] == int(form.screen(texts.TIMELOCK).text_hash, 16)
    # what is signed is what is sent: a changed register is another message
    payload["registers"][0] = 501
    assert not verify_tx_signature(payload)[0]


def test_cancel_and_request_build_what_the_node_parses(alice):
    payload, _ = _sent(["payment", "cancel", "--key", "alice", "--slot", "2",
                        "--network", NETWORK])
    assert payload["tx_type"] == "payment_order_cancel" and verify_tx_signature(payload)[0]
    assert payments.parse_order_cancel(payload) == payments.OrderCancel(alice, 2)

    instance = payments.order_key(OTHER, 1)
    payload, _ = _sent(["payment", "request", "--key", "alice", instance, "--amount", "3000",
                        "--named-key", OTHER, "--network", NETWORK])
    assert payload["tx_type"] == "payment_request" and verify_tx_signature(payload)[0]
    assert payments.parse_request(payload) == payments.Request(alice, instance, 3000, OTHER)


def test_the_read_commands_ask_the_node_by_address(alice):
    for argv, command in (
        (["payment", "orders", "--key", "alice"], f"getpaymentorders {alice}"),
        (["payment", "holdings", "--address", OTHER, "--role", "beneficiary"],
         f"getholdings {OTHER} beneficiary"),
        (["payment", "list", "--address", OTHER, "--since", "4"], f"getpayments {OTHER} from 4"),
        (["payment", "list", "--key", "alice"], f"getpayments {alice}"),
        (["payment", "interface"], "getpaymentinterface"),
    ):
        recorded = []
        rc, _, _ = _run_cli(argv, send_responses=[_ok({})], recorded=recorded)
        assert rc == 0 and recorded == [command]


def test_a_builder_refuses_what_is_no_order():
    base = dict(sender_pubkey=OTHER, sequence_number=0, expiration_time=1, expire_at_height=9)
    with pytest.raises(ValueError):
        tx_mod.build_payment_order_set_tx(**base, network=NETWORK, slot=16, text=texts.ROUTE)
    with pytest.raises(ValueError):
        tx_mod.build_payment_order_set_tx(**base, network="5e", slot=0, text=texts.ROUTE)
    with pytest.raises(ValueError):
        tx_mod.build_payment_order_set_tx(**base, network=NETWORK, slot=0, text=" ")
    with pytest.raises(ValueError):
        tx_mod.payment_registers(s=range(9))
    with pytest.raises(ValueError):
        tx_mod.build_payment_request_tx(**base, network=NETWORK, instance="", amount=1)
    assert tx_mod.payment_registers((1, 2), (OTHER,)) == [1, 2, 0, 0, 0, 0, 0, 0, OTHER, "", "", ""]
