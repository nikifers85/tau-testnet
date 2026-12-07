# The rules in force (`getrules`)

```
getrules [<address>|all] [<block_hash>|<height>] [full]
```

Answers what the engine runs after a canonical block and what became of every
rule: defaults are every rule, the canonical tip, and the rules-only replay.
With an address, the per-rule list is narrowed to the rules that account sent,
and its own rules outside the shared spec (o5 policy, authority chain) are added.

## How the answer is computed

1. **One read, by key.** Under the db lock: the block's `block_commits_v1`
   record, and the committed journal from the last RESET at or before the
   record's `journal_head` to that head. A commit record exists only for a block
   on the canonical chain (a reorganisation deletes every record and rebuilds),
   so nothing walks the chain while the lock is held.
2. **Hash links** of that slice are checked up to `journal_head`.
3. **Replay in a separate worker** at the program baseline, in the canonical
   representation: the block's stored plan with every interned stream made
   plain, so the engine prints full-width text and no node's id allocation
   enters the answer. Each replayed entry's semantic result fingerprint is
   compared with the committed one, and the replayed `spec_revision` with the
   commit record's. After every rule, and every unit a RESET re-applies, the
   worker's `current_spec()` is read.
4. The worker is disposed. The live evaluator is never queried and no stored
   text is reported as the answer.

**Rules only, by default.** Only RESET and REVISION entries are replayed. Main
refuses any rule text that reads another step, so the spec a rule leaves does
not depend on the steps between rules. The check that guards this: every
replayed revision must reproduce its committed fingerprint, and the final
`spec_revision` must equal the committed one (a step that changed the spec
would have advanced it). If either fails, every entry is replayed instead.
`full` asks for that replay directly; the e2e compares the two.

The replay is cached by journal head, sequence and the head entry's block. One
replay runs at a time, and the command is in `_EXPENSIVE_COMMANDS`.

## Fields

- `block_hash`, `height`, `head_height`, `journal_head`, `journal_sequence`.
- `verified`: the replay mode, the entries replayed, and what was checked.
- `running_spec`: `text` (canonical), `text_sha256`, `spec_revision` and
  `time_point` (the block's commit record), `mode`, `replayed_entries`,
  `replay_seconds`, `replay_started_at_reset`.
- `units`: each top-level conjunct of the text, with `owner_seq` (the journal
  entry after which it last appeared; 0 for the program baseline) and, for a
  unit a RESET re-applied, `reinitialized_from`.
- `revisions`: every REVISION up to the block, with
  - `origin`: `genesis`, `transaction` or `governance_activation`;
  - `submitter`, `tx_hash`, `tx_index`, `attribution`: the transaction that
    carried the rule, found by position in its canonical block (the k-th
    shared-spec rule of the block is the k-th REVISION the journal records for
    it; the texts must also be equal, else `unmatched`);
  - `outcome`: the engine's;
  - `status`, `owns`, `displaced_by`;
  and every RESET with `reinitialized_from`.
- `registry` (with an address): `chain` lists R0 (the o5 policy) to R(top), each
  with body, sha256 and `judged_by` (`R(min(level + 1, top))`, or nothing when
  the account has no authority rule), plus the account's rule-change requests.
- `limits`: what the answer does not establish.

`status` is read from the spec the engine runs, not from the outcome:

| status | meaning |
|---|---|
| `in_force` | the rule still owns every conjunct it introduced |
| `partially_displaced` | it owns some; `displaced_by` names the rules that removed the others |
| `displaced` | it owns none |
| `no_change` | it introduced no conjunct (a resend; the engine still reports `ACCEPTED_CHANGED`) |
| `reinitialized` | it precedes the last RESET, whose units are listed |

## Errors

`NOT_FOUND` (unknown block), `NOT_CANONICAL` (a block off the canonical chain),
`VIEW_UNAVAILABLE` (no commit record, e.g. while the journal is rebuilt; a
replay that fails or diverges; the journal changed during the read).

## Limits

- A conjunct is a top-level conjunct as the engine prints it. If the engine
  merges two rules into one conjunct, the later rule owns it.
- A rule the engine refuses never reaches a canonical block (admission refuses
  it; a refusal at apply rejects the block), so there is nothing canonical to
  list. Admission and `gettxstatus` report it, node-locally.
- The clause registry is committed state but stored for the tip only, so the
  `registry` part is answered at the tip and says so for an earlier block.
- The answer is computed by the node from committed history. It is the same on
  every node that holds the same chain, but it is not proven to a light client.

## Tests

- `tests/test_rules_view.py` (no engine): conjuncts, status, canonical plan,
  attribution, registry chain, the storage read, the command.
- `tests/test_rules_view_native.py` (real engine): rules-only equals full
  replay, canonical text, ownership, refusals of a changed fingerprint, a wrong
  `spec_revision`, a wrong head and a broken link.
- `scripts/e2e_rules_at_block.py` (two nodes, real engine): earlier blocks,
  sender and transaction, account view, restart, follower, reorganisation over
  p2p, a resend, a refused rule, a governance activation.
- `scripts/scale_rules_at_block.py`: cost as the journal grows.
