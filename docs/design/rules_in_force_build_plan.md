# Bounty 02: the build, commit by commit

The order the view would land in after approval, each commit with what it makes
answerable and what tests it. The prototype on `feat/rules-view-main` already
holds the code for 1 to 5. Read-cost commits come with the view (2 and 3), not
after it.

| # | Commit | Makes answerable | Tests |
|---|---|---|---|
| 1 | Worker `spec` op (`tau_speculation_worker`, `SpeculationSession.spec`, `WorkerSession.current_spec`) | nothing by itself: a worker can say what spec it runs | unit: op on a fresh worker; refused on an unusable session |
| 2 | `db.committed_view_at`, `db.journal_revisions_through`, two indexes on `tau_journal_v1` | a block's commit record and its journal slice, by key, in one lock; the slice starts at the last RESET | mock: canonical / orphan / no record / height vs hash; lock time flat in chain length |
| 3 | `rules_view.rules_at`: verified replay of the slice in a separate worker, rules-only with full-replay fallback, cache by `journal_head` | the spec the engine runs at any canonical block; `NOT_CANONICAL`, `VIEW_UNAVAILABLE` | native: tip, earlier block, divergence refused, spec_revision mismatch refused |
| 4 | Per-unit owner and per-rule status from the engine's spec after each rule (`units`, `owns`, `status`) | partial replacement: which rule each conjunct of the running spec comes from; in force / partially displaced / displaced / no change / reinitialized | native: A then B; resend; A, B, B, A; RESET units |
| 5 | `getrules [block]` RPC and CLI, in `_EXPENSIVE_COMMANDS` | the answer over the normal node interface | e2e two nodes: earlier blocks, restart, follower, reorg over p2p, resend, refused rule, governance activation; scale by transactions |
| 6 | `docs/rules_in_force.md` | how to read it | none |

Nothing on the apply path changes in any of them.
