## Bounty 02: amended design against the acceptance criteria

This amends my design for #42 ([original](https://github.com/IDNI/tau-testnet/issues/42#issuecomment-7024436896), [follow-up with the two-node run](https://github.com/IDNI/tau-testnet/issues/42)) point by point against the acceptance criteria posted today. Design only: I will not open a PR until it is approved. The parts already built are on my fork, and the evidence below was measured on them.

### 1. Architecture (no consensus change)

The lookup has three inputs, all read at one tip under the locks a block swap holds:

| Input | Source | Why it is authoritative |
|---|---|---|
| Per-account registry clauses (o5 policy, rule-change guard) | the committed clause registry | exact: `rule_clauses_root` is in the state hash |
| The shared spec the engine runs | **the engine itself**: a throwaway interpreter rebuilt from the committed rule history in journal order, seeded the way the node seeds its own, in a child process (native stream widths are process-global, so the node's interpreter is never touched), read with `current_spec()` | a pure function of committed history: the same bytes on every node, after a restart, and after a replay |
| What each rule transaction did | the apply outcome recorded per transaction (`gettxstatus`: `outcome`, `rule_effects`, engine verdict, `spec_revision`) | computed by every node at apply, and again in replay |

Stored submissions and reconstructed rule text are never reported as the answer. They appear only as provenance, next to what the engine runs.

### 2. Interface

`getactiverules <address | all>` returns, for one tip:

```
chain:   block_hash, height, history_sha256, rule_clauses_root, engine (tau-lang pin + engine profile)
running_spec: text, sha256, spec_revision
live_check: agrees | disagrees | unavailable   # running_spec sha256 vs the node's authoritative evaluator at this tip
registry: o5 clause and guard of the account: body, sha256, since (block, tx)
units:   every shared-spec unit the account submitted, in journal order:
         position (block, tx index), tx_hash, engine_outcome, status, owns[], displaced_by[]
failed:  the account's rule transactions that never took effect, with the reason
limits:  what this answer does not establish (below)
```

`status` is one of `in_force`, `partially_displaced`, `displaced` or `no_change` (the engine accepted the unit but its spec did not change). `owns` lists the fragments of the running spec that this unit is currently responsible for. `displaced_by` names the transactions whose steps removed this unit's other fragments.

`gettxstatus` keeps `confirmed` and adds the apply outcome, as already built: `revision: taken | noop`, `engine_outcome`, and `spec_revision` before and after.

### 3. The rules behind each status

- **Effective state.** The rebuild steps the committed units in journal order (block order, then position in the block, so two updates in one block are two steps). After every step it reads `current_spec()`.
- **Attribution by journal position, not by text.** Each conjunct of the final running spec is owned by **the latest step that introduced it**. A resent unit therefore owns what it re-introduces, and the earlier copy keeps only what nothing later re-introduced. Text matching is never used to decide ownership.
- **Partial replacement.** A unit whose introduced conjuncts all survive is `in_force`. If some survive it is `partially_displaced`, and if none survive it is `displaced`. The transaction whose step removed a conjunct is recorded in `displaced_by`.
- **Failed rules.** A rule the engine refuses never enters a block (`reason: rule_rejected` since aee9fcc). The node keeps that verdict and lists it under `failed`. An accepted unit that changed nothing is `no_change`, not `in_force`.

Measured on the real engine (tau-lang c3ea334; I am rebuilding on the pinned v0.8.5 now): genesis, then `o26 = {7} && o27 = {9}`, `o26 = {3}`, `o28 = {5}`, and the first unit resent:

| Unit | Status | Owns now |
|---|---|---|
| 1 `o26=7 && o27=9` | partially_displaced | `o27 = {9}` |
| 2 `o26=3` | displaced (by unit 4) | — |
| 3 `o28=5` | in_force | `o28 = {5}` |
| 4 resend of unit 1 | in_force | `o26 = {7}` (`o27 = {9}` was already in force from unit 1) |

### 4. Limits the answer states

- Fragments are the engine's normalized conjuncts. When normalization merges two units into one conjunct, ownership goes to the later unit, and the answer says the boundary is approximate.
- The registry part is exact and committed. The shared-spec part is computed by the node: it is identical on every honest node, but a light client still trusts the node it asks. A committed root would need a consensus change, which is out of scope.
- `failed` lists only refusals this node saw. A transaction refused by another proposer may be missing.

### 5. Evidence already measured (fork branch `feat/rules-view-outcomes`)

- **Real engine, two live nodes:** `scripts/e2e_rules_in_force.py`, 25/25 checks. The probe is sent as real rule transactions. `gettxstatus` reports `revision: taken` on the proposer and on the follower. The running spec reports `o26 = 3`, `o27 = 9` and no `7`. The proposer after a restart, and a follower replaying from genesis, return the same block hash, text and sha256.
- `tests/test_running_spec_native.py`: the node's live apply path ends on exactly the rebuilt spec (`ACCEPTED_CHANGED`, spec revision 0→1→2).
- Full mock suite: 5299 passed (only the 2 failures that also fail on main). Native suite: 132 passed.

### 6. Reliable operation and cost

- **Restart, replay and reorg.** The view is a function of the history at the tip. Tests will cover a reorg that removes a displacing block (the earlier unit returns to `in_force`), and they reuse the existing restart and follower-replay checks.
- **Execution cost.** Measured: 10 units take 0.15 s, 50 units 0.76 s and 100 units 1.67 s (about 15 ms per unit, linear). The shared spec is bounded by the budget on main (8fec531). The result is cached per history hash, so it is rebuilt only when a new unit lands. The rebuild runs in a child process with a timeout, off the block path.
- **Storage.** No consensus state. One node-local row per transaction outcome (already built), plus a small cache keyed by history hash.

### 7. Stages and what is unfinished

1. Apply outcomes in `gettxstatus`: built and tested on two live nodes.
2. Running spec from the engine: built and tested on two live nodes.
3. Per-unit status, journal-position attribution, `failed` and `limits` in `getactiverules`, plus the `live_check`: **to build after approval**, with the reorg test and the resend tests above on the real engine.
4. Rebase onto current main and the v0.8.5 engine, then a full run on two nodes.

Questions: (a) for shared-spec units, is the submitter the right account to attribute to, or should all units be reported with the submitter noted? (b) Is `live_check` against the node's authoritative evaluator what you want as the "matches the effective Tau state" check on a running node?
