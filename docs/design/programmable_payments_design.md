## Bounty 01 (#34, #35, #63): the design as it stands, in one text

This is the one text I ask you to review. It replaces my earlier designs on this issue, which stay in the thread as history; the earlier wording of this comment is in its edit history. Rewritten in place for the deadline of 18 Dec; what changed since 9 Dec, and since 16 Dec, is listed at the end. Design only: #128 is a draft of a superseded design and I will not build on it; nothing is pushed for review before approval. The node slice named below is evidence on a branch of my fork, not a pull request.

**What a reader can run.** Two branches of my fork on main `920e551`, with tau-lang v0.8.6 (`0cfd91ba`, main's pin), both run in main's own image in one public run (§12).

- [`design/payments-b01`](https://github.com/nikifers85/tau-testnet/tree/design/payments-b01): added files only, no file of main changed. Through main's own policy evaluator and worker: 58 tests of the seven rule texts and of every named case of the three issues in a reference machine, a search for the dearest admissible part, and the cost of every text.
- [`proto/payments-node`](https://github.com/nikifers85/tau-testnet/tree/proto/payments-node): **a slice of the node path.** Your review of 2 Dec said that the native cases ran rule texts and not the node path. The same texts now run inside main: three signed transaction types through `sendtx`, admission and the mempool; blocks sealed by `createblock` on main's proposal evaluator; every step inside `apply_block`, on main's staged balances and under its supply check; the book under `consensus_meta_hash` and in SQLite; a restart; a rebuild from block 0 that reproduces the four state-hash components of every block; a reorganisation whose losing branch held the payments. 63 tests, and main's own unit suite and real-Tau suite pass on the same tree. It changes 23 files of main and adds one module and four commands. Since 17 Dec it also runs as **two node processes** on main's own end-to-end harness, with the read-only commands, the command line, and a follower that agrees with the miner down to the rows of the book on disk (76 checks). §12 says what it still leaves out.

**What is shared and what is mine.** A rule that writes whole actions, a holding that carries its own registers, a wake the rule writes: @jimb000o posted that architecture first and your review of 2 Dec named it as what the criteria ask for. The five calendar facts are his too. A rate as a parameter of one text was @benzaid32's; the `bv[24]` wrap of a share was measured by @marox-cyber; a count and a head per account for payment records was proposed by @jr11ikhsan, after @kioway-dev's root over a block's records and @or4cl3-ai-1's point that a path shows inclusion and not completeness; that no screen on a whole text bounds its build was shown by @or4cl3-ai-1 and @forkproven. I claim none of it. What this text adds is one idea and its consequences: **a payment text is a decision list, and the node never builds it whole. It builds and steps its parts.** Admission is then a parser, with no engine and no clock in it; the cost of any admitted text is a sum over small parts whose dearest members can be searched; and a block's engine work is bounded by counts the state fixes (§3, §7).

### Your reviews, and where this text answers them

| Asked (of this design on 2 Dec, or of another one since) | Here |
|---|---|
| Tau writes an amount per signed party; it does not choose a recipient | The rule writes each action whole: amount, recipient key, and the text it is held under (§2). There is no party list. |
| The period and its counters are kept by the node | The node keeps no period, cap, window or deadline. An instance has 12 plain registers; the rule reads them and writes their next values, and its own next wake (§2, §5). |
| One pool, one week and one deadline per program | Each held payment is its own holding with its own registers; two arrivals are two holdings (§1; test). |
| A global cap that anyone can fill | No global cap. Limits are per account, and what fills them is the filler's own money (§9). |
| A fresh engine per evaluation, no bound per block | Parts are built once and kept by hash in main's policy worker; a block has a budget of steps and of builds; the dearest step and build are bounded part by part (§7). |
| Native cases run rule texts, not the node path | §12, B: the named cases through `sendtx`, `createblock`, `apply_block`, SQLite, a restart, a rebuild from block 0 and a reorganisation, and between two node processes, in a slice of the node path. |
| What bounds a build and a step on its own path; the slowest admissible text, by search | §7: the search is over parts, at the limits of the screen, with a hill climb and a second pass. |
| A validator whose build passes its ceiling; what keeps the network from splitting | §7: no verdict of the design depends on a clock. |
| One result per step; an output the text leaves free | §3: impossible by the form, checked by the parser. |
| The stream map with its widths; what keeps custom inputs off it | §2: one band, reserved from activation. |
| The screen of a payment text | §3. A payment text never passes main's clause screen or registry, which take `o5` alone. |
| Who pays for a clock step; who pays for a refusal; what ends a holding that cannot pay | §6. |
| The queue when more are due than a block serves; the number of accounts it is meant for | §9. |
| Each payment as a record under the block's hash, read by the payee's own address | §8. |
| Arrival rules next to retractable transfers, approval requests and the hold cap of #76 | §4, "Parked payments". |
| A payment made by a rule does not pass the recipient's route | §13, stated as a limit. |
| A refused arrival: held without end, or failing open | §4: neither; the transfer is refused whole. |
| Policy must be rule text: period, the 31st in February, caps, lock, refund | §5: all seven texts; the node has no such term. |
| Memory a validator needs | §7. |
| A part dearer than any the search found | §7: nodes are slow and do not split; a vote strikes the text (in the slice a key of main's `host_contract_patch`; test). |
| Decisions left to the maintainers | None is: §13 lists each choice and what it costs. |
| The acceptance cases of #34, #35 and #63 | §5, one row each. |
| What a reader can run | §12: the model, and a slice of the node path. |

### 1. Objects, all in one book under the state hash

- **Text.** A payment rule text (§3), stored once under the sha256 of its canonical form, kept while an order or a holding names it. A text belongs to nobody: two accounts that use the same text share its built parts.
- **Order.** An account's standing instruction: a slot (0–15) of the account holds a text, 12 registers and a wake. It runs on the owner's own balance; nothing is reserved. One order of an account may carry the arrival flag. #34's authorization is an order; #35's route is an order with the arrival flag.
- **Holding.** Money held for a beneficiary under a text: who made it (owner), who paid for it (source), the beneficiary, the balance, 12 registers, a wake, the time it was made. Nothing else. A holding is made by an action of a step, never provisioned ahead.
- **Heads.** Per order and holding: the count and the running hash of its step records, the count of its paying steps, the time of the last and the total paid. Per account that a rule ever paid: the count and the running hash of the records that name it (§8).
- **The hot list.** The texts stepped most recently, in order, as many as have 512 parts together (§7). It is the one thing in the book that is about cost and not about money.

The node knows no payment type. Rent, routes, royalties, allowances, time locks, escrows and refunds are texts; schedule, period, window, cap, recipients and the refund are written in them.

### 2. The stream map: one band, one meaning and one width per number

Scalars (amounts, times, codes, registers) are `bv[64]`; keys are `bv[384]`, as main types a public key; the hash of a text is `bv[256]`.

| Input | Fact |
|---|---|
| `i400` | trigger: 1 arrival, 2 request, 3 clock |
| `i401` | available: what this step may spend (§4) |
| `i402` | the event's amount: what arrived, or what a request names; 0 on the clock |
| `i403`, `i404` | who paid or who asks; the key a request names (keys) |
| `i405`, `i406`, `i407` | owner; source; beneficiary (keys; the last two are 0 for an order) |
| `i408`, `i409` | block time; the time the instance was made |
| `i410`–`i414` | months since January 1970; day of the month; days in this month; block time at which the next month starts; days in the next month (UTC) |
| `i420`–`i427`, `i428`–`i429`, `i430`–`i431` | registers: eight scalars, two keys, two text hashes |
| `i432` | the wake the instance has stored |

| Output | Meaning |
|---|---|
| `o400`–`o403`, `o404`–`o407`, `o408`–`o411` | actions 0–3: amount; recipient key; the text it is held under (0: paid out) |
| `o420`–`o431`, `o432` | the instance's next registers; its next wake (0: none) |
| `o440`–`o451`, `o452` | the registers and the first wake a holding made by this step starts with |

An action with amount 0 is no action. An output a text never names is not written: no action, the register kept, a new holding's register 0. Main's amounts are `bv[24]`; an amount above `2^24 - 1` is refused by the checks of §4. The scalars are wider than main's amounts on purpose: `amount * rate` cannot wrap at `bv[64]`, so a share is one line, exact for every amount main can hold, with the rate in a register (tested at 8,389 and at `2^24 - 1`, where the `bv[24]` product pays 0 or a wrong amount).

**Reservation.** Nothing on main keeps a number above its reserved ones free: `i26` and up are custom inputs a sender fills. The band is reserved by the node from the block after a governance update sets `payment_rules_active`, the way main reserves the approval slots from `approval_slots_active` (`tau_defs.reserved_operation_keys`, read from consensus state): from then on a transaction that carries an operation key in the band is refused at admission and in a block, and a rule for the shared spec, an `o5` clause or a guard that names a stream of the band is refused (`rule_text_forbidden_input_streams` gains the band; the output side likewise). The activation is refused while a rule or clause in force names the band. So only the node feeds the band, and no number of it has a second width in any process: payment parts are built in a worker pool of their own and never reach main's shared interpreter. `o498` and `o499` are the node's own: a registered text may not name them (§3). In the slice the flag is a host-contract patch key, the activation is refused while a text in force names the band, and an operation key of the band is refused in a block (tests) and at admission; once the flag is set a user rule text, a clause or a guard that names a stream of the band is refused at admission and in a block, by the check the activation runs on the texts in force (test).

### 3. A payment text is a decision list

```
(G1) ? (L1) : ( (G2) ? (L2) : ( ... : (Ln) ) )
```

in main's rule syntax, with these limits, all read from the text:

- a **guard** reads inputs only: `||` of `&&` of comparisons (each may be negated), at most 8 comparisons, a comparison between two terms of at most one `+` or `-`;
- a **leaf** is `&&` of `output = expression`, the expression reading inputs only, over `+ - * /`, at most 4 operators an assignment, 8 `*` or `/` and 16 outputs a leaf;
- every leaf writes the same outputs, each once;
- at most 8 guards, 8,192 bytes;
- every stream is one of the band at its width, at step `[t]`; keys and hashes are compared with `=` and `!=` and copied, nothing else.

No bitwise operator, shift, quantifier, implication, earlier step or nested conditional is admitted, because the tokens do not exist in the parser (`payments_ref/form.py`; 20 refusals are tests).

**One result, by the form.** The first guard that holds selects its leaf; the last leaf is taken when none holds. A guard reads no output and every leaf fixes the same outputs, so for every input there is exactly one result: nothing for the engine to choose, no input without an answer, and "conflicting conditions" inside one text means the earlier case wins. My text of 9 Dec admitted overlapping cases and asked the engine whether two results exist; that question took up to a minute and is gone.

**The node builds parts, never the text.** For each guard the node builds one small spec, `(G) ? (o498 = 1) : (o498 = 0)`; for each leaf, the leaf itself. A step asks the guards in order until one answers 1, then that case's leaf. Each part is `always ( part ).`, a pure function of the facts, built once and kept under the hash of its body in main's policy worker, exactly as main keeps an `o5` clause (`tau_policy_worker.py`; the design adds one request kind to it, "step this rule's parts"). Because the engine does not step a spec that reads no input, and reduces a guard that always holds to a constant, every part also copies the trigger to `o499`.

- **The node adds no meaning.** The text is one Tau formula; handed to the engine whole it gives the same outputs as its parts (test: the seven texts, each on its written fact sets and on 40 random ones). Stepping by parts is a way to evaluate that formula, and what bounds its cost.
- **A text is a rule of main's syntax.** Main's own parser (`consensus/rule_fragment.py`) takes five of the seven texts as they are. SPLIT and ROUTE multiply two inputs in a leaf, where main's fragment asks for a constant operand; that is the one widening, and §7 gives its cost.
- **The screen is the parser.** It asks the engine nothing and reads no clock, so a text is admitted or refused the same on every node.

This is narrower than "any rule of main's fragment": see §13, point 1.

### 4. One step, the same at every trigger

**Feed the facts, step the parts, decode, check, apply, record.** The checks are generic:

- every amount is at most `2^24 - 1`, and the amounts sum to no more than `i401`;
- a recipient passes main's key check (`validate_bls_pubkey`); an order does not pay its own account;
- a text an action holds under is registered; a holding locks at least the fee of one clock step;
- an action out of the owner's balance passes the owner's current `o5` clause (below);
- the limits of §9.

A step that fails a check moves nothing. Then: debit, credit or make the holding, write the registers and the wake the text named, append the record (§8). A holding whose balance reaches 0 is removed.

- **Triggers.** *Arrival:* a signed transfer that credits an account with an arrival order; one step per transaction and recipient, on the sum; `i401` is what arrived. *Request:* a `payment_request` from anyone, naming an order or a holding, one amount and one key; the rule sees who asks; `i401` is the owner's balance, or what the holding holds. *Clock:* after a block's transactions and main's release sweeps, the instances whose wake is reached, oldest wake first; `i401` is what is left after the step's fee.
- **A block exists for a due wake.** Main seals a block only when the pool has something to carry, and its miner already wakes on an empty pool when a retractable release is due, one attempt every 2 s (`miner/service.py`; `createblock` decides under the chain lock). A due wake is added to that test, pool empty or not. So the refund of §5 happens with every party offline and no transaction in the pool. In the slice `createblock` seals a block with no transaction for a wake that is reached, and none before it (test on a booted node); the miner's own test reads the due time from storage and is changed the same way, with no test of its thread.
- **Order.** Transactions in block order, then the clock. Each step sees the state the one before it left: two draws on one holding in a block are judged one after the other. Wakes that tie are served in the order of `hash(parent block hash, instance id)`, which nobody chooses by picking an id.
- **A transaction is applied whole or not at all,** as on main. A transfer whose arrival step fails a check has no effect on the state and pays no fee: gross, share and net commit together or not at all, and nothing is held without an end. A request is applied whenever it names an instance, whatever the rule decides (§6). On the node this is main's own mechanism: a step writes the transaction's staged balances and its fork of the book, and main commits both for an accepted transaction only (slice; tests).
- **Termination.** A credit made by an action starts no rule; a hold makes a holding and steps nothing. One event is one step of one rule, at most 4 actions. A wake is one step: after a clock step a wake that is not in the future is stored as 0.
- **Conflicts.** Inside a text: the first case that holds. Between rules: an event steps exactly one rule (an account has one arrival order, a request names one instance, a wake is one instance's); rules meet only in the balance, in the order of events. Between a rule and the wallet clause, the clause decides.
- **Wallet clause.** An action out of the owner's balance (an order on a request or the clock, also one that makes a holding) is asked of the owner's current `o5` clause as a transfer of that amount to that recipient, with no approval and no custom input, once. A clause that asks for approvals therefore blocks it: such an account's standing order needs a clause that lets it through. A paying step counts once in main's cooldown state (`last_transfer_ts`); the `i16` stream is not active on main today (`COOLDOWN_STREAM_ACTIVE` is False) and the spend totals of #31 do not exist; when they do, a paying step counts in them once, at the same point of the step. A share out of an arrival is not asked: #35 says the routed part never was the account's spend. Out of a holding the rule decides, and the clause is asked only for a recipient that is neither the beneficiary nor the source.
- **Set and cancel** of an order are rule changes of the account: two new change kinds after main's (`RULE_CHANGE_KIND_MAX` is 11), judged by its rule-change guard when it has one; a change the guard parks is made by `rule_change_request`, as on main (`docs/approvals.md`). In the slice the guard is asked in the block (test, on main's policy worker) and at admission, with kind 12 or 13 on `i1`; a request that carries the order itself is not wired: main's `rule_change_request` is typed for a clause body, so the owner of a guarded account changes the guard through main's own request and then sets the order. An order is never changed in place: a slot in use refuses a set, and a cancel followed by a set makes a new order with fresh registers. Holdings already made keep their text and registers.
- **Time** is the block's timestamp, which its proposer picks within main's bounds (not before the parent's, at most the local clock + 120 s). A deadline can be judged up to about two minutes early, as main's time releases are.

**Parked payments: only a transfer that is final is an arrival.** A retractable transfer or an approval request that would pay an account with an arrival order is refused at the park, at admission and in a block; one parked before the order existed is released as a plain credit. Next to #76 this reads as a hold cap of 0 that the node sets while the order stands. An account therefore chooses: a route on every arrival, or payments parked for it. The other form, stepping the order at the release, would run inside main's release sweep (`_release_due_retractables`), which has no transaction to refuse, no fee and no budget; I do not propose it. In the slice both parks are refused in a block and at admission (test of the retractable one, in a block).

### 5. Seven texts, none with a number or a key of a payment in it

| Text | What it is | Bytes | Guards | Parts |
|---|---|---|---|---|
| ROUTE | arrival order: `amount * s0 / 10000` to `k0`, with a least amount, a start and an end (#35; a royalty is the same text) | 365 | 1 | 3 |
| SPLIT | arrival order: hold `amount * s0 / s1` for `k0` under the text in `h0`, with a least amount and the terms the holding starts with | 780 | 1 | 3 |
| ALLOWANCE | holding: the beneficiary draws up to a cap per window between a start and a deadline; at the deadline the rest returns to the source | 1,259 | 3 | 7 |
| TIMELOCK | holding: the beneficiary takes it after a time; after a deadline it returns | 403 | 2 | 5 |
| RENT | order on the payer's balance: an amount to `k0` on a day of every month, or the last day of a month without that day; a window; daily retries inside it; a skipped month is not caught up; an end (#34) | 3,063 | 7 | 15 |
| OPEN | order: on its owner's request, hold an amount for a named key under a text | 1,052 | 1 | 3 |
| ESCROW | holding: two reviewers approve over two requests; the second pays both, moves a holdback into a TIMELOCK and pays the worker the rest, four actions that sum to what is held (#63) | 4,288 | 5 | 11 |

The only constants in them are the trigger codes, 0, 1, a day in seconds and three bounds of a share (9,000 and 10,000 basis points, `2^32`). Alice's "30% to Bob, 100 a week, December" and another account's "25% to Carol, 50 a week" are SPLIT and ALLOWANCE with other registers; a node builds their 10 parts once.

**The composition of the criteria, run** (`test_the_composition_of_the_criteria`). Alice signs one order, SPLIT with registers (3000, 10000, 1 Dec, 1 Jan, a week, 100, Bob, ALLOWANCE). Carol pays Alice 1,000: one transfer, one fee, one step, one action: 300 held for Bob, Alice keeps 700. On that holding: Bob before 1 Dec, nothing; Bob draws 80, paid, and the rule writes the window's start and 80; 30 more, nothing; Carol asks, nothing; 20 more, paid; 1 more, nothing; a week after the first draw 100, paid, the rule having opened a new window; 101, nothing. At the deadline nobody sends anything: the clock steps the holding, the holding pays its own step, and 99 goes back to Carol, who paid. Supply is conserved and every payee's records check against its head.

**The acceptance cases of the three issues.**

| Case | How | Shown (`node`: also a test of the slice of §12, on main's own path) |
|---|---|---|
| #34.1 at most once in a calendar period | RENT writes the month it paid in a register and reads it | test; node |
| #34.2 early, late or second execution | the rule pays nothing; the request is applied with outcome `nothing` and its sender pays for asking (§6; §13, point 3) | test; node |
| #34.3 anyone triggers, nobody alters the terms | a request carries no term; registers are written only by the rule; an order is never changed in place | test; node |
| #34.4 cancellation | the order is removed; in its own block, by block order | test; node |
| #34.5 insufficient funds | the step's sum is checked against the balance; RENT pays the whole amount or nothing and writes the month only when it pays | test; node |
| #34.6 replays, another network | main's sequence numbers; the signed hash of block 0 (§10) | node: a set signed for another network, one a proposer rewrote and one signed by another key have no effect |
| #34.7 policy, spend cap, cooldown once | §4, wallet clause | test; node: the owner's clause, on main's policy worker, blocks a rent over its cap and is not asked of a routed share; a paying step is stamped once in `last_transfer_ts`. The cooldown stream and spend totals are not on main |
| #34.8 admission and application agree | the same checks of the book at both (§10) | node: a transfer its recipient's rule refuses is stopped at `sendtx`; an ask of an order that the same block cancels first is admitted, rejected in the block and dropped |
| #34.9, #35.8 capability | `getpaymentinterface`; a wallet knows a schedule by the hash of its text | design |
| #35.1 20% of 101 gives 20 and 81 | ROUTE: `amount * s0 / 10000`, floor | test; node; exact up to `2^24 - 1` |
| #35.2 recipient offline | the node steps the order when the credit is applied | test; node |
| #35.3 no bypass by a normal transfer | every final transfer to the account is an arrival; a parked one is refused (§4) | test for transfers; node: a retractable park is refused |
| #35.4 self-route, bad destination, over 100%, recursion | a set refuses a key register that names the owner; a step that pays its own account, no valid key or more than arrived refuses the transfer whole; ROUTE routes nothing above 9,000 bp; a rule's credit starts no rule | tests; node for the key that is no key and for the owner's own key |
| #35.5 change under protected administration | set and cancel pass the rule-change guard | test; node: main's R1 guard on its policy worker |
| #35.6 gross, net, routed, fee visible | the record of the arrival step (§8) | test; node |
| #35.7 replay and restore | §11 | model: replay gives the same roots; node: restart, rebuild from block 0, reorganisation |
| #63 payout computed by a rule, legs atomic | ESCROW: two approvals, then four legs in one step that sum to what is held; caps are rule text (§13, point 7) | tests; node: the settlement in four legs |

### 6. Fees

- **Set, cancel, request** are fee-bearing types (`FEE_BEARING_TX_TYPES`), charged what main charges a transaction without transfers: one fee query, `o9 + o8`, with the sender on `i12` (`consensus/fees.py`). A set that brings a text the book does not hold pays that fee once more for each started KiB of it.
- **Arrival:** nothing beyond the payer's one transfer fee: 101 routed at a fifth gives 20 and 81 with one fee. A route cannot surprise a sender with a fee.
- **Clock:** what that fee query gives at the block's time with no sender, asked once a block. Every clock step of the block costs it, also one that pays nothing; it is taken before the step from the holding's balance, or from the owner's balance for an order, and paid where main's fees go. So a rule that wakes itself in every block pays for every block, out of its own money. An order's set signs the most its owner pays for one clock step; a wake whose fee is above that is not stepped (`asleep_fee_limit`).
- **Who pays for a rule's "no".** A request pays its fee whatever the rule decides, also when the rule's answer fails a check: it is applied, and its record says `nothing` or `refused:<check>`. A transfer refused by the checks of an arrival step pays nothing, as a transfer that its sender's clause blocks pays nothing on main; the step that refused it counts in the block's budget when a proposer carries it (§7), and at admission it runs under what main puts on every refused transaction: the request budget of admission, its four contexts, and the RPC and peer buckets.
- **No fee, no step.** A holding or an owner that cannot pay a wake's fee is not stepped: the wake is stored as 0 and the record says so. A request can start it again. Nothing accrues: there is no debt.
- **What ends a holding.** Its rule, by paying it out; or its life. A holding ends 366 days after it was made: the node returns what it holds to its source, without a step and without a fee. This is the only payment the node makes by itself, the same for every holding, and it is why money cannot stay held for ever under a text that never pays.

In the slice, on main's own fee rule: the set's fee and its multiple, the arrival's one fee, the clock's fee out of a holding and out of an owner's balance, the fee limit, and the ask that pays for a `nothing` (tests). The end after 366 days is in the book and has no test on the node.

### 7. What bounds a block's engine work

**No verdict depends on a clock.** A text is admitted by the parser. A step has one result by the form. Hot and cold (below) are read from the book. So two nodes can differ only in how long they take, never in what they decide.

**The cost of a text is a sum over its parts, and the parts are small.** A guard has at most 8 comparisons; a leaf at most 16 assignments. A text has at most 8 guards and 9 leaves, and a step asks at most 8 guards and one leaf. So

```
build(text) <= 8 * G + 9 * L        step(text) <= 8 * g + l
```

where `G`, `L`, `g`, `l` are the dearest build and step of a guard and of a leaf. Those are searched (`scripts/b01_part_search.py`): hand-made hostile shapes at the limits (tautologies, contradictions, chains, wrap-around sums, eight key comparisons, nested `*` and `/`, division by zero, sixteen outputs of four operators), random parts, and a hill climb that keeps mutating the dearest; then, in a second pass, the dearest 100 by build and the dearest 100 by step of each kind are built 5 more times and stepped 5 times on each fact set. On tau-lang v0.8.6, one core of a 2-core host:

| Kind | Parts measured | Build ms, single readings: median / p99 / largest | Step ms, single readings: median / p99 / largest | Second pass, build ms: largest median (largest reading) | Second pass, step ms: largest median (largest reading) |
|---|---|---|---|---|---|
| guard | 9,033 | 71.2 / 117.4 / 551.9 | 14.2 / 34.0 / 270.3 | 71.8 (110.8) | 19.0 (23.7) |
| leaf | 9,154 | 171.8 / 278.4 / 1,303.4 | 35.4 / 65.0 / 487.4 | 250.3 (484.6) | 51.6 (101.2) |

18,187 parts in all; none failed to build and none passed the 60 s limit. A single reading on a shared host carries the host's noise (one leaf build read 1,303 ms in the search and 168 ms as the median of five more), which is what the second pass is for. A part outside it read at most 117 ms to build and 34 ms to step as a guard, 277 and 64 as a leaf. With the second pass's largest medians, `8G + 9L` is 2.83 s and `8g + l` is 203 ms; with its largest readings, 5.25 s and 290 ms.

For comparison, the whole RENT text handed to the engine as one spec builds in 3.6 s; its 15 parts build in 0.44 s. That is the effect the searches on this issue found from the other side: a whole text's build is not bounded by its counts. Builds of 28 to 38 s were posted here for whole texts that pass other screens, and on 16 Dec one of 100 s (@kioway-dev's own stress text: an arithmetic chain of 477 operators in four outputs). A part has one conditional and nothing nested in it, no bitwise operator, at most 4 operators an assignment and 64 a leaf.

**The seven texts**, each in a worker that has built nothing of it (ms):

| Text | Parts | Build of all its parts (a cold step) | Step: median / largest | Engine calls of a step, at most | 32 hot steps | The whole text as one spec: build |
|---|---|---|---|---|---|---|
| ROUTE | 3 | 82 | 7.2 / 11.2 | 2 | 0.31 s | 88 |
| SPLIT | 3 | 159 | 11.0 / 18.0 | 2 | 0.35 s | 151 |
| ALLOWANCE | 7 | 283 | 25.2 / 36.3 | 4 | 0.93 s | 232 |
| TIMELOCK | 5 | 127 | 13.3 / 18.0 | 3 | 0.38 s | 93 |
| RENT | 15 | 444 | 52.1 / 65.1 | 8 | 1.90 s | 3,552 |
| OPEN | 3 | 175 | 18.1 / 21.9 | 2 | 0.57 s | 342 |
| ESCROW | 11 | 682 | 53.4 / 69.1 | 6 | 1.69 s | 1,670 |

**A block's work is bounded by counts every node keeps the same.** A transaction that would start a step beyond them has no effect in that block and starts no step, as a transaction main finds invalid inside a block has none; a wake beyond them stays due. A proposer leaves such a transaction in the pool: main's `createblock` already seals a block without what its simulation rejected, and in the slice it returns this one to pending instead of dropping it (test: seventeen asks, sixteen in the block, one in the pool, taken by the next block). I wrote on 16 Dec that an over-budget block is invalid, as main's rule budget makes one; building it showed that the count is not known before the block is applied, because whether a transfer is an arrival depends on the state the transactions before it leave. The bound on work is the same: what is over the budget is not stepped.

- **16 steps among a block's transactions and 16 on the clock.** One transaction starts at most 8 steps. A step that ran and was refused stays counted, so a block cannot carry more refused work than work.
- **Of each 16, one may be cold.** The book holds the **hot list**: the texts stepped most recently, in order, as many as have 512 parts together (30 texts of the largest form, 170 texts of three parts). A step of a text on it is hot. A step of any other text is cold: its text goes to the front of the list and the oldest leave. A node keeps every part of the hot texts built, and builds a cold text whole at its step. A cold wake that finds the block's cold step spent stays due, and the wakes after it are served; a hot text is never held back by a cold one. Hot and cold are read from the book, not from what a node happens to have built: a budget of builds that depended on a node's own cache would let two nodes count a block differently (3 tests).

So a block's payment work is at most `32 * (8g + l) + 2 * (8G + 9L)`: 12.2 s at the dearest medians of the second pass, 19.8 s at its largest readings. With the seven texts: 32 hot steps of RENT, the dearest to step, take 1.8 s, and a block whose two cold texts are RENT and ESCROW, the dearest to build, takes 2.1 s. For scale, main's own budget admits 8 rule transactions a block, each a build under a per-request budget of 60 s while mining and 600 s while validating.

A text costs a cold slot only when it has left the list. Because a text holds no number of a payment, the accounts that pay rent share one text, and it stays hot.

**A node that starts** builds the hot list before it follows the tip: at most 512 parts, 62 s when every part is at the limits. A worker is replaced as main replaces a policy worker (after 500 builds, here counted beyond the hot list, 20,000 steps or 1 GiB): for this pool the new process builds the hot list before the old one stops, so no block waits for it. A new process costs 124 ms before its first build. In the slice a node that starts builds its hot list before its network starts (test; the two-node run restarts a node and reads it in the log); a replaced worker builds a text again at its next step.

**A slow node.** A node whose part build or step passes main's `validation_ceiling` gives no verdict on the block and tries it again (`chain_state.py`, "not accepted now"), as main does for any Tau request: it is behind, never on another state. No request of this design is near it: the dearest is one text's build.

**Memory.** A worker before any part: 41.7 MB. With the 47 parts of the seven texts built: 69.2 MB. With a full hot list at the limits (512 parts, every guard of 8 comparisons, every leaf of 16 outputs): 458 MB, 0.76 MB a part. The engine does not give back the memory of a part that is dropped (the search's worker, which keeps 32 parts, reached 1 GiB about every 2,300 builds), and a built part grows as it is stepped (7.8 MB over 12,000 engine steps of ROUTE): the replacement of the worker is what bounds both, at about 0.85 GB in the worst case. Admission has a worker of its own, which holds what it was asked.

**What this is not.** It is a bound by measurement on one machine and one platform, summed over parts; it is not a proof about the engine, and it is not a meter. A search prices the tail and does not bound it, as @or4cl3-ai-1 says of this design. What the form gives without a meter: the object the engine is asked to build is small, known in advance, and the same shape for every text.

**If a dearer part is ever found.** Nodes are slow on it and never split, since no verdict reads a clock. The remedy is a vote, through main's governance, that strikes the hash of its text (a set in the host contract, as `max_rule_txs_per_block` is a number in it). From the next block a struck text is not stepped: a set of it, a request to it and a transfer to an account whose arrival order is under it are refused, its wakes are dropped, and what its holdings hold goes back to its source on the clock, as at the end of a holding's life (tests: in the model, and in the slice through `payment_strike`, a key of main's `host_contract_patch` that admission screens). The same vote can tighten the limits of §3 for new texts. A work counter inside the engine would make this automatic, and a part is the unit it would count; this design does not wait for one.

### 8. Each payment is a record under the block's hash, and the payee can check that none is missing

Every step leaves a **record**: the block height, the event that started it, the instance and the count of its steps, the trigger, who paid or asked, the event's amount, each action (amount, recipient, text held under, the holding made), the fee, the outcome (`paid`, `nothing`, `refused:<check>`, `asleep_no_fee`, `asleep_fee_limit`, `expired`), the registers and wake after it. A clock step has no transaction; its record is the same kind as the others. The event of a transaction is its sender and sequence number, not its place in the block, and the id of a holding is derived from it. That came out of building the slice: main's proposer simulates the pool, seals the block without the transactions the simulation rejected, and signs the state hash of that simulation (`createblock`), so an id that used the index would differ between the proposer and every node that applies the sealed block (tests: one block with and without two rejected transactions gives one state hash; a transaction rejected in a block on the booted node).

- The instance row holds the count and the running hash of its records: `head = H(head, record)`. So one instance's history is a chain under the state hash, and a missed payment is in it: a clock step that paid nothing, or a due wake in the row.
- The account row holds, for every address a rule ever paid or held money for, the count and the running hash of the records that name it: `head = H(head, record, action index)`. This is one more field beside a balance; an address that receives a rule's payment already has an account row on main.

Both are rows of the book, under `consensus_meta_hash` and the header's `state_hash`. `getpayments <address> [from <count>]` returns the address's records in order with the committed count and head; a reader recomputes the head. A node that leaves one out, changes one or adds one fails the head (test). In the slice the records are in a table keyed by block and served for canonical blocks only; `getpayments` returns them with the committed count and head, and the tests and the two-node run recompute the head from what was served, by the miner and by the follower. It finds an address's records by a scan and is in main's rate-limited tier. So a payee reads every payment by its own address and knows the list is complete, on the same footing as its balance: under the state hash that every node which applied the block computed. The records themselves are history, kept by nodes like blocks; the state grows by two numbers per instance and per paid address, not by a row per payment.

### 9. Limits nobody else can fill, and what the constants allow

- **Per account:** 16 orders, one of them the arrival order; 4,096 holdings made by one owner. Only a step of the owner's own rule makes one, out of money paid to the owner; SPLIT's least amount (a register) is what an arrival must bring to be split at all, so filling an account's 4,096 means paying it 4,096 arrivals of at least that amount.
- **Per step:** 4 actions. **Per holding:** one clock step per block, a life of 366 days.
- **Per block:** 16 + 16 steps, 1 + 1 of them cold (§7).
- **Storage:** an order or holding row is about 400 to 520 bytes; a text is stored once. Every holding comes from a step that paid a fee and locks at least one more.
- **The book's root** is a count and a lane sum of row hashes, the construction main uses for the clause registry (`clause_state_add`, `clause_root_from_state`), so a block touches the rows it changed and the root does not pass over the others. The due list is an index on (wake, id). The slice builds the root so, with main's two functions over the book's rows; in its tests and on both nodes of the two-node run every root is also summed over all rows.

**The clock, in numbers.** A block serves 16 wakes, and while wakes are due the miner seals one block every 2 s plus the block's own work. So at best 8 wakes a second: N wakes due in the same second are served in N/16 blocks, 1,000 in about two minutes, 100,000 in about 3.5 hours, a million in about a day and a half; a real node is slower by whatever a block costs it, which is not measured here. That is what this design is meant for: any number of orders whose due times are spread; a few thousand payments due at the same moment, served within minutes; a hundred thousand rents due at midnight on the 1st, served over the following hours, oldest first, none skipped, and RENT's window says whether a late step still pays (a window of 3 days does). A payee who cannot wait sends a request: it is served among the block's 16 transaction steps, by fee order as main orders any transaction, and the rule pays on it as it would on the clock.

What would raise it: the budgets are counts, parameters a vote can change beside `max_rule_txs_per_block` (`payment_steps_per_block`, `payment_cold_steps_per_block`, `payment_hot_parts`: keys of `host_contract_patch` in the slice, rows of the book once changed; test), and §7 says what a step costs. Steps of instances that share no account could run on several workers; that is not designed here.

### 10. Interfaces

- **Transactions.** Three new `tx_type`s, signed over main's fields plus their own, through `signing_message_bytes`, in the three places that build that message (the node, the web wallet, the Android wallet): `payment_order_set` (slot, text or its hash, up to two texts its actions hold under, 12 registers, first wake, arrival flag, the fee limit of a clock step); `payment_order_cancel` (slot); `payment_request` (instance, amount, key). Replays fail by main's sequence numbers. Each of the three also signs the hash of block 0 of its network: #34 asks that reuse on another network fails, and main's signed fields name no network. In the slice the node and the command line sign them (`tau-testnet payment set`, `cancel`, `request`), and the web wallet has the three bodies for its signing function, with tests of its preimage against the node's and no screen. Main's Android wallet builds one type, a transfer, and is not changed.
- **Admission and application use the same checks.** The book's checks of a set, a cancel and a request are one set of functions, called by `validate_mempool_admission` against the tip and by `apply_block` against the state before the transaction. A transfer to an account with an arrival order has its arrival step run at admission, on a copy of the tip's book, in an admission pool of parts, under main's request budget (slice; tests).
- **Read-only RPC (in the slice; tests, and the two-node run reads through them; `tau-testnet payment orders`, `holdings`, `list`, `interface` on the command line):** `getpaymentorders <address>` and `getholdings <address>` (as owner, beneficiary or source): text hash, registers, wake (the next due time), paying steps, last paid, total paid, status; `getpayments <address>` (§8); `gettxstatus` gives a transaction its records; `checktx` answers a transfer with the recipient's arrival step included (the actions and the one fee) and a request with the step it would cause, before it is sent, in main's tier of expensive commands; `getpaymentinterface` reports what the node owns: the version, the band, the limits of §3 and §9, the fee rule, which credits are arrivals, the definitions of the five calendar facts. A rule's own schedule and rounding are its text, which a wallet knows by its hash.

### 11. Persistent state, activation, restart, replay, reorganisation

- **State:** the rows of §1, in SQLite tables written in the block's commit transaction, and their root in `build_mechanism_metadata` beside `rule_clauses_root` and `retractable_transfers_root`. The root and `payment_rules_active` enter the metadata only once the flag is set, as `approval_slots_active` does, so an existing chain keeps its hashes until then. In the slice: one table of rows, written in the block's commit transaction by the rows the block changed, under a token as main's clause registry is (`ClausePlan`), and whole when the book does not descend from what the table holds, as after a rebuild; the root is the count and lane sum of §9 (tests).
- **Money:** a credit made by an action goes the way main's release sweep credits a recipient; what holdings hold is counted in main's supply check after every block (`_escrow_total`).
- **Determinism:** the state after a block is a function of the state before it and the block: the facts are consensus values (block time, balances, rows), the parts are pure functions, the checks read state only. A replay steps every rule again and reproduces the state hash or stops there.
- **A reorganisation** rebuilds state from stored blocks as main does; payment rows, the hot list and records are rebuilt with it, and the records of a dropped block are dropped. Built parts are not state: they survive a reorganisation and are rebuilt after a restart. Shown on the node in §12, B.
- **A governance activation** resets main's evaluator to its consensus and application rules; payment texts are not among them and their parts live in a pool of their own.
- **Dependencies:** tau-lang at main's pin; main's rule syntax, policy worker, rule-change guard and fee query. No change to `o5`, `o8`, `o9`.

### 12. Evidence, and its level

Main `920e551`, tau-lang v0.8.6 (`0cfd91ba`) built from source.

**A. The model.** Branch [`design/payments-b01`](https://github.com/nikifers85/tau-testnet/tree/design/payments-b01) at `98e03af`. Run: `PYTHONPATH=<tau-lang>/build-Release/bindings/python/nanobind python -m pytest tests/test_b01_design_native.py -p no:asyncio`.

- `payments_ref/`: the band, the screen and the split into parts, the evaluator on main's `tau_policy.PolicyEvaluator` with the worker of §3, and a reference machine for §4: a small ledger with orders, holdings, the hot list, the clock, fees and records. It is a model of the design, about 1,420 lines, **not the node**.
- `tests/test_b01_design_native.py`, 58 tests: the screen and 20 refusals; the parts against the whole text; the composition; the named cases (the grant of 5,000 at 500 a week; 101 routed at a fifth; the 5% royalty on 101; a routed share never routed again; the monthly payment on the 31st through February, also a leap one); once a month whoever asks; short of money; cancel inside a block; the end; the wallet clause; the guard; the escrow and its refund; who pays; the fee limit of a clock step; the sleeping holding and its return; the clock's budget; hot and cold; a struck text; replay, a reorganisation as a replay, and the payee's check.
- [`docs/evidence/b01_part_search.txt`](https://github.com/nikifers85/tau-testnet/blob/design/payments-b01/docs/evidence/b01_part_search.txt) and [`b01_costs.txt`](https://github.com/nikifers85/tau-testnet/blob/design/payments-b01/docs/evidence/b01_costs.txt): the numbers of §7; every measured part, by hash with its readings, is in `b01_part_search_parts.jsonl` beside them.
- **A public run of the model in main's own image** (Python 3.15, tau-lang built by main's `Dockerfile.standalone`): [run 49883002446](https://github.com/nikifers85/tau-testnet/actions/runs/49883002446), 70 passed: the 58 of this design and main's own 12 policy tests. It ran commit `cf0b872`: the design branch at `98e03af` plus one workflow file. The run also measures the seven texts on GitHub's runner, a second machine: RENT builds in 284 ms and steps in 29 ms, the block of 32 steps with two cold texts takes 1.2 s, a full hot list holds 452 MB.

**B. A slice of the node path.** Branch [`proto/payments-node`](https://github.com/nikifers85/tau-testnet/tree/proto/payments-node) at `c99088e`: the model's branch, `consensus/payments.py` (the book on main's types, 1,148 lines), four command modules and 1,684 lines added in 23 files of main; [`programmable_payments_node_slice.md`](https://github.com/nikifers85/tau-testnet/blob/proto/payments-node/docs/design/programmable_payments_node_slice.md) lists them file by file. Five of main's test files are changed too: the four that list every transaction type, gossip topic or use of `replay_mode` now list the new ones, and the web wallet's preimage test has the three types. The slice's tests, each skipped without the native module:

- `tests/test_payments_node_apply.py`, 31 tests. Every block goes through the real `apply_block`: main's signature check, sequence numbers, per-transaction lifecycle fork, staged balances, fee settlement, release sweeps, supply check and state hash. Every payment step is the real engine. Main's own Tau step is scripted there, as in main's `tests/test_retractable_apply.py`; the wallet clause and the rule-change guard run on main's policy worker. The cases: a chain that never sets the flag keeps main's hashes; 101 routed at a fifth with one fee; one arrival on the sum of a transaction's transfers; a refused arrival that leaves nothing and pays nothing; a cancel inside a block; a park refused; the rent paid by a block with no transaction, once a month; anyone asks; short of money; the fee limit; a holding in the supply check; the return at the deadline; the escrow's four legs; sixteen steps and one cold step a block, eight steps a transaction; the band's keys; what a transaction signs; a replay that gives every state hash again; a vote that strikes a text and one that sets the three counts; the end of a holding after 366 days; the band in a rule text, a clause and a guard.
- `tests/test_payments_node_chain.py`, 17 tests, on the harness of main's `tests/test_retractable_reorg.py`: ingestion, fork choice, the commit to SQLite, a restart, a rebuild from block 0, and a reorganisation in which the branch that held the payments loses. After it the node is where one that only followed the winner is, in memory and on disk, and the loser's records are not served. Main's Tau is down in that harness and fees are 0; the payment steps are the real engine. Also there: the read-only commands, the hot list built at start, the root summed from the rows by main's functions, and a commit that writes the rows that changed.
- `tests/test_payments_node_native.py`, 15 tests. A node booted from a genesis with the flag and main's fee rule, real Tau everywhere: `sendtx` to the mempool, `createblock` on main's proposal evaluator, `process_new_block`, SQLite; then `rebuild_state_from_blockchain(0)`, with the four state-hash components compared at each of the 11 blocks. On that chain: an arrival routed in the block of its transfer; a transfer stopped at admission by its recipient's rule; a rent paid by a block with no transaction, sealed because the wake was due; a second ask that pays its fee and nothing else; an amount held and returned at its deadline with nobody online; a transaction rejected inside a block and dropped; seventeen asks, sixteen in the block and one left in the pool. After the first write of the table, every commit of that node wrote only the rows its block changed.
- `tests/test_cli_payments.py`, 4 tests, and ten cases in main's `tests/test_web_wallet_preimage.py`: what the command line and the web wallet build is what the node parses, and what they sign is what it verifies.
- **Two node processes:** [`scripts/e2e_payments.py`](https://github.com/nikifers85/tau-testnet/blob/proto/payments-node/scripts/e2e_payments.py), on the harness of main's `scripts/e2e_retractable.py` (its node class, its isolation, its chain driving), real Tau in both, 76 checks ([transcript](https://github.com/nikifers85/tau-testnet/blob/proto/payments-node/docs/evidence/b01_e2e_two_nodes.txt)). Node 1 with its miner off and blocks by `createblock`: an arrival routed with one fee, shown by `checktx` before it is sent; an amount held; a rent on the clock; a restart with both wakes pending, after which the first block pays the rent and, both texts being cold, the next returns the holding (one cold step a block, on a live node); a second ask that pays its fee and nothing else. Then node 1 with its miner on and node 2 started from block 0: node 2 applies every block with its own engine and agrees on head, state hash, balances, sequences, every account's orders, holdings and records, and the rows of the book on disk; an order sent to node 2 reaches node 1 over the payments gossip topic and is mined there; a rent comes due with no transaction and no `createblock`, node 1's miner seals the block for it, and node 2 pays it too. All of it is read through the commands of §10.
- **A public run of both branches' tests, and of main's own suites on the slice's tree:** [run 49936270249](https://github.com/nikifers85/tau-testnet/actions/runs/49936270249), commit `230068b`, which is `proto/payments-node` at `c99088e` plus one workflow file. One job is main's own unit job, step for step: 7,055 passed, 457 skipped. The other builds main's image and runs in it the 63 tests of the slice (48 and 15 passed), the two-node run (75 checks; the 76th, on a git checkout's own data, has no checkout to look at there), the tests of the model with main's policy tests (70 passed), and main's own real-Tau consensus list (317 passed).

**Level.** In A every rule step is the real engine and everything around the step is the reference machine. In B the steps run on main's own path: signed transactions, admission, the mempool, block production, block application, the state hash, storage, a restart, a rebuild from block 0, a reorganisation, and gossip and block sync between two node processes. **Not in B:** a blocked change made by a request that carries the order (§4); a proposal, its votes and an activation height around a strike or a count (the tests apply the patch where main's activation applies it, and screen it at admission); a vote on the limits of §3; a screen in the web wallet, and any change to the Android wallet (§10); nodes on two machines, and a reorganisation between two nodes (the two processes share a host; the chain tests reorganise one node); and the costs of §13, point 13. The slice is evidence that the design fits main where this text says it does, and the two corrections of §7 and §8 came out of it. It is not a pull request: the order stays design, approval, code.

### 13. Limits and deviations, in one place

Each is a choice of this design; none is left open.

1. **The form.** The criteria ask for arbitrary valid Tau rules within documented limits. Here a payment text is a decision list of at most 8 cases with the limits of §3. A valid Tau rule that nests conditionals, leaves an output open, reads an output or an earlier step is not admitted; state lives in registers. That is the price of §7: the searches on this issue showed that counts on a whole text do not bound its build. A policy larger than one text is several texts: an action of one holds under the next, as ESCROW pays its holdback into TIMELOCK. In one point the form is wider than main's fragment: a leaf may multiply two inputs.
2. **A payment made by a rule starts no arrival order.** A route or a royalty takes its share of every transfer signed to the account and of nothing else: a draw from a holding, a rent or an escrow settlement reaches the account whole. A royalty on sales that a rule settles has to be an action of that rule.
3. **A request the rule answers with nothing is applied, not rejected** (#34, case 2, says rejected). It moves nothing, its record says `nothing`, and its sender pays its fee: a refusal that cost nothing would be engine work nobody paid for. `checktx` gives the answer before it is sent.
4. **A route is judged per payment as well as at installation** (#35 asks for installation). A set refuses a key register that is no key or names the owner. Whether a text pays its own account or more than arrived by other means is known only at a step, and then the payer's transfer is refused whole and `checktx` says so before it is sent.
5. **Parked payments** to an account with an arrival order are refused (§4), where #35 recommends routing claimed payments.
6. **A holding lives at most 366 days** (§6). An order has no end of its own beyond its text's; #34's "until I cancel it" holds.
7. **Caps (#63)** per execution and per period are rule text over registers, as in ALLOWANCE; the node enforces only that a step spends no more than is available. An occurrence limit or a maximum total (#34) is one more register and one more comparison in a text of the same form; RENT has an end and no such count.
8. **A request carries one amount and one key.** ESCROW collects two approvals over two requests.
9. **A text that has left the hot list waits for one of a block's cold slots** (§7): a rarely used text of one's own can be served a block or more late; a shared text is not.
10. **The bound of §7 is measured,** on Linux x86-64 only: the search on one host, the seven texts on that host and on GitHub's runner. Behind it stands a vote that strikes a text (§7), not an abort inside the engine. Main's own `o5` clauses are built the same way, by the same worker.
11. **Amounts** stay within main's `bv[24]`. **Time** is the proposer's timestamp within main's bounds (§4).
12. **The host of the search** has Python 3.14 (main's image has 3.15), and its tau-lang was built with a stub where the build looks for the Spot package. Main's engine profile hides the Spot tools from the engine at run time (`tau_engine_profile.py`), so no spec meets them on either. The public run of §12 is main's image on both counts.
13. **The slice copies the book for each transaction that writes it,** as main deep-copies its lifecycle state for each writing transaction, and its clock finds the due rows by passing over the rows in memory. With the limits of §9 that is a cost a full book would put on every block. The root and the table no longer pass over the book (§9, §11); for the copy, main's clause registry shows the remedy, a shared base with a private delta, and it is not applied to the book.

### 14. Stages, as the bounty page orders them

1. Payments the network starts: the band and its activation, texts and orders, the step path with its three triggers on orders, the budgets and the hot list, records and `getpayments`, the fee of a clock step, the miner's wake; RENT and ROUTE as named tests on two nodes with restart, replay and reorganisation.
2. Spending limits: holdings with registers, requests on them; ALLOWANCE.
3. Time-based restrictions: TIMELOCK; the window and calendar cases of RENT.
4. Conditional refunds: clock steps on holdings, the return, the 366-day end.
5. Combined rules: the composition, the grant and the escrow on two nodes; RPC, CLI, documentation.

Of stage 1 the slice of §12 has: the flag and the band's operation keys, texts and orders, the three triggers, the budgets and the hot list, the records table and `getpayments`, the fee of a clock step, the block for a due wake, restart, replay and reorganisation on one node, and RENT and ROUTE between two node processes with a restart. It has no reorganisation between two nodes. It also has holdings, so parts of stages 2 to 4 run on it: TIMELOCK, the return by the clock, and ESCROW. Of stage 5 it has the read-only commands and the command line.

### What changed since 9 Dec

- **Parts.** The text of 9 Dec built each text whole (up to 5.8 s for the dearest found) and said that a search is not a proof. A text is now a decision list built and stepped by its parts; the search is over parts.
- **One result** is by the form, with no question to the engine.
- **Budgets a block cannot exceed:** steps, and cold steps read from a hot list in the state (§7).
- **The band** is `i400`–`i432` and `o400`–`o452` with a stated reservation; the text of 9 Dec used numbers main reserves (`i12`, `i14`–`i16`).
- **Scalars are `bv[64]`,** so a share is exact; the text of 9 Dec was `bv[24]` and asked for small ratios.
- **Orders,** so that #34's rent runs on the payer's balance with nothing reserved; RENT, ROUTE, TIMELOCK, OPEN and ESCROW are new texts, each run.
- **Records and heads** (§8), **the arrival's one fee** (the text of 9 Dec charged the sender a step), **the clock and main's miner** (§4, §9), **parked payments**, **a struck text** (§7), and the pin: main `920e551`, tau-lang v0.8.6.

### What changed since 16 Dec, 19:30 UTC

- **A slice of the node path** (§12, B), and with it the level of the evidence.
- **Two corrections that building it forced.** A record and a holding are named by the transaction's sender and sequence number, not by its place in the block (§8). A transaction over a block's budget has no effect in that block and waits in the pool; the block is not invalid (§7).
- **Parked payments:** the sentence on the release sweep now says what that code does (§4).
- Nothing else of the design changed: the form, the band, the seven texts, the fees, the limits and every number of §7 are as they were.

### What changed since 16 Dec, 22:54 UTC

Nothing of the design. The slice of §12 now also has:

- **two node processes** end to end on main's own harness: a follower that agrees to the row on disk, an order gossiped to the miner, and the miner's wake for a due payment;
- the read-only commands, the previews of `checktx`, the command line, and the web wallet's three bodies (§10);
- the vote that strikes a text and the three counts, as keys of main's `host_contract_patch` (§7, §9);
- the band's screen in rule texts, clauses and guards (§2);
- the root as a count and a lane sum, and a commit that writes the rows a block changed (§9, §11);
- the end of a holding after 366 days, and the hot list built at start.

What it still leaves out is in §12 ("Not in B") and §13.
