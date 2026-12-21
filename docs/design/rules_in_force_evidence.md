## Bounty 02: the evidence for the design above, in this comment

This comment holds the test results the design (my comment above, revised 21 Dec) quotes, so that nothing in it rests on a link. All of it was run on GitHub's hosted runner, in the docker image main's own CI builds (tau-lang v0.8.6, `0cfd91ba`), on main `1c552fa` plus the prototype at `a236518` (run 50830286597).

### Totals

| Suite | Result |
|---|---|
| The view without the engine (`tests/test_rules_view.py`) | 79 passed |
| The view on the real engine (`tests/test_rules_view_native.py`, `…_guards_native.py`, `…_node_native.py`) | 63 passed (4 mock-only cases skipped) |
| Two node processes end to end (`scripts/e2e_rules_at_block.py`) | 100 checks of 100, 0 failed |
| Cost as the journal grows (`scripts/scale_rules_at_block.py`) | 15 checks of 15, 0 failed |
| Main's real-Tau list of `1c552fa` (40 files), on the same tree | 483 passed, 15 skipped |
| Main's unit job, on the same tree | 7,548 passed, 529 skipped |

### A rebuild and a reorganisation through main's staged replay (#255)

Main `1c552fa` replays a reorganisation, and a rebuild with worker-backed authority, on a staged store and swaps it in with one transaction. The view's rows of the replayed blocks go into the same swap. On the node's own block path, with the real engine (`tests/test_rules_view_node_native.py`):

| Test | What it checks | Result |
|---|---|---|
| `test_a_query_while_the_node_rebuilds_from_genesis` | another thread asks after the first replayed block: the tip and the block before answer from the stored records, computed again, with the same text sha256, and nothing is held; after the swap every answer is the same, and so are the state parts and the registry the view keeps for both blocks | passed |
| `test_a_rebuild_whose_swap_fails_leaves_the_view_and_its_records_as_they_were` | the canonical rows fail inside the swap: the rebuild reports that the swap failed, and the journal, the view's rows and the answer stay those of the prior head | passed |

Without the engine, `test_the_swap_writes_the_view_rows_in_its_one_transaction` makes the same swap fail and then commit, on `StagedStore.swap` itself. A reorganisation over p2p, from the two-node run:

```
node1 reorganises onto branch B                                                                   PASS
orphaned block A answers NOT_CANONICAL                                                            PASS
journal after the reorg: UB recorded, UA gone                                                     PASS
answer at h2 unchanged by the reorg                                                               PASS
node1 and node2 agree at the new tip                                                              PASS
```

The registry at an earlier block after that reorganisation, folded from the view's rows the swap wrote and checked against the header, is under "Checked against the block header" below.

### Guarded rules, against the evaluator

The four cases give the same statuses, verdicts and outputs as in the run of 20 Dec. Each case was recorded by a real worker. The view replayed the journal in its own worker; the recording worker was then stepped on each side of every guard. Outputs are the evaluator's; statuses are the view's.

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
after the reorg (rebuilt from genesis) on node1: pad1's R0 at the block that set it, folded and root-checked  PASS
after the reorg (rebuilt from genesis) on node1: and no R0 at the block before it                           PASS
on node2, which followed over p2p: pad1's R0 at the block that set it, folded and root-checked              PASS
  "source": "folded", "checked_against": "the block header's state_hash e57082647fb51c3f…"
on node2, which followed over p2p: and no R0 at the block before it                                         PASS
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
| 60 | 93 | 1.33 s (15 rule entries replayed, 15 questions) | 1 ms | 1.00 s |
| 180 | 213 | 4 ms (120 new entries link-checked) | 1 ms | 2.06 s |
| 360 | 393 | 5 ms | 1 ms | 3.67 s |
| 360, after a restart | 393 | 1.36 s | 1 ms | |

What the view stores, read from the node's database after 124 blocks: the state parts, 123 rows, 328 bytes a block; the texts they point to, 7 rows in all (the rule texts and three sets of meta arguments, each once); the carriers, 9 rows of 80 bytes, one per rule transaction. For comparison, main's `blocks` table took 507,904 bytes on disk for the same chain, the three tables 69,632 with the index.
