# Bounty 02: the build, commit by commit

The order the view would land in after approval, each commit with what it makes
answerable and what tests it. The prototype on `feat/rules-view-main` holds the
code and the tests for every commit. Read-cost commits come with the view (2
and 3), not after it. Nothing on the apply path changes in any of them; commit 7
writes one derived record inside the commit transaction, under a savepoint.

| # | Commit | Makes answerable | Tests |
|---|---|---|---|
| 1 | Worker ops `spec` and `valid` (`tau_speculation_worker`, `SpeculationSession.spec` / `.valid`, `WorkerSession.current_spec` / `.valid`) | what spec a worker runs; whether a formula is valid on the engine | native: read after each rule; verdicts on the pin |
| 2 | `db.committed_view_at`, `db.journal_rows`, `db.journal_link_at`, `db.journal_revisions_through`, two indexes on `tau_journal_v1`, one on `block_commits_v1(tip)` | a block's commit record and the bounds of its journal slice, by key, in one lock; the rows in bounded runs | unit: canonical, orphan, unknown, no record, hash and height, empty block, rebuild, a bounded run, no table scan in any plan |
| 3 | `rules_view`: the link check as a stream with a remembered point; verified replay in a separate worker, canonical representation, rules-only with full replay on any failed check; a replay kept by its last rule entry; bounds | the canonical text the engine runs at any canonical block; `NOT_CANONICAL`, `VIEW_UNAVAILABLE` | unit: stream, remembered point, altered step, rebuilt journal, bounds, steps-only block, spec revision mismatch; native: rules-only equals full; the rule entries alone equal the slice; changed fingerprint, wrong `spec_revision`, wrong head, broken link refused |
| 4 | Per-unit owner, alternatives, per-rule `status`, `owns`, `kept_inside`, `displaced_by` | partial replacement, also under a guard | native: A, B, B again, A again; a guard; a ternary |
| 5 | `implied` and `enforced`: the engine's verdict on `(running spec) -> (rule)`, asked in the replay's worker, bounded and kept by spec and rule | whether what a rule asked still holds, whatever became of its conjuncts | unit: the question, the bounds, the retry window; native: implied after displacement, a shared conjunct, an alternative, a resend, no verdict in time |
| 6 | Sender and transaction of each rule by alignment with its block, `not_taken`; account view with R0, the authority chain and the policy parts (`db.account_rule_clauses`, `db.account_rule_change_requests`: by key) | "which of my rules are in force", what judges a change, what a transfer must pass | unit: attribution, unmatched, ambiguous, chain and judge, policy parts, the tip read by key; node path: another builder's block |
| 7 | `db._record_clause_history` at commit and per replayed block in a rebuild, `db.clause_registry_at`, the fold checked against the recorded root | the account's rules at an earlier block | unit: fold, forged change, injected fault, rebuild; e2e after a reorganisation |
| 8 | `getrules [<address>\|all] [<block>] [full]` over RPC, in `_EXPENSIVE_COMMANDS`; `tau-testnet rule active` | the answer over the normal interfaces | unit: arguments and codes; CLI test; e2e on two nodes; scale by transactions |
| 9 | `docs/rules_in_force.md` | how to read it | none |
| 10 | Web wallet: the "Rules on an Account" panel (`rulesViewCommand`, `rulesViewSummary`, `renderRulesView`) and a button by the recipient field | the answer in the wallet, for one's own account and the other side of a payment | `tests/test_web_wallet_rules_view.py` (node, on two answers from live nodes); e2e: the wallet's code reads the live answers |
