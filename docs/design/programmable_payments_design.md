## Bounty 01 (#34, #35, #63): the design as it stands, in one text

This is the one text I ask you to review. It replaces my design of 27 Nov, the addendum of 30 Nov and amendment 3 of 2 Dec, which stay in the thread as history; the earlier wording of this comment is in its edit history. Rewritten in place on 7 Dec. Design only: #128 is a draft of the superseded design and I will not build on it; nothing is pushed before approval.

**What is shared and what is mine.** The architecture below — a rule that writes whole actions, a holding that carries its own registers, a wake written by the rule — is the one @jimb000o posted first, and your review of 2 Dec named it as what the criteria ask for. I arrived at holdings and rule-written actions in amendment 3 and adopt registers here; I claim no priority for any of it. What I add is narrower: rule texts with **no literal in them**, so one registered text serves every payment of its kind (§3), and public, runnable evidence on the pinned engine for every rule text and number in this comment (§8).

### The review of 2 Dec, point by point

| The review said | Now |
|---|---|
| Tau writes an amount per signed party; it does not choose a recipient | The rule writes each action whole: kind, recipient key, amount, governing rule (§2). There is no party list. |
| The period and its counters are kept by the node | The node keeps no period, cap or deadline. A holding has plain registers; the rule reads them and writes their next values, and it writes its own next wake (§2, §3). Amendment 3 still had the node count a window; that is gone. |
| One pool, one week and one deadline per program | Each held payment is its own holding with its own registers (§2). |
| A global cap of 4,096 that anyone can fill | No global cap. Bounds are per account and per source, and filling them locks the filler's own money (§5). |
| A fresh engine per evaluation, no bound per block | Texts are built once and cached; a block has a step budget and a deterministic queue (§6). |
| The native cases run rule texts, not the node path | Still true: the node path is the build. The rule texts and the engine numbers are public and runnable now (§8). |

### 1. Objects, all in hashed canonical state

- **Rule.** A Tau text an account registers; its id is the sha256 of the canonical text. Registering, replacing and removing one are rule changes of the account, judged by its authority chain (R1–R4 on main). A rule that an open holding names cannot be removed.
- **Arrival setting.** An account may name one of its rules as its arrival rule, with a set of registers (§2).
- **Holding.** Money held for a beneficiary: source, beneficiary, governing rule id, balance, registers, next wake, creation time. Nothing else.

The node knows no payment type. Rent, splits, royalties, allowances, time locks and refunds are rule texts.

### 2. One step, on every trigger

A step feeds the rule the facts once and reads its outputs.

| Input | Value |
|---|---|
| `i1` | available: the holding's balance, or the account's spendable balance |
| `i3`, `i4` | owner; source (the payer of an arrival, or the holding's source), bv[384] |
| `i5` | block time |
| `i12`, `i13` | incoming amount (arrival); requested amount (execute) |
| `i14`, `i16` | executor key; the holding's beneficiary, bv[384] |
| `i15` | trigger: 1 clock, 2 arrival, 3 execute |
| `i40`–`i43`, `i44`–`i47` | registers: four bv[64], four bv[24] |
| `i48`, `i49`, `i50` | account setting only: two key registers (bv[384]) and one rule id (bv[256]) |

| Output | Meaning |
|---|---|
| `o(10k+1)`..`o(10k+4)`, k = 1..4 | action k: kind (0 none, 1 pay, 2 hold, 3 return to source), recipient key, amount, governing rule id (hold only) |
| `o51`–`o58`, `o59` | the stepped holding's next registers and its next wake |
| `o61`–`o68`, `o69` | the registers and first wake of a holding this step creates |

Then the same path every time: **step → decode → check → apply**. The checks are generic: the kinds are valid, the amounts sum to no more than `i1`, a hold names a rule registered by the debited account, the bounds of §5 hold. A step with action 1 of kind 0 changes nothing, registers included.

- **Triggers.** Arrival: an ordinary transfer credited to an account with an arrival setting. Execute: a transaction from anyone, naming an account rule or a holding. Clock: a holding's wake.
- **Termination.** A credit made by an action starts no rule, and a hold creates a holding but steps nothing. One event is one step and at most 4 actions.
- **Policy.** An action that moves money out of an account passes that account's current o5 clause with the real recipient. So does a payment out of a holding to a key other than its beneficiary or its source (the fix from #128's review).
- **Conflicts.** Events are applied in block order; clock work comes first, ordered by `(wake, holding id)`. Each step sees the state the previous one left.

### 3. The composition, as two texts without a literal

**SPLIT**, an account's arrival rule: hold `incoming × a0 / a1` for the key in `k0` under the rule in `h0`, and give the new holding its registers (start, deadline, window length, cap). **ALLOWANCE**, the holding's rule: the beneficiary may draw up to the cap per window between start and deadline. The rule opens a new window and adds up what was drawn by writing the next registers (`o54`, `o56`); at the deadline, on the clock wake it scheduled itself (`o59`), it returns the balance to the holding's source read from `i4`.

Neither text contains a number or a key. Alice's "30% to Bob, 100 a week, December" and another account's "25% to Carol, 50 a week" are the same two texts with other registers. A node builds each text once.

Run on the real engine, feeding back only what the rule wrote: Carol pays Alice 1,000 → one action, hold 300 for Bob with registers (1 Dec, 1 Jan, one week, cap 100). Then, on that holding: Bob before 1 Dec, refused; Bob draws 80, paid, and the rule writes window start and drawn = 80; 30 more, refused; Carol as executor, refused; 20 more, paid, drawn = 100; 1 more, refused; a week after the first draw 100, paid, and the rule has written a new window; 101, refused; at the deadline, clock trigger, owner offline: `return 100` to Alice. A draw at the deadline is a return, not a payment.

### 4. Costs

- **Registration:** the ordinary rule transaction fee, by size.
- **Arrival:** the sender pays one step on top of the transfer fee; `checktx` shows it before sending.
- **Execute:** the executor's transaction fee.
- **Clock:** the base fee is taken from the holding's balance before the step and paid to the proposer; the rule sees what is left. A holding that cannot pay its wake is closed and the remainder returned to its source.
- **Storage:** a holding must lock at least a minimum amount when created.

### 5. Bounds nobody else can fill

16 rules per account, 4 KiB per text, 64 open holdings per source, 4 actions per step, one clock step per holding per block. A holding ends at the latest 366 days after it was created: the node then returns the balance to the source without stepping. A wake must fall inside that life. These are limits on any holding, not payment types.

### 6. Engine time per block

- **Built once.** A text is built at registration and cached per text. Because the texts carry no literal, a new payment of an existing kind builds nothing. The screen at registration is syntactic (size, the streams of §2 only, references to `[t]` only, cf. #115), so admission is deterministic.
- **Budget:** at most 1 registration and 24 steps per block. Measured: building the larger text and stepping it once takes 0.58 s; a cached step of it takes 24 ms (median of 64; max 41 ms). So a full block spends 0.6–1.0 s in steps, and 0.6 s more in a block that registers a text.
- **Queue.** Clock work beyond the budget waits, ordered by `(wake, holding id)`: delayed, never skipped. Arrival and execute transactions beyond it stay in the mempool.
- **A validator over its own time limit** on a build or step treats it as a node-local failure, stops applying the block and retries, as #185 does for node-local errors. It does not reject the transaction, so a slow node falls behind and the network does not split.
- **An output the rule leaves unconstrained** is whatever the engine picks (measured: 0), the same on every node at the pin. The node reads registers and wake only from a step whose action 1 is not kind 0. A badly written rule can therefore misdirect only money its own account or holding has, within the checks of §2; `previewpayment` (§7) steps a text on given inputs without sending anything.

### 7. Interfaces

Ordinary `user_tx` operations: register a rule, set the arrival rule and its registers, execute. Read-only RPC: `getpaymentrules <address>`, `getholdings <address>`, `getholding <id>`, `previewpayment`. `gettxstatus` lists the actions a transaction caused.

### 8. Evidence, on tau-lang `6ea436e8`

[`design/one-rule-amendment`](https://github.com/nikifers85/tau-testnet/tree/design/one-rule-amendment) at `64d3480`:

- `tests/test_amendment4_rules_native.py`: the two texts in full and the run of §3, on the real engine.
- `scripts/amendment4_budget.py`: build plus first step 0.58 s (ALLOWANCE) and 0.09 s (SPLIT); cached step 24 ms and 14 ms (medians); and what the engine writes on an output a refused step leaves unconstrained (0).

Not shown, and not claimed: the node path. Two nodes over `sendtx`, block apply and RPC, with a restart, a replay from genesis and a reorganisation that drops the arrival block, are the first deliverable of the build.

### 9. Limits

- A payment made by a rule does not pass the recipient's arrival rule (termination, §2). A royalty on arrival is therefore not charged on money that reaches the account through someone else's rule.
- Amounts are bv[24], as on main; `incoming × a0` must fit, so a share is given in small terms (3/10, not 300/1000).
- A window opens at the first draw, not on a calendar boundary.
- Retractable transfers and approval requests: I have not designed their meeting with an arrival rule beyond this: an arrival is a credit that is final, so a transfer that can still be retracted, or is parked for approval, is not yet one.

### 10. Stages

1. Rule registry, arrival setting, the step → decode → check → apply path with the three triggers; two-node runs with restart, replay and reorg.
2. Holdings with registers, wakes and the clock queue.
3. Budget, node-local failure handling, fees.
4. RPC, CLI, documentation.
