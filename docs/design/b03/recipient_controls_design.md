## Bounty 03 (#47, #76): receive parts, decided by the receiver's own Tau rule

This is the one text I ask you to review, and it is self-contained. It is written for main `f629ec2` and the pinned engine, tau-lang v0.8.6 (`0cfd91ba`), where the prototype of stages 1 to 3 (§8) runs. Bounty 03 opens after bounty 01 is merged and uses its agreed condition model. No model is agreed yet, so this text is written on the one I can state exactly, my bounty 01 design (#34, comment 7217045185); §11 says which parts depend on it. Nothing here is left for you to choose. No pull request is open, and none will be before approval. Revised on 21 Dec: stages 1 to 3 now run as a prototype through a node, on two nodes, with a restart, a replay and a reorganisation (§8), and a refused hold names the receiver's cap (§1, #76 case 5). Revised on 31 Dec: main #334 gave send parts the numbers 5 to 8 and every part its own authority chain and escape delay, so receive parts move to 129 to 132 and take main's new rules as they are (§1, §8).

**In one paragraph.** An account may register up to four **receive parts**, clauses of main's own form on `o5`, beside its send parts. Before money lands on an account, the node asks that account's receive parts, in order, on a **receive record**: the facts of the payment the node already holds (who pays, how much, how it arrives, how long it may be held, and for a payment held under conditions, the text it is held under and the terms it starts with). The first part that writes the block value refuses the whole payment, and the refusal names the account and the part. The node feeds facts and reads one output. It interprets no condition: a time lock, an allowance or a refund is a text with registers, and only the receiver's rule says which texts it accepts and on what terms.

**What a receiver writes** (three of the seven stock parts of §8, each run on the pinned engine through main's own clause evaluator):

```
part 129, senders: ( i3 = A || i3 = B || ( kind = 5 && origin = C ) ) ? allow : block
part 130, holds:   ( kind != 2 && kind != 3 ) || ( kind = 2 && hold_s <= 600 && hold_b <= 0 ) || ( kind = 3 && hold_b <= 0 )
part 131, terms:   kind != 6
                   || ( text = TIMELOCK  && wait <= 1 h && return >= 7 d )
                   || ( text = ALLOWANCE && wait <= 1 h && return >= 7 d && cap >= ceil(window / 3 d) * 50 )
```

### The criteria of 27 Nov, and where this text answers them

| Criterion | Answer |
|---|---|
| Design first | Interface §1, architecture §2 to §5, persistent state §6, dependencies §7. Approval before any pull request. |
| Complete integration | The path from a signed transaction or a rule's step through admission, block production, block application and main's clause evaluator on the pinned engine to the receiver's balance and the payer's refusal (§4). For stages 1 to 3 that path has run, in a prototype on two nodes (§8). |
| Reliable operation | A test plan naming restart, replay and reorganisation and what each checks (§9); execution and storage costs as functions of what grows, with measured constants (§8). |
| Clear scope | Five stages (§10). Stages 1 to 3 are prototyped in my fork and tested through a node; they are not a pull request. Stages 4 and 5 are unfinished and wait for bounty 01 (§8, §11). |
| Depends on bounty 01 | Written on my bounty 01 design; what changes if another model is agreed (§11). |
| General receive policies | The receiver's Tau rule reads the sender, the origin of a routed share, and every term a held payment starts with (§2, §3). |
| Precise comparisons | Hold times, allowance periods that differ from the receiver's, refund deadlines and unknown conditions, each defined (§3). |
| Complete enforcement | Ordinary transfers, parked transfers, approval requests, payments made by a rule, routed shares and held payments (§4); combined checks, refusal of the whole payment, the reason (§1, §4). |

### Open points of the reviews on this issue, answered

| Point (review) | Answer |
|---|---|
| Which clause, and send and receive together (10 Dec) | Receive parts 129 to 132, each one clause on `o5`, beside main's send parts 1 to 8. An account holds both; each direction asks only its own parts (§1). |
| A second output (2 Dec) | None. A receive part writes `o5` only, as every clause on main. The reason is which part refused, not a value it writes (§1). |
| `i2` on a receive ask (2 Dec) | A receive part may not read it: refused when the part is set (§2). |
| The node knows the terms (10 Dec) | It does not. It feeds a held payment's text hash and registers as they are; the receiver's part names the texts it accepts and reads their registers (§3). |
| The numbers (10 Dec) | The full map with widths, who feeds each and what reserves it (§2). |
| The reason read from the clause's text (10 Dec) | No text is read. The refusal names the account, the part and the part's hash (§1). |
| What bounds refusals that pay nothing (10 Dec) | At most 32 part steps a transaction, measured at about 6 ms each; refused transactions run under main's admission budget and buckets (§5). |
| A refusing payee (2 Dec) | The worst case is stated (§5). |
| Routes that have not run in a node (2 Dec) | Ordinary transfers, parks and approval requests have, on two nodes, through admission and sealed blocks, a restart, a replay from genesis and a reorganisation (§8). The routes of bounty 01 cannot run before it exists. |
| The cap in the refusal (#76 case 5) | `RECIPIENT_MAX_HOLD` carries it, found by asking the engine, not by reading the text (§1). |
| Clause size (2 Dec) | Each part has main's limit of 32 comparisons on its own; the receiver of §8 uses 6, 9 and 16, beside an outbound part (§8). Main's limit of 128 comparisons an account holds for each direction (§1). |

### 1. Interface

**Receive parts.** Main has send parts 1 to 8 at registry index `policy_part_index(part)` (part 1 is the `o5` clause; parts 2 to 8 at `0xFFFF0000 + part`), set through `rule_change_request` with `part`. Receive parts are parts 129 to 132, at `0xFFFF0081` to `0xFFFF0084`, set, revoked and taken from an offer by the same request with kinds 1, 2 and 3. Numbers from 129 up are the receive direction, so main can add send parts without the two meeting; `MAX_POLICY_PARTS` stays 8. Send parts are asked when the account sends, receive parts when money lands on it, and neither direction asks the other's.

**Who approves a change to a receive part, and when it runs without them** (main #334). Exactly main's rules for a send part, by main's own functions; nothing new is decided here:

- a receive part may have its own authority chain, set with kinds 4 and up and `chain` = 129 to 132, at `PART_CHAIN_INDEX_BASE + (chain << 8) + level`. A change to the part needs its chain's judge and the account-wide one, where each exists; the judge reads the kind on `i1` and the part or chain number on `i2`;
- an approver of a receive part has no say over a send part, nor the reverse. So an account can let one person approve who may pay it and another what it may spend;
- on an account that has any chain, a change no rule judges waits 1,000 blocks and can be cancelled. An account without any sets its receive parts alone, at once;
- `escape_blocks` sets the delay of a receive part and of each rule of its chain, 1 to 9,000 blocks or `"never"`, as for a send part;
- main's limit of 128 comparisons over an account's parts is counted for each direction apart, because a payment asks the payer's send parts and the receiver's receive parts, never both of one account.

**A receive part** is a clause of main's form: one `always` unit, main's fragment, at most 32 comparisons and depth 32, writing `o5` only; absent or any value but 0 allows, 0 blocks. When set, it must read only the receive record (§2). Anything else is refused at admission and in the block with the stream it named.

**Activation.** A governance update sets `receive_parts_active` in the host contract, as `approval_slots_active` is set today. (The prototype of §8 reads a node switch instead, as main's cooldown input once was; the behaviour before and after is the same.) Before it, a request for a receive part or its chain is refused with "receive parts are not active on this network" (#47 case 5, #76 case 6), and `getgovernance` reports the flag, so a wallet knows before it offers an inbound rule. The activation also reserves the record's band: from then on no clause, no shared rule and no transaction may name a number of it (§2).

**The refusal.** At admission: error `RECIPIENT_POLICY_BLOCK`, with `details`: `recipient`, `part`, `part_sha256`, `transfer` (the index of the refused output). In a block: the transaction is rejected whole, with receipt reason `recipient_policy_block` and the same details. The node says whose part refused and which; what the part means is the receiver's own text, which any wallet reads with `getrules <recipient>` (#42) or main's `getruleoffers <recipient> all`, each with its delay, beside the authority rules of its chain. A payer's wallet shows that part, or its template's name when it is one of §8. For #76 that reads: "Third accepts only payments held for up to 10 minutes", from the part it installed.

**The cap, for a held payment** (#76 case 5). When a part refuses a park or an approval request, admission asks the same part once more with the hold set to 0. If the part allows that, the hold is what it refuses, and admission finds the longest hold it allows by asking the engine: a bisection between 0 and the refused hold, at most 26 more steps. The error is then `RECIPIENT_MAX_HOLD`, with the same `details` plus `max_hold_seconds` (a park by time) or `max_hold_blocks` (a park by height or a request). On #76: a park of 1 hour to a receiver that allows 10 minutes is refused with `max_hold_seconds: 600`. Under "instant only" the cap is 0: the payer is told to send an ordinary transfer. A part that refuses the payment whatever the hold (a sender list, say) gives `RECIPIENT_POLICY_BLOCK`, with no cap. The node reads no cap out of the text; it reports what the engine allows. This assumes a part allows a shorter hold whenever it allows a longer one, as a cap does; for a part that is not like that, the reported hold is still one the part allows. The search runs only at admission, under the admission budget; a block only refuses, with `recipient_policy_block`.

**Reads.** `getrules <address>` lists the receive parts with the send parts, at any block (my #42 design records registry changes per block). `checktx` reports a refused receive part like any refused clause.

### 2. The receive record

The node computes it for each payment and receiver, and feeds it to that receiver's parts only. Main's own transfer inputs keep their meaning: `i1` amount (`bv[24]`), `i3` the payer's key, `i4` the receiver's key (`bv[384]`). `i12` is not fed to a receive part: `i3` already names the payer. The rest is in the band my bounty 01 design reserves (`i400`–`i499`, node-fed only, refused in every transaction, clause and rule once active), at numbers it does not use:

| Input | Width | Fact |
|---|---|---|
| `i460` | `bv[64]` | kind: 1 transfer; 2 retractable park; 3 approval request; 4 payment made by a rule; 5 routed share; 6 held payment |
| `i461` | `bv[64]` | block time (admission: the time main's admission uses for parks; apply: the block's timestamp) |
| `i462` | `bv[64]` | hold in seconds: a park by time, `release_at_time` minus `i461`; else 0 |
| `i463` | `bv[64]` | hold in blocks: a park by height, `release_at_height` minus the height; an approval request, `expire_at_height` minus the height; else 0 |
| `i464` | `bv[64]` | 1 when the payer can take it back before it lands (a retractable park); else 0 |
| `i465` | `bv[384]` | origin: for a routed share, who paid the arrival; for a held payment and a holding's payout, the holding's source; else 0 |
| `i466` | `bv[256]` | for a held payment, the hash of the text it is held under; else 0 |
| `i467`–`i474` | `bv[64]` | for a held payment, the eight scalar registers it starts with; else 0 |
| `i475`–`i476` | `bv[384]` | the two key registers it starts with |
| `i477`–`i478` | `bv[256]` | the two text registers it starts with |
| `i479` | `bv[64]` | its first wake |

Each number has one width, the one in the table, in every process: the band is reserved, and only receive parts name `i460`–`i479`. The payer (`i3`) is the account whose balance pays: the sender of a transfer, a park or a request; the owner of the order or holding whose step pays; the routing account for a routed share.

**What a receive part may not read.** `i2`: the sender's balance differs between admission and apply. `i16`: the sender's cooldown, which is not the receiver's to judge. `i18`–`i25`: the approval slots, filled by votes for the sender's policy. `i26` and up: custom inputs, which the sender fills. A receive part that named them would let a sender choose what the receiver's rule reads. Every other input but the record is refused too (`i5` among them: `i461` is the time), so a part reads the same facts at admission and in the block, block time aside. The screen names the stream it refuses, at admission and in the block, and checks each readable stream at its one width.

**The values by kind.**

| Kind | When | Payer | Hold | Recall | Origin | Text and registers |
|---|---|---|---|---|---|---|
| 1 transfer | each output of a transaction's operation 1 | sender | 0, 0 | 0 | 0 | 0 |
| 2 retractable park | at the park | sender | seconds or blocks to the release | 1 | 0 | 0 |
| 3 approval request | at the request | sender | 0, blocks to its expiry | 0 | 0 | 0 |
| 4 payment made by a rule | an action of a step paying the receiver outright | the instance's owner | 0, 0 | 0 | the holding's source; 0 for an order | 0 |
| 5 routed share | an arrival order's action paying a share onward | the routing account | 0, 0 | 0 | the arrival's payer | 0 |
| 6 held payment | an action that makes a holding for the receiver | the instance's owner | 0, 0 | 0 | the source it is paid from | the text, its registers, its first wake |

### 3. What a receiver's rule compares, precisely

The node feeds the numbers; the comparisons are the receiver's rule. These are the definitions the stock parts of §8 use, and the guards that keep `bv[64]` arithmetic from wrapping.

- **Hold time.** A park by time is held `release_at_time - i461` seconds; a park by height `release_at_height - height` blocks; an approval request may land at any block up to its expiry, so it counts as held for `expire_at_height - height` blocks. A held payment under TIMELOCK opens at `s0`: it is held `s0 - i461` seconds, or 0 when `s0 <= i461`, written `( s0 <= i461 || s0 - i461 <= H )`. Under ALLOWANCE the first draw opens at `s0`, the same way. "Instant only" is a cap of 0 seconds and 0 blocks: it refuses every park and request and accepts transfers and payments made by a rule (#76 cases 1 and 2).
- **Admission and the block.** Every fact of the record is fixed by the transaction except `i461`. Admission measures with the clock main's admission already uses to refuse a park that could be mined at or after its release; the block with its timestamp. A hold only shrinks between admission and the block, so a cap that admission accepts holds in the block too. What can still refuse in the block is a minimum ("held at least M", "no refund before M") that the block's later time no longer meets, or a part set between admission and the block; the transaction is then rejected whole and pays nothing, as a transfer that `o5` blocks in a block is today.
- **Refund deadlines.** TIMELOCK and ALLOWANCE return what is left to the source at `s1`. "Not before M": `( s1 >= i461 && s1 - i461 >= M )`; a deadline already past is refused, not wrapped. "No refunds at all": refuse kind 6; the stock holding texts all return.
- **Allowance periods that differ from the receiver's.** ALLOWANCE lets the beneficiary draw up to `C = s3` in a window of `P = s2` seconds that opens at its own first draw after the previous window. A receiver that needs at least `X` in every stretch of `W` seconds draws `X` once per stretch; one window then holds `ceil(P / W)` of its draws. So the terms leave the receiver what it requires exactly when `P >= 1` and `C >= X * ceil(P / W)`, written `s3 >= ( ( s2 + (W - 1) ) / W ) * X`, with `W` and `X` the receiver's constants, as main's fragment wants for `*` and `/`, and `s2 <= 31,536,000` before the product so it cannot wrap. When `W >= P` this is `C >= X`. A receiver that names a text with fixed calendar windows instead faces up to `ceil((P - 1) / W) + 1` of its stretches in one window, whatever the alignment; none of the stock holding texts has such windows. Measured: 150 a week against 50 every 3 days passes (3 stretches), 149 does not; 500 per 30 days against 100 a week passes (5), 499 does not; a window of 0 and one near `2^64` are refused (§8).
- **Unknown conditions.** A held payment under a text the part does not name. The stock part refuses it. A receiver may write a part that accepts it; the node never guesses what a text means.
- **Amounts.** `i1` is the amount of this output: the share for a routed share, the amount held for a held payment.

### 4. Where the parts are asked

In each place, after main's own checks and the sender's: the consensus rules' `o5`, then the sender's send parts, then each receiver's parts 129 to 132 in ascending order, stopping at the first that blocks (main's `policy_blocks`, over the receive indices). A receiver without parts is not asked and accepts everything (#47 case 2, #76 case 3).

| Path | Where | Effect of a refusal |
|---|---|---|
| A transaction's transfers (operation 1) | `commands/sendtx.py` at admission; `consensus/engine.py` in the block, once per output on `_transfer_input_map`'s values plus the record | the whole transaction is refused; in a block, rejected with no state change, as an `o5` block today. A batch to R and S where S refuses fails as one (#47 case 3) |
| A retractable park | the park at admission and in its block | the park is refused. A retract is never asked, and a release is not asked again (#76 case 4): the payment was judged when parked |
| An approval request | the request at admission and in its block | the request is refused. When votes later open it, it executes without a second ask: judged when parked, as a park |
| A step of bounty 01 (my design §4) | with the step's checks, after main's two `o5` conditions, for each action of kinds 4, 5 and 6 | the step fails as any check does: nothing moves. An arrival step that fails refuses the arriving transfer whole, as my bounty 01 design does for its own checks |

**Not asked:** what a holding pays its beneficiary or its source (the beneficiary's parts judged the holding when it was made, as kind 6; a return undoes the source's own payment), the node's return of a holding after 366 days, a release, a retract, rule offers and votes. Neither are they asked of a send part, as today.

**Combined checks.** Every part must allow, so a receiver combines conditions by writing them in different parts or in one; the record is the same for all four. #47 case 4: the account's outbound whitelist is its part 1, its inbound list its part 129, and both enforce, each in its own direction.

**Main's own paths, by file.** Admission: after the sender's parts in `commands/sendtx.py`, a loop over outputs with the record. Apply: the same in `consensus/engine.py` next to `sender_policy.policy_blocks`. Parks: `consensus/retractable.py` and `consensus/approvals.py` at admission and park. The record is built by one function used by all of them, as main builds `_transfer_input_map` once.

### 5. Costs that grow, refusals that pay nothing, a refusing payee

- **Per receiver.** At most four part steps. Measured on the pinned engine through main's own evaluator, on main `e01457b`: 5.8 ms median, 7.1 ms at most, over the 30 cases of §8; a part is built once, in 0.01 to 0.19 s, and kept by the hash of its body in main's policy evaluator, as send parts are.
- **Per transaction.** Main allows 64 transfers. Receive steps are capped at **32 a transaction**: a transaction that would need more is refused at admission and in the block with `RECEIVE_CHECKS_OVER_LIMIT`, before any part runs. A wallet splits such a batch. So one transaction costs at most 32 steps, about 0.19 to 0.23 s.
- **Refusals that pay nothing.** A transfer a receive part refuses pays nothing, as one the sender's own parts refuse today (at most 8 steps). It costs at most 32 steps and runs under what main puts on every refused transaction: admission's request budget, the RPC bucket of each connection (5 a second, a burst of 10) and the peer buckets. A refused transaction consumes no sequence number and is not relayed. The cap of a refused hold adds at most 27 steps at admission only (§1), about 0.2 s at the measured step.
- **Per block.** Receive steps count in the block's engine budget beside the other clause steps; with my bounty 01 design, in its §7 bound. A proposer that reaches it stops adding transactions.
- **A refusing payee.** A payee that refuses a routed share refuses the arrival, so a payment to the routing account fails whole, with the reason naming the payee, until the routing account changes its route. That account chose the payee. A holding's payouts to its beneficiary and returns to its source are never asked. The cases left are a text that pays a key that is neither its beneficiary nor its source, and a step that makes a new holding: in ESCROW of my bounty 01 design, the two reviewers' fees, and the worker's holdback held under TIMELOCK (kind 6). If one of those parts refuses, the request that completes the escrow is applied with `refused:<check>` and pays its fee; nothing moves; and at the escrow's deadline the clock returns what is held to the source, with one clock fee. So the worst case for a holding with two parties, one of which refuses until the return, is: the other party is not paid, and the money goes back to the source at the deadline set in the text, at most 366 days after the holding was made. A text that tries every minute pays one clock fee a try out of its own balance, as any self-waking text does in my bounty 01 design. A wallet can check the payees' parts with `getrules` before it makes such a holding.
- **Storage.** Up to four more clauses per account in the existing registry, under its root, and for each of them what main allows a send part: a chain of up to eight rules and their delays. Nothing else is stored: the record is computed, not kept. A refusal's details are in the node's receipt, as today.

### 6. Persistent state, restart, replay, reorganisation

Receive parts are rows of main's clause registry (`rule_clauses_v1`, keyed by account and index), under the registry root that is part of the committed state. `receive_parts_active` is a host-contract key under the state hash. No other state is added. So a restart reads them back, a rebuild from block 0 makes them again from the blocks, and a reorganisation keeps exactly the parts set on the branch that wins, as for send parts today. A verdict depends only on the record and the part, so it is the same on every node.

### 7. Dependencies

Main: the clause registry, `policy_part_index`, `authority_index` and `escape_delay_index`, `sender_policy.policy_blocks`, `rule_change_judges` and `escape_delay` and its evaluator, `rule_change_request` with `part`, `chain` and `escape_blocks`, `_transfer_input_map`, retractable transfers, approval requests, governance host-contract keys. The engine as pinned, tau-lang v0.8.6, with no change. My bounty 01 design for kinds 4 to 6 and the band (§11). Files of main that change: `tau_defs.py` (the receive indices and their chains, the band's record), `consensus/rule_offers.py` (the screen of a receive part), `consensus/sender_policy.py` (the receive loop, the record, the comparison limit of each direction), `consensus/clause_registry.py` and `chain_state.py` (the indices an account's rules can be at), the read commands `getruleoffers`, `getapprovalslots`, `getapprovalpreview` and `getgovernance`, `commands/sendtx.py`, `consensus/engine.py`, `consensus/retractable.py`, `consensus/approvals.py`, `consensus/governance.py` (the flag), the wallets (§10).

### 8. Evidence, and its level

Seven stock parts, generated as a wallet would, each screened by main's clause screen and parser and built once in main's policy evaluator on the pinned engine, then stepped on 30 records fed by hand. Every verdict is the expected one.

| Part | Comparisons | Bytes | First verdict |
|---|---|---|---|
| senders A, B; routed shares from C | 6 | 515 | 0.188 s |
| instant only | 9 | 338 | 0.033 s |
| held up to 10 minutes | 9 | 340 | 0.035 s |
| terms: wait 1 h, return after 7 d, 50 every 3 d | 16 | 883 | 0.073 s |
| terms: wait 1 h, return after 7 d, 100 a week | 16 | 884 | 0.073 s |
| no held payments | 3 | 120 | 0.014 s |
| above 100 only at once | 6 | 215 | 0.025 s |

The cases: #47 case 1 (A allowed, C refused); a payment made by an order of C refused; a share of C's payment routed by S allowed, a share of S's own refused; #76 cases 1 and 2 (a transfer allowed; parks of 60 s, of 5 blocks and an approval request refused under "instant only"; 10 minutes allowed and 1 hour refused under a cap of 600 s); TIMELOCK opening in 10 minutes allowed, in 2 days refused, returning in 3 days refused, a past deadline refused; the four allowance cases of §3 and the two malformed windows refused; ESCROW, an unknown text, refused; a held payment refused by "no held payments" while a park is left to the hold part; a park of 101 refused and a transfer of 5,000 allowed by "above 100 only at once". Steps: 5.8 ms median, 7.1 ms at most.

**Level of the table above.** These are the engine's verdicts on the parts a receiver would register, on records fed by hand. The script and its output are in my fork ([`design/b03-receive`](https://github.com/nikifers85/tau-testnet/tree/design/b03-receive/docs/design/b03), `receive_evidence.py`; the times are of its run on main `e01457b`, and on `f629ec2` the 30 verdicts are the same).

**Stages 1 to 3 through a node** (added 21 Dec). A prototype of stages 1 to 3 is in my fork, [`proto/b03-receive`](https://github.com/nikifers85/tau-testnet/tree/proto/b03-receive), merged with main `f629ec2` since 31 Dec. It runs in [CI run 52971504177](https://github.com/nikifers85/tau-testnet/actions/runs/52971504177), inside the image main's own CI builds, with the pinned engine:

| What | Result |
|---|---|
| main's unit suite on that tree, receive parts off | 8,804 passed, 596 skipped |
| receive parts with main's mock evaluator: indices, parse, activation, the screen, set and refuse, transfers, batches, the 32 limit, parks, requests, the cap, admission; the chain of a receive part, the account-wide R1 beside it, the wait, the delay, the comparison limit of each direction, no index shared by two rules | 69 passed |
| receive parts on the engine: the stock parts screened, built and stepped on the records the node builds; the cap by asking the engine; a booted node with the parts on (#47 cases 1 to 4, #76 cases 1, 2, 4 and 5, a payment that reaches a block without admission) and off (#47 case 5, #76 case 6) | 35 passed |
| two node processes end to end: #47, #76, a restart, a second node replaying from genesis, a reorganisation, a receive part with its own approver | 88 checks, all pass |
| main's real-engine list on that tree | 689 passed, 17 skipped |

What the two nodes show: a refusal at admission carries the recipient, the part, the part's hash and the output; a batch with one refusing receiver is refused whole and names output 2; the sender's own part still binds beside the receiver's; a park of 40 seconds to a receiver that allows 10 minutes parks and releases to it without a second ask; a park of 1 hour is refused with `max_hold_seconds: 600`, one of 20 blocks with `max_hold_blocks: 5`; "instant only" refuses a park and an approval request with a cap of 0 blocks, that is, send it as an ordinary transfer; after a restart the same parts give the same verdicts; a second node that replays every block from genesis holds the same parts and balances; a part set on a branch that loses is not in force after the reorganisation, the payment it refused on that branch lands on the winning one, and both nodes agree. On approvers: an account with an account-wide approver gives its part 129 another; a longer hold in part 129 is judged by both, stays out with one vote, while the old cap of 600 seconds still refuses a park of about an hour, and is written with the second, after which that park is admitted; the approver of part 129 alone cannot write the account's send part 1; and the same rules are there after a restart and on the node that replays from genesis. The script is `scripts/e2e_receive_parts.py`.

The prototype differs from this text in three ways, each stated where it applies: the switch is a node setting, not the governance flag (§1); an offer for a receive part cannot yet name the record, because main screens an offer as a send clause when it is made; and main's pre-fee transfer path, which does not decide consensus, is not checked. The routes of bounty 01 (kinds 4 to 6) cannot run before bounty 01 exists.

### 9. Test plan

| Test | Checks |
|---|---|
| set, revoke, take from an offer, parts 129 to 132 | judged by the part's chain and the account-wide R1, where each exists, with `i1` = kind and `i2` = part; refused before activation with the reason; refused when the part reads `i2`, `i16`, `i18`–`i25`, `i26`+ or anything outside the record |
| the authority chain and the delay of a receive part | one approver of two is not enough; no say over another part, in either direction; a change nothing judges waits 1,000 blocks; a set delay and `never`; at most 128 comparisons in each direction |
| #47 cases 1 to 5 | as written in the issue, at admission and in a block, on two nodes |
| #76 cases 1 to 6 | the same; the refusal carries the recipient, the part and its hash |
| a batch to R and S, S refuses | rejected whole, at admission and in a block; no partial apply |
| a payment that reaches a block without admission | refused in the block whole: no balance moves, no sequence number is used, the reason is `recipient_policy_block` |
| a park over the cap | refused at admission with `RECIPIENT_MAX_HOLD` and the cap, in seconds and in blocks |
| the four routes of bounty 01 (kinds 4 to 6) | a rule's payment, a routed share and a held payment each refused by the receiver's part; the step moves nothing; an arrival refused whole |
| the comparisons of §3 | each case of §8 on the node path, plus a deadline already past and arithmetic at the edges |
| 32 steps | a transaction needing 33 is refused before any part runs |
| restart | after setting parts on two accounts, stop and start the node: the same verdicts on the same transfers |
| replay | rebuild from block 0: the registry root, the parts and the verdicts are the same |
| reorganisation | a part set on a branch that loses is not in force after the switch; a transfer it would refuse passes on the new tip, and both nodes agree |
| cost | steps per receiver and per transaction as parts grow, on the pinned engine |

### 10. Stages

Stages 1 to 3 are prototyped in my fork and pass the tests of §8; they become a pull request only after approval and after bounty 01 is merged, as the criteria ask. Stages 4 and 5 are unfinished.

| # | Stage | Delivers |
|---|---|---|
| 1 | activation flag; receive parts 129 to 132 with their chains and delays; the screen; set, revoke and offers through `rule_change_request` | parts an account can register, and a wallet can detect (#47 case 5, #76 case 6) |
| 2 | the record and the receive loop for transfers at admission and in the block; the refusal; the 32-step cap | #47 cases 1 to 4 |
| 3 | retractable parks and approval requests, at the park | #76 cases 1 to 5 |
| 4 | bounty 01's payments: kinds 4 to 6 in the step's checks | generated, routed and held payments; the comparisons of §3 on held terms |
| 5 | wallets: the seven stock parts as templates, the refusal explained from `getrules`, documentation | what a user installs and reads |

### 11. What depends on bounty 01

Stages 1 to 3, the record's kinds 1 to 3, the refusal, the cap and the costs do not depend on bounty 01's model. Kinds 4 to 6 carry facts that only a bounty 01 design defines: who pays when a rule pays, what was routed, and what a held payment's terms are. Here they are written on my bounty 01 design: a held payment is a holding under a text with twelve registers and a wake, so the record carries the text's hash and the registers, and the receiver's part names the texts it accepts. If another model is agreed, kinds 4 to 6 and stage 4 are restated on its facts before any code, as the criteria ask. The rule stays the same: the node feeds that model's facts unchanged, and the receiver's own rule judges them.
