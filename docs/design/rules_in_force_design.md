## Bounty 02: the design as it stands, in one text

This is the one text I ask you to review, and it is self-contained. It replaces my earlier posts here, which stay below as history. I rewrote it in place on 19 Dec, and added the web wallet's panel the same day, for main `e01457b` and the pinned engine, tau-lang v0.8.6 (`0cfd91ba`); what changed since the text of 9 Dec is listed at the end, and the earlier wording is in the edit history. Nothing here is left for you to choose: the three questions the earlier text ended with are decided in §12. No pull request is open and none will be before approval. A prototype on my fork runs every stage, the web wallet's panel included (§10): [`feat/rules-view-main`](https://github.com/nikifers85/tau-testnet/tree/feat/rules-view-main) with the code at `7e1cd7f`; [public run 50510322292](https://github.com/nikifers85/tau-testnet/actions/runs/50510322292) passed every step of it, in main's docker image.

**In one paragraph.** `getrules` answers, for any canonical block, what the engine runs and what became of every rule. The text comes from an engine: the committed journal is replayed in a separate worker, and every replayed entry must reproduce the fingerprint the node committed. Each rule gets a status read from that text, and a verdict asked of the engine itself: does the specification it runs imply the rule as it was sent? With an address, the answer adds the account's own rules outside the shared specification: its policy parts and its authority chain, at the tip or at an earlier block.

**What a wallet gets.** From the two-node run of §9, `getrules <address>` for an account that sent two rules, the second replacing part of the first (abridged, hashes shortened):

```json
{"block_hash": "a38bb273…", "height": 4, "journal_sequence": 15,
 "verified": {"mode": "rules_only", "entries_replayed": 8,
              "links": {"entries_checked_now": 0, "through_seq": 15}},
 "running_spec": {"text": "always (… && o27[t]:bv[24] = { 9 }:bv[24] && o26[t]:bv[24] = { 3 }:bv[24])",
                  "text_sha256": "6395dd4d…", "spec_revision": 8, "time_point": 15},
 "revisions": [
  {"journal_seq": 7, "rule_text": "always ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] ).",
   "origin": "transaction", "submitter": "831646a4…", "tx_hash": "d369ef13…",
   "outcome": "ACCEPTED_CHANGED", "status": "partially_displaced",
   "owns": ["o27[t]:bv[24] = { 9 }:bv[24]"],
   "displaced_by": [{"journal_seq": 10, "tx_hash": "bd24e7c7…"}],
   "implied": {"value": false}, "enforced": "in_part"},
  {"journal_seq": 10, "rule_text": "always ( o26[t]:bv[24] = { 3 }:bv[24] ).",
   "origin": "transaction", "submitter": "831646a4…", "tx_hash": "bd24e7c7…",
   "outcome": "ACCEPTED_CHANGED", "status": "in_force",
   "owns": ["o26[t]:bv[24] = { 3 }:bv[24]"],
   "implied": {"value": true}, "enforced": "yes"}],
 "not_taken": [], "registry": {"…": "…"}, "limits": ["…"]}
```

and the `registry` part for another account, which set two policy parts:

```json
{"source": "committed registry", "root": "3858f3bc…", "top": 0,
 "policy_parts": [
  {"part": 1, "stream": 5, "sha256": "b4386fe8…", "judged_by": null,
   "body": "(i1[t]:bv[24] > { #x0001f4 }:bv[24]) ? ( o5[t]:bv[24] = { #x000000 }:bv[24] ) : ( o5[t]:bv[24] = { #x000001 }:bv[24] )"},
  {"part": 2, "stream": 4294901762, "sha256": "55e02bfe…", "judged_by": null,
   "body": "(i1[t]:bv[24] > { #x0003e8 }:bv[24]) ? ( o5[t]:bv[24] = { #x000000 }:bv[24] ) : ( o5[t]:bv[24] = { #x000001 }:bv[24] )"}],
 "transfer_passes_when": "every policy part allows it"}
```

### The criteria of 27 Nov, and where this text answers them

| Criterion | Answer |
|---|---|
| Design first | Interface §1, architecture §2 to §5, persistent state §6, dependencies §7. Approval before any pull request. |
| Complete integration | `getrules` over the node's RPC, the client and the web wallet (§1), answered by the real engine in a worker (§2); run end to end on two live nodes, with the wallet's own code reading their answers (§9). |
| Reliable operation | Named tests for restart, replay and reorganisation, and what each checks (§9); costs as functions of what grows, with measured constants (§8). |
| Clear scope | The stages, each built in the prototype, and what is out of scope (§10); what the answer does not establish (§11). |
| Actual effective rules | The specification the engine runs after a block; per rule, its status and the engine's verdict; rules that changed nothing, were replaced in part or in whole, or sit in a canonical block without having been taken (§3). |
| Authoritative results | Nothing stored is reported as the answer: a verified replay (§2), the engine's own verdict (§3), the committed registry checked against its root (§4). |
| Useful answers | By account, at any canonical block, with status, partial replacement, the transaction that replaced, and the limits the answer states (§1, §3, §4, §11). |

### The five points of the review of 2 Dec

| Point | Answer |
|---|---|
| An answer at an earlier block | `getrules … <block_hash\|height>`: the journal as it stood at that block's commit record (§2); the registry folded to that block and checked against its root (§4). |
| The authority rules now on main | With an address: R0 to R(top), the rule that judges a change to each, and the policy parts now on main (§4). |
| During a rebuild and after a reorganisation | No commit record: the answer held for the last committed head, or `VIEW_UNAVAILABLE`. An orphaned block: `NOT_CANONICAL`. Never stored text (§5). |
| What `live_check` compares | It is removed. No text is compared anywhere. The checks are the semantic result fingerprint of each replayed entry and `spec_revision`, against what was committed (§2); what a rule still asks is the engine's verdict (§3). |
| Numbers on the pin | Everything below is measured on tau-lang v0.8.6 (§8). |

### 1. Interface

```
getrules [<address>|all] [<block_hash>|<height>] [full]
tau-testnet rule active [<address>] [--key NAME] [--block <hash|height>] [--full]
```

Read-only, over the node's normal RPC (TCP and WebSocket), listed in `_EXPENSIVE_COMMANDS`, so main's token bucket per connection and its cap of two heavy calls at once apply. The client command sends the same line. Defaults: every rule, the canonical tip. It returns:

- `block_hash`, `height`, `head_height`, `journal_head`, `journal_sequence`. `journal_head` is this node's: a link takes in the node's own allocation context, so two nodes can name different heads for one text. What nodes share is the block, the text and `spec_revision`;
- `verified`: what was replayed and checked, and how many entries were link-checked for this answer;
- `running_spec`: the canonical text the engine runs, its sha256, and the `spec_revision` and `time_point` of the block's commit record;
- `units`: each top-level conjunct of that text and the journal entry that owns it;
- `revisions`: every rule in the journal up to the block, with its origin (genesis, transaction, governance activation), sender, transaction hash, the engine's outcome, `status`, `owns`, `kept_inside`, `displaced_by`, `implied` and `enforced` (§3); and every RESET with the units it re-initialized from;
- `not_taken`: rule transactions in canonical blocks that have no journal entry (§3);
- `registry` (with an address): the account's own rules outside the shared spec, at the block asked for (§4);
- `limits` (§11).

Errors: `NOT_FOUND` (unknown block), `NOT_CANONICAL` (a block off the canonical chain), `VIEW_UNAVAILABLE` with its reason (no commit record, links that do not verify, a replay that fails or diverges, a bound of §8).

**In the web wallet.** A panel, "Rules on an Account", sends `getrules <account> [<block>]` for the wallet's own account or any other. It shows what a transfer from that account must pass (the shared rules and every policy part), who can change the policy, and each rule the account sent with its `enforced` word: Enforced, Partly enforced, Not enforced or Unknown, with the reason when the engine gave no verdict. It shows the node's answer, as text, and works nothing out itself.

**Both sides of a payment.** Main checks a transfer against the shared spec and against the sender's policy parts: it passes only if every part allows it. Both sides read those conditions with the same call, from any node, with no key: `getrules <sender address>`, at the tip or at the block of the payment. In the wallet, a button by the recipient field opens the same panel on the other side of the payment. The `sha256` of a part is the `clause_sha256` main reports for it in `getapprovalslots`, so a counterparty can compare a part with the clause it expects. The answer is the state after a block; inside a block, `tx_index` orders a rule against a payment.

### 2. Where the answer comes from

1. **One read, by key.** Under the db lock: the block's `block_commits_v1` record, through an index on the block's hash, and the bounds of its journal slice, from the last RESET at or before that record's `journal_head` to that head. A reorganisation rebuilds from genesis and `reset_committed_journal` deletes every record first, so a record exists only for a canonical block. A block is therefore found by key: nothing walks the chain, and the hold does not grow with the chain or with the journal. A block without a record is explained by key as well: if another block holds its height with a record, it is off the canonical chain; if none does, the records are being rebuilt and it is not committed.
2. **Hash links, as a stream.** The slice is read 5,000 rows per hold of the db lock. Each entry must follow the one before it and carry the digest of its own content (`tau_journal.verify_entries`), up to the head the commit record names. Nothing of a STEP is kept, so memory does not grow with the journal. The entry reached is remembered with its link; before it is used again its link is read back from the journal, so a rebuilt journal is checked from its start, and a later answer checks only the entries added since.
3. **Replay in a separate worker**, at the program baseline, never the node's evaluator. Each replayed entry's semantic result fingerprint is compared with the committed one (`tau_journal.compare`), and the replayed `spec_revision` with the commit record's. A divergence is an error, not an answer.
4. **Canonical text.** The worker replays under the block's stored representation plan with every interned stream made plain. Nothing is interned, so the engine prints full-width text (`i3[t]:bv[384]`, not `bv[8]`) and no node's id allocation enters the answer. The fingerprints are representation-independent, and they verify under this plan.
5. **Rules only, by default.** Only RESET and REVISION entries are replayed. The basis is the one you noted on #144: main refuses any rule text, user or governance, that reads another step, so the spec a rule leaves does not depend on the steps between rules. Two checks guard it: each replayed revision must reproduce its committed fingerprint, and the final `spec_revision` must equal the committed one (a step that had changed the spec would have advanced it). If either fails, every entry is replayed instead. `full` asks for that replay directly, and the tests compare the two.
6. **What is kept.** A rules-only replay is decided by the rule entries alone, so it is kept by the last of them. A block that added steps and no rule is answered from the replay already made, after its new entries are link-checked and only if its commit record carries the spec revision that replay reached; if it carries another, every entry is replayed. A replay of every entry is kept by the head it ran to. One replay runs at a time, in a worker spawned for it and disposed after it.

Main's shared rule budget admits 10 accepted rules (`SharedRuleLimits.occurrences`, 80 rule nodes in all), so the rule entries since the last RESET are that budget, the genesis rules and the governance revisions: 15 in the measured run with 9 user rules. They do not grow with the chain (§8).

### 3. A status per rule, and the engine's verdict

After every rule, and after every unit a RESET re-applies, the replay reads the worker's `current_spec()`. Each unit of the final text is owned by the journal entry after which it last appeared. Ownership is decided by journal position; a rule's text is never matched against the spec.

| Status | Meaning |
|---|---|
| `in_force` | the rule still owns every conjunct it introduced |
| `partially_displaced` | it owns some, or the engine keeps one inside an alternative; `displaced_by` names the transactions whose rules removed the others |
| `displaced` | it owns none |
| `no_change` | it introduced no conjunct |
| `reinitialized` | it precedes the last RESET; the RESET lists the units the evaluator was rebuilt from, and each conjunct names its unit |

The status is read from the spec, not from the outcome. A rule sent again when it is already in force is recorded by the engine as `ACCEPTED_CHANGED`, with `spec_revision` advancing, and the spec text is unchanged: its status is `no_change`.

**The engine's verdict.** A status says what became of the conjuncts a rule added. It does not say whether what the rule asked still holds, and the text cannot say it. So, in the worker that replayed, the engine is asked for every rule of the slice, and for every unit a RESET re-applied, whether

```
(the specification it now runs) -> (the rule as it was sent)
```

is valid (`tau.valid`, which the pinned bindings expose). The answer is `implied`: `true`, `false`, or `null` with the reason. It is asked for every rule, not only for those that do not read `in_force`, because of the fifth row below. Rules listed from before the last RESET, and `not_taken` rules, are asked in a second worker under the same bounds.

**What the engine prints, and what each rule reads.** Measured on the pin, each row a test:

| Rules, in order | The engine's text | Reads |
|---|---|---|
| `o31 > 3`, then `o31 < 10` | two conjuncts, `{ 3 } < o31` and `o31 < { 10 }` | both `in_force`, `implied: true` |
| then `o31 = 5` | only `o31 = { 5 }`: the engine drops the two it implies | the first two `displaced` by the third, and `implied: true`: what they asked still holds |
| then `o31 = 20` | only `o31 = { 20 }` | `o31 = 5` and `o31 < 10`: `displaced`, `implied: false`. `o31 > 3`: `displaced`, `implied: true` |
| `o26 = 7 && o27 = 9`, then `o26 = 3` | `o26 = { 3 }` and `o27 = { 9 }` | the first `partially_displaced`, owns `o27 = 9`, `implied: false`; the second `in_force`, `implied: true` |
| `o34 > 3`, then `o34 > 3 && o35 = 9`, then `o34 = 2` | `o35 = { 9 }` and `o34 = { 2 }` | the second rule added `o35 = 9` alone and still owns it: `in_force`, and `implied: false`, because the conjunct it shared is gone |
| `o26 = 7`, then `i1 > 5 -> o26 = 3` | `always (…) && (always (o26 = { 7 } && { 5 } !< i1) \|\| always (o26 = { 3 } \|\| { 5 } !< i1))` | the later rule owns the unit of alternatives and is `implied: true`; the earlier one is `partially_displaced`, `kept_inside` names its conjunct in the first alternative, `implied: false` |
| `i1 > 5 ? o32 = 1 : o32 = 2`, then `i2 > 8 -> o32 = 4` | the first rule's two conjuncts inside the first alternative | the first `partially_displaced`, both conjuncts `kept_inside`; the second `in_force` |
| `o29 = 4 && o29 = 5` | unchanged | the engine refuses it; on a node it leaves no journal entry and is listed under `not_taken`, `implied: false` |

So the units are read from the shape the engine prints: `&&` binds tighter than `||`, a group `always (…)` is opened, and `always (A) || always (B)` is one unit whose alternatives are listed. A conjunct that leaves the top level but is kept inside an alternative of a unit added in the same step stays with its owner.

**Of the formula, not of a step.** `implied` is said of the formula the engine prints. Where the spec holds alternatives, a rule that follows from one of them only reads `implied: false`, and `kept_inside` says where the engine keeps it. Neither field claims what the evaluator does at one step with one input.

**When the engine gives no verdict.** The answer passes on the engine's own words. Measured on a node: of the six genesis rules, five read `in_force` and `implied: true`. The sixth is the router as genesis sends it, untyped; it adds no conjunct (`no_change`), and for its question the engine reports "transformed formula has a semantic error", so it reads `implied: null` with those words. The rule's text is never rewritten to get a verdict.

**The one word for a wallet.** `enforced` is derived from the two, the verdict first:

| `enforced` | When |
|---|---|
| `yes` | the engine says the running spec implies the rule as sent |
| `in_part` | it does not, and the rule still owns a conjunct or the engine keeps one inside an alternative |
| `no` | it does not, and nothing of the rule is left |
| `unknown` | the engine gave no verdict; `implied.reason` says why |

**The bounds of the questions.** The engine cannot be stopped, so a question with no verdict in time costs the worker it was asked in. The text, the units and their owners are read before the first question, so the answer stands and the rule reads `implied: null` with the reason. One answer asks at most 32 questions, 5 s each and 10 s together; what it did not ask, a later answer asks. A verdict is kept by the sha256 of the spec and of the rule, so it is asked once per specification. A question that got no verdict in time is not asked again on that node for 10 minutes. §8 has the measured times.

**Who sent a rule.** The journal does not hold a sender. Each rule is tied to its transaction from the canonical block alone: a block's transactions whose operation 0 is a shared-spec rule are aligned, in order and text for text, with the REVISIONs the journal records for that block. An entry with no transaction is `unmatched`, not guessed.

**A rule transaction in a block that was rejected.** Apply rejects a transaction and goes on, so a block of another builder can carry a rule transaction that was rejected. Measured on the node's own block path with the real engine: the committed journal has no entry for it, whether the engine was asked and refused (`o29 = 4 && o29 = 5`) or it was rejected before the engine was asked (a wrong sequence). The alignment leaves that transaction over, and it is listed under `not_taken` with its hash and sender; the reason is in `gettxstatus`, node-locally. If the same text appears twice in the block with one entry, which one the engine took cannot be told from the block: both are marked `ambiguous`.

**After a governance activation.** Main re-initializes the evaluator from the stored units, each text once, in first-sent order. The replay starts at that RESET and re-applies those units one by one. So after A, B, A and an activation, the answer is what the engine runs (A, B: B's part in force again), the earlier revisions are `reinitialized`, and the block before the activation still answers A.

### 4. The account's own rules

Policy parts and authority rules never enter the shared spec, so they are reported separately, from the committed clause registry (its root is part of the committed state). At the tip the account's clauses and requests are read by the tables' own keys, with the registry root recorded when the head was committed:

- **Policy parts**, 1 to 4 (`MAX_POLICY_PARTS`): part 1 is the o5 clause at stream 5, parts 2 to 4 are at `0xFFFF0000 + part`. Each is listed with its stream, body and sha256, and the answer says `transfer_passes_when: every policy part allows it`. A change to any part is judged by R1 when the account has an authority rule; the judge reads the kind of change on `i1` and the part on `i2`, and the answer says so (`judged_by`, `judge_reads_part_on`).
- **The authority chain**, R0 (the policy) and R1 to R4 (at `0xFFFFFFFF − (L − 1)`), each with body and sha256, and the rule that judges a change to that level, `R(min(level + 1, top))`, or nothing when the account has no authority rule.
- **Rule-change requests** of the account, with their state; `failure_reason` is labelled node-local, as `docs/approvals.md` says. They are listed at the tip only: main keeps their current state, not their state at a block.

**At an earlier block.** Main stores the registry for the tip only. For an earlier block the answer is folded from a record written at commit, and checked:

- At each commit, in the same database transaction, the keys of the registry that changed in that block are written (`rule_clause_changes_v1`: block, account, stream, new body or removal) together with the registry root of that block (`rule_clause_roots_v1`). The plan of changes is the one main already computes to write the registry; nothing is derived from transactions.
- A query folds those changes up to the block, recomputes the root with main's own `ClauseRegistry`, and compares it with the root recorded for that block. If they differ, or no root was recorded, the part answers that it is not available, with the reason. It never answers from an unchecked fold.
- **This is the one write on the commit path**, and it is isolated: the record is written under a savepoint; on any fault the savepoint is rolled back, the height is noted as a gap, and the commit goes on unchanged. Blocks from a gap onwards answer "not available". A test injects the fault and checks that the state committed is the same.
- A rebuild from genesis commits the journal block by block but the registry once, at the end. The rebuild loop therefore records each replayed block's changes itself; after a reorganisation the history is that of the new branch. `reset_committed_journal` empties it with the journal.

### 5. Restart, rebuild and reorganisation

- **After a restart** the node remembers nothing of the view. The first answer link-checks the slice from its start, replays the rule entries and asks the questions again. It is the same answer: the same block, text sha256 and `spec_revision`.
- **During a rebuild** main answers its reads for the last committed head (#207). The tip of the view is that same head (`get_committed_head_hash`). The journal and the commit records are deleted while the rebuild runs, so nothing can be replayed; the view returns the answer it last computed for that head, marked `held`. A head it never answered, and any earlier block, answer `VIEW_UNAVAILABLE` until re-committed. It never replays a half-rebuilt journal.
- **A block off the canonical chain** answers `NOT_CANONICAL`. After a reorganisation the tip runs the new branch's rules, the orphaned block's rule is gone from the journal, and the answer at the common ancestor is unchanged.
- **If the journal is rebuilt between two reads** of one call, the links do not chain, or the head the first read saw is no longer there: the call answers `VIEW_UNAVAILABLE`, to be retried.
- **The view's worker** is its own process, spawned for a replay and disposed after it. The state of the authority's worker (`UNINITIALIZED`, `LENT`, `UNAVAILABLE`) does not enter the answer.

### 6. Persistent state

| Stored | Written | Size (measured) |
|---|---|---|
| `rule_clause_roots_v1`: the registry root of each block | one row per commit | 230 bytes a block with its index |
| an index on `block_commits_v1` by block hash | with each commit record | 84 bytes a block |
| `rule_clause_changes_v1`: the registry keys a block changed | one row per changed clause | 207 bytes plus the clause body |
| two indexes on `tau_journal_v1`, by link and by kind and sequence | with each journal entry | 46 bytes an entry |

So the view adds 314 bytes a block, 46 bytes a journal entry, and a row per changed clause. For scale, main itself stores about 4,100 bytes a block of three transfers in `blocks`, 400 in `block_commits_v1`, and 580 bytes a journal entry. Nothing else is stored. None of it is read by consensus, and none enters the state hash. There is no consensus change and no restart of the testnet: an upgraded node builds the three indexes at its first start and records the registry history from its first commit; blocks committed before that answer the registry part after the node's next rebuild, and say so until then.

Kept in memory, all bounded: 16 replays, 512 verdicts, the rule entries of 4 slices, the rule transactions of 1,024 blocks, 64 answers held for a rebuild.

### 7. Dependencies

- **Of main:** the commit records and the committed journal (`block_commits_v1`, `tau_journal_v1`, `tau_journal.verify_entries` and `compare`); the worker session and the representation plan (`tau_session.WorkerSession`, `tau_reconstruction.RepresentationPlan`); `ClauseRegistry`, `tau_defs.policy_part` and `authority_level`; `counts_toward_shared_budget`; `chain_state.get_committed_head_hash`.
- **Of the engine:** tau-lang v0.8.6 as pinned. Two read-only worker operations are added to main's worker protocol: `spec` (the text the interpreter runs) and `valid` (`tau.valid` of a formula). Neither changes an interpreter, and only the view's own worker is asked. No engine change and no new Python dependency.
- **Files of main that change:** `tau_speculation_worker.py`, `tau_speculation.py`, `tau_session.py` (the two operations); `db.py` (the readers, the three indexes, the derived record); `chain_state.py` (the rebuild loop records each replayed block); `server.py` and `app/container.py` (the command); `tau_testnet_cli/cli.py` (`rule active`); `web-wallet/index.html`, `app.js` and `style.css` (the panel). New files: `rules_view.py`, `commands/getrules.py`, the tests and scripts of §9, `docs/rules_in_force.md`.

### 8. Costs, as functions of what grows

What grows: **E**, the journal entries since the last RESET, one per transaction; **r**, the rule entries among them, bounded by main's budget (§2); **u**, the units of the spec; **R**, the rule entries of the whole journal; **B**, blocks; **C**, registry clauses changed.

| Part of an answer | Cost | When it is paid |
|---|---|---|
| The block's record and slice bounds | by key: 0.1 ms at 100,000 blocks | every answer |
| Link check | about 20 µs an entry, 5,000 rows per hold of the db lock, memory flat | once per entry: an answer pays for the entries added since the last one; the first answer after a restart pays for E |
| Replay of the rule entries | one worker start plus 12 ms a rule entry at 10 rules, 24 ms at 40: 0.43 s on a node at r = 15 | when a rule entry was added, and after a restart |
| The engine's verdicts | per question, by u: see below; at most 32 questions, 5 s each, 10 s an answer | once per specification and rule |
| The per-rule list | 6 µs a rule entry of the journal; a block is parsed once for its rule transactions | every answer |
| Replay of every entry (`full`, or the fallback) | 12 to 14 ms an entry | refused over 1,000 entries |
| The account's registry rows at the tip | by key | with an address |
| The registry at an earlier block | 10 µs a clause changed up to the block, 9 of them to recompute the root: 0.1 s at 10,000, 1 s at 100,000 | with an address and an earlier block |

The link check, measured on journals of steps shaped like real ones: 0.16 s at E = 10,000; 1.7 s at 100,000; 18 s at 1,000,000, in 200 reads of at most 47 ms each, with the same peak memory at 100,000 as at 1,000,000. For comparison, main's own start-up replays those E entries on the engine, at about 12 ms each.

A question, by the units of the spec (one rule per unit, each on its own output):

| Units of the spec | 12 | 22 | 42 | 82 | 122 | 202 |
|---|---|---|---|---|---|---|
| verdict `true` | 0.05 s | 0.10 s | 0.26 s | 1.0 s | 2.6 s | 10.5 s |
| verdict `false` | 0.08 s | 0.16 s | 0.52 s | 2.8 s | 9.0 s | none in 30 s |

The time grows about with the square of the units. In the run below, at 9 of the 10 rules of main's budget, the spec has 14 units and a question takes 0.084 s. If governance raises the budget, verdicts stop arriving within 5 s near 100 units for `false` and 150 for `true`; those rules read `implied: null` with the reason and `enforced: unknown`, and the text, units, statuses and owners are answered as before, because they are read before any question.

On a live node (`scripts/scale_rules_at_block.py`: 9 user rules, then transfers, 3 per block; each transaction adds one journal entry, empty blocks add none):

| Transfers | Journal entries | First answer at the tip | of it: link check | replay | verdicts | Again | Every entry (`full`) |
|---|---|---|---|---|---|---|---|
| 60 | 93 | 1.69 s | 93 entries, 2.0 ms | 15 rule entries, 0.43 s | 15 questions, 1.25 s | 1 ms | 93 entries, 1.30 s |
| 180 | 213 | 4 ms | 120 entries, 2.4 ms | none: already made | none: kept | 1 ms | 213 entries, 2.69 s |
| 360 | 393 | 10 ms | 180 entries, 4.2 ms | none: already made | none: kept | 1 ms | 393 entries, 4.68 s |
| 360, after a restart | 393 | 1.74 s | 393 entries, 8.9 ms | 15 rule entries, 0.44 s | 15 questions, 1.29 s | 1 ms | |

So a wallet that asks after each block pays milliseconds while no rule is sent, about 1.7 s once after a rule is sent, and the same once after the node restarts. An answer at a block halfway down the chain took 1 ms at every checkpoint. Both replays give the same text at every checkpoint.

Bounds, each answered with `VIEW_UNAVAILABLE` and its reason rather than run past: a full replay over 1,000 entries; more than 1,000 rule entries since the last RESET (main's budget is 10). Storage is in §6.

### 9. Test plan

Tests in `tests/test_rules_view.py` (no engine), `tests/test_rules_view_native.py` (real engine), `tests/test_rules_view_node_native.py` (the node's own block path, real engine), `tests/test_cli_rule.py` and `tests/test_web_wallet_rules_view.py` (the wallet's panel, run in node on two answers the live nodes gave), and two scripts on live nodes (`scripts/e2e_rules_at_block.py`, two nodes; `scripts/scale_rules_at_block.py`, one), all in the branch. Results on that code: 65 tests without the engine, 21 on the real engine, 3 on the node's block path with the real engine, 9 for the wallet's panel and the client test, all passing; two live nodes, 97 of 97 checks; the cost run, 14 of 14. In the public run linked above, on GitHub's runner in main's docker image: our tests 65 and 24 passed (3 mock skips), two nodes 97 of 97, the cost run 14 of 14, main's real-Tau list 377 passed, and main's unit job 7,308 passed, the 9 wallet tests among them.

**Restart**

| Test | Checks |
|---|---|
| e2e `restart` | after stopping and starting the node, the tip and an earlier block give the same block, text sha256 and `spec_revision` |
| e2e `restart after the activation` | the same after a governance activation: the replay starts at the RESET again |
| scale `after a restart` | a node that remembers nothing link-checks the whole journal, replays and asks again, and gives the same answer; the cost of that first answer |

**Replay**

| Test | Checks |
|---|---|
| `test_rules_only_and_full_replay_give_the_same_spec`; e2e at the tip and at an earlier block | the rules-only replay and the replay of every entry give the same text, owners and introduced conjuncts |
| `test_the_rule_entries_alone_give_the_same_answer_as_the_whole_slice` | the rule entries the link check hands over replay to the same answer as the slice |
| `test_a_changed_fingerprint_is_a_divergence_not_an_answer`, `…_is_caught_in_the_rule_entries_alone` | a replayed entry that does not reproduce its committed fingerprint is refused |
| `test_a_spec_revision_other_than_the_committed_one_is_refused` | the replayed `spec_revision` must be the commit record's |
| `test_a_slice_that_does_not_end_at_the_blocks_head_is_refused`, `test_a_broken_link_is_refused`, `test_an_altered_step_is_caught_although_no_step_is_replayed` | the links are checked up to the block's journal head, steps included |
| `test_the_links_are_checked_as_a_stream…`, `test_a_later_answer_checks_only_the_entries_added_since`, `test_a_journal_rebuilt_since_is_checked_again_from_its_start` | bounded reads, the remembered point, and its invalidation |
| `test_a_block_that_added_no_rule_is_answered_from_the_replay_already_made`; e2e `a block that adds steps and no rule` | no second replay for a block of steps; its links are checked; the replay of every entry agrees |
| `test_a_block_whose_spec_revision_the_rules_alone_do_not_give_is_replayed_in_full`, `test_a_failed_fast_replay_falls_back_to_every_entry` | the fallback when the basis of the rules-only replay does not hold |
| `test_the_text_is_canonical_whatever_the_recording_worker_interned` | full-width text although the recording worker interned its streams |
| `test_every_read_of_a_block_is_by_key`, `test_at_the_tip_the_accounts_rows_are_read_by_key…` | the query plan of each read holds no table scan |

**Reorganisation and rebuild**

| Test | Checks |
|---|---|
| e2e `reorganisation over p2p` | the orphaned block answers `NOT_CANONICAL`; the tip runs the new branch's rule and not the orphaned one; the journal holds the new branch's rule only; the answer at the common ancestor is unchanged; both nodes agree |
| e2e registry history `after the reorg` and `on node2, which followed over p2p` | the registry at an earlier block is folded and root-checked on the node that rebuilt from genesis and on the follower |
| `test_a_query_while_the_node_rebuilds_from_genesis` (node path, real engine) | a query from another thread in the middle of a rebuild gets the answer held for the last committed head, and the same answer after it |
| `test_during_a_rebuild_the_last_committed_head_keeps_its_answer`, `test_a_rebuild_leaves_nothing_to_answer_from` | a head never answered and earlier blocks are unavailable during a rebuild; nothing half-rebuilt is replayed |
| `test_a_rebuild_records_each_replayed_block…`, `test_a_rebuild_empties_the_history_with_the_journal` | the registry history across a rebuild |
| `test_a_block_without_a_record_is_explained_by_key` | an orphan is `not_canonical` by a lookup of its height; during a rebuild it is not committed; no walk of the chain |

**Status, verdict, account**

| Test | Checks |
|---|---|
| the rows of the table in §3, one native test each | what the engine prints, the status and `implied` of each rule |
| `test_a_question_with_no_verdict_in_time_costs_the_verdict_not_the_answer` (real engine) | a question past its time loses the worker; the text, units and owners stand; each rule says why it has no verdict |
| `test_a_question_with_no_verdict_in_time_ends_the_asking` | the limits of 32 questions, 5 s and 10 s, and the 10 minutes before a retry |
| `test_a_block_of_another_builder_with_rejected_rule_transactions` (node path, real engine) | the valid rule is `in_force` with its transaction; both rejected ones are `not_taken`; the journal has no entry for either |
| e2e `governance activation` | A, B, B, A read `partially_displaced`, `displaced`, `no_change`, `in_force`; after the activation B's part is in force again; the block before still answers A |
| e2e account view | an account's two rules; another account's policy parts 1 and 2 with the bodies main's own `getruleoffers` lists; one part at the block before, folded and root-checked |
| `test_a_fault_in_the_record_leaves_the_commit_whole_and_marks_the_gap`, `test_a_fold_that_does_not_reproduce_the_recorded_root_is_not_an_answer` | the write on the commit path is isolated; a forged change is caught by the root |
| e2e `the web wallet's code reads the live answers` | the wallet's own functions read the live nodes' answers: each of an account's rules with the node's verdict; another account's two policy parts and that a transfer must pass both |
| `tests/test_web_wallet_rules_view.py` | the panel on two real answers: the verdict on each rule, policy parts, who judges each change, a missing verdict with its reason, an account part the node cannot give; everything from the chain is shown as text, never as markup |
| `tests/test_cli_rule.py::test_rule_active_calls_getrules` | the client sends the command for an account, a key, a block, `--full` |

To reproduce, from the branch with the pinned engine built: `python -m pytest tests/test_rules_view.py tests/test_rules_view_native.py tests/test_rules_view_node_native.py -p no:asyncio`; `python scripts/e2e_rules_at_block.py provision --dir D && python scripts/e2e_rules_at_block.py run --dir D`; the same two steps with `scripts/scale_rules_at_block.py`.

### 10. Stages

Nothing on the apply path changes in any stage. Stage 7 writes one derived record inside the commit transaction, under a savepoint (§4).

| # | Stage | Makes answerable | In the prototype |
|---|---|---|---|
| 1 | worker operations `spec` and `valid` | what spec a worker runs; whether a formula is valid on the engine | yes |
| 2 | `committed_view_at`, `journal_rows`, `journal_link_at`, `journal_revisions_through`, two journal indexes and one on the commit records | a block's commit record and slice bounds by key; the rows in bounded runs | yes |
| 3 | the link check as a stream; verified replay in a separate worker, canonical plan, rules only with full replay on a failed check; what is kept; the bounds | the text at any canonical block; `NOT_CANONICAL`; `VIEW_UNAVAILABLE` | yes |
| 4 | owner per unit, alternatives, `status`, `owns`, `kept_inside`, `displaced_by` | partial replacement, also under a guard | yes |
| 5 | `implied` and `enforced` | whether what a rule asked still holds | yes |
| 6 | sender and transaction by alignment with the block, `not_taken`; the account view with policy parts and the authority chain | "which of my rules are in force", what a transfer must pass, what judges a change | yes |
| 7 | registry changes and root recorded at commit and in a rebuild; `clause_registry_at` | the account's rules at an earlier block | yes |
| 8 | `getrules` over RPC; `tau-testnet rule active` | the answer over the normal interfaces | yes |
| 9 | `docs/rules_in_force.md` | how to read it | yes |
| 10 | web wallet: the "Rules on an Account" panel (§1) | the answer in the wallet, for one's own account and for the other side of a payment | yes |

Out of scope: a proof for a light client (it would need a committed root of the journal, a consensus change); rules still in the mempool; an index of transactions by sender.

### 11. Limits the answer states

- `status`, `owns` and `displaced_by` are read from the engine's text; `implied` is the engine's verdict on the formula. Neither says what the evaluator does at one step (§3).
- `implied: null` is not a verdict. Its reason says whether the engine gave none, gave none in time, or was not asked in this answer.
- A rule kept inside an alternative is recognised when its conjunct appears there as the engine printed it before. If the engine rewrites it inside the alternative, the rule reads `displaced`; its `implied` is unaffected.
- `not_taken` is found by aligning a block's rule transactions with that block's journal entries, so it covers the blocks in which at least one rule was taken. It gives no reason, and does not say whether the engine was asked: the committed journal holds no entry either way. A rule refused at admission never reaches a block and is not listed.
- The registry at an earlier block exists from the first commit that recorded it (§6). Rule-change requests are tip only (§4).
- The answer is the state after a block, not between two transactions of it.
- The answer is computed by the node from committed history. Every node with the same chain gives the same text and statuses, and the same verdict where it has one, but it is not proven to a light client.

### 12. The three questions of the earlier text, decided

1. **The registry at an earlier block is recorded at commit**, as §4 says: one derived record in the commit transaction, isolated by a savepoint, never read by consensus. The alternative, tip only, would leave "the account's rules at the block of a payment" unanswerable.
2. **A rule is tied to its transaction by alignment with its block.** The journal entry does not carry the transaction hash, so nothing the apply path records changes. The price is stated: `ambiguous` for two equal texts with one entry, and no word on whether the engine was asked about a rejected rule (§11).
3. **The hold of #207 is not widened.** During a rebuild the view returns the answers it already computed for the last committed head, for the 64 accounts asked most recently, and `VIEW_UNAVAILABLE` with the reason for anything else: an account that had not asked waits for the rebuild to end. Keeping the head's commit record and journal slice in the hold would change what a rebuild deletes, and that is main's recovery path, not the view's to alter.

### What changed since the text of 9 Dec

- **On main `e01457b` and tau-lang v0.8.6.** Main's unit suite and its real-Tau list pass on the merged tree (§9). The earlier text was on `569b09d` and engine `6ea436e8`.
- **New: the engine's verdict per rule** (`implied`, `enforced`, §3), with its bounds, and the case that shows a status alone is not enough: a rule that reads `in_force` and is not implied.
- **New: policy parts** in the account view (§4), now on main, and how both sides of a payment read them (§1).
- **Changed: the reads.** The slice was read whole under the db lock on every call; it is now link-checked as a stream in bounded holds, and the point reached is remembered (§2). A replay is kept by its last rule entry, so a block of transfers costs no replay. The commit record was found by a scan of one row per block (13 ms at 100,000 blocks) and an orphan by a walk from the head; both are lookups now. At the tip the registry was read whole; the account's rows are read by key.
- **Added:** the client command (§1); persistent state with measured sizes (§6); dependencies (§7); costs as functions (§8); the named test plan (§9); the web wallet's panel (§1, §10); the bound on rule entries and on the answers held for a rebuild (§8, §6).
- **Decided:** the three questions (§12).
