# Bounty 01: a slice of the node path

Branch `proto/payments-node`. Evidence for the design in
`programmable_payments_design.md` (the comment on IDNI/tau-testnet#34), not a
pull request and not offered for review: the design is what is asked to be
reviewed, and the order stays design, approval, code.

The design branch (`design/payments-b01`) changes no file of main and runs the
rule texts in a reference machine. The review of 2 Dec said of the earlier
evidence that its native cases ran rule texts, not the node path. This branch
runs the same texts on the node path: main `920e551` with 23 of its files
changed (about 1,680 lines added, 25 removed), one new module, four new
command modules, and five of main's test files (the ones that list every
transaction type, gossip topic or use of `replay_mode`, and the web wallet's
preimage test).

## What is wired into main

| Where | What |
|---|---|
| `consensus/payments.py` (new) | The book: texts, orders, holdings, heads, the hot list, struck texts and the three counts a vote sets; the three transactions parsed from root fields; the step (facts, decode, checks, apply, record); the clock; the root as a count and a lane sum of the book's rows, kept by the rows a block touches; the storage plan by changed rows; the views of the read-only commands; the pool of payment parts on main's policy worker. |
| `consensus/tx_signing.py` | The signed fields of `payment_order_set`, `payment_order_cancel`, `payment_request`, each with the hash of block 0. |
| `consensus/governance.py` | The book as a field of the lifecycle manager, so the per-transaction fork copies it and only an accepted transaction's copy is adopted. Host-contract patch keys: the one-way flag `payment_rules_active`, refused while a text in force names the band; `payment_strike` (text hashes that are not stepped any more); `payment_steps_per_block`, `payment_cold_steps_per_block`, `payment_hot_parts`. The flag and the book's root in `build_mechanism_metadata`, only once the flag is set. |
| `consensus/engine.py` | The three types are fee-bearing. A set, a cancel and a request are checked in the type branch and take effect after main's fee settlement; a set pays the fee once more per started KiB of new text. The arrival step runs after a `user_tx`'s transfers, on that transaction's staged balances, one step per recipient on the sum. The clock's fee is one fee query with no sender, in a proposal branch of its own; the clock runs after main's release sweeps and before the supply check, which counts what holdings hold. Once the flag is set a user rule text, a clause or a guard that names a stream of the band is refused. |
| `chain_state.py`, `db.py` | The book and the flag in the canonical state: written in the block's commit transaction by the rows the block changed, under a token as the clause registry's rows are, and whole when the book does not descend from what the table holds (a rebuild, a reorganisation); read back at start; rebuilt from stored blocks. Records are node history keyed by block, served for canonical blocks only. A genesis may set the flag (`scripts/gen_genesis.py --payment-rules`). |
| `consensus/admission.py`, `commands/sendtx.py`, `commands/checktx.py` | Admission against the tip with the book's own checks, the guard, the band's screen, the patch keys, the fee estimate (with the set's multiple) and, for a transfer to an account with an arrival order, the arrival step itself on a copy of the tip's book in an admission pool of parts. `checktx estimate` returns the steps a transfer or a request would start. |
| `commands/getpayments.py`, `getpaymentorders.py`, `getholdings.py`, `getpaymentinterface.py` (new), `commands/gettxstatus.py`, `app/container.py`, `server.py` | The read-only commands of the design; `gettxstatus` gives a transaction the records of its steps; `getpayments` is in the rate-limited tier. A node that starts builds the parts of its hot texts before its network starts, and stops the part workers when it stops. |
| `commands/createblock.py`, `miner/service.py` | A block is sealed for a due wake, pool empty or not. A transaction whose step found the block's budget spent goes back to pending instead of being dropped. |
| `network/service.py`, `network/protocols.py` | A gossip topic for the three types with its handler, structural checks, size caps and a quota in the mempool snapshot. |
| `tau_testnet_cli/tx.py`, `tau_testnet_cli/cli.py` | Builders of the three transactions and `tau-testnet payment set, cancel, request, orders, holdings, list, interface`. |
| `web-wallet/app.js` | The bodies of the three transactions, for the wallet's own signing function. No screen. |
| `tau_defs.py`, `consensus/lanes.py`, `consensus/facade.py`, `consensus/sender_policy.py` | The band, two change kinds after main's, the types that need Tau, the tip's flag, the guard call. |

## What the tests show

Run with the native tau module on `PYTHONPATH`; the three node files are
skipped without it. In them every root of the book is also summed over all of
its rows, so a row changed without being marked cannot pass.

- `tests/test_payments_node_apply.py`, 31 tests. Every block goes through the
  real `TauConsensusEngine.apply_block`; payment steps are the real engine;
  main's own Tau step is scripted, as in `tests/test_retractable_apply.py`,
  except in the two tests of the wallet clause and of the guard, which use
  main's policy worker. Among them: a struck text, the counts a vote sets, the
  end of a holding after 366 days, the band's screen.
- `tests/test_payments_node_chain.py`, 17 tests, on the harness of
  `tests/test_retractable_reorg.py`: main's ingestion, fork choice, commit to
  SQLite, restart, rebuild from block 0, a reorganisation in which the branch
  with the payments loses, the read-only commands, the hot list built at
  start, the root and the rows a commit writes.
- `tests/test_payments_node_native.py`, 15 tests. A node booted from a genesis
  with `--payment-rules --base-fee 10`, real Tau everywhere: `sendtx` to the
  mempool, `createblock` on main's proposal evaluator, `process_new_block`,
  SQLite; then `rebuild_state_from_blockchain(0)` with the four state-hash
  components compared at every block. Every commit after the first wrote only
  the rows its block changed.
- `tests/test_cli_payments.py`, 4 tests, and the payment cases of
  `tests/test_web_wallet_preimage.py`: what the command line and the web
  wallet build is what the node parses, and what they sign is what it verifies.
- `scripts/e2e_payments.py`: two node processes on the harness of main's
  `scripts/e2e_retractable.py`, real Tau, 76 checks; a transcript is in
  `docs/evidence/b01_e2e_two_nodes.txt`. An arrival routed with one fee and
  shown by `checktx` first; an amount held; a rent on the clock; a restart with
  both wakes pending; one cold step a block; a second ask; a follower that
  applies every block and agrees on head, state hash, balances, orders,
  holdings, heads and the rows of the book on disk; an order gossiped from the
  follower to the miner; the miner's own wake for a due payment.

## Found by building it

A step's record and the id of a holding it makes cannot name the transaction by
its place in the block. Main's proposer simulates the pool, seals the block
without the transactions the simulation rejected, and signs the state hash of
that simulation (`commands/createblock.py`). An id that used the index would
differ between the proposer and every node that applies the sealed block. The
slice names a transaction's steps by its sender and sequence number.

A block over the step budget is not invalid: the count is not known before the
block is applied. A transaction over it has no effect in that block and waits.

A head switch in main replays from block 0 unless worker-backed authority is on
(`chain_state.reorg_to`), so on that path the book's table is written whole, as
the clause registry's is; a node that mines or extends its head writes the
changed rows.

## Not wired

- A change the guard blocks cannot be made through `rule_change_request` with
  the order as its body. Main's request is typed for a clause body: it is parsed
  as one clause and its id commits to that body. The owner changes the guard
  through main's own request (kinds 4 to 11) and then sets the order.
- A strike and the three counts are applied where main applies a
  host-contract patch and screened at admission; no test runs a proposal, its
  votes and its activation height around them. A vote on the limits of the
  form is not built.
- The web wallet has no screen for the three types. The Android wallet builds
  one transaction type in main, a transfer, and is not changed.
- The per-transaction fork copies the whole book, as main copies its lifecycle
  state, and the clock finds the due rows by passing over the rows in memory;
  the count of an owner's holdings, the held total and the texts no row uses
  are found the same way. Main's clause registry shows the remedy (a shared
  base and a private delta); it is not applied to the book.
- `getpayments` finds an address's records by a scan of the records table.
- The two node processes of the end-to-end run share one host, and it runs no
  reorganisation between them (the chain tests run one on a single node).
- A worker that is replaced builds a hot text again at its next step, not
  before the old one stops.
- The cooldown stream and spend totals, which are not active on main.
- A release of a transfer parked before the order existed is a plain credit, as
  the design says; no test of it.
