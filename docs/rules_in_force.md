# The rules in force (`getrules`)

`getrules [block_hash|height]` (default: the canonical tip) answers what the
engine runs after a canonical block, and what each rule became.

## How the answer is computed

1. Under the db lock, read by key: the block's `block_commits_v1` record and
   the committed journal from the last RESET at or before the record's
   `journal_head` to that head. A record exists only for a canonical block (a
   reorganisation deletes every record and rebuilds), so the chain is not walked.
2. Check the slice's hash links up to `journal_head`.
3. Replay the slice in a fresh worker process at the program baseline, under
   the representation plan stored with the commit, comparing every entry's
   semantic result fingerprint with the committed one. After each rule (and each
   unit a RESET re-applies) read the engine's `current_spec()`.
4. The replayed `spec_revision` must equal the commit record's. The worker is
   disposed. The live evaluator is never queried and no stored text is read.

By default only the RESET and REVISION entries are replayed: main refuses any
rule text that reads another step, so the spec a rule leaves does not depend on
the steps between rules, and every replayed revision is still checked against
its committed fingerprint. If that check ever fails, the full replay (every
entry) runs instead. The cost of a first answer is therefore bounded by the
rule budget, not by the length of the chain (`docs/evidence/rules_at_block_scale.md`).

Answers are cached by `journal_head`. One replay runs at a time.

## Fields

- `running_spec`: `text` (the engine's runtime representation), `text_sha256`, `mode` (`rules_only` or `full`),
  `spec_revision`, `time_point`, `replayed_entries`, `replay_seconds`,
  `replay_started_at_reset`.
- `units`: each top-level conjunct of `running_spec.text`, with `owner_seq`
  (the journal entry after which it appeared; 0 for the program baseline) and,
  for a unit a RESET re-applied, `reinitialized_from` (the unit text).
- `revisions`: every journal REVISION up to the block, with `block_hash`,
  `outcome` (the engine's), `status` and `owns`; and every RESET with
  `reinitialized_from`.

`status` is read from the spec the engine runs, not from the outcome:

| status | meaning |
|---|---|
| `in_force` | every conjunct the rule introduced is still owned by it |
| `partially_displaced` | some are, some were replaced by a later rule |
| `displaced` | none are |
| `no_change` | the rule introduced no conjunct (e.g. a resend; the engine may still report ACCEPTED_CHANGED) |
| `reinitialized` | the rule precedes the last RESET; see the RESET's units |

A rule the engine refuses is rejected at admission or dropped at apply, so it
never reaches a canonical block or the journal (`gettxstatus` reports it).

## Errors

`NOT_FOUND` (unknown block), `NOT_CANONICAL` (a block off the canonical chain),
`VIEW_UNAVAILABLE` (no commit record, e.g. while the journal is rebuilt, or the
replay failed or diverged). There is no fallback to stored text.

## Evidence

`scripts/e2e_rules_at_block.py` on two nodes with the pinned engine:
earlier blocks, restart, follower, reorganisation over p2p, a resend, a refused
rule, and a governance activation. Run log in `docs/evidence/`.
