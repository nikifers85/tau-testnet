## Bounty 02: the design as it stands, in one text

This is the one text I ask you to review. It replaces my posts here since 27 Nov (the amendment of 2 Dec and the three follow-ups of 4 Dec), which stay below as history. Rewritten in place on 7 Dec and edited twice on 9 Dec; what each edit changed is listed at the end, and the earlier wording is in the edit history. No pull request is open and none will be before approval. A prototype on my fork runs everything described here, so that each claim can be reproduced: [`feat/rules-view-main`](https://github.com/nikifers85/tau-testnet/tree/feat/rules-view-main) at `EVIDENCE_HASH`, on main `569b09d`, engine tau-lang `6ea436e8`.

### The criteria of 27 Nov, and where this text answers them

- **Actual effective rules.** The answer is the specification the engine runs after a block, read from an engine, with every rule the journal holds and what became of it: in force, partly replaced, replaced, changed nothing, or re-initialized by a governance activation (§3). A rule transaction that sits in a canonical block and was rejected is listed too (§3).
- **Authoritative results.** Nothing stored is reported as the answer. The committed journal is replayed into a separate worker and every replayed entry must reproduce its committed fingerprint (§2).
- **Useful answers.** By account, at any canonical block, with the status of each rule, the transaction that replaced part of it, and the limits of the answer (§1, §3, §6).

### The five points of the review of 2 Dec

| Point | Answer |
|---|---|
| An answer at an earlier block | `getrules … <block_hash\|height>`: the journal as it stood at that block's commit record (§2). |
| The authority rules now on main | With an address: R0 to R(top), and the rule that judges a change to each level, at the tip and at an earlier block (§4). |
| During a rebuild and after a reorganisation | No commit record: `VIEW_UNAVAILABLE`. An orphaned block: `NOT_CANONICAL`. Never stored text (§5). |
| What `live_check` compares | It is removed. No text is compared. The check is the semantic result fingerprint of each replayed entry, and `spec_revision`, against what was committed (§2). |
| Numbers on the pin | Everything below is measured on `6ea436e8` (§7). |

### 1. Interface

```
getrules [<address>|all] [<block_hash>|<height>] [full]
```

Read-only, over the normal RPC, listed in `_EXPENSIVE_COMMANDS`. Defaults: every rule, the canonical tip. It returns:

- `block_hash`, `height`, `journal_head`, `journal_sequence`, and `verified` (what was replayed and checked). `journal_head` is this node's: a link takes in the node's own allocation context, so two nodes can name different heads for one text. What nodes share is the block, the text and `spec_revision`;
- `running_spec`: the canonical text the engine runs, its sha256, and the `spec_revision` and `time_point` of the block's commit record;
- `units`: each top-level conjunct of that text and the journal entry that owns it;
- `revisions`: every rule in the journal up to the block, with its origin (genesis, transaction, governance activation), sender, transaction hash, the engine's outcome, `status`, `owns`, `kept_inside` and `displaced_by`; and every RESET with the units it re-initialized from;
- `not_taken`: rule transactions in canonical blocks that have no journal entry (§3);
- `registry` (with an address): the account's own rules outside the shared spec, at the block asked for (§4);
- `limits` (§6).

### 2. Where the answer comes from

1. **One read, by key.** Under the db lock: the block's `block_commits_v1` record, and the committed journal from the last RESET at or before that record's `journal_head` to that head. A reorganisation rebuilds from genesis and `reset_committed_journal` deletes every record first, so a record exists only for a canonical block. A block is therefore found by key, and nothing walks the chain while the lock is held.
2. **Hash links** of the slice are checked up to `journal_head`.
3. **Replay in a separate worker**, at the program baseline, never the node's evaluator. Each replayed entry's semantic result fingerprint is compared with the committed one (`tau_journal.compare`), and the replayed `spec_revision` with the commit record's. A divergence is an error, not an answer.
4. **Canonical text.** The worker replays under the block's stored representation plan with every interned stream made plain. Nothing is interned, so the engine prints full-width text (`i3[t]:bv[384]`, not `bv[8]`) and no node's id allocation enters the answer. The fingerprints are representation-independent, and they verify under this plan.
5. **Rules only, by default.** Only RESET and REVISION entries are replayed. The basis is the one you noted on #144: main refuses any rule text, user or governance, that reads another step, so the spec a rule leaves does not depend on the steps between rules. Two checks guard it: each replayed revision must reproduce its committed fingerprint, and the final `spec_revision` must equal the committed one (a step that had changed the spec would have advanced it). If either fails, every entry is replayed instead. `full` asks for that replay directly, and the tests compare the two. The full replay grows with transactions (§7), so it is bounded: over 1,000 entries since the last RESET (about 15 s at the measured 14 ms an entry) it is not run, as a fallback or on request, and the call answers `VIEW_UNAVAILABLE` with that reason.

The shared rule budget on main admits 10 accumulating user rules, so the entries replayed since the last RESET are bounded by that budget and by the governance revisions, not by the length of the chain (§7).

### 3. A status per rule, from the engine

After every rule, and after every unit a RESET re-applies, the replay reads the worker's `current_spec()`. Each unit of the final text is owned by the journal entry after which it last appeared. Ownership is decided by journal position; a rule's text is never matched against the spec.

| Status | Meaning |
|---|---|
| `in_force` | the rule still owns every conjunct it introduced |
| `partially_displaced` | it owns some; `displaced_by` names the transactions whose rules removed the others |
| `displaced` | it owns none |
| `no_change` | it introduced no conjunct |
| `reinitialized` | it precedes the last RESET; the RESET lists the units the evaluator was rebuilt from, and each conjunct names its unit |

The status is read from the spec, not from the outcome. A rule sent again when it is already in force is recorded by the engine as `ACCEPTED_CHANGED`, with `spec_revision` advancing, and the spec text is unchanged: its status is `no_change`.

**What the engine prints, and what each rule reads.** Measured on the pin, each case a test:

| Rules, in order | The engine's text | Reads |
|---|---|---|
| `o31 > 3`, then `o31 < 10` | two conjuncts, `{ 3 } < o31` and `o31 < { 10 }` | both `in_force`, each owns its own |
| then `o31 = 5` | only `o31 = { 5 }`: the engine drops the two it implies | the first two `displaced` by the third, although what they asked still holds |
| then `o31 = 20` | only `o31 = { 20 }` | `o31 = 5` is `displaced` |
| `o26 = 7`, then `i1 > 5 -> o26 = 3` | `always (…) && (always (o26 = { 7 } && { 5 } !< i1) \|\| always (o26 = { 3 } \|\| { 5 } !< i1))` | the later rule owns the unit of alternatives; the earlier one is `partially_displaced`, with `kept_inside` naming its conjunct in the first alternative, because the engine still applies it where the guard is off |
| `i1 > 5 ? o32 = 1 : o32 = 2`, then `i2 > 8 -> o32 = 4` | the first rule's two conjuncts inside the first alternative | the first `partially_displaced`, both conjuncts `kept_inside`; the second `in_force` |
| `o29 = 4 && o29 = 5` | unchanged | the engine refuses it (`REJECTED_NOT_ROUTED`); on a node it leaves no journal entry and is listed under `not_taken` |

So the units are read from the shape the engine prints: `&&` binds tighter than `||`, a group `always (…)` is opened, and `always (A) || always (B)` is one unit whose alternatives are listed. A conjunct that leaves the top level but is kept inside an alternative of a unit added in the same step stays with its owner.

**Who sent a rule.** The journal does not hold a sender. Each rule is tied to its transaction from the canonical block alone: a block's transactions whose operation 0 is a shared-spec rule are aligned, in order and text for text, with the REVISIONs the journal records for that block. An entry with no transaction is `unmatched`, not guessed.

**A rule transaction in a block that was rejected.** Apply rejects a transaction and goes on, so a block of another builder can carry a rule transaction that was rejected. Measured on the node's own block path with the real engine (`tests/test_rules_view_node_native.py`): the committed journal has no entry for it, whether the engine was asked and refused (`o29 = 4 && o29 = 5`) or it was rejected before the engine was asked (a wrong sequence). So the journal does not tell the two apart, and neither does this view. The alignment leaves that transaction over, and it is listed under `not_taken` with its hash and sender; the reason is in `gettxstatus`, node-locally. If the same text appears twice in the block with one entry, which one the engine took cannot be told from the block: both are marked `ambiguous`. A status `refused` exists in the code only for a journal that does carry a rejected revision (a worker's own journal does); no committed journal I produced on the node path has one.

**After a governance activation.** Main re-initializes the evaluator from the stored units, each text once, in first-sent order. The replay starts at that RESET and re-applies those units one by one. So after A, B, A and an activation, the answer is what the engine runs (A, B: B's part in force again), the earlier revisions are `reinitialized`, and the block before the activation still answers A.

### 4. The account's own rules

Authority rules and the o5 policy never enter the shared spec, so they are reported separately, from the committed clause registry: R0 (the o5 policy at index 5) and R1 to R4 (at `0xFFFFFFFF − (L − 1)`), each with body and sha256, and the rule that judges a change to that level, `R(min(level + 1, top))`, or nothing when the account has no authority rule. The account's rule-change requests are listed with their state; `failure_reason` is labelled node-local, as `docs/approvals.md` says.

**At an earlier block.** The clause registry is committed (its root is in the state hash) and main stores it for the tip only. For an earlier block the answer is folded from a record written at commit, and checked:

- At each commit, in the same database transaction, the keys of the registry that changed in that block are written (`rule_clause_changes_v1`: block, account, stream, new body or removal) together with the registry root of that block (`rule_clause_roots_v1`). The plan of changes is the one main already computes to write the registry; nothing is derived from transactions.
- A query folds those changes up to the block, recomputes the root with main's own `ClauseRegistry`, and compares it with the root recorded for that block. If they differ, or no root was recorded, the part answers that it is not available, with the reason. It never answers from an unchecked fold.
- **This is the one change on the commit path**, and it is isolated: the record is written under a savepoint; on any fault the savepoint is rolled back, the height is noted as a gap, and the commit goes on unchanged. Blocks from a gap onwards answer "not available". A test injects the fault and checks that the state committed is the same.
- A rebuild from genesis commits the journal block by block but the registry once, at the end. The rebuild loop therefore records each replayed block's changes itself; after a reorganisation the history is that of the new branch (checked on two live nodes, §7). `reset_committed_journal` empties it with the journal.
- Rule-change requests are listed at the tip only: main keeps their current state, not their state at a block.

Cost: one row per changed clause per block; in a rebuild, a comparison of the registry's keys per replayed block.

### 5. Rebuild and reorganisation

- **During a rebuild** main answers its reads for the last committed head (#207). The tip of the view is that same head (`get_committed_head_hash`). The journal and the commit records are deleted while the rebuild runs, so nothing can be replayed; the view returns the answer it last computed for that head, marked `held`. A head it never answered, and any earlier block, answer `VIEW_UNAVAILABLE` until re-committed. It never replays a half-rebuilt journal.
- **A block off the canonical chain** answers `NOT_CANONICAL`.
- **If the journal is rebuilt between the two reads** of one call, the second read no longer finds the head the first one saw, and the call answers `VIEW_UNAVAILABLE`.
- **The view's worker** is its own process, spawned for the replay and disposed after it. The state of the authority's worker (`UNINITIALIZED`, `LENT`, `UNAVAILABLE`) does not enter the answer.
- **Cache.** A replay is cached by journal head, sequence and the block of the head entry, because a rebuilt journal can repeat content under new blocks. The per-rule list is read on every call.

### 6. Limits the answer states

- Ownership is read from the engine's text. When the engine takes a rule it can drop conjuncts the new one implies (row 2 of the table in §3). Those rules read `displaced` although what they asked still holds; the text alone does not tell that from being overridden.
- A rule kept inside an alternative is recognised when its conjunct appears there as the engine printed it before. If the engine rewrites it inside the alternative, the rule reads `displaced`.
- `not_taken` gives no reason: the reason for a rejection before the engine is node-local.
- `not_taken` does not say whether the engine was asked: the committed journal holds no entry either way (§3).
- A rule refused at admission never reaches a block and is not listed.
- The registry at an earlier block exists from the first commit that recorded it; a node upgraded on an existing database answers earlier blocks after its next rebuild. Rule-change requests are tip only (§4).
- The answer is computed by the node from committed history. Every node with the same chain gives the same text and statuses, but it is not proven to a light client; that would need a committed root, a consensus change, which is out of scope.

### 7. Evidence, all on `6ea436e8`, all reproducible from the branch

- **Two live nodes, native engine, worker-backed authority: 81 of 81 checks**, after merging main `569b09d` (`scripts/e2e_rules_at_block.py`, [run log](https://github.com/nikifers85/tau-testnet/blob/feat/rules-view-main/docs/evidence/rules_at_block_e2e.txt)).

| Case | Result |
|---|---|
| Tip after `o26=7 && o27=9`, then `o26=3` | runs `o26=3` and `o27=9`; the first rule is `partially_displaced`, owns `o27=9`, and names the second rule's transaction in `displaced_by`; stored `application_rules` still holds `o26=7` |
| Earlier block, by hash and by height | runs `o26=7`; that rule is `in_force` there |
| Sender and transaction | each rule carries the hash of the transaction that sent it and its sender |
| Rules only against every entry | same text at the tip and at an earlier block |
| Account view | the author's two rules; another account's o5 policy as R0, absent from the shared spec |
| Restart; follower synced over p2p | same block, text sha256 and `spec_revision` |
| Reorganisation over p2p | the orphaned block answers `NOT_CANONICAL`; the tip runs the new branch's rule and not the orphaned one; the answer at the common ancestor is unchanged; both nodes agree |
| A resend; a refused rule | `no_change`; refused at admission, nothing changes |
| The registry at an earlier block | another account's R0 at the block that set it, folded and equal to the recorded root, and absent at the block before; the same on the node that reorganised and on the follower |
| A, B, B, A, then a governance activation | `partially_displaced`, `displaced`, `no_change`, `in_force`; after the activation B's part is in force again, the replay starts at the RESET, and the block before it still answers A |

- **On the node's own block path, real engine** (`tests/test_rules_view_node_native.py`, 3, using main's harness of `tests/test_replay_verdict.py`): a block built by another builder with two rejected rule transactions (one the engine refuses, one with a wrong sequence) is applied; the valid rule is `in_force` with its transaction, both rejected ones are under `not_taken`, the journal has no entry for either; rules-only and the full replay agree at that block and the one before; a query from another thread in the middle of a rebuild from genesis gets the answer held for the last committed head, and the same answer after it.
- **Tests.** `tests/test_rules_view_native.py`, 14 on the real engine: rules-only equals the full replay; the text is canonical although the recording worker interned its address streams; the rows of the table in §3; a changed fingerprint, a wrong `spec_revision`, a wrong head and a broken link are each refused. `tests/test_rules_view.py`, 48 without the engine: the storage read, the alignment with a rejected transaction left in the block, the chain and its judges, a lost worker, the fallback and its bound, the held answer during a rebuild, the registry history (fold, a forged change caught by the root, the injected fault, the rebuild), the command. Main's own suite passes with the branch: 6,925 passed.
- **Not run on two live nodes:** the block of another builder (the live builder is main's and does not include a transaction it rejects) and the query during a rebuild. Both now run on the node's block path with the real engine, above.
- **Cost** (`scripts/scale_rules_at_block.py`: one node, 9 rules, then transfers, 3 per block; empty blocks add no journal entry, each transaction adds one):

| Transfers | Journal entries | Rules only: entries, first answer | Every entry (`full`): entries, first answer | Cached |
|---|---|---|---|---|
| 60 | 93 | 15, 0.50 s | 93, 1.47 s | 2 ms |
| 180 | 213 | 15, 0.53 s | 213, 3.04 s | 3 ms |
| 360 | 393 | 15, 0.52 s | 393, 5.39 s | 4 ms |

Both replays give the same text at every checkpoint. A first answer is one worker start plus the rules since the last RESET, about 0.5 s whatever the length of the chain. A repeated answer is a cache read.

- **Build.** tau-lang `6ea436e8` built from source. One local change: cvc5 is the package of the same pinned commit (ea1b484, same flags) reused from an earlier build. This host has no Spot, so `ltlsynt` is a stub; nothing here calls it.

### 8. The build, in order

Nothing on the apply path changes in any commit. Commit 6 writes one record inside the commit transaction, under a savepoint (§4); it can be left out, and the registry part is then tip only.

| # | Commit | Makes answerable |
|---|---|---|
| 1 | worker `spec` op | what spec a worker runs |
| 2 | `committed_view_at`, `journal_revisions_through`, two journal indexes | a block's commit record and journal slice, by key, in one lock |
| 3 | verified replay: separate worker, canonical plan, rules only with full replay on a failed check, cache | the text at any canonical block; `NOT_CANONICAL`; `VIEW_UNAVAILABLE` |
| 4 | owner per unit, alternatives, `status`, `owns`, `kept_inside`, `displaced_by` | partial replacement, also under a guard |
| 5 | sender and transaction by alignment with the block, `not_taken`; the account view with the authority chain | "which of my rules are in force", and what judges a change |
| 6 | registry changes and root recorded at commit and in a rebuild; `clause_registry_at` | the account's rules at an earlier block |
| 7 | `getrules` over RPC and CLI | the answer over the normal interface |
| 8 | `docs/rules_in_force.md` | how to read it |

### Questions

1. The registry at an earlier block is built as §4 says: one record in the commit transaction, isolated by a savepoint. Is that acceptable on the commit path, or should the registry part stay tip only?
2. Is tying a rule to its transaction by alignment with the block acceptable, or should the journal entry carry the transaction hash (a change to what the apply path records)? It would also let the journal say whether the engine was asked about a rejected rule.
3. During a rebuild the view returns only an answer it already computed (tested on the node path, §7). To answer any query for the last committed head, the hold of #207 would also keep that head's commit record and journal slice. Do you want that in the hold?

### What the edits of 9 Dec changed

It follows your reviews of 9 Dec on this issue; none was of this text, but four of their points applied to it.

- **Wrong before:** the text said a refusal at apply rejects the block. Apply rejects the transaction and goes on. §3 now has `refused` and `not_taken`, and the alignment replaces the count by position.
- **Wrong before:** a rule kept by the engine under a later guard read `displaced`. The units are now read from the shape the engine prints, and that rule reads `partially_displaced` with `kept_inside` (§3).
- **Added:** the table of what the engine prints for rules that meet on one output (§3); the bound on the full replay (§2); the answer during a rebuild (§5); that `journal_head` is the node's own (§1).

Second edit, the same day, after running what the first one listed as not run:

- **Wrong before:** the text said a rule the engine refuses at apply leaves a REVISION with the refusal, status `refused`. On the node's block path it leaves no entry: it is under `not_taken`, like a transaction rejected before the engine (§3). The status is out of the table.
- **Added:** the registry at an earlier block, folded and checked against the recorded root (§4); it replaces "tip only" and question 1. The tests on the node's own block path for another builder's block and for a query during a rebuild (§7). Two-node run 81 of 81.
