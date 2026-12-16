"""Payment rules inside main's block application (bounty 01, the node slice).

Every block here goes through the real `TauConsensusEngine.apply_block`: main's
signature check, sequence numbers, fee settlement, per-transaction lifecycle
fork, release sweeps, supply check and state hash.  Every payment step is
evaluated by tau-lang, part by part, through main's policy worker.  Main's own
Tau step (o1, o5, the fee on o9) is scripted, as in tests/test_retractable_apply.py:
the files that run it for real are tests/test_payments_node_native.py.

Skipped when the native tau module is not built.
"""
import itertools
import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

import consensus.payments as payments
from block import Block
from consensus.engine import ActiveConsensusView, TauConsensusEngine
from consensus.governance import ConsensusLifecycleManager
from consensus.state import TauStateSnapshot
from payments_ref import form, texts
from tests import bls_keys


def _native_available():
    try:
        import tau_native
        tau_native.load_tau_module()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _native_available(), reason="native tau module not built")

# Every root a test reads is also summed over all rows of the book.
payments.PaymentBook.VERIFY_ROOT = True

NETWORK = "5e" * 32
FAR = 9_999_999_999
DAY = 86400


def ts(year, month, day, hour=0):
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())


SK = {"alice": 0xA11CE, "bob": 0xB0B, "carol": 0xCA401, "dave": 0xDA7E, "erin": 0xE417,
      "proposer": 0xF00D}
ALICE, BOB, CAROL, DAVE, ERIN, PROPOSER = (bls_keys.pubkey_hex(SK[n]) for n in
                                           ("alice", "bob", "carol", "dave", "erin", "proposer"))
SK_OF = {bls_keys.pubkey_hex(sk): sk for sk in SK.values()}
T = {name: form.screen(text).text_hash for name, text in texts.ALL.items()}
T["OPEN"] = form.screen(texts.OPEN).text_hash

KIB = {name: (len(form.screen(text).text.encode()) + 1023) // 1024 for name, text in texts.ALL.items()}

_TX = itertools.count()


def regs(s=(), k=(), h=()):
    return (list(s) + [0] * 8)[:8] + (list(k) + [""] * 2)[:2] + (list(h) + [""] * 2)[:2]


def _base(sender, seq, tx_type, fee_limit):
    return {
        "tx_id": "%s-%d" % (tx_type, next(_TX)),
        "tx_type": tx_type,
        "sender_pubkey": sender,
        "sequence_number": seq,
        "expiration_time": FAR,
        "expire_at_height": 10_000,
        "fee_limit": str(fee_limit),
    }


def order_tx(sender, seq, slot, text, *, s=(), k=(), h=(), wake=0, arrival=False, under=(),
             clock_fee_limit=None, fee_limit=1000, network=NETWORK, mutate=None, sk=None):
    tx = _base(sender, seq, "payment_order_set", fee_limit)
    tx.update({"network": network, "slot": slot, "text": text, "under_texts": list(under),
               "registers": regs(s, k, h), "wake": wake, "arrival": arrival,
               "clock_fee_limit": clock_fee_limit})
    bls_keys.sign_payload(tx, sk if sk is not None else SK_OF[sender])
    if mutate:
        mutate(tx)
    return tx


def cancel_tx(sender, seq, slot, fee_limit=1000):
    tx = _base(sender, seq, "payment_order_cancel", fee_limit)
    tx.update({"network": NETWORK, "slot": slot})
    return bls_keys.sign_payload(tx, SK_OF[sender])


def request_tx(sender, seq, instance, amount=0, key="", fee_limit=1000):
    tx = _base(sender, seq, "payment_request", fee_limit)
    tx.update({"network": NETWORK, "instance": instance, "amount": amount, "key": key})
    return bls_keys.sign_payload(tx, SK_OF[sender])


def pay_tx(sender, seq, *transfers, fee_limit=1000):
    tx = _base(sender, seq, "user_tx", fee_limit)
    tx["operations"] = {"1": [[sender, to, amount] for to, amount in transfers]}
    return bls_keys.sign_payload(tx, SK_OF[sender])


def park_tx(sender, seq, recipient, amount, at_height):
    tx = _base(sender, seq, "retractable_transfer", 1000)
    tx.update({"recipient_pubkey": recipient, "amount": amount, "release_at_height": at_height})
    return bls_keys.sign_payload(tx, SK_OF[sender])


class Chain:
    """Carries state across blocks through the real apply_block; main's Tau is scripted."""

    def __init__(self, balances, *, fee=10, active=True):
        self.bal = dict(balances)
        self.seq = {}
        self.lts = {}
        self.lm = ConsensusLifecycleManager(active_validators=[bytes.fromhex(PROPOSER)])
        if active:
            self.lm.activate_payment_rules()
        self.fee = fee
        self.height = 20
        self.history = []          # (txs, height, time, state_hash)
        self.last = None
        self.records = []
        self.tau_steps = 0

    def _multi(self, **kwargs):
        self.tau_steps += 1
        vals = kwargs.get("input_stream_values") or {}
        return {1: str(vals.get(1, "0")), 8: "0", 9: str(self.fee), 5: "1"}

    def block(self, now, txs=(), *, replay=False, parent_hash=None):
        self.height += 1
        txs = list(txs)
        parent = TauStateSnapshot(
            state_hash="0" * 64,
            tau_bytes=b"always (o0[t]=1).",
            metadata={
                "balances": dict(self.bal),
                "sequence_numbers": dict(self.seq),
                "last_transfer_ts": dict(self.lts),
                "lifecycle_manager": self.lm,
                "consensus_rules_state": "always (o6[t]:bv[16] = i10[t]:bv[16]).",
                "active_consensus_id": "",
            },
        )
        view = ActiveConsensusView(
            target_height=self.height,
            consensus_rules=parent.metadata["consensus_rules_state"],
            active_validators=[bytes.fromhex(PROPOSER)],
            mechanism_specific_metadata={"poa": True},
        )
        blk = Block.create(
            block_number=self.height,
            previous_hash=parent_hash or ("%064x" % self.height),
            transactions=txs, proposer_pubkey=PROPOSER, timestamp=now,
        )
        engine = TauConsensusEngine()
        with patch("tau_manager.communicate_with_tau", return_value="T"), \
             patch("tau_manager.communicate_with_tau_multi", side_effect=self._multi), \
             patch("chain_state.get_application_rules_state", return_value=""), \
             patch("consensus.payments.network_id", return_value=NETWORK), \
             patch("tau_manager.tau_ready") as ready:
            ready.is_set.return_value = True
            result = engine.apply_block(view, blk, parent, replay_mode=replay)
        meta = result.next_snapshot.metadata
        self.bal = dict(meta["balances"])
        self.seq = dict(meta["sequence_numbers"])
        self.lts = dict(meta["last_transfer_ts"])
        self.lm = meta["lifecycle_manager"]
        self.history.append((txs, self.height, now, result.next_snapshot.state_hash))
        self.records.extend(meta["payment_records"])
        self.last = result
        return result

    # -- what a test reads ------------------------------------------------------

    @property
    def book(self):
        return self.lm.payments

    def balance(self, who):
        return self.bal.get(who, 0)

    def supply(self):
        return sum(self.bal.values()) + self.book.held_total()

    def invalid(self):
        return {o.tx_id: o.reason for o in self.last.outcomes if o.status == "invalid"}

    def outcomes(self):
        return [r["outcome"] for r in self.last.next_snapshot.metadata["payment_records"]]


@pytest.fixture(scope="module", autouse=True)
def _parts():
    yield
    payments.close_part_evaluators()


START = {ALICE: 100_000, BOB: 50_000, CAROL: 1_000, DAVE: 1_000, ERIN: 1_000}
DEC1, JAN1, FEB1 = ts(2026, 12, 1), ts(2027, 1, 1), ts(2027, 2, 1)


def route_order(owner, seq, to, bps=2000, least=1):
    return order_tx(owner, seq, 0, texts.ROUTE, s=(bps, least, 0, FAR), k=(to,), arrival=True)


def rent_order(owner, seq, payee, amount=500, day=1, window=5, end=FAR, wake=JAN1, **kw):
    return order_tx(owner, seq, 1, texts.RENT, s=(amount, day, window, 0, end), k=(payee,),
                    wake=wake, **kw)


# --- activation --------------------------------------------------------------------


def test_until_the_flag_is_set_a_payment_transaction_has_no_effect_and_the_hash_is_mains():
    off = Chain(START, active=False)
    plain = ConsensusLifecycleManager(active_validators=[bytes.fromhex(PROPOSER)])
    assert off.lm.consensus_meta_hash() == plain.consensus_meta_hash()
    tx = route_order(BOB, 0, CAROL)
    off.block(DEC1, [tx])
    assert off.invalid() == {tx["tx_id"]: "payment_refused"}
    assert off.bal == START and off.book.is_empty() and off.seq == {}
    # A plain transfer is what it was: no arrival step, one fee.
    off.block(DEC1 + 60, [pay_tx(ALICE, 0, (BOB, 101))])
    assert off.balance(BOB) == START[BOB] + 101 and off.records == []
    assert off.lm.consensus_meta_hash() == plain.consensus_meta_hash()


def test_the_flag_and_the_root_enter_the_state_hash_once_it_is_set():
    on = Chain(START)
    plain = ConsensusLifecycleManager(active_validators=[bytes.fromhex(PROPOSER)])
    assert on.lm.consensus_meta_hash() != plain.consensus_meta_hash()
    before = on.lm.consensus_meta_hash()
    on.block(DEC1, [route_order(BOB, 0, CAROL)])
    assert on.lm.consensus_meta_hash() != before


def test_a_governance_patch_sets_the_flag_once_and_a_text_in_force_that_names_the_band_stops_it():
    lm = ConsensusLifecycleManager(active_validators=[bytes.fromhex(PROPOSER)])
    lm.apply_host_contract_patch(
        {"payment_rules_active": True},
        effective_spec_texts=[("application_rules", "always (o1[t] = i401[t]).")])
    assert lm.payment_rules_active is False
    lm.apply_host_contract_patch(
        {"payment_rules_active": True},
        effective_spec_texts=[("application_rules", "always (o1[t] = i1[t]).")])
    assert lm.payment_rules_active is True
    with pytest.raises(ValueError):
        lm.apply_host_contract_patch({"payment_rules_active": False})
    assert lm.payment_rules_active is True


# --- arrival: #35 ------------------------------------------------------------------


def test_an_arrival_is_routed_in_the_block_of_the_transfer_with_one_fee():
    chain = Chain(START)
    chain.block(DEC1, [route_order(BOB, 0, CAROL)])
    assert chain.balance(BOB) == START[BOB] - 20          # one fee, and one more for the new text
    assert chain.book.arrival_order(BOB).text_hash == T["ROUTE"]
    chain.block(DEC1 + 60, [pay_tx(ALICE, 0, (BOB, 101))])
    assert chain.invalid() == {}
    assert chain.balance(ALICE) == START[ALICE] - 101 - 10
    assert chain.balance(BOB) == START[BOB] - 20 + 81
    assert chain.balance(CAROL) == START[CAROL] + 20
    assert chain.balance(PROPOSER) == 30
    (record,) = chain.last.next_snapshot.metadata["payment_records"]
    assert record["outcome"] == "paid" and record["actor"] == ALICE and record["amount"] == 101
    assert record["actions"] == [{"amount": 20, "to": CAROL, "under": "", "holding": ""}]
    assert chain.supply() == sum(START.values())
    # the routed share starts no rule at its recipient, and is never routed again
    assert len(chain.records) == 1


def test_one_transaction_that_pays_an_account_twice_is_one_arrival_on_the_sum():
    chain = Chain(START)
    chain.block(DEC1, [route_order(BOB, 0, CAROL)])
    chain.block(DEC1 + 60, [pay_tx(ALICE, 0, (BOB, 60), (DAVE, 7), (BOB, 41))])
    (record,) = chain.last.next_snapshot.metadata["payment_records"]
    assert record["amount"] == 101 and record["actions"][0]["amount"] == 20
    assert chain.balance(BOB) == START[BOB] - 20 + 81 and chain.balance(DAVE) == START[DAVE] + 7
    assert chain.balance(ALICE) == START[ALICE] - 108 - 3 * 10      # main's fee: one step a transfer


def test_a_transfer_whose_arrival_step_fails_a_check_has_no_effect_and_pays_nothing():
    chain = Chain(START)
    nobody = "ab" * 48                                              # 96 hex characters, no key
    chain.block(DEC1, [order_tx(BOB, 0, 0, texts.ROUTE, s=(2000, 1, 0, FAR), k=(nobody,), arrival=True)])
    before = dict(chain.bal)
    hot_before = list(chain.book.hot)
    tx = pay_tx(ALICE, 0, (BOB, 101))
    chain.block(DEC1 + 60, [tx])
    assert chain.invalid() == {tx["tx_id"]: "payment_step_refused"}
    assert chain.bal == before and chain.seq.get(ALICE, 0) == 0
    assert chain.book.hot == hot_before and chain.records == []
    # below the least amount the rule routes nothing and the transfer is a transfer
    chain.block(DEC1 + 120, [order_tx(CAROL, 0, 0, texts.ROUTE, s=(2000, 500, 0, FAR), k=(DAVE,),
                                      arrival=True),
                             pay_tx(ALICE, 0, (CAROL, 101))])
    assert chain.invalid() == {} and chain.balance(CAROL) == START[CAROL] - 10 + 101
    assert chain.outcomes() == ["nothing"]


def test_a_cancelled_order_stops_in_the_same_block():
    chain = Chain(START)
    chain.block(DEC1, [route_order(BOB, 0, CAROL)])
    chain.block(DEC1 + 60, [pay_tx(ALICE, 0, (BOB, 100)), cancel_tx(BOB, 1, 0),
                            pay_tx(ALICE, 1, (BOB, 100))])
    assert chain.invalid() == {}
    assert chain.balance(CAROL) == START[CAROL] + 20
    assert chain.balance(BOB) == START[BOB] - 20 - 10 + 80 + 100
    assert chain.book.arrival_order(BOB) is None and chain.book.texts == {}


def test_once_the_flag_is_set_only_the_node_feeds_a_number_of_the_band():
    def with_custom_input(seq):
        tx = _base(ALICE, seq, "user_tx", 1000)
        tx["operations"] = {"1": [[ALICE, BOB, 5]], "401": "7"}
        return bls_keys.sign_payload(tx, SK["alice"])

    off = Chain(START, active=False)
    tx = with_custom_input(0)
    off.block(DEC1, [tx])
    assert off.invalid() == {}                                      # i401 is a custom input there
    on = Chain(START)
    tx = with_custom_input(0)
    on.block(DEC1, [tx])
    assert on.invalid() == {tx["tx_id"]: "reserved_operation_key"} and on.bal == START
    import tau_defs
    assert 400 not in tau_defs.reserved_operation_keys("")
    reserved = tau_defs.reserved_operation_keys("", payment_rules_active=True)
    assert {400, 432, 452, 498, 499} <= set(reserved) and 399 not in reserved and 500 not in reserved


def test_a_park_for_an_account_with_an_arrival_order_is_refused():
    chain = Chain(START)
    chain.block(DEC1, [route_order(BOB, 0, CAROL)])
    tx = park_tx(ALICE, 0, BOB, 100, at_height=chain.height + 10)
    chain.block(DEC1 + 60, [tx])
    assert chain.invalid() == {tx["tx_id"]: "retractable_not_parked"}
    assert chain.balance(ALICE) == START[ALICE]
    ok = park_tx(ALICE, 0, DAVE, 100, at_height=chain.height + 10)
    chain.block(DEC1 + 120, [ok])
    assert chain.invalid() == {}


# --- the clock: #34 ----------------------------------------------------------------


def test_rent_is_paid_once_a_month_by_a_block_that_carries_no_transaction():
    chain = Chain(START)
    chain.block(DEC1, [rent_order(ALICE, 0, BOB)])
    after_set = chain.balance(ALICE)
    assert after_set == START[ALICE] - 10 * (1 + KIB["RENT"])       # one fee, and one per started KiB
    chain.block(JAN1 - 60)                                          # early: nothing is due
    assert chain.records == [] and chain.balance(BOB) == START[BOB]
    steps_before = chain.tau_steps
    chain.block(JAN1 + 5)                                           # nobody sent anything
    assert chain.tau_steps == steps_before + 1                      # the fee query, once a block
    assert chain.outcomes() == ["paid"]
    assert chain.balance(BOB) == START[BOB] + 500
    assert chain.balance(ALICE) == after_set - 500 - 10
    assert chain.book.orders[payments.order_key(ALICE, 1)].wake == FEB1
    assert chain.lts[ALICE] == JAN1 + 5                             # once in main's cooldown state
    chain.block(JAN1 + 6 * DAY)                                     # the same month: not due
    assert chain.outcomes() == [] and chain.balance(BOB) == START[BOB] + 500
    chain.block(FEB1 + 30)
    assert chain.outcomes() == ["paid"] and chain.balance(BOB) == START[BOB] + 1000
    assert chain.supply() == sum(START.values())


def test_anyone_may_ask_and_nobody_alters_the_payment_and_a_second_ask_pays_nothing():
    chain = Chain(START)
    chain.block(DEC1, [rent_order(ALICE, 0, BOB)])
    key = payments.order_key(ALICE, 1)
    early = request_tx(CAROL, 0, key, amount=9999, key=CAROL)
    chain.block(DEC1 + DAY * 10, [early])                           # the 11th: outside the window
    assert chain.invalid() == {} and chain.outcomes() == ["nothing"]
    assert chain.balance(CAROL) == START[CAROL] - 10                # an ask pays whatever the answer
    chain.block(JAN1 + 3600, [request_tx(DAVE, 0, key, amount=1, key=DAVE)])
    assert chain.outcomes() == ["paid"]
    assert chain.balance(BOB) == START[BOB] + 500 and chain.balance(DAVE) == START[DAVE] - 10
    chain.block(JAN1 + 7200, [request_tx(DAVE, 1, key)])
    assert chain.outcomes() == ["nothing"] and chain.balance(BOB) == START[BOB] + 500
    # the wake of 1 January finds the month paid: a step, its fee, nothing more
    assert chain.book.orders[key].wake == FEB1


def test_short_of_money_the_clock_tries_again_a_day_later_and_then_skips_the_month():
    chain = Chain({**START, ERIN: 400})
    chain.block(DEC1, [order_tx(ERIN, 0, 1, texts.RENT, s=(300, 1, 2, 0, FAR), k=(BOB,), wake=JAN1,
                                fee_limit=100)])
    assert chain.balance(ERIN) == 400 - 10 * (1 + KIB["RENT"])      # 360
    chain.block(JAN1 - DAY, [pay_tx(ERIN, 1, (CAROL, 200))])        # 360 - 200 - 10 = 150
    chain.block(JAN1 + 5)
    assert chain.outcomes() == ["nothing"] and chain.balance(ERIN) == 140
    key = payments.order_key(ERIN, 1)
    assert chain.book.orders[key].wake == JAN1 + 5 + DAY
    chain.block(JAN1 + 5 + DAY)
    assert chain.outcomes() == ["nothing"] and chain.book.orders[key].wake == FEB1
    assert chain.balance(BOB) == START[BOB] and chain.balance(ERIN) == 130


def test_no_fee_no_step_and_the_owner_signs_the_most_a_clock_step_may_cost():
    chain = Chain(START, fee=10)
    chain.block(DEC1, [rent_order(ALICE, 0, BOB, clock_fee_limit=5)])
    chain.block(JAN1 + 5)
    assert chain.outcomes() == ["asleep_fee_limit"] and chain.balance(BOB) == START[BOB]
    key = payments.order_key(ALICE, 1)
    assert chain.book.orders[key].wake == 0
    chain.block(JAN1 + 3600, [request_tx(CAROL, 0, key)])           # a request starts it again
    assert chain.outcomes() == ["paid"] and chain.book.orders[key].wake == FEB1


def spend_cap(limit):
    """A wallet clause as main registers them: it blocks a transfer above `limit`."""
    return ("( (i1[t]:bv[24] > { #x%06x }:bv[24]) ? (o5[t]:bv[24] = { #x000000 }:bv[24]) "
            ": (o5[t]:bv[24] = { #x000001 }:bv[24]) )" % limit)


def test_the_owners_wallet_clause_decides_a_payment_out_of_its_balance_and_is_not_asked_of_a_share():
    """main's own clause registry and its policy worker, on the real engine
    (the suite's default answers a clause from a mock; this test installs the worker)."""
    import tau_policy
    from consensus import sender_policy
    sender_policy.set_evaluator("apply", tau_policy.get_policy_evaluator("apply"))
    try:
        _wallet_clause_story()
    finally:
        sender_policy.set_evaluator("apply", None)


def test_set_and_cancel_are_rule_changes_and_the_accounts_guard_judges_them():
    """The account's rule-change guard (main's R1), on its real policy worker."""
    import tau_defs
    import tau_policy
    from consensus import sender_policy

    def guard(blocks):
        return ("( (%s) ? (o5[t]:bv[24] = { #x000000 }:bv[24]) : (o5[t]:bv[24] = { #x000001 }:bv[24]) )"
                % blocks)

    sender_policy.set_evaluator("apply", tau_policy.get_policy_evaluator("apply"))
    try:
        chain = Chain(START)
        chain.block(DEC1, [rent_order(ALICE, 0, BOB)])
        r1 = (ALICE, tau_defs.authority_index(1))
        # a guard that blocks the cancel of a payment order and nothing else
        chain.lm.rule_offers.accepted_clauses[r1] = guard(
            "i1[t]:bv[24] = { #x%06x }:bv[24]" % tau_defs.RULE_CHANGE_KIND_PAYMENT_ORDER_CANCEL)
        blocked = cancel_tx(ALICE, 1, 1)
        allowed = order_tx(ALICE, 1, 5, texts.ROUTE, s=(1, 1, 0, FAR), k=(DAVE,))
        chain.block(DEC1 + 60, [blocked, allowed])
        assert chain.invalid() == {blocked["tx_id"]: "rule_change_needs_approval"}
        assert sorted(chain.book.orders) == sorted([payments.order_key(ALICE, 1),
                                                    payments.order_key(ALICE, 5)])
        # a guard that blocks every change blocks a set too; a request is no change
        chain.lm.rule_offers.accepted_clauses[r1] = guard("i1[t]:bv[24] > { #x000000 }:bv[24]")
        another = order_tx(ALICE, 2, 6, texts.ROUTE, s=(1, 1, 0, FAR), k=(DAVE,))
        ask = request_tx(CAROL, 0, payments.order_key(ALICE, 1))
        chain.block(DEC1 + 120, [another, ask])
        assert chain.invalid() == {another["tx_id"]: "rule_change_needs_approval"}
        assert chain.outcomes() == ["paid"] and chain.seq[ALICE] == 2      # the ask went through
    finally:
        sender_policy.set_evaluator("apply", None)


def _wallet_clause_story():
    chain = Chain(START)
    chain.lm.rule_offers.accepted_clauses[(ALICE, 5)] = spend_cap(1000)
    chain.lm.rule_offers.accepted_clauses[(BOB, 5)] = spend_cap(10)
    chain.block(DEC1, [rent_order(ALICE, 0, CAROL, amount=2000),
                       order_tx(ALICE, 1, 4, texts.RENT, s=(500, 1, 5, 0, FAR), k=(DAVE,), wake=JAN1 + 60),
                       route_order(BOB, 0, ERIN)])
    alice = chain.balance(ALICE)
    chain.block(JAN1 + 5)                               # 2000 is over the clause's 1000
    assert chain.outcomes() == ["refused:POLICY"]
    assert chain.balance(CAROL) == START[CAROL] and chain.balance(ALICE) == alice - 10
    assert chain.book.orders[payments.order_key(ALICE, 1)].wake == 0     # the wake is spent
    chain.block(JAN1 + 90)                              # 500 passes it
    assert chain.outcomes() == ["paid"] and chain.balance(DAVE) == START[DAVE] + 500
    # a share out of an arrival never was the account's spend: bob's clause is not asked
    chain.block(JAN1 + 120, [pay_tx(CAROL, 0, (BOB, 101))])
    assert chain.invalid() == {} and chain.outcomes() == ["paid"]
    assert chain.balance(ERIN) == START[ERIN] + 20


# --- holdings: #63, and what the supply check counts ---------------------------------


def open_order(owner, seq, *, deadline, start=0):
    """An OPEN order: on its owner's request it holds the amount for the key
    the request names, under TIMELOCK, with the terms in its registers."""
    return order_tx(owner, seq, 2, texts.OPEN, s=(start, deadline, 0, 0, 0, 0, deadline),
                    h=(T["TIMELOCK"],), under=(texts.TIMELOCK,))


def test_a_holding_is_counted_in_the_supply_and_its_beneficiary_takes_it():
    chain = Chain(START)
    chain.block(DEC1, [open_order(ALICE, 0, deadline=JAN1)])
    key = payments.order_key(ALICE, 2)
    chain.block(DEC1 + 60, [request_tx(ALICE, 1, key, amount=3000, key=BOB)])
    assert chain.invalid() == {} and chain.outcomes() == ["paid"]
    (holding,) = chain.book.holdings.values()
    assert (holding.balance, holding.beneficiary, holding.source) == (3000, BOB, ALICE)
    assert chain.book.held_total() == 3000
    assert chain.supply() == sum(START.values())                    # and apply_block checked it too
    chain.block(DEC1 + 120, [request_tx(CAROL, 0, holding.key)])    # not the beneficiary
    assert chain.outcomes() == ["nothing"] and chain.book.held_total() == 3000
    chain.block(DEC1 + 180, [request_tx(BOB, 0, holding.key)])
    assert chain.outcomes() == ["paid"] and chain.book.holdings == {}
    assert chain.balance(BOB) == START[BOB] - 10 + 3000


def test_at_the_deadline_the_clock_returns_what_is_held_with_every_party_offline():
    chain = Chain(START)
    chain.block(DEC1, [open_order(ALICE, 0, deadline=JAN1)])
    chain.block(DEC1 + 60, [request_tx(ALICE, 1, payments.order_key(ALICE, 2), amount=3000, key=BOB)])
    alice = chain.balance(ALICE)
    (holding,) = chain.book.holdings.values()
    assert holding.wake == JAN1
    chain.block(JAN1 - 1)
    assert chain.book.held_total() == 3000
    chain.block(JAN1)                                               # an empty block
    assert chain.outcomes() == ["paid"] and chain.book.holdings == {}
    assert chain.balance(ALICE) == alice + 3000 - 10                # the fee came out of the holding
    assert chain.balance(PROPOSER) == sum(START.values()) - sum(
        chain.balance(who) for who in START)
    assert T["TIMELOCK"] in chain.book.texts                        # the order still names it


def test_an_escrow_settles_in_one_step_and_its_four_legs_sum_to_what_is_held():
    """#63 on the node.  Poster Carol locks 1,000 for worker Bob.  Two reviewers
    approve over two requests; the second pays both reviewers, moves the holdback
    into a time lock and pays the worker the rest: four actions of one step,
    which main commits together or not at all."""
    chain = Chain({**START, CAROL: 20_000})
    opens, hold_end, escrow_end = DEC1 + 30 * DAY, DEC1 + 60 * DAY, DEC1 + 20 * DAY
    chain.block(DEC1, [order_tx(
        CAROL, 0, 0, texts.OPEN, s=(50, 200, opens, hold_end, escrow_end, 0, escrow_end),
        k=(DAVE, ERIN), h=(T["ESCROW"], T["TIMELOCK"]), under=(texts.ESCROW, texts.TIMELOCK))])
    assert chain.invalid() == {}
    chain.block(DEC1 + 60, [request_tx(CAROL, 1, payments.order_key(CAROL, 0), amount=1000, key=BOB)])
    (escrow,) = chain.book.holdings.values()
    assert (escrow.balance, escrow.source, escrow.beneficiary, escrow.wake) == (1000, CAROL, BOB, escrow_end)
    chain.block(DEC1 + 120, [request_tx(BOB, 0, escrow.key)])            # the worker cannot settle
    assert chain.outcomes() == ["nothing"]
    chain.block(DEC1 + 180, [request_tx(DAVE, 0, escrow.key)])           # first approval: a register
    assert chain.outcomes() == ["nothing"] and chain.book.holdings[escrow.key].registers[5] == 1
    chain.block(DEC1 + 240, [request_tx(DAVE, 1, escrow.key)])           # the same reviewer twice
    assert chain.outcomes() == ["nothing"] and chain.book.held_total() == 1000
    before = dict(chain.bal)
    chain.block(DEC1 + 300, [request_tx(ERIN, 0, escrow.key)])           # second approval settles
    (record,) = chain.last.next_snapshot.metadata["payment_records"]
    assert [a["amount"] for a in record["actions"]] == [50, 50, 200, 700]
    assert [a["to"] for a in record["actions"]] == [DAVE, ERIN, BOB, BOB]
    assert chain.balance(DAVE) - before[DAVE] == 50
    assert chain.balance(ERIN) - before[ERIN] == 50 - 10                 # and the fee of the ask
    assert chain.balance(BOB) - before[BOB] == 700
    (lock,) = chain.book.holdings.values()                               # the holdback travels on
    assert (lock.balance, lock.beneficiary, lock.source) == (200, BOB, CAROL)
    assert lock.registers[:2] == [opens, hold_end] and lock.text_hash == T["TIMELOCK"]
    assert chain.supply() == sum(START.values()) - START[CAROL] + 20_000
    chain.block(opens - 1, [request_tx(BOB, 1, lock.key)])
    assert chain.outcomes() == ["nothing"]
    chain.block(opens, [request_tx(BOB, 2, lock.key)])
    assert chain.outcomes() == ["paid"] and chain.book.holdings == {}
    assert chain.supply() == sum(START.values()) - START[CAROL] + 20_000


# --- the budgets of a block ----------------------------------------------------------


def test_a_block_starts_sixteen_steps_and_the_seventeenth_transaction_waits():
    chain = Chain({**START, CAROL: 100_000})
    chain.block(DEC1, [rent_order(ALICE, 0, BOB)])
    key = payments.order_key(ALICE, 1)
    chain.block(DEC1 + 60, [request_tx(CAROL, 0, key)])             # the text is hot from here
    asks = [request_tx(CAROL, 1 + n, key) for n in range(17)]
    chain.block(DEC1 + 120, asks)
    assert chain.invalid() == {asks[16]["tx_id"]: "payment_block_budget"}
    assert chain.outcomes() == ["nothing"] * 16
    assert chain.seq[CAROL] == 17 and chain.balance(CAROL) == 100_000 - 17 * 10
    chain.block(DEC1 + 180, [asks[16]])                             # it was never spent: it fits now
    assert chain.invalid() == {} and chain.seq[CAROL] == 18


def test_one_transaction_starts_at_most_eight_steps():
    payees = [bls_keys.pubkey_hex(0x5EED00 + n) for n in range(9)]
    for n, payee in enumerate(payees):
        SK_OF[payee] = 0x5EED00 + n
    chain = Chain({**START, **{payee: 100 for payee in payees}})
    chain.block(DEC1, [route_order(payee, 0, CAROL) for payee in payees])
    assert chain.invalid() == {}
    nine = pay_tx(ALICE, 0, *[(payee, 10) for payee in payees])
    chain.block(DEC1 + 60, [nine])
    assert chain.invalid() == {nine["tx_id"]: "payment_step_refused"}
    eight = pay_tx(ALICE, 0, *[(payee, 10) for payee in payees[:8]])
    chain.block(DEC1 + 120, [eight])
    assert chain.invalid() == {} and chain.outcomes() == ["paid"] * 8
    assert chain.balance(CAROL) == START[CAROL] + 8 * 2


def test_one_step_of_a_block_may_be_cold_and_a_refused_step_stays_counted():
    chain = Chain(START)
    nobody = "ab" * 48
    chain.block(DEC1, [rent_order(ALICE, 0, BOB),
                       order_tx(BOB, 0, 0, texts.ROUTE, s=(2000, 1, 0, FAR), k=(nobody,), arrival=True)])
    assert chain.book.hot == []                                     # set steps nothing
    refused = pay_tx(CAROL, 0, (BOB, 101))                          # cold, and its step fails a check
    ask = request_tx(DAVE, 0, payments.order_key(ALICE, 1))         # cold too
    chain.block(DEC1 + 60, [refused, ask])
    assert chain.invalid() == {refused["tx_id"]: "payment_step_refused",
                               ask["tx_id"]: "payment_block_budget"}
    assert chain.book.hot == [] and chain.balance(DAVE) == START[DAVE]
    chain.block(DEC1 + 120, [ask])
    assert chain.invalid() == {} and chain.book.hot == [T["RENT"]]


def test_a_rejected_transaction_leaves_nothing_behind_wherever_it_stood_in_the_block():
    """A proposer simulates the pool, drops what was rejected and seals the rest
    with the state hash of the simulation.  Every node must reach that hash from
    the sealed block: no id, record or head may depend on a dropped transaction."""
    def chain_with(extra):
        chain = Chain(START)
        chain.block(DEC1, [open_order(ALICE, 0, deadline=JAN1), rent_order(BOB, 0, CAROL)])
        key = payments.order_key(ALICE, 2)
        chain.block(DEC1 + 60, extra + [request_tx(ALICE, 1, key, amount=3000, key=BOB)])
        return chain

    gone = request_tx(DAVE, 0, payments.order_key(ERIN, 9))          # names no instance
    stale = pay_tx(CAROL, 7, (DAVE, 5))                              # a sequence number from nowhere
    simulated, sealed = chain_with([gone, stale]), chain_with([])
    assert set(simulated.invalid()) == {gone["tx_id"], stale["tx_id"]}
    assert simulated.history[-1][3] == sealed.history[-1][3]
    assert simulated.book.root() == sealed.book.root() and simulated.bal == sealed.bal
    assert list(simulated.book.holdings) == list(sealed.book.holdings)
    assert [r["hash"] for r in simulated.records] == [r["hash"] for r in sealed.records]


# --- what a transaction signs ---------------------------------------------------------


def test_a_set_signed_for_another_network_and_one_a_proposer_rewrote_have_no_effect():
    chain = Chain(START)
    elsewhere = route_order(BOB, 0, CAROL)
    elsewhere["network"] = "77" * 32
    bls_keys.sign_payload(elsewhere, SK["bob"])
    rewritten = order_tx(BOB, 0, 0, texts.ROUTE, s=(2000, 1, 0, FAR), k=(CAROL,), arrival=True,
                         mutate=lambda tx: tx["registers"].__setitem__(8, DAVE))
    not_bobs = order_tx(BOB, 0, 0, texts.ROUTE, s=(2000, 1, 0, FAR), k=(CAROL,), arrival=True,
                        sk=SK["dave"])
    chain.block(DEC1, [elsewhere, rewritten, not_bobs])
    assert chain.invalid() == {elsewhere["tx_id"]: "payment_refused",
                               rewritten["tx_id"]: "invalid_signature",
                               not_bobs["tx_id"]: "invalid_signature"}
    assert chain.book.is_empty() and chain.bal == START


def test_what_a_set_is_refused_for():
    chain = Chain(START)
    chain.block(DEC1, [route_order(BOB, 0, CAROL)])
    refused = [
        order_tx(BOB, 1, 0, texts.ROUTE, s=(1, 1, 0, FAR), k=(DAVE,)),                  # the slot is taken
        order_tx(BOB, 1, 3, texts.ROUTE, s=(1, 1, 0, FAR), k=(DAVE,), arrival=True),    # one arrival order
        order_tx(BOB, 1, 3, texts.ROUTE, s=(1, 1, 0, FAR), k=(BOB,)),                   # its own account
        order_tx(BOB, 1, 3, texts.RENT, s=(1, 1, 1, 0, FAR), k=(DAVE,), wake=DEC1),     # a wake not later
        order_tx(BOB, 1, 3, "always (o1[t] = i1[t])."),                                  # not a payment text
        order_tx(BOB, 1, 3, texts.OPEN, h=(T["TIMELOCK"],)),                            # a text nobody brought
        order_tx(BOB, 1, 16, texts.ROUTE, s=(1, 1, 0, FAR), k=(DAVE,)),                 # no such slot
    ]
    for tx in refused:
        before = (dict(chain.bal), chain.book.root())
        chain.block(DEC1 + 60, [tx])
        assert chain.invalid() == {tx["tx_id"]: "payment_refused"}, tx
        assert (chain.bal, chain.book.root()) == before
    assert chain.seq[BOB] == 1


# --- replay ---------------------------------------------------------------------------


def _story(chain):
    chain.block(DEC1, [route_order(BOB, 0, CAROL), rent_order(ALICE, 0, DAVE),
                       open_order(ERIN, 0, deadline=JAN1)])
    chain.block(DEC1 + 60, [pay_tx(ALICE, 1, (BOB, 101))])
    chain.block(DEC1 + 120, [request_tx(ERIN, 1, payments.order_key(ERIN, 2), amount=300, key=CAROL)])
    chain.block(JAN1)                    # two wakes tie, both cold: one is served, one stays due
    chain.block(JAN1 + 60, [request_tx(CAROL, 0, payments.order_key(ALICE, 1))])
    chain.block(JAN1 + 120)
    chain.block(FEB1 + 5, [cancel_tx(BOB, 1, 0), pay_tx(ALICE, 2, (BOB, 50))])


def test_a_replay_from_the_first_block_gives_every_state_hash_again():
    mined = Chain(START)
    _story(mined)
    assert [r["outcome"] for r in mined.records].count("paid") >= 5
    assert mined.book.holdings == {} and mined.supply() == sum(START.values())
    replayed = Chain(START)
    for txs, height, now, state_hash in mined.history:
        replayed.block(now, txs, replay=True)
        assert replayed.history[-1][3] == state_hash
    assert replayed.book.root() == mined.book.root() and replayed.bal == mined.bal
    assert [r["hash"] for r in replayed.records] == [r["hash"] for r in mined.records]


def test_the_book_survives_being_written_down_and_read_back():
    chain = Chain(START)
    _story(chain)
    import json
    again = payments.PaymentBook.restore(json.loads(json.dumps(chain.book.snapshot_state())))
    assert again.root() == chain.book.root()
    assert again.held_total() == chain.book.held_total()
    # a reader recomputes the head of what an address was paid from the records alone
    for payee, (count, head) in chain.book.paid_in.items():
        assert payments.payee_head(chain.records, payee) == (count, head)


# --- what a vote does: a struck text, the counts of a block ------------------------
def _strike(chain, *names):
    chain.lm.apply_host_contract_patch({"payment_strike": [T[name] for name in names]})


def test_a_vote_strikes_a_text_and_from_the_next_block_it_is_not_stepped():
    chain = Chain(START)
    chain.block(DEC1, [route_order(BOB, 0, CAROL), rent_order(ALICE, 0, DAVE),
                       open_order(ALICE, 1, deadline=FEB1)])
    chain.block(DEC1 + 60, [request_tx(ALICE, 2, payments.order_key(ALICE, 2), amount=3000, key=ERIN)])
    assert chain.invalid() == {} and chain.book.held_total() == 3000
    before = chain.lm.consensus_meta_hash()
    _strike(chain, "ROUTE", "RENT", "TIMELOCK")
    assert chain.lm.consensus_meta_hash() != before                 # a strike is state
    _strike(chain, "ROUTE")                                         # and striking twice is striking once
    assert sorted(chain.book.struck) == sorted(T[n] for n in ("ROUTE", "RENT", "TIMELOCK"))

    # A set of a struck text, a request to it and a transfer to an account whose
    # arrival order is under it have no effect.
    set_tx = order_tx(CAROL, 0, 0, texts.ROUTE, s=(2000, 1, 0, FAR), k=(DAVE,), arrival=True)
    ask_tx = request_tx(DAVE, 0, payments.order_key(ALICE, 1))
    pay = pay_tx(ERIN, 0, (BOB, 100))
    alice = chain.balance(ALICE)
    chain.block(DEC1 + 120, [set_tx, ask_tx, pay])
    assert chain.invalid() == {set_tx["tx_id"]: "payment_refused",
                               ask_tx["tx_id"]: "payment_refused",
                               pay["tx_id"]: "payment_step_refused"}
    # What a holding under a struck text holds goes back to its source, on the
    # clock of the same block, as at the end of a holding's life.
    assert chain.outcomes() == ["struck"] and chain.book.holdings == {}
    assert chain.balance(ALICE) == alice + 3000
    assert chain.supply() == sum(START.values())

    # A wake of a struck text is dropped when it comes: nothing is paid.
    dave = chain.balance(DAVE)
    chain.block(JAN1)
    assert chain.outcomes() == ["struck"] and chain.balance(DAVE) == dave
    assert chain.book.orders[payments.order_key(ALICE, 1)].wake == 0
    chain.block(FEB1)
    assert chain.outcomes() == []

    # The owner of an order under a struck text cancels it and is paid again.
    chain.block(FEB1 + 60, [cancel_tx(BOB, 1, 0), pay_tx(ERIN, 0, (BOB, 100))])
    assert chain.invalid() == {} and chain.records[-1]["outcome"] == "struck"
    assert chain.book.arrival_order(BOB) is None


def test_a_strike_and_the_counts_are_screened_at_admission_and_decline_before_the_flag():
    from consensus import admission
    lm = ConsensusLifecycleManager(active_validators=[bytes.fromhex(PROPOSER)])
    lm.apply_host_contract_patch({"payment_strike": [T["RENT"]], "payment_hot_parts": 64})
    assert lm.payments.is_empty() and lm.payment_rules_active is False
    for bad in ({"payment_strike": []}, {"payment_strike": ["zz"]}, {"payment_strike": T["RENT"]},
                {"payment_strike": [T["RENT"], T["RENT"]]}, {"payment_steps_per_block": 0},
                {"payment_steps_per_block": True}, {"payment_cold_steps_per_block": "1"},
                {"payment_hot_parts": 16}, {"payment_rules_active": False}):
        with pytest.raises(ValueError):
            lm.apply_host_contract_patch(dict(bad))
        with patch("consensus.admission._tip_payment_book", return_value=payments.PaymentBook()), \
             patch("consensus.admission._tip_effective_spec_texts", return_value=[]):
            assert admission._check_host_contract_patch(dict(bad), [bytes.fromhex(PROPOSER)])
    good = {"payment_strike": [T["RENT"]], "payment_steps_per_block": 8}
    with patch("consensus.admission._tip_payment_book", return_value=None):
        assert "not active" in admission._check_host_contract_patch(dict(good), [bytes.fromhex(PROPOSER)])
    with patch("consensus.admission._tip_payment_book", return_value=payments.PaymentBook()):
        assert admission._check_host_contract_patch(dict(good), [bytes.fromhex(PROPOSER)]) is None
    with patch("consensus.admission._tip_effective_spec_texts",
               return_value=[("application_rules", "always (o1[t] = i401[t]).")]):
        refusal = admission._check_host_contract_patch({"payment_rules_active": True},
                                                       [bytes.fromhex(PROPOSER)])
    assert "i401" in refusal


def test_a_vote_changes_the_counts_of_a_block_and_they_are_state():
    chain = Chain(START)
    chain.block(DEC1, [rent_order(ALICE, 0, DAVE)])
    key = payments.order_key(ALICE, 1)
    before = chain.lm.consensus_meta_hash()
    chain.lm.apply_host_contract_patch({"payment_steps_per_block": 2, "payment_hot_parts": 64})
    assert chain.book.limit("steps_per_block") == 2 and chain.book.limit("hot_parts") == 64
    assert chain.lm.consensus_meta_hash() != before
    asks = [request_tx(who, 0, key) for who in (BOB, CAROL, DAVE)]
    chain.block(DEC1 + 60, asks)
    assert chain.invalid() == {asks[2]["tx_id"]: "payment_block_budget"}
    again = payments.PaymentBook.restore(json.loads(json.dumps(chain.book.snapshot_state())))
    assert again.limits == {"steps_per_block": 2, "hot_parts": 64} and again.root() == chain.book.root()
    chain.lm.apply_host_contract_patch({"payment_steps_per_block": 16, "payment_hot_parts": 512})
    assert chain.book.limits == {}                                  # the default is not a row
    chain.block(DEC1 + 120, [request_tx(DAVE, 0, key)])
    assert chain.invalid() == {}


def test_a_holding_ends_after_366_days_and_what_it_holds_goes_back_to_its_source():
    chain = Chain(START)
    late = DEC1 + 800 * DAY                                         # its own deadline is later than its life
    chain.block(DEC1, [open_order(ALICE, 0, deadline=late)])
    chain.block(DEC1 + 60, [request_tx(ALICE, 1, payments.order_key(ALICE, 2), amount=3000, key=BOB)])
    (holding,) = chain.book.holdings.values()
    end = holding.created + payments.HOLDING_LIFE
    assert holding.wake == late and chain.book.due_at(holding) == end
    alice = chain.balance(ALICE)
    chain.block(end - 1)
    assert chain.outcomes() == [] and chain.book.held_total() == 3000
    chain.block(end)                                                # an empty block, 366 days on
    assert chain.outcomes() == ["expired"] and chain.book.holdings == {}
    assert chain.balance(ALICE) == alice + 3000                     # whole: the end takes no fee
    assert chain.records[-1]["actions"] == [
        {"amount": 3000, "to": ALICE, "under": "", "holding": ""}]
    assert chain.supply() == sum(START.values())


# --- the band in main's own rule texts -----------------------------------------------
def test_once_the_flag_is_set_no_rule_text_clause_or_guard_names_the_band():
    from consensus import admission
    from consensus.engine import _clause_domain_rejection

    assert payments.band_names("o1[t] = i401[t] && o452[t] = i40[t] + i399[t] + o500[t]") == ["i401", "o452"]
    rule = "always ( o420[t]:bv[24] = i1[t]:bv[24] )."
    plain = admission.screen_user_rule_text(rule, "", False, ALICE)
    assert plain is None or plain.reason != "payment_band"
    refused = admission.screen_user_rule_text(rule, "", False, ALICE, payment_rules_active=True)
    assert refused.reason == "payment_band" and "o420" in refused.error
    kept = admission.screen_user_rule_text(
        "always ( o20[t]:bv[24] = i1[t]:bv[24] ).", "", False, ALICE, payment_rules_active=True)
    assert kept is None or kept.reason != "payment_band"

    clause = "o5[t]:bv[24] = i418[t]:bv[24]"
    off = _clause_domain_rejection(clause)
    assert off is None or off[1] != "payment_band"
    assert _clause_domain_rejection(clause, payment_rules_active=True)[1] == "payment_band"
    assert _clause_domain_rejection(clause, guard=True, payment_rules_active=True)[1] == "payment_band"
    assert _clause_domain_rejection("o5[t]:bv[24] = i1[t]:bv[24]", payment_rules_active=True) is None

    class Tip:
        payment_rules_active = True
    assert "i418" in admission._tip_band_error(clause, Tip())
    Tip.payment_rules_active = False
    assert admission._tip_band_error(clause, Tip()) is None

    # and in a block: a rule transaction that names the band has no effect
    def rule_tx(seq):
        tx = _base(ALICE, seq, "user_tx", 1000)
        tx["operations"] = {"0": rule}
        return bls_keys.sign_payload(tx, SK["alice"])
    on = Chain(START)
    tx = rule_tx(0)
    on.block(DEC1, [tx])
    assert on.invalid() == {tx["tx_id"]: "payment_band"} and on.bal == START
