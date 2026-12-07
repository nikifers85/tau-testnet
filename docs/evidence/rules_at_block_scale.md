# getrules cost as the journal grows (tau-lang 6ea436e8)

One node, 9 user rules (the shared rule budget admits 10), then ordinary transfers, 3 per block. Empty blocks add no journal entry; each transaction adds one STEP. Both replays run in the canonical representation and give the same text at every checkpoint. `scripts/scale_rules_at_block.py`.

| Transfers | Journal entries | Rules only: entries, first answer | Every entry (`full`): entries, first answer | Cached |
|---|---|---|---|---|
| 60 | 93 | 15, 0.50 s | 93, 1.47 s | 2 ms |
| 180 | 213 | 15, 0.53 s | 213, 3.04 s | 3 ms |
| 360 | 393 | 15, 0.52 s | 393, 5.39 s | 4 ms |
