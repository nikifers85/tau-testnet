## Bounty 02: the evidence for the design above, in this comment

This comment holds the test results the design (my comment above, revised 20 Dec) quotes, so that nothing in it rests on a link. All of it was run on GitHub's hosted runner, in the docker image main's own CI builds (tau-lang v0.8.6, `0cfd91ba`), on main `e01457b` plus the prototype at `133fc38`.

### Totals

| Suite | Result |
|---|---|
| The view without the engine (`tests/test_rules_view.py`) | 78 passed |
| The view on the real engine (`tests/test_rules_view_native.py`, `…_guards_native.py`, `…_node_native.py`) | 62 passed (3 mock-only tests skipped) |
| Two node processes end to end (`scripts/e2e_rules_at_block.py`) | 100 checks of 100, 0 failed |
| Cost as the journal grows (`scripts/scale_rules_at_block.py`) | 15 checks of 15, 0 failed |
| Main's real-Tau list, on the same tree | 377 passed |
| Main's unit job, on the same tree | 7,321 passed, 445 skipped |

### Guarded rules, against the evaluator

Each case was recorded by a real worker. The view replayed the journal in its own worker; the recording worker was then stepped on each side of every guard. Outputs are the evaluator's; statuses are the view's.

**Three overlapping guards.** Rules, in order: `o26 = 7`; `(i1 > 5) -> (o26 = 3)`; `(i1 > 8) -> (o26 = 1)`.

| Rule | Reads | `implied` |
|---|---|---|
| `o26 = 7` | `partially_displaced` | `false` |
| `(i1 > 5) -> (o26 = 3)` | `partially_displaced` | `false` |
| `(i1 > 8) -> (o26 = 1)` | `in_force` | `true` |

Evaluator, o26: (2, 3) → 7, (2, 9) → 7, (6, 3) → 3, (6, 9) → 3, (9, 3) → 1, (9, 9) → 1.
Kept inside the last unit: `o26 = 3 || 5 !< i1` (entry 2); `o26 = 7` (entry 1).

**The same guards, the other order.** Rules, in order: `o26 = 7`; `(i1 > 8) -> (o26 = 1)`; `(i1 > 5) -> (o26 = 3)`.

| Rule | Reads | `implied` |
|---|---|---|
| `o26 = 7` | `partially_displaced` | `false` |
| `(i1 > 8) -> (o26 = 1)` | `displaced` | `false` |
| `(i1 > 5) -> (o26 = 3)` | `in_force` | `true` |

Evaluator, o26: (2, 3) → 7, (2, 9) → 7, (6, 3) → 3, (6, 9) → 3, (9, 3) → 3, (9, 9) → 3.
Kept inside the last unit: `o26 = 7` (entry 1).
Named under `printed_but_never_binds`: `o26 = 1 || 8 !< i1` (entry 2).

**A guard on i2 over guards on i1.** Rules, in order: `o26 = 7`; `(i1 > 5) -> (o26 = 3)`; `(i2 > 8) -> (o26 = 4)`.

| Rule | Reads | `implied` |
|---|---|---|
| `o26 = 7` | `partially_displaced` | `false` |
| `(i1 > 5) -> (o26 = 3)` | `partially_displaced` | `false` |
| `(i2 > 8) -> (o26 = 4)` | `in_force` | `true` |

Evaluator, o26: (2, 3) → 7, (2, 9) → 4, (6, 3) → 3, (6, 9) → 4, (9, 3) → 3, (9, 9) → 4.
Kept inside the last unit: `o26 = 3 || 5 !< i1` (entry 2); `o26 = 7` (entry 1).

**A guard over a disjunction unit.** Rules, in order: `o36 = 1 || o36 = 2`; `(i1 > 5) -> (o36 = 3)`.

| Rule | Reads | `implied` |
|---|---|---|
| `o36 = 1 \|\| o36 = 2` | `partially_displaced` | `false` |
| `(i1 > 5) -> (o36 = 3)` | `in_force` | `true` |

Evaluator, o36: (2, 3) → 2, (2, 9) → 2, (6, 3) → 3, (6, 9) → 3, (9, 3) → 3, (9, 9) → 3.
Kept inside the last unit: `o36 = 2 || o36 = 1` (entry 1).

In every case: a rule decides a sampled step (its guard on, no later guard on its output on, its value given) exactly when it reads `in_force` or `partially_displaced`; a rule that reads `in_force`, or that the engine says is implied, gives its value at every step its guard allows.

These cases found one wrong answer in the text of 19 Dec, fixed in the revision: in the first case the middle rule read `displaced` although it decides i1 = 6. In the other order the engine keeps the earlier guard inside an alternative that cannot hold where its guard is on; the engine is asked `(alternative) -> always (guard off)`, says it is valid, and the answer names the conjunct under `printed_but_never_binds`.

### Checked against the block header

From the two-node run, at the block that set an account's policy, after a reorganisation, on the node that rebuilt from genesis and on the follower:

```
after the reorg (rebuilt from genesis) on node1: pad1's R0 at the block that set it, folded and header-checked  PASS
after the reorg on node1: and no R0 at the block before it                                                    PASS
on node2, which followed over p2p: pad1's R0 at the block that set it                                         PASS
  "source": "folded", "checked_against": "the block header's state_hash e57082647fb51c3f…"
on node2: and no R0 at the block before it                                                                    PASS
```

And without the engine: a change record and its recorded root forged together are consistent with each other and refused by the header (`test_an_earlier_block_is_checked_against_its_header_not_a_record_of_this_node`); state parts that do not give the header's `state_hash` are not used.

### After a governance activation

`o26 = 7 && o27 = 9` sent as A, then `o26 = 3` as B, then B again and A again, then a consensus rule update voted and activated. The RESET's units were checked against the rules the header commits to (`verified.reset_units.ok: true`). What each sending reads after it:

```
first A  (entry 7)   partially_displaced  owns o27 = 9   displaced_by: entry 10 (B's transaction), in_reset: 26
                                         held_since_reset: entry 26
B        (entry 10)  in_force             held_since_reset: entry 26
B again  (entry 19)  reinitialized        same_text_as: entry 10
A again              reinitialized        same_text_as: entry 7
running spec after it: o26 = 3 in force again, not 7 (A, B, B, A became A, B); node2 and a restart give the same answer
```

### Cost and storage on the runner

| Transfers | Journal entries | First answer at the tip | Again | `full` |
|---|---|---|---|---|
| 60 | 93 | 1.36 s (15 rule entries replayed, 15 questions) | 1 ms | 1.05 s |
| 180 | 213 | 4 ms (120 new entries link-checked) | 1 ms | 2.19 s |
| 360 | 393 | 5 ms | 1 ms | 3.84 s |
| 360, after a restart | 393 | 1.40 s | 1 ms | |

What the view stores, read from the node's database after 124 blocks: the state parts, 123 rows, 328 bytes a block; the texts they point to, 7 rows in all (the rule texts and three sets of meta arguments, each once); the carriers, 9 rows of 80 bytes, one per rule transaction. For comparison, main's `blocks` table took 507,904 bytes on disk for the same chain, the three tables 69,632 with the index.
