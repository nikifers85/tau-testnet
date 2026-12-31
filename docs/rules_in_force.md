# The rules in force (`getrules`)

```
getrules [<address>|all] [<block_hash>|<height>] [full]
tau-testnet rule active [<address>] [--key NAME] [--block <hash|height>] [--full]
```

Answers what the engine runs after a canonical block and what became of every
rule. Defaults: every rule, the canonical tip, the rules-only replay. With an
address, the per-rule list is narrowed to the rules that account sent, and its
own rules outside the shared spec (policy parts, authority chains, escape delays) are added.

The command is read-only and is listed in `_EXPENSIVE_COMMANDS`. Any node gives
the same text and statuses for the same block; a verdict is the engine's, so
two nodes that both have one have the same one.

## In the web wallet

The panel "Rules on an Account" sends `getrules <account> [<block>]` for the
wallet's own account (button "My account") or any other, and shows:

- what a transfer from the account must pass: the shared rules (collapsed, with
  their revision) and each policy part, and that every part must allow it;
- who can change the policy: for each part, each authority rule and the empty
  parts, who must approve a change and after how many blocks it runs without them;
- each rule the account sent, with the node's verdict as one word (Enforced,
  Partly enforced, Not enforced, Unknown), what became of it, and the
  transactions that replaced it;
- rule transactions in a block that the network did not take;
- what the answer does not establish.

The button "Rules on this account" by the recipient field opens the same panel
on the other side of a payment. The wallet shows the node's answer as text and
works nothing out itself.

## How the answer is computed

1. **One read, by key.** Under the db lock: the block's `block_commits_v1`
   record, through an index on the block's hash, and the bounds of its journal
   slice, from the last RESET at or before the record's `journal_head` to that
   head. A commit record exists only for a block on the canonical chain (a
   reorganisation deletes every record and rebuilds), so nothing walks the
   chain and the hold does not grow with the chain or the journal. A block
   without a record is off the canonical chain when another block holds its
   height with a record, and not committed when none does.
2. **Hash links, as a stream.** The slice is read `TAU_RULES_VIEW_LINK_CHUNK`
   rows (5000) per hold of the db lock. Each entry must follow the one before
   it and carry the digest of its own content, up to `journal_head`. Nothing of
   a step is kept. The entry reached is remembered with its link; the link is
   read back before it is used again, so a rebuilt journal is checked from its
   start, and a later answer checks only the entries added since.
3. **Replay in a separate worker** at the program baseline, in the canonical
   representation: the block's stored plan with every interned stream made
   plain, so the engine prints full-width text and no node's id allocation
   enters the answer. Each replayed entry's semantic result fingerprint is
   compared with the committed one, and the replayed `spec_revision` with the
   commit record's. After every rule, and every unit a RESET re-applies, the
   worker's `current_spec()` is read.
4. **The engine's verdict per rule.** In the same worker, for every rule of the
   slice: is `(running spec) -> (rule as sent)` valid? The worker is then
   disposed. The live evaluator is never queried and no stored text is reported
   as the answer.

**Rules only, by default.** Only RESET and REVISION entries are replayed. Main
refuses any rule text that reads another step, so the spec a rule leaves does
not depend on the steps between rules. The check that guards this: every
replayed revision must reproduce its committed fingerprint, and the final
`spec_revision` must equal the committed one (a step that changed the spec
would have advanced it). If either fails, every entry is replayed instead.
`full` asks for that replay directly; the e2e compares the two.

**What is kept.** A rules-only replay is decided by the rule entries alone, so
it is kept by the last of them. A block that added steps and no rule is
answered from the replay already made, once its links are checked and its
commit record carries the spec revision that replay reached; if it carries
another, every entry is replayed. A replay of every entry is kept by the head
it ran to. One replay runs at a time.

## Fields

- `block_hash`, `height`, `head_height`, `journal_head`, `journal_sequence`.
- `verified`: the replay mode, the entries replayed, what was checked, and
  `links` (entries link-checked for this answer, and the seconds it took).
- `cached`: the replay was already made; `held`: the answer kept for a rebuild.
- `running_spec`: `text` (canonical), `text_sha256`, `spec_revision` and
  `time_point` (the block's commit record), `mode`, `replayed_entries`,
  `replay_seconds`, `implied_questions`, `implied_seconds`,
  `replay_started_at_reset`.
- `units`: each top-level conjunct of the text, with `owner_seq` (the journal
  entry after which it last appeared; 0 for the program baseline) and, for a
  unit a RESET re-applied, `reinitialized_from`.
- `revisions`: every REVISION up to the block, with
  - `origin`: `genesis`, `transaction` or `governance_activation`;
  - `submitter`, `tx_hash`, `tx_index`, `attribution`: the transaction that
    carried the rule, found by aligning the block's rule transactions with the
    journal entries of that block, in order and text for text (`unmatched` when
    none carries it, `ambiguous` when two equal texts cannot be told apart);
  - `outcome`: the engine's;
  - `status`, `owns`, `kept_inside` (conjuncts the engine keeps for the rule
    inside an alternative of a later, guarded rule), `displaced_by`;
  - `implied`: `{"value": true | false | null, "reason"?}`, the engine's
    verdict on the running spec implying the rule as sent;
  - `enforced`: `yes`, `in_part`, `no` or `unknown` (below);
  and every RESET with `reinitialized_from`.
- `not_taken`: rule transactions in canonical blocks with no journal entry
  (apply rejected them), with hash, sender, `implied` and `enforced`.
- `registry` (with an address), the account's own rules:
  - `policy_parts`: each registered part (1 to 8) with stream, body, sha256 and
    `change`;
  - `authority_chains`: the account-wide chain (`chain` 0) and one per part that
    has one, each rule with level, name, body, sha256 and `change`;
  - `change`: what a change to that rule needs. `needs` is `approval` (every
    rule in `judged_by` must allow it), `wait` (nothing judges it; it runs after
    the delay and can be cancelled) or `immediate` (the account has no authority
    rule); `releases_after_blocks` is when it runs without approvals, `"never"`,
    or null when it runs at once. Both come from main's own
    `sender_policy.rule_change_judges` and `escape_delay`, given the registry at
    the block asked for;
  - `empty_parts`: the parts with neither a rule nor a chain, and what filling
    one needs;
  - `comparisons`: comparisons used by the parts, and the account's limit;
  - `transfer_passes_when`; `root` (at the tip, the registry root recorded when
    the head was committed); the account's rule-change requests, each with its
    `part` or its `chain` (tip only). At the tip the account's rows are read by
    key.
- `limits`: what the answer does not establish.

`status` is read from the spec the engine runs, not from the outcome:

| status | meaning |
|---|---|
| `in_force` | the rule still owns every conjunct it introduced |
| `partially_displaced` | it owns some, or the engine keeps one inside an alternative; `displaced_by` names the rules that removed the others |
| `displaced` | it owns none |
| `no_change` | it introduced no conjunct (a resend; the engine still reports `ACCEPTED_CHANGED`) |
| `refused` | a journal entry that carries a rejected revision; a node's committed journal has none (a rejected rule transaction leaves no entry and is under `not_taken`) |
| `reinitialized` | it precedes the last RESET, whose units are listed |

`status` says what became of the conjuncts a rule added. `implied` says whether
the spec still implies what the rule asked. They differ in both directions:

- after `o31 > 3` and `o31 < 10`, the rule `o31 = 5` leaves only `o31 = 5`: the
  first two read `displaced` and `implied: true`;
- after `o34 > 3`, the rule `o34 > 3 && o35 = 9` adds `o35 = 9` alone; when
  `o34 = 2` then removes `o34 > 3`, the second rule still reads `in_force` (it
  owns all it added) and `implied: false`.

`enforced` is the one word a wallet can show:

| enforced | when |
|---|---|
| `yes` | the engine says the running spec implies the rule as sent |
| `in_part` | it does not, and the rule still owns a conjunct or the engine keeps one inside an alternative |
| `no` | it does not, and nothing of the rule is left |
| `unknown` | the engine gave no verdict; `implied.reason` says why |

`implied` is said of the formula the engine prints, not of what the evaluator
does at one step: where the spec holds alternatives, a rule that follows from
one of them only reads `implied: false`, with `kept_inside` naming where the
engine keeps it.

## Both sides of a payment

A transfer is checked against the shared spec and against the sender's policy
parts: it passes only if every part allows it. Either side reads the same
conditions from any node: `getrules <sender address>` gives the sender's policy
parts and authority chains beside the shared spec, at the tip or at the block of
the payment. The `sha256` of a part is the `clause_sha256` main reports for it
in `getapprovalslots`, so a counterparty can compare it with the clause it
expects. Within a block, `tx_index` orders a rule against a payment.

## Errors

`NOT_FOUND` (unknown block), `NOT_CANONICAL` (a block off the canonical chain),
`VIEW_UNAVAILABLE` (no commit record, e.g. while the journal is rebuilt; links
that do not verify; a replay that fails or diverges; a bound below; the journal
changed during the read).

## Units

The engine prints `always (c1 && c2 && ...)` and, once a rule under a guard
meets an earlier rule, `always (...) && (always (A) || always (B))`. `&&` binds
tighter than `||`: a text with `||` at its top level is one unit; an
`always (...)` group is opened and split at `&&`. A unit of alternatives lists
them, and a conjunct that leaves the top level but is kept inside an
alternative of a unit added in the same step stays with its owner.

## Bounds and rebuilds

| Setting | Default | Bounds |
|---|---|---|
| `TAU_RULES_VIEW_FULL_MAX` | 1000 | entries a full replay runs; over it `VIEW_UNAVAILABLE`, as a fallback or on request |
| `TAU_RULES_VIEW_RULES_MAX` | 1000 | rule entries since the last RESET a rules-only replay runs |
| `TAU_RULES_VIEW_LINK_CHUNK` | 5000 | journal rows read per hold of the db lock |
| `TAU_RULES_VIEW_IMPLIED_MAX` | 32 | questions one answer asks the engine |
| `TAU_RULES_VIEW_IMPLIED_TIMEOUT` | 5 | seconds one question may take |
| `TAU_RULES_VIEW_IMPLIED_BUDGET` | 10 | seconds all the questions of one answer may take |
| `TAU_RULES_VIEW_IMPLIED_RETRY` | 600 | seconds before a question that got no verdict in time is asked again |

A value that is not a number stops the node with one line that names the
setting, as for main's own `TAU_*` values.

- The engine cannot be stopped, so a question with no verdict in time costs the
  worker that was asked. The text, the units and their owners are read before
  the first question, so the answer stands; the rule reads `implied: null` with
  the reason, and `enforced: unknown`. A later answer asks what an earlier one
  did not. A verdict is kept by the spec and the rule it was given for.
- Kept in memory: 16 replays, 512 verdicts, the rule entries of 4 slices, the
  rule transactions of 1024 blocks.
- The tip is main's last committed head. While a rebuild or a reorganisation
  replays the chain, main keeps the stored records of that head until one
  transaction swaps the replay in, so the view answers as usual. Just after the
  swap, until main names the new head, a question about the old head answers
  `VIEW_UNAVAILABLE` with `retry: true`.
- `journal_head` is the node's own; nodes share the block, the text and
  `spec_revision`.

## Limits

- `status`, `owns` and `displaced_by` are read from the engine's text; `implied`
  is the engine's verdict on the formula. Neither says what the evaluator does
  at one step.
- A rule kept inside an alternative is recognised when its conjunct appears
  there as printed before.
- `not_taken` is found by aligning a block's rule transactions with the journal
  entries of that block, so it covers the blocks in which at least one rule was
  taken. It gives no reason and does not say whether the engine was asked. A
  rule refused at admission never reaches a block and is not listed.
- `registry` at an earlier block is folded from the changes recorded at each
  commit (`rule_clause_changes_v1`) and checked against the root recorded for
  that block (`rule_clause_roots_v1`); if the check fails, or a commit could not
  record its changes, it says it is not available. The record is written under
  a savepoint, so a fault in it never changes a commit. Rule-change requests
  are listed at the tip only.
- The answer is per block: it is the state after the block's last transaction.
- Computed by the node from committed history; not proven to a light client.

## Tests

- `tests/test_rules_view.py` (no engine): conjuncts, status, canonical plan,
  attribution, each part and chain with its judges and delay, the storage read, the link
  check as a stream, the replay kept by its rule entries, the bounds of the
  questions, the registry history, the command.
- `tests/test_rules_view_native.py` (real engine): rules-only equals full
  replay, the rule entries alone equal the whole slice, canonical text,
  ownership, the engine's verdict per rule, a question with no verdict in time,
  refusals of a changed fingerprint, a wrong `spec_revision`, a wrong head and a
  broken link.
- `tests/test_rules_view_node_native.py` (the node's own block path, real
  engine): another builder's block with rejected rule transactions; a query in
  the middle of a rebuild.
- `tests/test_cli_rule.py`: `tau-testnet rule active`.
- `tests/test_web_wallet_rules_view.py`: the wallet's panel, run in node on two
  answers the live nodes gave.
- `scripts/e2e_rules_at_block.py` (two nodes, real engine): earlier blocks,
  the registry at an earlier block, policy parts, authority chains per part
  against main's own RPCs, the engine's verdict,
  sender and transaction, account view, restart, follower, reorganisation over
  p2p, a resend, a refused rule, a governance activation, a block of steps only.
- `scripts/scale_rules_at_block.py`: cost as the journal grows, and after a
  restart.
