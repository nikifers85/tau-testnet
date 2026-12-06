## Bounty 01: amendment 3, the rule writes the whole action and the conditions travel with each payment

@andrei-idni thank you for the review of 2 Dec. This amends [my design](https://github.com/IDNI/tau-testnet/issues/34) on each point you raised. Its shape, a rule that writes the action and a holding that carries its own conditions, is the one your review names, and the same one @jimb000o's design uses. The interface below is mine, and it answers the questions you asked of that shape (engine time per block, the build ceiling and the queue) up front. Design only; nothing is built before approval.

### 1. The rule writes the whole action, recipient included

A step writes up to 4 actions. Action k sits on `o(10k+1)`..`o(10k+8)`:

| Output | Meaning |
|---|---|
| `+1` kind | 0 none, 1 pay, 2 hold, 3 return |
| `+2` recipient | a key (bv[384]) written by the rule: a literal, or a key it reads (the owner, the holding's source, the executor) |
| `+3` amount | |
| `+4` governing rule | for a hold: the id (sha256) of the registered rule text that will govern the holding |
| `+5`..`+8` holding params | for a hold: four values stored on the holding and fed back to its rule (start, deadline, cap, window) |

There is no party list. Where the money goes is written by the rule on every step, and the node only checks the generic bounds in §4.

### 2. The conditions travel with each payment

A hold action creates a **holding**: amount, recipient, source, governing rule id, the four params written by the creating rule, the creation time and its own counters (total drawn, drawn in its window, last draw). Each payment that is held becomes its own holding, with its own clock, cap window and deadline. Two arrivals never share a pool, a week or a deadline.

The governing rule is stepped **per holding**, with that holding's facts:

| Input | Value |
|---|---|
| `i1` | available: the holding's balance, or the owner's spendable balance for an arrival or clock rule |
| `i3` | owner (bv[384]) |
| `i4` | source of the holding (bv[384]) |
| `i5` | block time |
| `i12` | incoming amount (arrival trigger) |
| `i13`..`i20` | executor data |
| `i14` | executor key (bv[384]) |
| `i15` | trigger: 1 clock, 2 arrival, 3 execute |
| `i40`..`i43` | the holding's params |
| `i44` | drawn in the holding's current window (window length = the param on `i43`) |

### 3. One path

Rules are registered once per account, by text: a rule's id is the sha256 of the canonical text. An account enables at most one arrival rule. Every payment, on every trigger, goes through the same step → decode → check → apply path:

- **Triggers.** Clock (a holding's or rule's wake), arrival (an ordinary transfer to an account with an arrival rule) and execute (any sender).
- **Termination.** A pay or return never fires an arrival rule. A hold creates a holding but runs nothing. So one event costs one step plus at most 4 actions, and there is no chain at all.
- **Policy.** Every action that moves money out of an account or a holding, to anyone other than the holding's own source, passes the debited owner's current o5 clause with the real recipient (the fix from #128's review).
- **Rule changes.** Registering, replacing and removing a rule are rule changes of the account and are judged by its authority chain (R1–R4 on main).

### 4. Bounds that nobody else can fill

The global cap of 4,096 programs is removed. Instead:

- **Per account:** at most 16 registered rules.
- **Per source:** at most 64 open holdings.
- **Minimum size and fee:** a holding must lock at least the minimum amount, and its creation pays the ordinary fee. Filling storage therefore costs the filler's own locked funds, and nobody can exhaust another account's room.
- **Mandatory expiry:** a holding without a return before its deadline is returned to its source by the clock sweep.

### 5. Engine time per block, ceiling and queue

- **Cached, deterministic steps.** A registered text is built once per node and cached per text in the payment pool. At registration, the screen refuses any reference other than `[t]` and any stream outside the map, so a cached step depends only on its inputs (cf. #115). Measured on the pinned engine 6ea436e8: build plus first step 0.223 s, then 9.8 ms per cached step (median of 20; max 12.0 ms).
- **Per-block budget:** at most 4 builds of texts not yet cached, and at most 64 steps, sized so engine time per block stays under 1 s on the pinned engine. Measured (`scripts/amendment3_budget.py`): a build plus first step has a median of 0.088 s (max 0.158 s); a cached step has a median of 8.4 ms (p99 9.8 ms); so 4 builds + 64 steps is about 0.9 s. The budget first posted, 8 builds + 256 steps, measures 2.9 s, too much for one block. Due clock work is queued deterministically by `(due_time, holding id)`. What does not fit waits for the next block: a holding is delayed, never skipped. Execute and arrival transactions beyond the budget stay in the mempool. 12 new texts take 3 blocks; 20 clock wakes (0.16 s) fit in one.
- **Build ceiling.** The text limits are checked syntactically when the rule is registered (size at most 4 KiB, only the streams above, at most 64 conjuncts), so admission is deterministic. A validator whose build or step still exceeds its local time limit treats that as a node-local failure: it stops applying the block and retries, as #185 proposes for node-local errors. It does not reject the transaction. A slow node therefore falls behind; it never forks the network.

### 6. The composition, as the two posted rule texts on the real engine

Carol pays Alice 1,000. Alice's arrival rule writes one action: hold 300 for Bob under the allowance rule, with params start 1 Dec, deadline 1 Jan, cap 100 and window one week. The other 700 stay with Alice. The allowance rule, stepped per holding:

- refuses Bob before 1 Dec;
- pays Bob 80;
- refuses 30 more in the same week;
- refuses any executor other than Bob;
- pays 100 the next week;
- at the deadline, with Alice offline, writes `return 120` to the holding's source, Alice, read from `i4`.

Both texts are in full in `tests/test_amendment3_rules_native.py` on [my fork](https://github.com/nikifers85/tau-testnet/blob/design/one-rule-amendment/tests/test_amendment3_rules_native.py), and the 7 cases pass on the real engine. You noted that these run the rule texts, not the node path. The build delivers the same scenario through `sendtx`, block apply and RPC on two live nodes, with a restart, a replay from genesis and a reorganisation that drops the arrival block, on the pinned engine 6ea436e8, which I am rebuilding now.

### 7. Stages

1. Rule registry, the step → decode → check → apply path, and the three triggers.
2. Holdings, with params, counters and the clock sweep.
3. Budget, queue and node-local failure handling.
4. RPC and CLI, then documentation and the two-node runs.

Question: is a recipient key read from an input (owner, source, executor), or written as a literal, enough, or should a rule also be able to address a recipient it receives in executor data?
