"""The one path of the design, on a small ledger: step -> decode -> check -> apply -> record.

A reference machine, not the node.  It has what the design adds to main's state
(texts, orders, holdings, the heads of the payment records) and applies blocks
of the design's transactions.  What main already decides is a parameter here:
the fee of a step (`fee`), the wallet clause (`policy`), the rule-change guard
(`guard`).  Every rule step runs on the real engine through `PartEvaluator`.
"""
from __future__ import annotations

import calendar
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

from payments_ref import band, form

ORDERS_PER_ACCOUNT = 16
HOLDINGS_PER_OWNER = 4096
HOLDING_LIFE = 366 * 86400
TX_STEPS_PER_BLOCK = 16       # arrival and request steps
CLOCK_STEPS_PER_BLOCK = 16
HOT_PARTS = 512               # the hot list: the texts stepped most recently, 512 parts in all
COLD_TX_STEPS_PER_BLOCK = 1   # steps of a text outside the hot list, among a block's transactions
COLD_CLOCK_STEPS_PER_BLOCK = 1
MIN_HOLD = 1                  # a holding must lock at least this much


def calendar_facts(now: int) -> Dict[int, int]:
    """The five calendar facts of a block time (UTC).  Nothing here is about a payment."""
    t = datetime.fromtimestamp(now, tz=timezone.utc)
    dim = calendar.monthrange(t.year, t.month)[1]
    ny, nm = (t.year + 1, 1) if t.month == 12 else (t.year, t.month + 1)
    return {
        410: (t.year - 1970) * 12 + (t.month - 1),
        411: t.day,
        412: dim,
        413: int(datetime(ny, nm, 1, tzinfo=timezone.utc).timestamp()),
        414: calendar.monthrange(ny, nm)[1],
    }


def _h(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass
class Instance:
    kind: str                     # "order" or "holding"
    key: str                      # "<owner>/<slot>" or the holding id
    owner: int
    text_hash: str
    registers: List[int]          # s0..s7, k0, k1, h0, h1
    wake: int = 0
    created: int = 0
    source: int = 0               # holding: who funded it
    beneficiary: int = 0          # holding
    balance: int = 0              # holding
    arrival: bool = False         # order
    fee_limit: Optional[int] = None   # order: the most its owner signed to pay for one clock step
    steps: int = 0                # records of this instance, and their running hash
    head: str = "0" * 64
    paid_steps: int = 0
    last_paid: int = 0
    total_paid: int = 0

    def row(self) -> list:
        return [self.kind, self.key, self.owner, self.text_hash, self.registers, self.wake,
                self.created, self.source, self.beneficiary, self.balance, self.arrival,
                self.fee_limit, self.steps, self.head, self.paid_steps, self.last_paid, self.total_paid]


class Refused(Exception):
    """A transaction or a step that has no effect.  `code` says why."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__("%s %s" % (code, detail))
        self.code, self.detail = code, detail


class Machine:
    def __init__(self, evaluator, balances: Dict[int, int], *, fee: int = 1,
                 policy: Optional[Callable[[int, int, int], bool]] = None,
                 guard: Optional[Callable[[int, str], bool]] = None, proposer: int = 0xFEE):
        self.ev = evaluator
        self.balances: Dict[int, int] = dict(balances)
        self.fee = fee
        self.policy = policy or (lambda owner, recipient, amount: True)
        self.guard = guard or (lambda owner, kind: True)
        self.proposer = proposer
        self.texts: Dict[str, str] = {}
        self.orders: Dict[str, Instance] = {}
        self.holdings: Dict[str, Instance] = {}
        self.arrival: Dict[int, str] = {}                  # owner -> order key
        self.paid_in: Dict[int, Tuple[int, str]] = {}      # payee -> (count, running hash)
        self.hot: List[str] = []                           # text hashes, most recently stepped first
        self.struck: set = set()                           # text hashes a governance update has struck
        self.height = 0
        self.parent = "0" * 64
        self.records: List[dict] = []                      # history; not state
        self.policy_asks = 0

    # --- state --------------------------------------------------------------

    def root(self) -> str:
        """One hash over the whole state.  (On main: the lane-sum root of the
        book's rows under consensus_meta_hash, beside the accounts hash.)"""
        return _h(
            sorted(self.balances.items()), sorted(self.texts),
            sorted(i.row() for i in self.orders.values()),
            sorted(i.row() for i in self.holdings.values()),
            sorted(self.arrival.items()), sorted(self.paid_in.items()), list(self.hot),
            sorted(self.struck),
        )

    def strike(self, text_hash: str) -> None:
        """What a governance update does to a text whose part turned out dearer
        than the bound: from the next block it is not stepped any more.  A set
        of it, a request to it and a transfer to an account whose arrival order
        is under it are refused; its wakes are dropped; what its holdings hold
        goes back to its source on the clock, as at the end of a holding's life."""
        self.struck.add(text_hash)

    def held(self) -> int:
        return sum(h.balance for h in self.holdings.values())

    def supply(self) -> int:
        return sum(self.balances.values()) + self.held()

    def instance(self, key: str) -> Optional[Instance]:
        return self.orders.get(key) or self.holdings.get(key)

    def payments_to(self, payee: int) -> List[dict]:
        """What `getpayments <address>` answers: the payee's records, in order."""
        out = []
        for rec in self.records:
            for index, action in enumerate(rec["actions"]):
                if action["to"] == payee:
                    out.append({"record": rec, "action": index})
        return out

    def check_payments(self, payee: int) -> bool:
        """Recompute the payee's running hash from the records a node served."""
        count, head = 0, "0" * 64
        for item in self.payments_to(payee):
            count, head = count + 1, _h(head, item["record"]["hash"], item["action"])
        return (count, head) == self.paid_in.get(payee, (0, "0" * 64))

    # --- blocks -------------------------------------------------------------

    def apply_block(self, now: int, txs: List[dict]) -> List[dict]:
        """Transactions in order, then the clock.  Returns the block's records."""
        self.height += 1
        self.now = now
        self._block_records: List[dict] = []
        self._tx_steps = 0
        self._cold_tx = 0
        self._cold_clock = 0
        self.outcomes: List[Tuple[str, str]] = []
        for index, tx in enumerate(txs):
            snapshot = self._snapshot()
            try:
                self._apply_tx(tx, index)
                self.outcomes.append(("applied", ""))
            except Refused as refusal:
                # No effect on the state.  A step that ran was work, though: it stays
                # counted in the block's budgets, so a block cannot carry more refused
                # steps than it could carry steps.
                spent = (self._tx_steps, self._cold_tx)
                self._restore(snapshot)
                self._tx_steps, self._cold_tx = spent
                self.outcomes.append(("refused", refusal.code))
        self._clock()
        self.records.extend(self._block_records)
        self.parent = _h(self.parent, self.height, [r["hash"] for r in self._block_records])
        return self._block_records

    def _snapshot(self):
        import copy
        return (dict(self.balances), dict(self.texts), copy.deepcopy(self.orders),
                copy.deepcopy(self.holdings), dict(self.arrival), dict(self.paid_in),
                len(self._block_records), self._tx_steps, self.policy_asks,
                list(self.hot), self._cold_tx, self._cold_clock)

    def _restore(self, snap) -> None:
        (self.balances, self.texts, self.orders, self.holdings, self.arrival, self.paid_in,
         kept, self._tx_steps, self.policy_asks, self.hot, self._cold_tx, self._cold_clock) = snap
        del self._block_records[kept:]

    def _charge(self, payer: int, amount: int, code: str = "FEE") -> None:
        if self.balances.get(payer, 0) < amount:
            raise Refused(code, "balance below %d" % amount)
        self.balances[payer] -= amount
        self.balances[self.proposer] = self.balances.get(self.proposer, 0) + amount

    # --- transactions -------------------------------------------------------

    def _apply_tx(self, tx: dict, index: int) -> None:
        kind = tx["type"]
        sender = tx["from"]
        if kind == "transfer":
            amount, to = tx["amount"], tx["to"]
            if not 0 < amount <= band.MAX_AMOUNT:
                raise Refused("AMOUNT")
            self._charge(sender, self.fee)
            if self.balances.get(sender, 0) < amount:
                raise Refused("FUNDS")
            self.balances[sender] -= amount
            self.balances[to] = self.balances.get(to, 0) + amount
            key = self.arrival.get(to)
            if key is not None:                       # one payment, one fee: no fee for the step
                self._tx_step(self.orders[key])
                self._step(self.orders[key], band.ARRIVAL, sender, amount, 0, limit=amount,
                           event="tx:%d:%d" % (self.height, index))
        elif kind == "order_set":
            self._order_set(sender, tx)
        elif kind == "order_cancel":
            self._charge(sender, self.fee)
            key = "%d/%d" % (sender, tx["slot"])
            if key not in self.orders:
                raise Refused("NO_ORDER")
            if not self.guard(sender, "cancel"):
                raise Refused("GUARD")
            if self.arrival.get(sender) == key:
                del self.arrival[sender]
            del self.orders[key]
            self._drop_unused_texts()
        elif kind == "request":
            inst = self.instance(tx["instance"])
            if inst is None:
                raise Refused("NO_INSTANCE")
            if not 0 <= tx.get("amount", 0) <= band.MAX_AMOUNT:
                raise Refused("AMOUNT")
            self._charge(sender, self.fee)             # paid whatever the rule decides
            self._tx_step(inst)
            self._heat(inst.text_hash)
            limit = inst.balance if inst.kind == "holding" else self.balances.get(inst.owner, 0)
            event = "tx:%d:%d" % (self.height, index)
            asked = self._snapshot()
            try:
                self._step(inst, band.REQUEST, sender, tx.get("amount", 0), tx.get("named", 0),
                           limit=limit, event=event, fee=self.fee)
            except Refused as refusal:
                # The rule's answer failed a check: nothing moves, the request and its fee stand.
                self._restore(asked)
                self._record(self.instance(tx["instance"]), band.REQUEST, sender, tx.get("amount", 0), [],
                             "refused:" + refusal.code, fee=self.fee, event=event)
        else:
            raise Refused("TX_TYPE")

    def _tx_step(self, inst: Instance) -> None:
        if inst.text_hash in self.struck:
            raise Refused("STRUCK", "this text is not stepped any more")
        if self._tx_steps >= TX_STEPS_PER_BLOCK:
            raise Refused("BLOCK_STEPS", "the block's step budget is spent; the transaction waits")
        if inst.text_hash not in self.hot:
            if self._cold_tx >= COLD_TX_STEPS_PER_BLOCK:
                raise Refused("BLOCK_COLD", "the block's cold steps are spent; the transaction waits")
            self._cold_tx += 1
        self._tx_steps += 1

    def _heat(self, text_hash: str) -> None:
        """The text goes to the front of the hot list.  A text that was not on
        it is cold: the node builds every part of it now, so that the steps
        that follow, in this block and later, build nothing."""
        if text_hash in self.hot:
            self.hot.remove(text_hash)
        else:
            self.ev.build_text(self.texts[text_hash])
        self.hot.insert(0, text_hash)
        parts = 0
        for index, hot_hash in enumerate(self.hot):       # the oldest leave once the list is full
            parts += len(self.ev.rule(self.texts[hot_hash]).parts)
            if parts > HOT_PARTS:
                del self.hot[index:]
                break

    def _order_set(self, owner: int, tx: dict) -> None:
        slot = tx["slot"]
        if not (isinstance(slot, int) and 0 <= slot < ORDERS_PER_ACCOUNT):
            raise Refused("SLOT")
        key = "%d/%d" % (owner, slot)
        if key in self.orders:
            raise Refused("SLOT_TAKEN", "cancel it first: an order's terms never change in place")
        if not self.guard(owner, "set"):
            raise Refused("GUARD")
        try:
            rules = [form.screen(tx["text"])] + [form.screen(t) for t in tx.get("under_texts", [])]
        except form.NotAPaymentRule as exc:
            raise Refused("SCREEN", str(exc))
        if len(rules) > 3:
            raise Refused("UNDER_TEXTS")
        if any(rule.text_hash in self.struck for rule in rules):
            raise Refused("STRUCK", "this text is not stepped any more")
        registers = (list(tx.get("registers", [])) + [0] * band.REGISTERS)[:band.REGISTERS]
        if any(not (isinstance(v, int) and 0 <= v < 1 << w)
               for v, w in zip(registers, band.REGISTER_WIDTHS)):
            raise Refused("REGISTER")
        wake = tx.get("wake", 0)
        if wake and wake <= self.now:
            raise Refused("WAKE", "a first wake is later than the block")
        if tx.get("arrival") and owner in self.arrival:
            raise Refused("ARRIVAL_TAKEN", "an account has one arrival order")
        if owner in registers[8:10]:
            raise Refused("SELF_REGISTER", "a key register of an order does not name its own account")
        fee_limit = tx.get("clock_fee_limit")
        if fee_limit is not None and not (isinstance(fee_limit, int) and fee_limit >= 0):
            raise Refused("FEE_LIMIT")
        # One fee, and one more for each started KiB of a text the book does not hold.
        new_bytes = sum(len(r.text.encode()) for r in {r.text_hash: r for r in rules}.values()
                        if r.text_hash not in self.texts)
        self._charge(owner, self.fee * (1 + (new_bytes + 1023) // 1024))
        for rule in rules:
            self.texts[rule.text_hash] = rule.text
        # A key register is 0 or a key; a text register is 0 or the hash of a text the book holds.
        if any(v and "%064x" % v not in self.texts for v in registers[10:12]):
            raise Refused("TEXT_REGISTER", "a text register names no registered text")
        self.orders[key] = Instance("order", key, owner, rules[0].text_hash, registers, wake,
                                    self.now, arrival=bool(tx.get("arrival")), fee_limit=fee_limit)
        if tx.get("arrival"):
            self.arrival[owner] = key

    def _drop_unused_texts(self) -> None:
        used = {i.text_hash for i in self.orders.values()} | {i.text_hash for i in self.holdings.values()}
        for inst in list(self.orders.values()) + list(self.holdings.values()):
            for named in inst.registers[10:12]:
                if "%064x" % named in self.texts:
                    used.add("%064x" % named)
        for text_hash in list(self.texts):
            if text_hash not in used:
                del self.texts[text_hash]
        self.hot = [text_hash for text_hash in self.hot if text_hash in self.texts]

    # --- the clock ----------------------------------------------------------

    def _clock(self) -> None:
        due = [i for i in list(self.orders.values()) + list(self.holdings.values())
               if (i.wake and i.wake <= self.now)
               or (i.kind == "holding" and i.created + HOLDING_LIFE <= self.now)
               or (i.kind == "holding" and i.text_hash in self.struck)]
        # Oldest wake first; a tie in an order nobody chooses: by the parent block's hash.
        due.sort(key=lambda i: (i.wake or i.created + HOLDING_LIFE, _h(self.parent, i.key)))
        served = 0
        for key in [i.key for i in due]:
            if served >= CLOCK_STEPS_PER_BLOCK:
                break
            inst = self.instance(key)               # the row as the steps before this one left it
            if inst is None:
                continue
            if inst.text_hash in self.struck:
                if inst.kind == "holding":
                    self._expire(inst, "struck")        # back to its source, without a step
                else:
                    inst.wake = 0
                    self._record(inst, band.CLOCK, 0, 0, [], "struck", fee=0, event="clock:%d" % self.height)
                served += 1
                continue
            if inst.kind == "holding" and inst.created + HOLDING_LIFE <= self.now:
                self._expire(inst)
                served += 1
                continue
            payer_has = inst.balance if inst.kind == "holding" else self.balances.get(inst.owner, 0)
            over_limit = inst.fee_limit is not None and self.fee > inst.fee_limit
            if payer_has < self.fee or over_limit:
                inst.wake = 0                       # asleep: a request can start it again
                self._record(inst, band.CLOCK, 0, 0, [], "asleep_fee_limit" if over_limit else "asleep_no_fee",
                             fee=0, event="clock:%d" % self.height)
                served += 1
                continue
            if inst.text_hash not in self.hot:
                if self._cold_clock >= COLD_CLOCK_STEPS_PER_BLOCK:
                    continue                        # it stays due; the wakes after it are not held back
                self._cold_clock += 1
            served += 1
            self._heat(inst.text_hash)              # before the snapshot: a refused step was a step too
            snapshot = self._snapshot()
            if inst.kind == "holding":
                inst.balance -= self.fee
                self.balances[self.proposer] = self.balances.get(self.proposer, 0) + self.fee
                limit = inst.balance
            else:
                self._charge(inst.owner, self.fee)
                limit = self.balances.get(inst.owner, 0)
            try:
                self._step(inst, band.CLOCK, 0, 0, 0, limit=limit, event="clock:%d" % self.height,
                           fee=self.fee)
            except Refused as refusal:
                # The step moves nothing but its fee; the wake is spent.
                self._restore(snapshot)
                inst = self.instance(inst.key)
                if inst.kind == "holding":
                    inst.balance -= self.fee
                    self.balances[self.proposer] = self.balances.get(self.proposer, 0) + self.fee
                else:
                    self._charge(inst.owner, self.fee)
                inst.wake = 0
                self._record(inst, band.CLOCK, 0, 0, [], "refused:" + refusal.code, fee=self.fee,
                             event="clock:%d" % self.height)

    def _expire(self, inst: Instance, outcome: str = "expired") -> None:
        """A holding's life is over: what it holds goes back to its source.  No step."""
        amount = inst.balance
        self.balances[inst.source] = self.balances.get(inst.source, 0) + amount
        inst.balance = 0
        self._record(inst, band.CLOCK, 0, 0, [{"amount": amount, "to": inst.source, "under": "", "holding": ""}],
                     outcome, fee=0, event="clock:%d" % self.height)
        del self.holdings[inst.key]
        self._drop_unused_texts()

    # --- one step -----------------------------------------------------------

    def _facts(self, inst: Instance, trigger: int, actor: int, amount: int, named: int,
               limit: int) -> Dict[int, int]:
        facts = {400: trigger, 401: limit, 402: amount, 403: actor, 404: named, 405: inst.owner,
                 406: inst.source, 407: inst.beneficiary, 408: self.now, 409: inst.created,
                 band.WAKE_IN: inst.wake}
        facts.update(calendar_facts(self.now))
        facts.update({420 + n: value for n, value in enumerate(inst.registers)})
        return facts

    def _step(self, inst: Instance, trigger: int, actor: int, amount: int, named: int, *,
              limit: int, event: str, fee: int = 0) -> None:
        text = self.texts[inst.text_hash]
        self._heat(inst.text_hash)
        outs, _ = self.ev.step(text, self._facts(inst, trigger, actor, amount, named, limit))
        actions = []
        for k in range(band.ACTIONS):
            value = outs.get(400 + k, 0)
            if value:
                actions.append({"amount": value, "to": outs.get(404 + k, 0),
                                "under": ("%064x" % outs[408 + k]) if outs.get(408 + k) else ""})
        # --- checks: the same at every trigger, and none knows a payment type ---
        total = sum(a["amount"] for a in actions)
        if any(a["amount"] > band.MAX_AMOUNT for a in actions) or total > limit:
            raise Refused("OVER_AVAILABLE", "the actions sum to %d of %d" % (total, limit))
        for a in actions:
            if not 0 < a["to"] < 1 << band.KEY:
                raise Refused("RECIPIENT", "an action names no valid key")
            if inst.kind == "order" and a["to"] == inst.owner and not a["under"]:
                raise Refused("SELF_PAY", "an order does not pay its own account")
            if a["under"] and a["under"] not in self.texts:
                raise Refused("UNDER", "no registered text has this hash")
            if a["under"] and a["amount"] < max(MIN_HOLD, self.fee):
                raise Refused("MIN_HOLD", "a holding locks at least the fee of one clock step")
            asked = (inst.kind == "order" and trigger != band.ARRIVAL) or \
                    (inst.kind == "holding" and a["to"] not in (inst.beneficiary, inst.source))
            if asked:
                self.policy_asks += 1
                if not self.policy(inst.owner, a["to"], a["amount"]):
                    raise Refused("POLICY", "the owner's wallet clause blocks this payment")
        new_holdings = sum(1 for a in actions if a["under"])
        if new_holdings and sum(1 for h in self.holdings.values() if h.owner == inst.owner) \
                + new_holdings > HOLDINGS_PER_OWNER:
            raise Refused("HOLDINGS")
        # --- apply ---
        record_id = _h(event, inst.key)
        for index, a in enumerate(actions):
            if inst.kind == "holding":
                inst.balance -= a["amount"]
            else:
                self.balances[inst.owner] -= a["amount"]
            if a["under"]:
                hid = _h(record_id, index)
                source = actor if trigger == band.ARRIVAL else (inst.source if inst.kind == "holding" else inst.owner)
                self.holdings[hid] = Instance(
                    "holding", hid, inst.owner, a["under"],
                    [outs.get(440 + n, 0) for n in range(band.REGISTERS)],
                    outs.get(band.NEW_WAKE_OUT, 0), self.now,
                    source=source, beneficiary=a["to"], balance=a["amount"])
                a["holding"] = hid
            else:
                self.balances[a["to"]] = self.balances.get(a["to"], 0) + a["amount"]
                a["holding"] = ""
        for n in range(band.REGISTERS):
            if 420 + n in outs:
                inst.registers[n] = outs[420 + n]
        if band.WAKE_OUT in outs:
            inst.wake = outs[band.WAKE_OUT]
        if trigger == band.CLOCK and inst.wake <= self.now:
            inst.wake = 0                              # one wake is one step
        self._record(inst, trigger, actor, amount, actions, "paid" if actions else "nothing",
                     fee=fee, event=event)
        if inst.kind == "holding" and inst.balance == 0:
            del self.holdings[inst.key]
            self._drop_unused_texts()

    def _record(self, inst: Instance, trigger: int, actor: int, amount: int, actions: List[dict],
                outcome: str, *, fee: int, event: str) -> None:
        record = {"height": self.height, "index": len(self._block_records), "event": event,
                  "instance": inst.key, "owner": inst.owner, "trigger": trigger, "actor": actor,
                  "amount": amount, "actions": actions, "fee": fee, "outcome": outcome,
                  "registers": list(inst.registers), "wake": inst.wake, "time": self.now}
        record["hash"] = _h(record)
        inst.steps += 1
        inst.head = _h(inst.head, record["hash"])
        if actions and outcome == "paid":
            inst.paid_steps += 1
            inst.last_paid = self.now
            inst.total_paid += sum(a["amount"] for a in actions)
        for index, a in enumerate(actions):
            count, head = self.paid_in.get(a["to"], (0, "0" * 64))
            self.paid_in[a["to"]] = (count + 1, _h(head, record["hash"], index))
        self._block_records.append(record)
