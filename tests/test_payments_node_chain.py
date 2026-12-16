"""Payment rules across storage, restart, rebuild and reorganisation (bounty 01, the node slice).

Blocks go through main's own ingestion (`chain_state.ingest_block`, fork
choice, `reorg_to`, the rebuild from stored blocks) and its commit to SQLite,
on the harness of tests/test_retractable_reorg.py.  Main's Tau is down in that
harness (blocks replay without it, fees 0); every payment step is still
evaluated by tau-lang through main's policy worker.

What is required of a branch that loses: the winner's state is what a node that
only ever followed the winner has, in memory and on disk.

Skipped when the native tau module is not built.
"""
import json
import os
import tempfile
from datetime import datetime, timezone

import pytest

import chain_state
import config
import consensus.payments as payments
import db
from block import Block
from bls_keys import SK_ALICE, SK_BOB, SK_CAROL, pubkey_hex, sign_payload, signed_block
from payments_ref import form, texts
from test_reorg_deep_chain import BASE_TS, FUNDED_ACCOUNT, DeepChainTestCase, _tx, quiet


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

SK_OWNER, SK_PAYEE, SK_THIRD = 0x0E12, 0x9A7EE, 0x731D
OWNER, PAYEE, THIRD = pubkey_hex(SK_OWNER), pubkey_hex(SK_PAYEE), pubkey_hex(SK_THIRD)
ALICE = FUNDED_ACCOUNT
SK_OF = {OWNER: SK_OWNER, PAYEE: SK_PAYEE, THIRD: SK_THIRD, ALICE: SK_ALICE}
FAR = 9_999_999_999
DAY = 86400
T = {name: form.screen(text).text_hash for name, text in texts.ALL.items()}
# BASE_TS is 14 November 2023: the day of the month RENT is set to below.
BASE_DAY = datetime.fromtimestamp(BASE_TS, tz=timezone.utc).day
DEC_14 = int(datetime(2023, 12, 14, tzinfo=timezone.utc).timestamp())
WAKE = 500                      # offsets from BASE_TS
DEADLINE = 900
OWNER_START, THIRD_START = 8000, 1500


def regs(s=(), k=(), h=()):
    return (list(s) + [0] * 8)[:8] + (list(k) + [""] * 2)[:2] + (list(h) + [""] * 2)[:2]


def _signed(sender, seq, tx_type, fields):
    tx = {"tx_type": tx_type, "sender_pubkey": sender, "sequence_number": seq,
          "expiration_time": FAR, "expire_at_height": 5000, "fee_limit": "0",
          "network": db.get_genesis_hash()}
    tx.update(fields)
    return sign_payload(tx, SK_OF[sender])


def order(sender, seq, slot, text, *, s=(), k=(), h=(), wake=0, arrival=False, under=()):
    return _signed(sender, seq, "payment_order_set", {
        "slot": slot, "text": text, "under_texts": list(under), "registers": regs(s, k, h),
        "wake": wake, "arrival": arrival, "clock_fee_limit": None})


def cancel(sender, seq, slot):
    return _signed(sender, seq, "payment_order_cancel", {"slot": slot})


def ask(sender, seq, instance, amount=0, key=""):
    return _signed(sender, seq, "payment_request", {"instance": instance, "amount": amount, "key": key})


def pay(sender, seq, to, amount):
    return _tx(sender, seq, [[sender, to, str(amount)]], sk=SK_OF[sender])


def funding():
    """The funded account of the harness holds 10,000 in all."""
    return [_tx(ALICE, 0, [[ALICE, OWNER, str(OWNER_START)]]),
            _tx(ALICE, 1, [[ALICE, THIRD, str(THIRD_START)]])]


def rent(seq=0):
    return order(OWNER, seq, 1, texts.RENT, s=(500, BASE_DAY, 5, 0, FAR), k=(PAYEE,),
                 wake=BASE_TS + WAKE)


def route(seq):
    return order(OWNER, seq, 0, texts.ROUTE, s=(2000, 1, 0, FAR), k=(PAYEE,), arrival=True)


def vault(seq):
    return order(OWNER, seq, 2, texts.OPEN, s=(0, BASE_TS + DEADLINE, 0, 0, 0, 0, BASE_TS + DEADLINE),
                 h=(T["TIMELOCK"],), under=(texts.TIMELOCK,))


class PaymentChainTestCase(DeepChainTestCase):
    def setUp(self):
        super().setUp()
        chain_state._sequence_numbers.clear()
        self._switch_on()
        self.addCleanup(payments.close_part_evaluators)
        self.addCleanup(setattr, chain_state, "_genesis_payment_rules_active", False)

    @staticmethod
    def _switch_on():
        """Payment rules on from block 0, as a genesis made with --payment-rules has them."""
        chain_state._genesis_payment_rules_active = True
        chain_state._lifecycle_manager.activate_payment_rules()
        chain_state.commit_state_to_db(db.get_genesis_hash(), 0)

    def blocks(self, parent, specs):
        """Blocks on `parent`, oldest first. A spec is (timestamp offset, txs)."""
        out = []
        number = parent.header.block_number if isinstance(parent, Block) else 0
        prev_hash = parent.block_hash if isinstance(parent, Block) else parent
        for offset, txs in specs:
            number += 1
            blk = signed_block(SK_BOB, block_number=number, previous_hash=prev_hash,
                               transactions=txs, timestamp=BASE_TS + offset)
            out.append(blk)
            prev_hash = blk.block_hash
        return out

    def reorg_to(self, blocks):
        self.ingest(blocks)
        with quiet():
            assert chain_state.maybe_update_canonical_head()
        self.assertEqual(self.head(), blocks[-1].block_hash)

    @staticmethod
    def state():
        lm = chain_state._lifecycle_manager
        return {
            "balances": {k: v for k, v in chain_state._balances.items() if v},
            "sequences": {k: v for k, v in chain_state._sequence_numbers.items() if v},
            "book": lm.payments.snapshot_state(),
            "root": lm.payments.root(),
            "held": lm.payments.held_total(),
            "active": lm.payment_rules_active,
            "meta": lm.consensus_meta_hash(),
        }

    @staticmethod
    def disk():
        active, book = db.load_payment_state()
        return active, payments.PaymentBook.restore(book).root()

    def restart(self):
        """What a process restart does to the in-memory state."""
        chain_state._balances.clear()
        chain_state._sequence_numbers.clear()
        chain_state._lifecycle_manager = chain_state.ConsensusLifecycleManager(
            active_validators=["d" * 96])
        payments.close_part_evaluators()            # a new process has nothing built
        self.assertTrue(chain_state.load_state_from_db())

    def fresh_node(self):
        """A brand-new database at genesis, as setUp builds one."""
        if db._db_conn is not None:
            db._db_conn.close()
            db._db_conn = None
        if os.path.exists(self.temp_db_path):
            os.remove(self.temp_db_path)
        fd, self.temp_db_path = tempfile.mkstemp(suffix=".sqlite")
        os.close(fd)
        config.set_database_path(self.temp_db_path)
        chain_state._balances.clear()
        chain_state._sequence_numbers.clear()
        db.init_db()
        db.clear_mempool()
        chain_state.load_genesis("data/genesis.json")
        chain_state._genesis_accounts_state = {FUNDED_ACCOUNT: chain_state.GENESIS_BALANCE}
        chain_state._balances[FUNDED_ACCOUNT] = chain_state.GENESIS_BALANCE
        self._switch_on()
        self.genesis_hash = db.get_genesis_hash()

    def supply(self):
        return sum(chain_state._balances.values()) + chain_state._lifecycle_manager.payments.held_total()


class TestTheBookOnDisk(PaymentChainTestCase):
    def story(self):
        """Orders set, an arrival routed, an amount held, and a rent the clock pays."""
        return self.blocks(self.genesis_hash, [
            (1, funding()),
            (2, [rent(0), route(1), vault(2)]),
            (3, [pay(THIRD, 0, OWNER, 101)]),                                  # ROUTE: 20 to the payee
            (4, [ask(OWNER, 3, payments.order_key(OWNER, 2), 3000, THIRD)]),   # 3000 held for THIRD
            (WAKE, []),                                                        # the rent, nobody online
        ])

    def test_every_block_leaves_the_book_on_disk_as_it_is_in_memory(self):
        chain = self.story()
        self.adopt(chain)
        now = self.state()
        self.assertEqual(now["balances"][PAYEE], 20 + 500)
        self.assertEqual(now["balances"][OWNER], OWNER_START + 81 - 3000 - 500)
        self.assertEqual(now["balances"][THIRD], THIRD_START - 101)
        self.assertEqual(now["held"], 3000)
        self.assertEqual(self.supply(), chain_state.GENESIS_BALANCE)
        self.assertEqual(self.disk(), (True, now["root"]))
        order_row = chain_state._lifecycle_manager.payments.orders[payments.order_key(OWNER, 1)]
        self.assertEqual(order_row.wake, DEC_14)
        self.assertEqual((order_row.paid_steps, order_row.total_paid), (1, 500))

    def test_a_restart_reads_back_the_state_a_node_that_never_stopped_has(self):
        chain = self.story()
        self.adopt(chain)
        before = self.state()
        self.restart()
        self.assertEqual(self.state(), before)
        # and the node goes on from there: the holding is taken by its beneficiary
        (holding,) = chain_state._lifecycle_manager.payments.holdings.values()
        more = self.blocks(chain[-1], [(WAKE + 10, [ask(THIRD, 1, holding.key)])])
        self.adopt(more)
        after = self.state()
        self.assertEqual(after["held"], 0)
        self.assertEqual(after["balances"][THIRD], THIRD_START - 101 + 3000)
        self.assertEqual(self.disk(), (True, after["root"]))

    def test_a_rebuild_from_block_zero_gives_the_same_state(self):
        chain = self.story()
        self.adopt(chain)
        live = self.state()
        with quiet():
            chain_state.rebuild_state_from_blockchain(0)
        self.assertEqual(self.state(), live)
        self.fresh_node()
        self.adopt(chain)
        self.assertEqual(self.state(), live)

    def test_the_records_a_node_serves_recompute_the_heads_in_the_state(self):
        chain = self.story()
        self.adopt(chain)
        book = chain_state._lifecycle_manager.payments
        served = db.get_canonical_payment_records(payee=PAYEE)
        self.assertEqual([r["outcome"] for r in served], ["paid", "paid"])
        self.assertEqual(payments.payee_head(served, PAYEE), tuple(book.paid_in[PAYEE]))
        rent_key = payments.order_key(OWNER, 1)
        (of_rent,) = db.get_canonical_payment_records(instance=rent_key)
        self.assertEqual(of_rent["actions"], [{"amount": 500, "to": PAYEE, "under": "", "holding": ""}])
        self.assertEqual(book.orders[rent_key].head,
                         payments._h(payments.ZERO_HEAD, of_rent["hash"]))

    def test_storage_tells_the_miner_when_a_wake_is_reached(self):
        chain = self.story()
        self.adopt(chain[:2])
        self.assertFalse(db.has_due_payments(BASE_TS + WAKE - 1))
        self.assertTrue(db.has_due_payments(BASE_TS + WAKE))
        self.adopt(chain[2:])
        self.assertFalse(db.has_due_payments(BASE_TS + WAKE))       # paid: the next wake is in December
        self.assertTrue(db.has_due_payments(BASE_TS + DEADLINE))    # the holding's deadline


class TestABranchThatLoses(PaymentChainTestCase):
    def build(self):
        common = self.blocks(self.genesis_hash, [(1, funding()), (2, [rent(0), route(1), vault(2)])])
        fork_a = self.blocks(common[-1], [
            (3, [pay(THIRD, 0, OWNER, 101)]),
            (4, [ask(OWNER, 3, payments.order_key(OWNER, 2), 3000, THIRD)]),
            (WAKE, []),
        ])
        fork_b = self.blocks(common[-1], [(3, []), (4, [cancel(OWNER, 3, 1)]), (5, []), (WAKE + 1, [])])
        return common, fork_a, fork_b

    def test_its_payments_never_happened(self):
        common, fork_a, fork_b = self.build()
        self.adopt(common + fork_a)
        paid = self.state()
        self.assertEqual(paid["balances"][PAYEE], 520)
        self.assertEqual(paid["held"], 3000)

        self.reorg_to(fork_b)

        after = self.state()
        self.assertNotIn(PAYEE, after["balances"])
        self.assertEqual(after["balances"][OWNER], OWNER_START)
        self.assertEqual(after["balances"][THIRD], THIRD_START)
        self.assertEqual(after["held"], 0)
        self.assertEqual(after["book"]["holdings"], [])
        self.assertEqual(after["book"]["paid_in"], {})
        self.assertNotIn(payments.order_key(OWNER, 1), [o["key"] for o in after["book"]["orders"]])
        self.assertEqual(self.disk(), (True, after["root"]), "the winner's rows replace the loser's")
        self.assertEqual(self.supply(), chain_state.GENESIS_BALANCE)

    def test_its_records_are_not_served(self):
        common, fork_a, fork_b = self.build()
        self.adopt(common + fork_a)
        self.assertEqual(len(db.get_canonical_payment_records(owner=OWNER)), 3)
        self.reorg_to(fork_b)
        self.assertEqual(db.get_canonical_payment_records(owner=OWNER), [])
        self.assertEqual(db.get_canonical_payment_records(payee=PAYEE), [])

    def test_the_node_ends_where_one_that_only_followed_the_winner_is(self):
        common, fork_a, fork_b = self.build()
        self.adopt(common + fork_a)
        self.reorg_to(fork_b)
        after = self.state()

        self.restart()
        self.assertEqual(self.state(), after)

        self.fresh_node()
        self.adopt(common + fork_b)
        self.assertEqual(self.state(), after)

    def test_a_rent_the_loser_paid_is_paid_once_on_the_winner(self):
        """The same wake on both branches: the payment is the winner's, once."""
        common = self.blocks(self.genesis_hash, [(1, funding()), (2, [rent(0)])])
        fork_a = self.blocks(common[-1], [(WAKE, [])])
        fork_b = self.blocks(common[-1], [(3, []), (WAKE + 7, []), (WAKE + 8, [])])
        self.adopt(common + fork_a)
        self.assertEqual(self.state()["balances"][PAYEE], 500)
        (on_a,) = db.get_canonical_payment_records(payee=PAYEE)
        self.reorg_to(fork_b)
        self.assertEqual(self.state()["balances"][PAYEE], 500)
        (on_b,) = db.get_canonical_payment_records(payee=PAYEE)
        self.assertNotEqual(on_a["hash"], on_b["hash"])
        self.assertEqual((on_a["time"], on_b["time"]), (BASE_TS + WAKE, BASE_TS + WAKE + 7))
        order_row = chain_state._lifecycle_manager.payments.orders[payments.order_key(OWNER, 1)]
        self.assertEqual((order_row.paid_steps, order_row.total_paid, order_row.wake), (1, 500, DEC_14))


class TestWhatANodeAnswers(PaymentChainTestCase):
    """The read-only commands of the design (§10), on the chain of the story."""

    def setUp(self):
        super().setUp()
        self.chain = TestTheBookOnDisk.story(self)
        self.adopt(self.chain)
        self.book = chain_state._lifecycle_manager.payments

    @staticmethod
    def ask(command):
        import importlib

        class Container:
            pass
        container = Container()
        container.db = db
        module = importlib.import_module("commands." + command.split()[0])
        return json.loads(module.execute(command, container))

    def data(self, command):
        answer = self.ask(command)
        self.assertEqual(answer["status"], "ok", answer)
        return answer["data"]

    def test_a_payee_reads_its_payments_and_recomputes_the_committed_head(self):
        got = self.data(f"getpayments {PAYEE}")
        self.assertEqual((got["count"], got["head"]), tuple(self.book.paid_in[PAYEE]))
        self.assertEqual([r["outcome"] for r in got["records"]], ["paid", "paid"])
        self.assertEqual(payments.payee_head(got["records"], PAYEE), (got["count"], got["head"]))
        # one left out, or one altered, does not reach the committed head
        self.assertNotEqual(payments.payee_head(got["records"][1:], PAYEE)[1], got["head"])
        altered = json.loads(json.dumps(got["records"]))
        altered[0]["hash"] = "0" * 64
        self.assertNotEqual(payments.payee_head(altered, PAYEE)[1], got["head"])
        # a reader that has the first payment asks for the rest and goes on from its head
        rest = self.data(f"getpayments {PAYEE} from 1")
        self.assertEqual((rest["from"], len(rest["records"])), (1, 1))
        self.assertEqual(rest["head_before"], payments.payee_head(got["records"][:1], PAYEE)[1])
        head = rest["head_before"]
        for record in rest["records"]:
            for index, action in enumerate(record["actions"]):
                if action["to"] == PAYEE:
                    head = payments._h(head, record["hash"], index)
        self.assertEqual(head, got["head"])
        none = self.data(f"getpayments {'ab' * 48}")
        self.assertEqual((none["count"], none["head"], none["records"]),
                         (0, payments.ZERO_HEAD, []))
        self.assertEqual(self.ask("getpayments nobody")["error"]["code"], "INVALID_PARAMS")
        self.assertEqual(self.ask(f"getpayments {PAYEE} from x")["error"]["code"], "INVALID_PARAMS")

    def test_an_account_reads_its_orders_and_the_holdings_it_has_a_part_in(self):
        got = self.data(f"getpaymentorders {OWNER}")
        self.assertEqual([o["slot"] for o in got["orders"]], [0, 1, 2])
        self.assertEqual(got["arrival_order"], payments.order_key(OWNER, 0))
        route_view, rent_view, vault_view = got["orders"]
        self.assertEqual((route_view["text_hash"], route_view["arrival"], route_view["status"]),
                         (T["ROUTE"], True, "active"))
        self.assertEqual((rent_view["wake"], rent_view["paying_steps"], rent_view["total_paid"],
                          rent_view["status"]), (DEC_14, 1, 500, "active"))
        self.assertEqual(rent_view["registers"]["s"][0], 500)
        self.assertEqual(rent_view["registers"]["k"][0], PAYEE)
        self.assertEqual(vault_view["registers"]["h"][0], T["TIMELOCK"])
        self.assertEqual(vault_view["status"], "waiting_for_a_request")
        self.assertEqual(rent_view["head"], self.book.orders[payments.order_key(OWNER, 1)].head)

        for command in (f"getholdings {THIRD}", f"getholdings {THIRD} beneficiary",
                        f"getholdings {OWNER} owner", f"getholdings {OWNER} source"):
            held = self.data(command)
            self.assertEqual(held["held"], 3000, command)
            (holding,) = held["holdings"]
            self.assertEqual((holding["balance"], holding["beneficiary"], holding["source"],
                              holding["text_hash"]), (3000, THIRD, OWNER, T["TIMELOCK"]))
            self.assertEqual(holding["ends"], holding["created"] + payments.HOLDING_LIFE)
        self.assertEqual(self.data(f"getholdings {PAYEE}")["holdings"], [])
        self.assertEqual(self.data(f"getholdings {THIRD} owner")["holdings"], [])
        self.assertEqual(self.ask(f"getholdings {THIRD} nobody")["error"]["code"], "INVALID_PARAMS")

    def test_a_transaction_status_carries_the_records_of_the_steps_it_started(self):
        transfer_hash = db.get_block_by_hash(self.chain[2].block_hash)["tx_ids"][0]
        status = self.data(f"gettxstatus {transfer_hash}")
        self.assertEqual(status["status"], "confirmed")
        (record,) = status["payments"]
        self.assertEqual((record["outcome"], record["instance"]),
                         ("paid", payments.order_key(OWNER, 0)))
        self.assertEqual(record["actions"], [{"amount": 20, "to": PAYEE, "under": "", "holding": ""}])
        funding_hash = db.get_block_by_hash(self.chain[0].block_hash)["tx_ids"][0]
        self.assertNotIn("payments", self.data(f"gettxstatus {funding_hash}"))

    def test_the_interface_says_what_the_node_owns(self):
        got = self.data("getpaymentinterface")
        self.assertEqual((got["active"], got["network"]), (True, db.get_genesis_hash()))
        self.assertEqual((got["band"]["low"], got["band"]["high"]), (400, 499))
        self.assertEqual(got["band"]["inputs"]["i400"], {"name": "trigger", "width": 64})
        self.assertEqual(got["band"]["outputs"]["o404"], {"name": "to0", "width": 384})
        self.assertEqual(got["band"]["node_only"], ["o498", "o499"])
        self.assertEqual((got["limits"]["steps_per_block"], got["limits"]["cold_steps_per_block"],
                          got["limits"]["hot_parts"], got["form"]["cases"]), (16, 1, 512, 8))
        self.assertEqual(sorted(got["transaction_types"]), sorted(payments.PAYMENT_TX_TYPES))
        chain_state._lifecycle_manager.apply_host_contract_patch(
            {"payment_steps_per_block": 8, "payment_strike": [T["RENT"]]})
        got = self.data("getpaymentinterface")
        self.assertEqual((got["limits"]["steps_per_block"], got["struck"]), (8, [T["RENT"]]))
        self.assertEqual(self.data(f"getpaymentorders {OWNER}")["orders"][1]["status"], "struck")

    def test_a_node_that_starts_builds_its_hot_list_before_it_steps(self):
        hot = list(self.book.hot)
        self.assertTrue(hot)
        self.restart()                                  # a new process: nothing built
        book = chain_state._lifecycle_manager.payments
        self.assertEqual(book.hot, hot)
        evaluator = payments.part_evaluator("apply")
        before = evaluator.stats()
        self.assertEqual(payments.warm(book), len(hot))
        built = evaluator.stats()
        self.assertNotEqual(built, before)
        # every hot text again: nothing is left to build
        self.assertEqual(payments.warm(book), len(hot))
        self.assertEqual(evaluator.stats(), built)


class TestTheRowsABlockChanges(PaymentChainTestCase):
    """The root is a count and a lane sum of the book's rows (design §9), and a
    block's commit writes the rows it changed (§11), as main's clause registry does."""

    def setUp(self):
        super().setUp()
        self.chain = TestTheBookOnDisk.story(self)
        self.adopt(self.chain)

    @staticmethod
    def table():
        with db._db_lock:
            return sorted(db._db_conn.execute(
                "SELECT kind, key, body, due FROM payment_book_v2").fetchall())

    def commit(self, book):
        """Write a book as a block's commit does, and return what was written:
        the changed rows, or None for a rewrite of the whole table."""
        plan = book.storage_plan()
        before = dict(db.payment_write_stats)
        with db._db_lock, db._db_conn:
            db._write_payment_rows({"active": True, "plan": plan})
        plan.confirm()
        delta = db.payment_write_stats["delta"] == before["delta"] + 1
        self.assertEqual(db.payment_write_stats["full"], before["full"] + (0 if delta else 1))
        return sorted((kind, key) for kind, key, _, _ in plan.changes) if delta else None

    def test_the_root_is_a_count_and_a_lane_sum_of_the_rows_by_mains_own_functions(self):
        from consensus.serialization import clause_root_from_state, clause_state_add
        book = chain_state._lifecycle_manager.payments
        rows = book.rows()
        lanes = 0
        for kind, key, body, _ in rows:
            lanes = clause_state_add(lanes, payments.row_vector(kind, key, body))
        self.assertEqual(book.root(), clause_root_from_state(len(rows), lanes))
        self.assertEqual({kind for kind, _, _, _ in rows},
                         {"text", "order", "holding", "arrival", "paid_in", "hot"})
        self.assertEqual(self.table(), sorted(rows))             # and the table holds exactly them
        # the empty book is the empty sum, as an empty clause registry is
        self.assertEqual(payments.PaymentBook().root(), clause_root_from_state(0, 0))

    def test_a_commit_writes_the_rows_the_block_changed_and_the_table_is_the_book(self):
        import copy
        canonical = chain_state._lifecycle_manager.payments
        self.assertEqual(self.table(), sorted(canonical.rows()))
        route_key = payments.order_key(OWNER, 0)
        # A block is applied on a copy of the book it extends, as main copies its
        # lifecycle state; these are changes a block can make without the engine.
        book = copy.deepcopy(canonical)
        book.set_limit("hot_parts", 64)
        book.strike(T["RENT"])
        book.order_cancel(payments.OrderCancel(OWNER, 0))        # the route: its text leaves too
        self.assertEqual(self.commit(book), sorted([
            ("limit", "hot_parts"), ("struck", T["RENT"]), ("order", payments.order_key(OWNER, 1)),
            ("order", route_key), ("arrival", OWNER), ("text", T["ROUTE"]), ("hot", T["ROUTE"])]))
        self.assertEqual(self.table(), sorted(book.rows()))
        self.assertEqual(self.disk(), (True, book.root()))
        due = {(kind, key): d for kind, key, _, d in self.table()}
        self.assertEqual(due[("order", payments.order_key(OWNER, 1))], DEC_14)
        # the next block's book descends from it: one row
        child = copy.deepcopy(book)
        child.set_limit("steps_per_block", 8)
        self.assertEqual(self.commit(child), [("limit", "steps_per_block")])
        self.assertEqual(self.table(), sorted(child.rows()))
        # a book that does not descend from what the table holds is written whole
        self.assertEqual(self.commit(copy.deepcopy(canonical)), None)
        self.assertEqual(self.table(), sorted(canonical.rows()))
        # and so is any book once the table was written by another
        self.assertEqual(self.commit(child), None)
        self.assertEqual(self.table(), sorted(child.rows()))
        self.assertEqual(self.disk(), (True, child.root()))

    def test_a_restart_goes_on_writing_only_what_changes(self):
        import copy
        self.restart()
        book = copy.deepcopy(chain_state._lifecycle_manager.payments)
        book.set_limit("cold_steps_per_block", 2)
        self.assertEqual(self.commit(book), [("limit", "cold_steps_per_block")])
        self.assertEqual(self.table(), sorted(book.rows()))
