@andrei-idni My design for bounty 01 is one comment, rewritten in place for the deadline: https://github.com/IDNI/tau-testnet/issues/34#issuecomment-7217045185. It is the one text I ask you to review. On 17 Dec I wrote into it the seven points of [your review of that day](https://github.com/IDNI/tau-testnet/issues/34#issuecomment-7797260737); the last row of its first table says where each one is, and its last section lists what changed. This note carries evidence only: nothing a criterion needs is here and not there.

In one line: a payment text is a decision list that the node builds and steps by its parts, never whole. Admission is then a parser with no engine and no clock in it, the cost of any admitted text is a sum over small parts whose dearest members are searched, and a block's engine work is bounded by counts every node keeps the same.

What a reader can run on main `920e551`: branch [`design/payments-b01`](https://github.com/nikifers85/tau-testnet/tree/design/payments-b01) adds files only: 58 tests on tau-lang v0.8.6 through main's own policy worker, the part search and the cost of every text. Branch [`proto/payments-node`](https://github.com/nikifers85/tau-testnet/tree/proto/payments-node) is a slice of the node path, as evidence and not as a pull request: the same texts through `sendtx`, `createblock` and `apply_block`, with the book under the state hash and in SQLite, a restart, a rebuild from block 0 and a reorganisation, in 63 tests; and two node processes on main's own end-to-end harness, in which a follower applies every block with its own engine and agrees with the miner down to the rows of the book on disk. One public run has the tests of both branches and the two-node run in main's own image, and main's own unit and real-Tau suites on the slice's tree: https://github.com/nikifers85/tau-testnet/actions/runs/49936270249.

### Evidence the design points to

**1. The text that caps a computed share (design, §13, point 7).** An arrival order: a share of `s0` basis points to `k0`, at most a month's base `s6` (the cap times 10000 over `s0`); `s4` is the base still open, `s5` the month it belongs to, `s1` a least amount, `s2` and `s3` a start and an end. It has 4 guards of at most 7 comparisons and 5 leaves of at most 2 operators an assignment:

```
((i400[t]:bv[64] = { 1 }:bv[64]) && (i420[t]:bv[64] <= { 9000 }:bv[64]) && (i402[t]:bv[64] >= i421[t]:bv[64]) && (i408[t]:bv[64] >= i422[t]:bv[64]) && (i408[t]:bv[64] < i423[t]:bv[64]) && !(i425[t]:bv[64] = i410[t]:bv[64]) && (i402[t]:bv[64] <= i426[t]:bv[64])) ? (o400[t]:bv[64] = (i402[t]:bv[64] * i420[t]:bv[64]) / { 10000 }:bv[64] && o404[t]:bv[384] = i428[t]:bv[384] && o424[t]:bv[64] = i426[t]:bv[64] - i402[t]:bv[64] && o425[t]:bv[64] = i410[t]:bv[64]) : (((i400[t]:bv[64] = { 1 }:bv[64]) && (i420[t]:bv[64] <= { 9000 }:bv[64]) && (i402[t]:bv[64] >= i421[t]:bv[64]) && (i408[t]:bv[64] >= i422[t]:bv[64]) && (i408[t]:bv[64] < i423[t]:bv[64]) && !(i425[t]:bv[64] = i410[t]:bv[64])) ? (o400[t]:bv[64] = (i426[t]:bv[64] * i420[t]:bv[64]) / { 10000 }:bv[64] && o404[t]:bv[384] = i428[t]:bv[384] && o424[t]:bv[64] = { 0 }:bv[64] && o425[t]:bv[64] = i410[t]:bv[64]) : (((i400[t]:bv[64] = { 1 }:bv[64]) && (i420[t]:bv[64] <= { 9000 }:bv[64]) && (i402[t]:bv[64] >= i421[t]:bv[64]) && (i408[t]:bv[64] >= i422[t]:bv[64]) && (i408[t]:bv[64] < i423[t]:bv[64]) && (i402[t]:bv[64] <= i424[t]:bv[64])) ? (o400[t]:bv[64] = (i402[t]:bv[64] * i420[t]:bv[64]) / { 10000 }:bv[64] && o404[t]:bv[384] = i428[t]:bv[384] && o424[t]:bv[64] = i424[t]:bv[64] - i402[t]:bv[64] && o425[t]:bv[64] = i425[t]:bv[64]) : (((i400[t]:bv[64] = { 1 }:bv[64]) && (i420[t]:bv[64] <= { 9000 }:bv[64]) && (i402[t]:bv[64] >= i421[t]:bv[64]) && (i408[t]:bv[64] >= i422[t]:bv[64]) && (i408[t]:bv[64] < i423[t]:bv[64])) ? (o400[t]:bv[64] = (i424[t]:bv[64] * i420[t]:bv[64]) / { 10000 }:bv[64] && o404[t]:bv[384] = i428[t]:bv[384] && o424[t]:bv[64] = { 0 }:bv[64] && o425[t]:bv[64] = i425[t]:bv[64]) : (o400[t]:bv[64] = { 0 }:bv[64] && o404[t]:bv[384] = { 0 }:bv[384] && o424[t]:bv[64] = i424[t]:bv[64] && o425[t]:bv[64] = i425[t]:bv[64]))))
```

Through the screen of the design (`payments_ref.form.screen`) and stepped by its parts on tau-lang v0.8.6 (`PartEvaluator`), with `s0` = 2000 and `s6` = 250, a fifth capped at 50 a month; each entry is (arrived, paid to `k0`, base left):

```
screen ok: bytes 1800 parts 9 hash 99dce7a549f0
month 683 [(100, 20, 150), (100, 20, 50), (100, 10, 0), (100, 0, 0), (7, 0, 0)] paid 50
next month, 1000 arrives: 50 0 684
OK
```

The script and this output are in [`docs/evidence/b01_capped_share.txt`](https://github.com/nikifers85/tau-testnet/blob/proto/payments-node/docs/evidence/b01_capped_share.txt).

**2. Main's own Tau step for a transfer (design, §7, `m`).** A node booted in one process on the search's host, real Tau, genesis rules, 35 transfers through `sendtx`: one Tau step a transfer, 7.74 ms as a median, 9.02 ms at the 90th percentile, 9.54 ms at most; the whole admission of a transfer took 10.85 ms as a median.

**3. What a block and a record weigh (design, §9).** Read from the first node's database after the two-node run: a block with no transaction is about 850 bytes of block; a payment record is 590 to 1,030 bytes, about 750 for a clock step with one action. 1.6 KB a block at 43,200 blocks a day is 69 MB a day.

**4. The steps of the two-node run (design, §12, B).**

- **Two node processes:** [`scripts/e2e_payments.py`](https://github.com/nikifers85/tau-testnet/blob/proto/payments-node/scripts/e2e_payments.py), on the harness of main's `scripts/e2e_retractable.py` (its node class, its isolation, its chain driving), real Tau in both, 76 checks ([transcript](https://github.com/nikifers85/tau-testnet/blob/proto/payments-node/docs/evidence/b01_e2e_two_nodes.txt)). Node 1 with its miner off and blocks by `createblock`: an arrival routed with one fee, shown by `checktx` before it is sent; an amount held; a rent on the clock; a restart with both wakes pending, after which the first block pays the rent and, both texts being cold, the next returns the holding (one cold step a block, on a live node); a second ask that pays its fee and nothing else. Then node 1 with its miner on and node 2 started from block 0: node 2 applies every block with its own engine and agrees on head, state hash, balances, sequences, every account's orders, holdings and records, and the rows of the book on disk; an order sent to node 2 reaches node 1 over the payments gossip topic and is mined there; a rent comes due with no transaction and no `createblock`, node 1's miner seals the block for it, and node 2 pays it too. All of it is read through the commands of §10.

**5. The cases of the tests (design, §12).**

- `tests/test_b01_design_native.py`, 58 tests: the screen and 20 refusals; the parts against the whole text; the composition; the named cases (the grant of 5,000 at 500 a week; 101 routed at a fifth; the 5% royalty on 101; a routed share never routed again; the monthly payment on the 31st through February, also a leap one); once a month whoever asks; short of money; cancel inside a block; the end; the wallet clause; the guard; the escrow and its refund; who pays; the fee limit of a clock step; the sleeping holding and its return; the clock's budget; hot and cold; a struck text; replay, a reorganisation as a replay, and the payee's check.
- `tests/test_payments_node_apply.py`, 31 tests. Every block goes through the real `apply_block`: main's signature check, sequence numbers, per-transaction lifecycle fork, staged balances, fee settlement, release sweeps, supply check and state hash. Every payment step is the real engine. Main's own Tau step is scripted there, as in main's `tests/test_retractable_apply.py`; the wallet clause and the rule-change guard run on main's policy worker. The cases: a chain that never sets the flag keeps main's hashes; 101 routed at a fifth with one fee; one arrival on the sum of a transaction's transfers; a refused arrival that leaves nothing and pays nothing; a cancel inside a block; a park refused; the rent paid by a block with no transaction, once a month; anyone asks; short of money; the fee limit; a holding in the supply check; the return at the deadline; the escrow's four legs; sixteen steps and one cold step a block, eight steps a transaction; the band's keys; what a transaction signs; a replay that gives every state hash again; a vote that strikes a text and one that sets the three counts; the end of a holding after 366 days; the band in a rule text, a clause and a guard.
- `tests/test_payments_node_native.py`, 15 tests. A node booted from a genesis with the flag and main's fee rule, real Tau everywhere: `sendtx` to the mempool, `createblock` on main's proposal evaluator, `process_new_block`, SQLite; then `rebuild_state_from_blockchain(0)`, with the four state-hash components compared at each of the 11 blocks. On that chain: an arrival routed in the block of its transfer; a transfer stopped at admission by its recipient's rule; a rent paid by a block with no transaction, sealed because the wake was due; a second ask that pays its fee and nothing else; an amount held and returned at its deadline with nobody online; a transaction rejected inside a block and dropped; seventeen asks, sixteen in the block and one left in the pool. After the first write of the table, every commit of that node wrote only the rows its block changed.

**6. The search of wallet clauses (design, §7, `C` and `c`).** `o5` clauses at main's limits, built on main's own policy worker (the evaluator of main's `scripts/bench_policy_clauses.py`) with tau-lang v0.8.6 on the search's host: flat conjunctions and disjunctions, blocks of 2, 4 and 8, alternating chains to the depth the screen admits, random trees with negations, parities, one comparison repeated; over the amount, the balance, the time, keys and approval slots, also with `+` and `-` and two inputs compared; then a hill climb on the dearest. 1,455 clauses built, of 12 to 32 comparisons and up to 4,257 bytes; 321 more did not build: main refuses a clause that reduces to no input. Build, single readings: 156.2 ms as a median, 381.1 ms at the 99th percentile, 424.1 ms at most (a random tree of 32 comparisons, late in a worker that had built hundreds). Five variants of each of the dearest 16, in a fresh worker: 164.8 ms as the largest median, 176.6 ms as the largest reading. The dearest clause is judged in 9.21 ms as a median of 12, 20.35 ms at most. The design's bound takes 0.42 s for a build. The script and its output are in [`docs/evidence/b01_clause_search.txt`](https://github.com/nikifers85/tau-testnet/blob/proto/payments-node/docs/evidence/b01_clause_search.txt).

### Earlier changes of the design text

**What changed since 9 Dec**

- **Parts.** The text of 9 Dec built each text whole (up to 5.8 s for the dearest found) and said that a search is not a proof. A text is now a decision list built and stepped by its parts; the search is over parts.
- **One result** is by the form, with no question to the engine.
- **Budgets a block cannot exceed:** steps, and cold steps read from a hot list in the state (§7).
- **The band** is `i400`–`i432` and `o400`–`o452` with a stated reservation; the text of 9 Dec used numbers main reserves (`i12`, `i14`–`i16`).
- **Scalars are `bv[64]`,** so a share is exact; the text of 9 Dec was `bv[24]` and asked for small ratios.
- **Orders,** so that #34's rent runs on the payer's balance with nothing reserved; RENT, ROUTE, TIMELOCK, OPEN and ESCROW are new texts, each run.
- **Records and heads** (§8), **the arrival's one fee** (the text of 9 Dec charged the sender a step), **the clock and main's miner** (§4, §9), **parked payments**, **a struck text** (§7), and the pin: main `920e551`, tau-lang v0.8.6.

**What changed since 16 Dec, 19:30 UTC**

- **A slice of the node path** (§12, B), and with it the level of the evidence.
- **Two corrections that building it forced.** A record and a holding are named by the transaction's sender and sequence number, not by its place in the block (§8). A transaction over a block's budget has no effect in that block and waits in the pool; the block is not invalid (§7).
- **Parked payments:** the sentence on the release sweep now says what that code does (§4).
- Nothing else of the design changed: the form, the band, the seven texts, the fees, the limits and every number of §7 are as they were.

**What changed since 16 Dec, 22:54 UTC**

Nothing of the design. The slice of §12 now also has:

- **two node processes** end to end on main's own harness: a follower that agrees to the row on disk, an order gossiped to the miner, and the miner's wake for a due payment;
- the read-only commands, the previews of `checktx`, the command line, and the web wallet's three bodies (§10);
- the vote that strikes a text and the three counts, as keys of main's `host_contract_patch` (§7, §9);
- the band's screen in rule texts, clauses and guards (§2);
- the root as a count and a lane sum, and a commit that writes the rows a block changed (§9, §11);
- the end of a holding after 366 days, and the hot list built at start.

What it still leaves out is in §12 ("Not in B") and §13.
