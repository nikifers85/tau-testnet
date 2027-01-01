# getrules cost as the journal grows (tau-lang v0.8.6, main f629ec2)

One node, 9 user rules (main's shared rule budget admits 10), then ordinary transfers, 3 per block. Empty blocks add no journal entry; each transaction adds one STEP. The spec has 14 units. `scripts/scale_rules_at_block.py`; the run's figures are in `scale.json`.

| Transfers | Journal entries | First answer at the tip | of it: link check | replay of the rule entries | the engine's verdicts | The same answer again | Every entry (`full`) |
|---|---|---|---|---|---|---|---|
| 60 | 93 | 1.38 s | 93 entries, 1.8 ms | 15 rule entries, 0.34 s | 15 questions, 1.03 s | 1 ms | 93 entries, 0.94 s |
| 180 | 213 | 4 ms | 120 entries, 2.5 ms | none: already made | none: kept | 1 ms | 213 entries, 1.95 s |
| 360 | 393 | 6 ms | 180 entries, 3.7 ms | none: already made | none: kept | 1 ms | 393 entries, 3.41 s |
| 360, after a restart | 393 | 1.41 s | 393 entries, 10 ms | 15 rule entries, 0.36 s | 15 questions, 1.04 s | 1 ms | |

- The first answer after the rules were sent pays for a replay of the 15 rule entries (6 of genesis, 9 of users) and for the engine's verdict on each: 0.07 s a question at 14 units.
- Later blocks added transfers and no rule: the answer is the link check of the entries added since (about 20 µs each) and the replay already made. The replay of every entry gives the same text at each checkpoint.
- An answer at a block halfway down the chain takes 1 ms: it lies inside the run already link-checked and its rule entries are the same.
- After a restart the node remembers nothing: it link-checks the 393 entries, replays and asks again, and gives the same block, text sha256 and `spec_revision`.

Measured apart, on the same engine and host:

| What | Measured |
|---|---|
| Link check of a journal of steps shaped like real ones | 0.16 s at 10,000 entries; 1.7 s at 100,000; 18 s at 1,000,000, in 200 reads of at most 5,000 rows and 47 ms each; the same peak memory at 100,000 as at 1,000,000 |
| A question, by the units of the spec: verdict `true` / `false` | 12 units: 0.05 / 0.08 s; 22: 0.10 / 0.16 s; 42: 0.26 / 0.52 s; 82: 1.0 / 2.8 s; 122: 2.6 / 9.0 s; 202: 10.5 s / none in 30 s |
| A rule entry in a replay (apply, read the spec, split it) | 12 ms at 10 rules, 24 ms at 40 |
| A block's commit record by its hash | 0.1 ms at 100,000 blocks (the scan it replaced: 13 ms) |
| The registry folded to an earlier block and its root recomputed | 10 µs a changed clause: 0.1 s at 10,000, 1 s at 100,000 |
| Stored per block | 230 bytes (registry root and its index) and 84 bytes (index of the commit records) |
| Stored per journal entry | 46 bytes (two indexes) |
| Stored per changed clause | 207 bytes plus the clause body |
