## Bounty 01: amendment 2, one payment interface for arbitrary Tau rules

This amends [my one-rule amendment](https://github.com/IDNI/tau-testnet/issues/34) point by point against the acceptance criteria posted today. It keeps that design's single object and fixed input/output map and closes the two gaps the criteria expose: restricted funds could only come from a signed fund transaction, and refunds went to a fixed address. Programs can now fund programs, so rules compose. Design only: nothing will be built before approval, and #128 stays a draft.

### 1. Architecture: one interface, no feature handlers

The node has **one** consensus object, the *payment program*, and **one** execution path. A program has an owner, a Tau rule, up to 8 parties, the triggers that run it, bounds, and a held balance. A party is either an account **or another program**. When a trigger fires, the node steps the rule once on a fresh engine with a fixed input map, reads the amounts and actions the rule writes, checks them against generic bounds, and applies them all or nothing.

Rent, splits, royalties, allowances, time locks and refunds are rules on this one interface. The node holds no book or handler per feature: the four books of #128 and its 11 transaction types are removed. What the node keeps is generic state machinery that a stateless Tau rule cannot hold: held balances, period counters, wake times and run keys.

### 2. Interfaces

**Transactions** (all signed over `chain_id`, sequence and every term):

| Type | Who | Effect |
|---|---|---|
| `program_install` | owner | creates or replaces a program (rule, parties, triggers, period, bounds, `expires_at`, `locked_until`, `max_fee_per_evaluation`), optionally funding it from the owner |
| `program_deposit` | anyone | moves an amount from the sender into a program's held balance (restricted funds), recorded per source |
| `program_execute` | anyone | runs the rule with executor data on `i13`..`i20`; the executor pays the fee |
| `program_remove` | owner | judged by the account's rule-change guard (#33, on main since 211b780); refused before `locked_until`. `program_install`, as an install or a replace, is judged by the same guard |

**Rule inputs (fixed map):**
- `i1` available amount: the held balance, or the owner's spendable balance for an unfunded program.
- `i2`/`i3` paid amount and number of payments in the current period.
- `i4` total paid.
- `i5` block time.
- `i6` seconds since the last payment.
- `i7`..`i10` weekday, hour, day of month, days in month.
- `i11` trigger: 1 time, 2 credit, 3 execute, 4 deposit.
- `i12` incoming amount, for a credit or deposit trigger.
- `i13`..`i20` executor data.
- `i21` which party sent the execute.
- `i22` depth of this evaluation in a chain.

**Rule outputs:**
- `o1`..`o8` amount to party k. A party that is a program receives a **deposit**.
- `o9` = 1 closes the program.
- `o10` seconds until the next time trigger.
- `o11` refund mode on close: 0 = back to each depositor in proportion to what is left of its deposits, k = all to party k.

**Read interface:** `getprogram <id>` and `getprograms <account>` return terms, rule, held balance with deposits per source, counters, next wake, and the run history.

### 3. Defined execution

- **Triggers.** There are four, and nothing else starts a payment:
  - **time:** the end-of-block sweep, for programs whose wake time has passed, in `(wake, id)` order, at most 64 per block;
  - **credit:** an ordinary transfer to an account with a credit program, at most one per account;
  - **execute:** a `program_execute` transaction;
  - **deposit:** a deposit into a program that enables this trigger.
- **Time.** Only the block timestamp (`i5`), which is already monotone and drift-bounded. Calendar values are computed in integer-only code; there is no node clock.
- **Fees.**
  - **time:** the owner pays the ordinary fee step, capped by the signed `max_fee_per_evaluation`; an owner who cannot pay is closed and refunded.
  - **credit:** no fee beyond the sender's one transfer fee.
  - **execute:** the executor pays.
  - **deposit-triggered evaluations:** charged to whoever started the chain, inside the chain budget below.
- **State updates.** After a successful evaluation, and only then, the node updates the held balance, the deposits per source, the period counters, total paid, last payment time, wake time and run key. A failed evaluation changes nothing: no debt, no partial payment, no advanced counter.
- **Policy.** Every payment that leaves an owner's control goes through that owner's current o5 clause with the real destination, fee step and balance check (`_execute_fee_era_transfer`). That covers a debit from free balance and a payment out of held funds, including a refund to a party, so no address the policy never saw can receive funds. The one exception is mode 0 (`o11 = 0`), which returns to each depositor what is left of its own deposit.
- **Conflicting conditions.**
  - Inside one program the rule decides: the conditions in its text are its precedence.
  - Between events: transactions apply in block order, then the time sweep. So an execute in the deadline block lands before the refund.
  - A chain runs depth-first, in leg order.
- **Termination.** Chain depth is at most 4, there are at most 8 evaluations per originating event, and a program cannot appear twice in one chain; a deposit that would revisit one stays held and evaluates nothing. Refunds and payments to accounts never trigger anything. Every chain therefore ends within 8 evaluations.
- **Execution limits.**
  - Rule text at most 8 KiB, using only the streams above and no reference to earlier steps (`[t-k]`), checked at install.
  - At most 8 parties.
  - `max_per_evaluation`, and a mandatory `expires_at` at most 5 years ahead.
  - At most 16 programs per account and 4,096 in total.

### 4. Composition demonstrated: the required scenario as rules

Carol pays Alice 1,000. Alice's credit program sends 30% into an allowance program for Bob. Bob may spend at most 100 a week from 1 December. At the deadline the rest returns to Alice, with Alice offline throughout.

| Step | Program and trigger | Rule writes | Result |
|---|---|---|---|
| Carol → Alice 1,000 | Alice's split, `credit` | `o1 = i12 * 3 / 10` = 300, party 1 = the allowance program | Alice +700; allowance holds 300 (a deposit from Alice) |
| Bob draws 50 before 1 Dec | allowance, `execute` | 0 (time lock) | refused, nothing moves |
| Bob draws 80 | allowance, `execute` | 80 | Bob +80, holds 220 (partial spend) |
| Bob draws 30 the same week | allowance, `execute` | 0 (`i2 + i13 > 100`) | refused |
| Bob draws 100 the next week | allowance, `execute` | 100 | Bob +100, holds 120 |
| Deadline | allowance, `time` | `o9 = 1`, `o11 = 2` | 120 back to Alice, with no transaction and no signature |

Both rules ran on the real Tau engine, one fresh step per evaluation, and write exactly those amounts. These are 6 composition cases among 23 in `tests/test_amendment_rules_native.py` on [my fork](https://github.com/nikifers85/tau-testnet/blob/design/one-rule-amendment/tests/test_amendment_rules_native.py); the rest are rent, royalties, idle refunds and time windows. After approval, the same scenario runs end to end through `sendtx`, block apply and RPC on two live nodes, with a restart and a follower replay.

### 5. Reliable operation and cost

- **Tests.** Every #34 and #35 acceptance case and every #63 requirement, through the real `apply_block`. The scenario above on two live nodes with the native engine, including restart, replay from genesis and a reorg that drops the deposit block (the allowance must be empty on the winning branch). Determinism: apply, replay and follower runs give the same legs and state hash.
- **"New combinations need no node change" as a test.** A combination absent from the examples (a split into two allowances with different caps, one of them with an idle refund) is installed and runs with zero code changes.
- **Execution cost.** One evaluation is one fresh engine step, about 100 ms including worker start on the current engine; I will remeasure on the pinned v0.8.5. Per block it is bounded by 64 time evaluations plus 8 per transaction.
- **Storage cost.** Per program: terms, rule (≤ 8 KiB), held balance, up to 8 deposit sources and counters. One book root joins the meta hash once a program exists (no regenesis). Escrow counts in the supply check.

### 6. Dependencies and scope

- **Dependencies.** The isolated policy-evaluator pool (on main), the rule-change guard (#33, on main), the per-account clause registry, and the block timestamp.
- **Not in scope.** Spend totals across programs (#31), attested inputs (#62).
- **Stages:**
  1. book, transactions and the four triggers;
  2. composition (program parties, deposits, chain budget);
  3. read RPC and CLI;
  4. tests on two live nodes and documentation.

Questions: (a) the chain bounds (depth 4, 8 evaluations); (b) refund mode 0, which returns funds in proportion to deposits per source: is that the refund semantics you want, or should refunds always go to a party?
