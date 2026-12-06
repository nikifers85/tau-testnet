# getrules cost as the journal grows (tau-lang 6ea436e8)

One node, 9 user rules (the consensus rule budget caps shared user rules at 10), then ordinary transfers, 3 per block. Empty blocks add no journal entries; each transaction adds one STEP. `scripts/scale_rules_at_block.py`.

| Transfers | Journal entries | Full replay: entries, first answer | Rules-only replay: entries, first answer | Cached |
|---|---|---|---|---|
| 60 | 93 | 93, 1.089 s | 15, 0.353 s | 0.002 s |
| 180 | 213 | 213, 2.369 s | 15, 0.388 s | 0.002 s |
| 360 | 393 | 393, 3.958 s | 15, 0.368 s | 0.003 s |
