"""Payment rules on the node: the book of the bounty 01 design (issues 34, 35, 63).

A slice of the node path, for evidence on a fork. It is not a pull request and
it is not complete: docs/design/programmable_payments_node_slice.md lists what
is wired and what is not.

The book holds what the design adds to consensus state: payment rule texts,
orders, holdings, the heads of the payment records and the hot list. It lives
on the lifecycle manager as the retractable book does, so block apply forks it
per transaction, adopts it only for an accepted one, and binds its root into
the consensus meta hash.

A rule step is evaluated by the Tau engine, part by part, through main's policy
worker (payments_ref.evaluator).  Nothing here knows a payment type.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import os
import re
import secrets
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from consensus.serialization import (
    CLAUSE_LANE_MASK,
    CLAUSE_STATE_BYTES,
    clause_root_from_state,
    clause_state_add,
    clause_state_remove,
    encode_string,
)
from errors import TauCommunicationError
from payments_ref import band, form

TX_TYPE_PAYMENT_ORDER_SET = "payment_order_set"
TX_TYPE_PAYMENT_ORDER_CANCEL = "payment_order_cancel"
TX_TYPE_PAYMENT_REQUEST = "payment_request"
PAYMENT_TX_TYPES = frozenset(
    {TX_TYPE_PAYMENT_ORDER_SET, TX_TYPE_PAYMENT_ORDER_CANCEL, TX_TYPE_PAYMENT_REQUEST}
)

# Consensus constants of the design.  Module constants, not config: a per-node
# value would make two honest nodes disagree about a block.
ORDERS_PER_ACCOUNT = 16
HOLDINGS_PER_OWNER = 4096
HOLDING_LIFE = 366 * 86400
TX_STEPS_PER_BLOCK = 16
STEPS_PER_TX = 8                 # arrival steps one transaction may start
CLOCK_STEPS_PER_BLOCK = 16
COLD_TX_STEPS_PER_BLOCK = 1
COLD_CLOCK_STEPS_PER_BLOCK = 1
HOT_PARTS = 512
MAX_UNDER_TEXTS = 2
MIN_HOLD = 1

# The band of stream numbers the node alone feeds and reads once payment
# rules are active: i400-i432, o400-o452 and the node's own o498, o499.
BAND_LOW, BAND_HIGH = 400, 499

# The block budgets and the size of the hot list are counts in the book, so a
# vote changes them as it changes max_rule_txs_per_block: host_contract_patch
# keys payment_steps_per_block, payment_cold_steps_per_block, payment_hot_parts.
DEFAULT_LIMITS = {
    "steps_per_block": TX_STEPS_PER_BLOCK,            # among a block's transactions, and as many on the clock
    "cold_steps_per_block": COLD_TX_STEPS_PER_BLOCK,  # of each of the two
    "hot_parts": HOT_PARTS,
}
# A hot list holds at least one text of the largest form (8 guards, 9 leaves).
LIMIT_BOUNDS = {
    "steps_per_block": (1, 1024),
    "cold_steps_per_block": (1, 1024),
    "hot_parts": (17, 16384),
}
MAX_STRIKES_PER_PATCH = 16

_HEX = frozenset("0123456789abcdef")
_U64 = (1 << 64) - 1
ZERO_HEAD = "0" * 64


class PaymentRefused(Exception):
    """A transaction or a step that has no effect.  `code` says why."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(("%s %s" % (code, detail)).strip())
        self.code, self.detail = code, detail


class PaymentShapeError(ValueError):
    """A payment transaction does not have a shape the node can record."""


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


def network_id() -> str:
    """The hash of block 0.  A payment transaction signs it, so the same bytes
    are no transaction on another network."""
    import db
    return db.get_genesis_hash() or ""


_BAND_NAME = re.compile(r"\b[io](\d+)\b")


def band_names(text) -> List[str]:
    """The streams of the payment band a text names.  Comments count: the
    screen is the same wherever a text is read."""
    if not isinstance(text, str):
        return []
    return sorted({m.group(0) for m in _BAND_NAME.finditer(text)
                   if BAND_LOW <= int(m.group(1)) <= BAND_HIGH})


def band_error(text) -> Optional[str]:
    """Why a rule text, a clause or a guard is refused once payment rules are
    active: from then on only the node names a stream of the band."""
    named = band_names(text)
    if named:
        return ("rule text names %s of the payment band (i400-i499, o400-o499), "
                "which only the node feeds and reads once payment rules are active"
                % ", ".join(named))
    return None


def audit_payment_band(spec_texts) -> List[str]:
    """Texts in force that name a stream of the payment band.  Empty means the
    band is free and can be reserved."""
    findings = []
    for label, text in spec_texts or ():
        if not isinstance(text, str) or not text.strip():
            continue
        hit = band_names(text)
        if hit:
            findings.append("%s names %s" % (label, ", ".join(hit)))
    return findings


def validate_strike(value) -> Optional[str]:
    """A host_contract_patch value for payment_strike, or why it is not one."""
    if not (isinstance(value, list) and 1 <= len(value) <= MAX_STRIKES_PER_PATCH):
        return "must be a list of 1 to %d text hashes" % MAX_STRIKES_PER_PATCH
    for item in value:
        if not (isinstance(item, str) and len(item) == 64 and set(item) <= _HEX):
            return "each text hash is 64 lowercase hex characters"
    if len(set(value)) != len(value):
        return "a text hash is named once"
    return None


def validate_limit(name: str, value) -> Optional[str]:
    """A host_contract_patch value for one of the three counts, or why not."""
    low, high = LIMIT_BOUNDS[name]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return "must be an integer between %d and %d" % (low, high)
    return None


def _h(*parts) -> str:
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def key_int(pubkey: str) -> int:
    return int(pubkey, 16) if pubkey else 0


def key_hex(value: int) -> str:
    return "%096x" % value if value else ""


# --- transactions: parsed from ROOT fields only (a nested payload is unsigned) -----


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _pubkey(value: Any, name: str, *, empty_ok: bool = False) -> str:
    if empty_ok and value in ("", None):
        return ""
    if not (isinstance(value, str) and len(value) == 96 and set(value) <= _HEX):
        raise PaymentShapeError(f"{name} must be 96 lowercase hex characters")
    return value


def _u64(value: Any, name: str, top: int = _U64) -> int:
    if not _is_int(value) or not 0 <= value <= top:
        raise PaymentShapeError(f"{name} must be an integer between 0 and {top}")
    return value


@dataclass(frozen=True)
class OrderSet:
    owner: str
    slot: int
    text: str
    under_texts: Tuple[str, ...]
    registers: Tuple[int, ...]      # s0..s7, k0, k1, h0, h1 as numbers
    wake: int
    arrival: bool
    clock_fee_limit: Optional[int]


@dataclass(frozen=True)
class OrderCancel:
    owner: str
    slot: int


@dataclass(frozen=True)
class Request:
    sender: str
    instance: str
    amount: int
    key: str


def parse_order_set(tx: Dict[str, Any]) -> OrderSet:
    if not isinstance(tx, dict):
        raise PaymentShapeError("transaction must be an object")
    owner = _pubkey(tx.get("sender_pubkey"), "sender_pubkey")
    slot = _u64(tx.get("slot"), "slot", ORDERS_PER_ACCOUNT - 1)
    text = tx.get("text")
    if not isinstance(text, str) or not text:
        raise PaymentShapeError("text must be a rule text")
    under = tx.get("under_texts", [])
    if not (isinstance(under, list) and len(under) <= MAX_UNDER_TEXTS
            and all(isinstance(t, str) and t for t in under)):
        raise PaymentShapeError(f"under_texts must be a list of at most {MAX_UNDER_TEXTS} rule texts")
    raw = tx.get("registers", [])
    if not (isinstance(raw, list) and len(raw) == band.REGISTERS):
        raise PaymentShapeError(f"registers must be a list of {band.REGISTERS} values")
    registers = []
    for index, value in enumerate(raw):
        if index < 8:
            registers.append(_u64(value, f"register s{index}"))
        elif index < 10:
            registers.append(key_int(_pubkey(value, f"register k{index - 8}", empty_ok=True)))
        else:
            if value in ("", None):
                registers.append(0)
            elif isinstance(value, str) and len(value) == 64 and set(value) <= _HEX:
                registers.append(int(value, 16))
            else:
                raise PaymentShapeError(f"register h{index - 10} must be 64 lowercase hex characters or empty")
    arrival = tx.get("arrival", False)
    if not isinstance(arrival, bool):
        raise PaymentShapeError("arrival must be true or false")
    limit = tx.get("clock_fee_limit")
    if limit is not None:
        limit = _u64(limit, "clock_fee_limit")
    return OrderSet(owner, slot, text, tuple(under), tuple(registers),
                    _u64(tx.get("wake", 0), "wake"), arrival, limit)


def parse_order_cancel(tx: Dict[str, Any]) -> OrderCancel:
    if not isinstance(tx, dict):
        raise PaymentShapeError("transaction must be an object")
    return OrderCancel(_pubkey(tx.get("sender_pubkey"), "sender_pubkey"),
                       _u64(tx.get("slot"), "slot", ORDERS_PER_ACCOUNT - 1))


def parse_request(tx: Dict[str, Any]) -> Request:
    if not isinstance(tx, dict):
        raise PaymentShapeError("transaction must be an object")
    instance = tx.get("instance")
    if not isinstance(instance, str) or not instance or len(instance) > 128:
        raise PaymentShapeError("instance must name an order or a holding")
    return Request(_pubkey(tx.get("sender_pubkey"), "sender_pubkey"), instance,
                   _u64(tx.get("amount", 0), "amount", band.MAX_AMOUNT),
                   _pubkey(tx.get("key", ""), "key", empty_ok=True))


def order_key(owner: str, slot: int) -> str:
    return "%s/%d" % (owner, slot)


# --- the rows ------------------------------------------------------------------------


@dataclass
class Instance:
    kind: str                     # "order" or "holding"
    key: str                      # "<owner>/<slot>" or the holding id
    owner: str
    text_hash: str
    registers: List[int]          # s0..s7, k0, k1, h0, h1
    wake: int = 0
    created: int = 0
    source: str = ""              # holding: who funded it
    beneficiary: str = ""         # holding
    balance: int = 0              # holding
    arrival: bool = False         # order
    fee_limit: Optional[int] = None   # order: the most its owner signed for one clock step
    steps: int = 0                # records of this instance, and their running hash
    head: str = ZERO_HEAD
    paid_steps: int = 0
    last_paid: int = 0
    total_paid: int = 0


# --- the root and the stored rows: main's construction for its clause registry --------
DOMAIN_PAYMENT_ROW_V1 = b"tau.payment.row.v1"
ROW_KINDS = ("text", "order", "holding", "arrival", "paid_in", "hot", "struck", "limit")
UNSAVED_CAP = 4096


def row_vector(kind: str, key: str, body: str) -> int:
    """A row of the book as main's multiset hash takes an entry: 1024 lanes of
    16 bits (consensus.serialization, clause_entry_vector), under a domain of
    its own."""
    from blake3 import blake3
    digest = blake3(
        DOMAIN_PAYMENT_ROW_V1 + encode_string(kind) + encode_string(key) + encode_string(body)
    ).digest(length=CLAUSE_STATE_BYTES)
    return int.from_bytes(digest, "little") & CLAUSE_LANE_MASK


def _row_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


class BookPlan:
    """What a block commit writes for the payment book, after main's ClausePlan:
    the rows that changed since the table was last written, when the table
    still holds what this book descends from (the token says so); else every row."""

    def __init__(self, book: "PaymentBook") -> None:
        book._settle()
        self.token: Optional[str] = book._token
        self.new_token: str = secrets.token_hex(8)
        self.changes: Optional[List[tuple]] = None
        if book._token is not None and book._unsaved is not None:
            self.changes = [(kind, key, book._summed.get((kind, key)), book._due_of(kind, key))
                            for kind, key in sorted(book._unsaved)]
        self._origin = book
        self._version = book._version

    def full_rows(self) -> List[tuple]:
        book = self._origin
        if book._version != self._version:
            raise RuntimeError("the payment book moved before its rows were written")
        return [(kind, key, body, book._due_of(kind, key))
                for (kind, key), body in sorted(book._summed.items())]

    def confirm(self) -> None:
        """Call once the transaction carrying this plan has committed."""
        self._origin._confirm(self)


class BlockBudget:
    """The step counters of one block.  They are not state: a step that ran and
    was refused stays counted, so they live outside the per-transaction fork."""

    def __init__(self):
        self.tx_steps = 0
        self.cold_tx = 0
        self.clock_steps = 0
        self.cold_clock = 0


BUDGET_CODES = frozenset({"BLOCK_STEPS", "BLOCK_COLD"})


class BlockRun:
    """What the application of one block keeps for its payment steps."""

    def __init__(self, parent_hash: str = ""):
        self.budget = BlockBudget()
        self.parent_hash = str(parent_hash or "")
        self.records: List[dict] = []          # of accepted transactions, then of the clock
        self.clock: Optional[Callable[[], List[dict]]] = None


class StepContext:
    """What main supplies to a step: the engine, the balances, the wallet clause."""

    def __init__(self, *, evaluator, read_bal: Callable[[str], int],
                 write_bal: Callable[[str, int], None], now: int, height: int,
                 budget: BlockBudget,
                 policy: Optional[Callable[[str, str, int], bool]] = None,
                 valid_key: Optional[Callable[[str], bool]] = None,
                 paid: Optional[Callable[[str], None]] = None):
        self.evaluator = evaluator
        self.read_bal = read_bal
        self.write_bal = write_bal
        self.now = int(now)
        self.height = int(height)
        self.budget = budget
        self.policy = policy or (lambda owner, recipient, amount: True)
        self.valid_key = valid_key or (lambda pubkey: True)
        self.paid = paid or (lambda owner: None)


class PaymentBook:
    # Tests and the end-to-end harness set this: every root is then also summed
    # over all rows, so a row changed without being marked cannot pass.
    VERIFY_ROOT = os.environ.get("TAU_PAYMENT_VERIFY_ROOT") == "1"

    def __init__(self):
        # The root is a count and a lane sum of row vectors.  `_summed` is each
        # row as the sum holds it; `_dirty` the rows touched since; `_unsaved`
        # the rows touched since the table was written under `_token` (None:
        # not known, write every row).
        self._summed: Dict[Tuple[str, str], str] = {}
        self._lanes = 0
        self._dirty: set = set()
        self._unsaved: Optional[set] = None
        self._token: Optional[str] = None
        self._version = 0
        self.heat: Dict[str, int] = {}                     # hot text -> the stamp of its last step
        self.texts: Dict[str, str] = {}
        self.orders: Dict[str, Instance] = {}
        self.holdings: Dict[str, Instance] = {}
        self.arrival: Dict[str, str] = {}                  # owner -> order key
        self.paid_in: Dict[str, List] = {}                 # payee -> [count, running hash]
        self.hot: List[str] = []                           # text hashes, most recently stepped first
        self.struck: List[str] = []                        # text hashes a vote has struck
        self.limits: Dict[str, int] = {}                   # the counts a vote has changed

    # -- queries -------------------------------------------------------------------

    def is_empty(self) -> bool:
        return not (self.texts or self.orders or self.holdings or self.paid_in or self.hot
                    or self.struck or self.limits)

    def limit(self, name: str) -> int:
        return int(self.limits.get(name, DEFAULT_LIMITS[name]))

    def set_limit(self, name: str, value: int) -> None:
        """A count a vote has set.  The default is not a row."""
        error = validate_limit(name, value)
        if error:
            raise ValueError("%s %s" % (name, error))
        if value == DEFAULT_LIMITS[name]:
            self.limits.pop(name, None)
        else:
            self.limits[name] = int(value)
        self._touch("limit", name)

    def snapshot_state(self) -> Dict[str, Any]:
        state = {
            "texts": dict(sorted(self.texts.items())),
            "orders": [asdict(self.orders[k]) for k in sorted(self.orders)],
            "holdings": [asdict(self.holdings[k]) for k in sorted(self.holdings)],
            "arrival": dict(sorted(self.arrival.items())),
            "paid_in": {k: list(v) for k, v in sorted(self.paid_in.items())},
            "hot": [[text_hash, self.heat[text_hash]] for text_hash in self.hot],
            "struck": sorted(self.struck),
        }
        if self.limits:
            state["limits"] = dict(sorted(self.limits.items()))
        return state

    def due_at(self, inst: Instance) -> int:
        """The block time from which the clock has something to do for this row; 0 = never."""
        if inst.kind == "holding":
            if inst.text_hash in self.struck:
                return 1
            end = inst.created + HOLDING_LIFE
            return min(inst.wake, end) if inst.wake else end
        return inst.wake

    # -- rows: what the root sums and the table stores ---------------------------------
    def _touch(self, kind: str, key: str) -> None:
        self._dirty.add((kind, key))
        if self._unsaved is not None:
            self._unsaved.add((kind, key))
            if len(self._unsaved) > UNSAVED_CAP:
                self._unsaved = None

    def _row(self, kind: str, key: str) -> Optional[str]:
        """The body of a row as the book has it now; None when there is none."""
        if kind == "text":
            return self.texts.get(key)
        if kind == "order":
            inst = self.orders.get(key)
            return _row_json(asdict(inst)) if inst is not None else None
        if kind == "holding":
            inst = self.holdings.get(key)
            return _row_json(asdict(inst)) if inst is not None else None
        if kind == "arrival":
            return self.arrival.get(key)
        if kind == "paid_in":
            value = self.paid_in.get(key)
            return _row_json(list(value)) if value is not None else None
        if kind == "hot":
            return str(self.heat[key]) if key in self.heat else None
        if kind == "struck":
            return "" if key in self.struck else None
        if kind == "limit":
            return str(self.limits[key]) if key in self.limits else None
        raise KeyError(kind)

    def _row_keys(self):
        for kind, keys in (("text", self.texts), ("order", self.orders),
                           ("holding", self.holdings), ("arrival", self.arrival),
                           ("paid_in", self.paid_in), ("hot", self.heat),
                           ("struck", self.struck), ("limit", self.limits)):
            for key in keys:
                yield kind, key

    def _due_of(self, kind: str, key: str) -> int:
        """The storage column the miner's wake reads (db.has_due_payments)."""
        if kind == "order" and key in self.orders:
            return self.due_at(self.orders[key])
        if kind == "holding" and key in self.holdings:
            return self.due_at(self.holdings[key])
        return 0

    def _settle(self) -> None:
        """Bring the lane sum up to the rows touched since it was last read."""
        for kind, key in self._dirty:
            body = self._row(kind, key)
            old = self._summed.get((kind, key))
            if old == body:
                continue
            if old is not None:
                self._lanes = clause_state_remove(self._lanes, row_vector(kind, key, old))
                del self._summed[(kind, key)]
            if body is not None:
                self._lanes = clause_state_add(self._lanes, row_vector(kind, key, body))
                self._summed[(kind, key)] = body
            self._version += 1
        self._dirty.clear()

    def rows(self) -> List[tuple]:
        """Every row (kind, key, body, due), as a full write of the table stores them."""
        self._settle()
        return [(kind, key, body, self._due_of(kind, key))
                for (kind, key), body in sorted(self._summed.items())]

    def storage_plan(self) -> BookPlan:
        return BookPlan(self)

    def adopt_stored_token(self, token: Optional[str]) -> None:
        """Pair a book rebuilt from the stored rows with the table's token."""
        self._settle()
        self._token = token
        self._unsaved = set() if token is not None else None

    def _confirm(self, plan: BookPlan) -> None:
        if self._version != plan._version or self._token != plan.token:
            return
        self._token = plan.new_token
        self._unsaved = set()

    @classmethod
    def restore(cls, state: Optional[Dict[str, Any]]) -> "PaymentBook":
        book = cls()
        if not state:
            return book
        try:
            book.texts = {str(k): str(v) for k, v in state.get("texts", {}).items()}
            for text_hash, text in book.texts.items():
                if form.screen(text).text_hash != text_hash:
                    raise ValueError("a stored text does not hash to its key")
            for row in state.get("orders", []):
                inst = Instance(**row)
                book.orders[inst.key] = inst
            for row in state.get("holdings", []):
                inst = Instance(**row)
                book.holdings[inst.key] = inst
            book.arrival = {str(k): str(v) for k, v in state.get("arrival", {}).items()}
            book.paid_in = {str(k): [int(v[0]), str(v[1])] for k, v in state.get("paid_in", {}).items()}
            for text_hash, stamp in state.get("hot", []):
                book.heat[str(text_hash)] = int(stamp)
            book.hot = sorted(book.heat, key=lambda text_hash: -book.heat[text_hash])
            if len(set(book.heat.values())) != len(book.heat) or not set(book.heat) <= set(book.texts):
                raise ValueError("a hot text is unknown or two share a stamp")
            book.struck = [str(h) for h in state.get("struck", [])]
            for name, value in (state.get("limits") or {}).items():
                if name not in DEFAULT_LIMITS:
                    raise ValueError("an unknown limit")
                book.set_limit(name, int(value))
        except (TypeError, KeyError, IndexError, form.NotAPaymentRule) as exc:
            raise ValueError(f"corrupt payment book state: {exc}") from exc
        book._dirty = set(book._row_keys())
        book._settle()
        return book

    def root(self) -> bytes:
        """The count of the rows and the lane sum of their vectors, bound by
        main's clause_root_from_state.  A block changes the sum by the rows it
        touched; the root does not pass over the others."""
        self._settle()
        root = clause_root_from_state(len(self._summed), self._lanes)
        if PaymentBook.VERIFY_ROOT:
            lanes, count = 0, 0
            for kind, key in self._row_keys():
                lanes = clause_state_add(lanes, row_vector(kind, key, self._row(kind, key)))
                count += 1
            if root != clause_root_from_state(count, lanes):
                raise AssertionError("payment book: a changed row was not marked")
        return root

    def held_total(self) -> int:
        return sum(h.balance for h in self.holdings.values())

    def instance(self, key: str) -> Optional[Instance]:
        return self.orders.get(key) or self.holdings.get(key)

    def arrival_order(self, owner: str) -> Optional[Instance]:
        key = self.arrival.get(owner)
        return self.orders.get(key) if key is not None else None

    def _due(self, now: int) -> List[Instance]:
        return [i for i in list(self.orders.values()) + list(self.holdings.values())
                if (i.wake and i.wake <= now)
                or (i.kind == "holding" and i.created + HOLDING_LIFE <= now)
                or (i.kind == "holding" and i.text_hash in self.struck)]

    def has_due(self, now: int) -> bool:
        return bool(self._due(int(now)))

    def strike(self, text_hash: str) -> None:
        """A text that is not stepped any more: a vote names its hash in a
        host_contract_patch (payment_strike) and main's activation calls this."""
        if text_hash not in self.struck:
            self.struck.append(text_hash)
            self._touch("struck", text_hash)
            for inst in list(self.orders.values()) + list(self.holdings.values()):
                if inst.text_hash == text_hash:
                    self._touch(inst.kind, inst.key)     # its due time in storage changes

    def parts_of(self, text_hash: str) -> int:
        return len(form.screen(self.texts[text_hash]).parts)

    # -- set and cancel ---------------------------------------------------------------

    def check_order_set(self, req: OrderSet, now: int) -> Tuple[List[form.Rule], int]:
        """(the screened texts, the bytes of text the book does not hold yet), or PaymentRefused."""
        key = order_key(req.owner, req.slot)
        if key in self.orders:
            raise PaymentRefused("SLOT_TAKEN", "cancel it first: an order's terms never change in place")
        try:
            rules = [form.screen(req.text)] + [form.screen(t) for t in req.under_texts]
        except form.NotAPaymentRule as exc:
            raise PaymentRefused("SCREEN", str(exc))
        if any(rule.text_hash in self.struck for rule in rules):
            raise PaymentRefused("STRUCK", "this text is not stepped any more")
        if req.wake and req.wake <= now:
            raise PaymentRefused("WAKE", "a first wake is later than the block")
        if req.arrival and req.owner in self.arrival:
            raise PaymentRefused("ARRIVAL_TAKEN", "an account has one arrival order")
        if key_int(req.owner) in req.registers[8:10]:
            raise PaymentRefused("SELF_REGISTER", "a key register of an order does not name its own account")
        known = set(self.texts) | {rule.text_hash for rule in rules}
        if any(v and "%064x" % v not in known for v in req.registers[10:12]):
            raise PaymentRefused("TEXT_REGISTER", "a text register names no registered text")
        distinct = {rule.text_hash: rule for rule in rules}
        new_bytes = sum(len(rule.text.encode()) for rule in distinct.values()
                        if rule.text_hash not in self.texts)
        return rules, new_bytes

    def order_set(self, req: OrderSet, now: int) -> int:
        """Record the order.  Returns the KiB of text the book did not hold (started ones)."""
        rules, new_bytes = self.check_order_set(req, now)
        for rule in rules:
            self.texts[rule.text_hash] = rule.text
            self._touch("text", rule.text_hash)
        key = order_key(req.owner, req.slot)
        self.orders[key] = Instance(
            "order", key, req.owner, rules[0].text_hash, list(req.registers), req.wake,
            int(now), arrival=req.arrival, fee_limit=req.clock_fee_limit)
        self._touch("order", key)
        if req.arrival:
            self.arrival[req.owner] = key
            self._touch("arrival", req.owner)
        return (new_bytes + 1023) // 1024

    def check_order_cancel(self, req: OrderCancel) -> None:
        if order_key(req.owner, req.slot) not in self.orders:
            raise PaymentRefused("NO_ORDER")

    def check_request(self, req: Request) -> None:
        inst = self.instance(req.instance)
        if inst is None:
            raise PaymentRefused("NO_INSTANCE")
        if inst.text_hash in self.struck:
            raise PaymentRefused("STRUCK", "this text is not stepped any more")

    def order_cancel(self, req: OrderCancel) -> None:
        key = order_key(req.owner, req.slot)
        if key not in self.orders:
            raise PaymentRefused("NO_ORDER")
        if self.arrival.get(req.owner) == key:
            del self.arrival[req.owner]
            self._touch("arrival", req.owner)
        del self.orders[key]
        self._touch("order", key)
        self._drop_unused_texts()

    def _drop_unused_texts(self) -> None:
        used = {i.text_hash for i in self.orders.values()} | {i.text_hash for i in self.holdings.values()}
        for inst in list(self.orders.values()) + list(self.holdings.values()):
            for named in inst.registers[10:12]:
                if "%064x" % named in self.texts:
                    used.add("%064x" % named)
        for text_hash in list(self.texts):
            if text_hash not in used:
                del self.texts[text_hash]
                self._touch("text", text_hash)
                if text_hash in self.heat:
                    del self.heat[text_hash]
                    self._touch("hot", text_hash)
        self.hot = [text_hash for text_hash in self.hot if text_hash in self.texts]

    # -- the steps a transaction starts --------------------------------------------------

    def _tx_step(self, ctx: StepContext, inst: Instance) -> None:
        if inst.text_hash in self.struck:
            raise PaymentRefused("STRUCK", "this text is not stepped any more")
        if ctx.budget.tx_steps >= self.limit("steps_per_block"):
            raise PaymentRefused("BLOCK_STEPS", "the block's step budget is spent; the transaction waits")
        if inst.text_hash not in self.hot:
            if ctx.budget.cold_tx >= self.limit("cold_steps_per_block"):
                raise PaymentRefused("BLOCK_COLD", "the block's cold step is spent; the transaction waits")
            ctx.budget.cold_tx += 1
        ctx.budget.tx_steps += 1

    def step_arrival(self, ctx: StepContext, recipient: str, payer: str, amount: int,
                     event: str) -> Optional[dict]:
        """The arrival step of a final transfer, after the credit is staged.
        None when the recipient has no arrival order.  PaymentRefused: the
        transfer has no effect."""
        inst = self.arrival_order(recipient)
        if inst is None:
            return None
        if not 0 < amount <= band.MAX_AMOUNT:
            raise PaymentRefused("AMOUNT", "an arrival above main's amounts is not stepped")
        self._tx_step(ctx, inst)
        return self._step(ctx, inst, band.ARRIVAL, payer, amount, "", limit=amount, event=event)

    def step_request(self, ctx: StepContext, req: Request, event: str, fee: int = 0) -> dict:
        """A request is applied whenever it names an instance, whatever the rule
        decides.  PaymentRefused only when it cannot be a request of this block."""
        inst = self.instance(req.instance)
        if inst is None:
            raise PaymentRefused("NO_INSTANCE")
        self._tx_step(ctx, inst)
        limit = inst.balance if inst.kind == "holding" else ctx.read_bal(inst.owner)
        try:
            return self._step(ctx, inst, band.REQUEST, req.sender, req.amount, req.key,
                              limit=limit, event=event, fee=fee)
        except PaymentRefused as refusal:
            # The rule's answer failed a check: nothing moved, the request stands.
            return self._record(ctx, inst, band.REQUEST, req.sender, req.amount, [],
                                "refused:" + refusal.code, fee=fee, event=event)

    # -- the clock ---------------------------------------------------------------------

    def clock(self, ctx: StepContext, *, parent_hash: str, fee: int,
              pay_fee: Callable[[int], None]) -> List[dict]:
        """The wakes that are due, oldest first, up to the block's budget.
        `pay_fee(amount)` credits where main's fees go."""
        now = ctx.now
        due = self._due(now)
        # A tie in an order nobody chooses: by the parent block's hash.
        due.sort(key=lambda i: (i.wake or i.created + HOLDING_LIFE, _h(parent_hash, i.key)))
        records = []
        for key in [i.key for i in due]:
            if ctx.budget.clock_steps >= self.limit("steps_per_block"):
                break
            inst = self.instance(key)               # the row as the steps before this one left it
            if inst is None:
                continue
            event = "clock:%d" % ctx.height
            if inst.text_hash in self.struck:
                if inst.kind == "holding":
                    records.append(self._expire(ctx, inst, event, "struck"))
                else:
                    inst.wake = 0
                    records.append(self._record(ctx, inst, band.CLOCK, "", 0, [], "struck",
                                                fee=0, event=event))
                ctx.budget.clock_steps += 1
                continue
            if inst.kind == "holding" and inst.created + HOLDING_LIFE <= now:
                records.append(self._expire(ctx, inst, event))
                ctx.budget.clock_steps += 1
                continue
            payer_has = inst.balance if inst.kind == "holding" else ctx.read_bal(inst.owner)
            over_limit = inst.fee_limit is not None and fee > inst.fee_limit
            if payer_has < fee or over_limit:
                inst.wake = 0                       # asleep: a request can start it again
                records.append(self._record(
                    ctx, inst, band.CLOCK, "", 0, [],
                    "asleep_fee_limit" if over_limit else "asleep_no_fee", fee=0, event=event))
                ctx.budget.clock_steps += 1
                continue
            if inst.text_hash not in self.hot:
                if ctx.budget.cold_clock >= self.limit("cold_steps_per_block"):
                    continue                        # it stays due; the wakes after it are not held back
                ctx.budget.cold_clock += 1
            ctx.budget.clock_steps += 1
            if fee:
                if inst.kind == "holding":
                    inst.balance -= fee
                else:
                    ctx.write_bal(inst.owner, ctx.read_bal(inst.owner) - fee)
                pay_fee(fee)
            limit = inst.balance if inst.kind == "holding" else ctx.read_bal(inst.owner)
            try:
                records.append(self._step(ctx, inst, band.CLOCK, "", 0, "", limit=limit,
                                          event=event, fee=fee))
            except PaymentRefused as refusal:
                # The step moves nothing but its fee; the wake is spent.
                inst.wake = 0
                records.append(self._record(ctx, inst, band.CLOCK, "", 0, [],
                                            "refused:" + refusal.code, fee=fee, event=event))
        return records

    def _expire(self, ctx: StepContext, inst: Instance, event: str,
                outcome: str = "expired") -> dict:
        """A holding's life is over: what it holds goes back to its source.  No step."""
        amount = inst.balance
        ctx.write_bal(inst.source, ctx.read_bal(inst.source) + amount)
        inst.balance = 0
        record = self._record(
            ctx, inst, band.CLOCK, "", 0,
            [{"amount": amount, "to": inst.source, "under": "", "holding": ""}],
            outcome, fee=0, event=event)
        del self.holdings[inst.key]
        self._touch("holding", inst.key)
        self._drop_unused_texts()
        return record

    # -- one step ----------------------------------------------------------------------

    def _heat(self, ctx: StepContext, text_hash: str) -> None:
        """The text goes to the front of the hot list.  A text that was not on it
        is cold: the node builds every part of it now."""
        stamp = self.heat[self.hot[0]] + 1 if self.hot else 1
        if text_hash in self.hot:
            self.hot.remove(text_hash)
        else:
            ctx.evaluator.build_text(self.texts[text_hash])
        self.hot.insert(0, text_hash)
        self.heat[text_hash] = stamp               # one row moves; the others keep their stamps
        self._touch("hot", text_hash)
        parts = 0
        for index, hot_hash in enumerate(self.hot):       # the oldest leave once the list is full
            parts += self.parts_of(hot_hash)
            if parts > self.limit("hot_parts"):
                for gone in self.hot[index:]:
                    del self.heat[gone]
                    self._touch("hot", gone)
                del self.hot[index:]
                break

    def _facts(self, ctx: StepContext, inst: Instance, trigger: int, actor: str, amount: int,
               named: str, limit: int) -> Dict[int, int]:
        facts = {400: trigger, 401: limit, 402: amount, 403: key_int(actor), 404: key_int(named),
                 405: key_int(inst.owner), 406: key_int(inst.source), 407: key_int(inst.beneficiary),
                 408: ctx.now, 409: inst.created, band.WAKE_IN: inst.wake}
        facts.update(calendar_facts(ctx.now))
        facts.update({420 + n: value for n, value in enumerate(inst.registers)})
        return facts

    def _step(self, ctx: StepContext, inst: Instance, trigger: int, actor: str, amount: int,
              named: str, *, limit: int, event: str, fee: int = 0) -> dict:
        """Feed the facts, step the parts, decode, check, apply, record.  Nothing
        but the hot list changes before the checks have passed."""
        text = self.texts[inst.text_hash]
        self._heat(ctx, inst.text_hash)
        outs, _ = ctx.evaluator.step(
            text, self._facts(ctx, inst, trigger, actor, amount, named, limit))
        actions = []
        for k in range(band.ACTIONS):
            value = outs.get(400 + k, 0)
            if value:
                actions.append({"amount": value, "to": key_hex(outs.get(404 + k, 0)),
                                "under": ("%064x" % outs[408 + k]) if outs.get(408 + k) else ""})
        # --- checks: the same at every trigger, and none knows a payment type ---
        total = sum(a["amount"] for a in actions)
        if any(a["amount"] > band.MAX_AMOUNT for a in actions) or total > limit:
            raise PaymentRefused("OVER_AVAILABLE", "the actions sum to %d of %d" % (total, limit))
        for a in actions:
            if not a["to"] or len(a["to"]) != 96 or not ctx.valid_key(a["to"]):
                raise PaymentRefused("RECIPIENT", "an action names no valid key")
            if inst.kind == "order" and a["to"] == inst.owner and not a["under"]:
                raise PaymentRefused("SELF_PAY", "an order does not pay its own account")
            if a["under"] and a["under"] not in self.texts:
                raise PaymentRefused("UNDER", "no registered text has this hash")
            if a["under"] and a["amount"] < max(MIN_HOLD, fee):
                raise PaymentRefused("MIN_HOLD", "a holding locks at least the fee of one clock step")
            asked = (inst.kind == "order" and trigger != band.ARRIVAL) or \
                    (inst.kind == "holding" and a["to"] not in (inst.beneficiary, inst.source))
            if asked and not ctx.policy(inst.owner, a["to"], a["amount"]):
                raise PaymentRefused("POLICY", "the owner's wallet clause blocks this payment")
        new_holdings = sum(1 for a in actions if a["under"])
        if new_holdings and sum(1 for h in self.holdings.values() if h.owner == inst.owner) \
                + new_holdings > HOLDINGS_PER_OWNER:
            raise PaymentRefused("HOLDINGS")
        # --- apply ---
        record_id = _h(event, inst.key)
        for index, a in enumerate(actions):
            if inst.kind == "holding":
                inst.balance -= a["amount"]
            else:
                ctx.write_bal(inst.owner, ctx.read_bal(inst.owner) - a["amount"])
            if a["under"]:
                hid = _h(record_id, index)
                source = actor if trigger == band.ARRIVAL else (
                    inst.source if inst.kind == "holding" else inst.owner)
                self.holdings[hid] = Instance(
                    "holding", hid, inst.owner, a["under"],
                    [outs.get(440 + n, 0) for n in range(band.REGISTERS)],
                    outs.get(band.NEW_WAKE_OUT, 0), ctx.now,
                    source=source, beneficiary=a["to"], balance=a["amount"])
                self._touch("holding", hid)
                a["holding"] = hid
            else:
                ctx.write_bal(a["to"], ctx.read_bal(a["to"]) + a["amount"])
                a["holding"] = ""
        for n in range(band.REGISTERS):
            if 420 + n in outs:
                inst.registers[n] = outs[420 + n]
        if band.WAKE_OUT in outs:
            inst.wake = outs[band.WAKE_OUT]
        if trigger == band.CLOCK and inst.wake <= ctx.now:
            inst.wake = 0                              # one wake is one step
        if actions and inst.kind == "order" and trigger != band.ARRIVAL:
            ctx.paid(inst.owner)                       # once, in main's cooldown state
        record = self._record(ctx, inst, trigger, actor, amount, actions,
                              "paid" if actions else "nothing", fee=fee, event=event)
        if inst.kind == "holding" and inst.balance == 0:
            del self.holdings[inst.key]
            self._touch("holding", inst.key)
            self._drop_unused_texts()
        return record

    def _record(self, ctx: StepContext, inst: Instance, trigger: int, actor: str, amount: int,
                actions: List[dict], outcome: str, *, fee: int, event: str) -> dict:
        record = {"height": ctx.height, "event": event, "instance": inst.key, "owner": inst.owner,
                  "trigger": trigger, "actor": actor, "amount": amount, "actions": actions,
                  "fee": fee, "outcome": outcome, "registers": list(inst.registers),
                  "wake": inst.wake, "time": ctx.now, "step": inst.steps}
        record["hash"] = _h(record)
        self._touch(inst.kind, inst.key)           # every step leaves its instance row changed
        inst.steps += 1
        inst.head = _h(inst.head, record["hash"])
        if actions and outcome == "paid":
            inst.paid_steps += 1
            inst.last_paid = ctx.now
            inst.total_paid += sum(a["amount"] for a in actions)
        for index, a in enumerate(actions):
            count, head = self.paid_in.get(a["to"], [0, ZERO_HEAD])
            self.paid_in[a["to"]] = [count + 1, _h(head, record["hash"], index)]
            self._touch("paid_in", a["to"])
        return record


def payee_head(records: List[dict], payee: str) -> Tuple[int, str]:
    """What a reader recomputes from the records a node served for an address."""
    count, head = 0, ZERO_HEAD
    for record in records:
        for index, action in enumerate(record["actions"]):
            if action["to"] == payee:
                count, head = count + 1, _h(head, record["hash"], index)
    return count, head


# --- the engine: one pool of parts per use, as main keeps its policy pools --------------


class PaymentEngineUnavailable(TauCommunicationError):
    """A part could not be evaluated on this node.  Never a rule's answer: the
    block gets no verdict (TauCommunicationError is one of main's node-local
    apply errors, consensus/local_errors.py)."""


def _unavailable(exc: Exception) -> PaymentEngineUnavailable:
    return PaymentEngineUnavailable(f"payment parts could not be evaluated: {exc}")


class NodeEvaluator:
    """The parts of one pool, in a policy worker of main of their own."""

    def __init__(self):
        from payments_ref.evaluator import PartEvaluator
        # Room for the whole hot list and the text being stepped; nothing is
        # pinned, so what leaves the hot list can leave the worker.
        self._parts = PartEvaluator(cache_size=HOT_PARTS + 64, pin_build_seconds=1e9)

    def build_text(self, text: str) -> float:
        from payments_ref.evaluator import PartFailure
        try:
            return self._parts.build_text(text)
        except PartFailure as exc:
            raise _unavailable(exc) from exc

    def step(self, text: str, facts: Dict[int, int]):
        from payments_ref.evaluator import PartFailure
        try:
            return self._parts.step(text, facts)
        except PartFailure as exc:
            raise _unavailable(exc) from exc

    def stats(self) -> dict:
        return self._parts.stats()

    def close(self) -> None:
        self._parts.close()


_evaluators: Dict[str, Any] = {}
_evaluators_lock = threading.Lock()


def part_evaluator(pool: str = "apply") -> NodeEvaluator:
    """The payment parts of `pool`.  Admission and apply do not share a worker."""
    with _evaluators_lock:
        if pool not in _evaluators:
            _evaluators[pool] = NodeEvaluator()
        return _evaluators[pool]


def warm(book: "PaymentBook", pool: str = "apply") -> int:
    """Build every part of the hot texts, as a node that starts does before it
    steps anything.  Returns the number of texts built."""
    evaluator = part_evaluator(pool)
    for text_hash in book.hot:
        evaluator.build_text(book.texts[text_hash])
    return len(book.hot)


def close_part_evaluators() -> None:
    with _evaluators_lock:
        evaluators = list(_evaluators.values())
        _evaluators.clear()
    for evaluator in evaluators:
        evaluator.close()


# --- what a node answers: views for the read-only commands --------------------------------
PREVIEW_FIELDS = ("instance", "owner", "trigger", "actor", "amount", "actions", "fee",
                  "outcome", "wake")
TRIGGER_NAMES = {band.ARRIVAL: "arrival", band.REQUEST: "request", band.CLOCK: "clock"}


def preview_of(record: dict) -> dict:
    """The part of a record a sender is shown before a transaction is sent."""
    return {name: record[name] for name in PREVIEW_FIELDS if name in record}


def registers_view(registers) -> dict:
    """s0..s7 as numbers, k0 and k1 as keys, h0 and h1 as text hashes."""
    regs = list(registers)
    return {
        "s": [int(v) for v in regs[:8]],
        "k": [key_hex(v) for v in regs[8:10]],
        "h": [("%064x" % v) if v else "" for v in regs[10:12]],
    }


def instance_view(book: "PaymentBook", inst: Instance) -> dict:
    """One order or holding as getpaymentorders and getholdings return it."""
    if inst.text_hash in book.struck:
        status = "struck"
    elif inst.kind == "order" and not inst.wake and not inst.arrival:
        status = "waiting_for_a_request"
    else:
        status = "active"
    view = {
        "instance": inst.key, "kind": inst.kind, "owner": inst.owner,
        "text_hash": inst.text_hash, "registers": registers_view(inst.registers),
        "wake": inst.wake, "created": inst.created, "status": status,
        "steps": inst.steps, "head": inst.head, "paying_steps": inst.paid_steps,
        "last_paid": inst.last_paid, "total_paid": inst.total_paid,
    }
    if inst.kind == "order":
        view.update(slot=int(inst.key.rsplit("/", 1)[1]), arrival=inst.arrival,
                    clock_fee_limit=inst.fee_limit)
    else:
        view.update(source=inst.source, beneficiary=inst.beneficiary, balance=inst.balance,
                    ends=inst.created + HOLDING_LIFE)
    return view


def describe_interface(book: Optional["PaymentBook"], active: bool, network: str) -> dict:
    """What the node owns of a payment rule: nothing here is a rule's own."""
    book = book if book is not None else PaymentBook()
    return {
        "version": 1,
        "active": bool(active),
        "network": network,
        "transaction_types": sorted(PAYMENT_TX_TYPES),
        "band": {
            "low": BAND_LOW, "high": BAND_HIGH,
            "inputs": {"i%d" % n: {"name": name, "width": width}
                       for n, (name, width) in sorted(band.INPUTS.items())},
            "outputs": {"o%d" % n: {"name": name, "width": width}
                        for n, (name, width) in sorted(band.OUTPUTS.items())},
            "node_only": ["o%d" % band.HIT, "o%d" % band.ECHO],
            "triggers": {str(code): name for code, name in sorted(TRIGGER_NAMES.items())},
        },
        "form": {
            "text_bytes": form.MAX_TEXT_BYTES, "cases": form.MAX_CASES,
            "guard_comparisons": form.MAX_GUARD_COMPARISONS,
            "leaf_assignments": form.MAX_LEAF_ASSIGNMENTS,
            "assignment_operators": form.MAX_ASSIGN_OPS, "leaf_muldiv": form.MAX_LEAF_MULDIV,
        },
        "limits": {
            "orders_per_account": ORDERS_PER_ACCOUNT, "holdings_per_owner": HOLDINGS_PER_OWNER,
            "holding_life_seconds": HOLDING_LIFE, "actions_per_step": band.ACTIONS,
            "under_texts_per_set": MAX_UNDER_TEXTS, "steps_per_transaction": STEPS_PER_TX,
            "max_amount": band.MAX_AMOUNT,
            "steps_per_block": book.limit("steps_per_block"),
            "cold_steps_per_block": book.limit("cold_steps_per_block"),
            "hot_parts": book.limit("hot_parts"),
        },
        "fees": {
            "set": "main's fee, once more for each started KiB of text the book does not hold",
            "cancel": "main's fee", "request": "main's fee, whatever the rule answers",
            "arrival": "nothing beyond the payer's fee for the transfer",
            "clock": "main's fee for a step with no sender, from the holding or the order's "
                     "owner, never above the order's clock_fee_limit",
        },
        "arrivals": "a final signed transfer (user_tx): one step per transaction and "
                    "recipient, on the sum; a payment made by a rule starts no arrival order",
        "calendar": {
            "i410": "months since January 1970 of the block time, UTC",
            "i411": "day of the month, 1-31", "i412": "days in that month",
            "i413": "block time at which the next month starts",
            "i414": "days in the next month",
        },
        "struck": sorted(book.struck),
        "hot_texts": len(book.hot),
    }
