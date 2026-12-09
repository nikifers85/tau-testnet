# Bounty 02: the build, commit by commit

The order the view would land in after approval, each commit with what it makes
answerable and what tests it. The prototype on `feat/rules-view-main` holds the
code and the tests for all of them. Read-cost commits come with the view (2 and
3), not after it. Nothing on the apply path changes in any of them; commit 6 writes one record inside the commit transaction, under a savepoint.

| # | Commit | Makes answerable | Tests |
|---|---|---|---|
| 1 | Worker `spec` op (`tau_speculation_worker`, `SpeculationSession.spec`, `WorkerSession.current_spec`) | what spec a worker runs | native: read after each rule |
| 2 | `db.committed_view_at`, `db.journal_revisions_through`, two indexes on `tau_journal_v1` | a block's commit record and journal slice, by key, in one lock; the slice starts at the last RESET | unit: canonical, orphan, unknown, no record, hash and height, empty block, rebuild |
| 3 | `rules_view`: verified replay in a separate worker, canonical representation, rules-only with full replay on any failed check, cache | the canonical text the engine runs at any canonical block; `NOT_CANONICAL`, `VIEW_UNAVAILABLE` | native: rules-only equals full; changed fingerprint, wrong `spec_revision`, wrong head, broken link refused |
| 4 | Per-unit owner, per-rule `status`, `owns`, `displaced_by` | partial replacement | native: A, B, B again, A again |
| 5 | Sender and transaction of each rule by block position; account view with R0 and the authority chain | "which of my rules are in force", and what judges a change | unit: attribution, unmatched block, chain and judge |
| 6 | `db._record_clause_history` at commit and per replayed block in a rebuild, `db.clause_registry_at`, the fold checked against the recorded root | the account's rules at an earlier block | unit: fold, forged change, injected fault, rebuild; e2e after a reorganisation |
| 7 | `getrules [<address>\|all] [<block>] [full]` over RPC and CLI, in `_EXPENSIVE_COMMANDS` | the answer over the normal interface | e2e on two nodes; scale by transactions |
| 8 | `docs/rules_in_force.md` | how to read it | none |
