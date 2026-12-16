# Bounty 01: a slice of the node path

Branch `proto/payments-node`. Evidence for the design in
`programmable_payments_design.md` (the comment on IDNI/tau-testnet#34), not a
pull request and not offered for review: the design is what is asked to be
reviewed, and the order stays design, approval, code.

The design branch (`design/payments-b01`) changes no file of main and runs the
rule texts in a reference machine. The review of 2 Dec said of the earlier
evidence that its native cases ran rule texts, not the node path. This branch
runs the same texts on the node path: main `920e551` with 16 of its files
changed (about 980 lines added, 9 removed), one new module, and four of main's
test files that list every transaction type, gossip topic or use of
`replay_mode`.

## What is wired into main

| Where | What |
|---|---|
| `consensus/payments.py` (new) | The book: texts, orders, holdings, heads, the hot list; the three transactions parsed from root fields; the step (facts, decode, checks, apply, record); the clock; the pool of payment parts on main's policy worker. |
| `consensus/tx_signing.py` | The signed fields of `payment_order_set`, `payment_order_cancel`, `payment_request`, each with the hash of block 0. |
| `consensus/governance.py` | The book as a field of the lifecycle manager, so the per-transaction fork copies it and only an accepted transaction's copy is adopted; the one-way flag `payment_rules_active` as a host-contract patch key, refused while a text in force names the band; the flag and the book's root in `build_mechanism_metadata`, only once the flag is set. |
| `consensus/engine.py` | The three types are fee-bearing. A set, a cancel and a request are checked in the type branch and take effect after main's fee settlement; a set pays the fee once more per started KiB of new text. The arrival step runs after a `user_tx`'s transfers, on that transaction's staged balances, one step per recipient on the sum. The clock's fee is one fee query with no sender, in a proposal branch of its own; its steps run in `apply_block` after main's release sweeps. Holdings are counted in the supply check. A park (retractable transfer, approval request) for an account with an arrival order is refused. The band's operation keys are reserved once the flag is set. The account's rule-change guard judges a set and a cancel. The owner's wallet clause is asked for a payment out of its balance, through main's policy worker. |
| `chain_state.py`, `db.py` | The book and the flag in the canonical state: written in the block's commit transaction, read back at start, rebuilt from stored blocks, replaced by the winner of a reorganisation. Records are node history keyed by block, served for canonical blocks only. A genesis may set the flag (`scripts/gen_genesis.py --payment-rules`). |
| `consensus/admission.py`, `commands/sendtx.py` | Admission against the tip with the book's own checks, the guard, the fee estimate (with the set's multiple) and, for a transfer to an account with an arrival order, the arrival step itself on a copy of the tip's book in an admission pool of parts. |
| `commands/createblock.py`, `miner/service.py` | A block is sealed for a due wake, pool empty or not. A transaction whose step found the block's budget spent goes back to pending instead of being dropped. |
| `network/service.py`, `network/protocols.py` | A gossip topic for the three types with its handler, structural checks, size caps and a quota in the mempool snapshot. |
| `tau_defs.py`, `consensus/lanes.py`, `consensus/facade.py`, `consensus/sender_policy.py` | The band, two change kinds after main's, the types that need Tau, the tip's flag, the guard call. |

## What the tests show

Run with the native tau module on `PYTHONPATH`; each file is skipped without it.

- `tests/test_payments_node_apply.py`, 26 tests. Every block goes through the
  real `TauConsensusEngine.apply_block`; payment steps are the real engine;
  main's own Tau step is scripted, as in `tests/test_retractable_apply.py`,
  except in the two tests of the wallet clause and of the guard, which use
  main's policy worker.
- `tests/test_payments_node_chain.py`, 9 tests, on the harness of
  `tests/test_retractable_reorg.py`: main's ingestion, fork choice, commit to
  SQLite, restart, rebuild from block 0, and a reorganisation in which the
  branch with the payments loses.
- `tests/test_payments_node_native.py`, 14 tests. A node booted from a genesis
  with `--payment-rules --base-fee 10`, real Tau everywhere: `sendtx` to the
  mempool, `createblock` on main's proposal evaluator, `process_new_block`,
  SQLite; then `rebuild_state_from_blockchain(0)` with the four state-hash
  components compared at every block.

## Found by building it

A step's record and the id of a holding it makes cannot name the transaction by
its place in the block. Main's proposer simulates the pool, seals the block
without the transactions the simulation rejected, and signs the state hash of
that simulation (`commands/createblock.py`). An id that used the index would
differ between the proposer and every node that applies the sealed block. The
slice names a transaction's steps by its sender and sequence number.

## Not wired

- A run on two nodes. The three types have a gossip topic, and main's gossip
  tests cover its handler and its caps; no two processes were run. A second
  node applies the blocks that carry them on the path of the chain tests.
- The read-only RPC of the design (`getpayments`, `getpaymentorders`,
  `getholdings`, `getpaymentinterface`), `gettxstatus` for the new types, the
  CLI, the web wallet and the Android wallet (which build their own copy of
  the signing message). `checktx estimate` answers the three types.
- A change the guard blocks cannot be made through `rule_change_request`.
- The vote that strikes a text. The book's side of it is there and tested in
  the reference machine; nothing calls it on the node.
- The end of a holding after 366 days is in the book and has no test on the
  node.
- The screen of main's rule texts, clauses and guards for names of the band.
  Only operation keys are refused, and the activation audit reads the texts in
  force.
- The cooldown stream and spend totals, which are not active on main.
- A release of a transfer parked before the order existed is a plain credit, as
  the design says; no test of it.
- The root of the book is one hash over its rows, recomputed per block; the
  design's count and lane sum are not built. The per-transaction fork copies
  the whole book, as main copies its lifecycle state.
- The budgets are counted by every node and a transaction over them has no
  effect in the block; the block itself stays valid, as a block that carries a
  transaction main finds invalid stays valid.
- A starting node builds the parts of the hot list on demand, not ahead.
