## Bounty 03: stages 1 to 3 through a node, and the cap in the refusal

Evidence for the revised design above (edited 31 Dec). Updated 31 Dec: the prototype is merged with main `f629ec2`, follows its authority chain and escape delay for each part (#334), and the numbers below are of that tree. Everything here ran in my fork on main `f629ec2` and the pinned engine, tau-lang v0.8.6 (`0cfd91ba`), inside the image main's own CI builds. No pull request is open.

**What runs.** Branch [`proto/b03-receive`](https://github.com/nikifers85/tau-testnet/tree/proto/b03-receive) adds stages 1 to 3 of the design: receive parts 129 to 132 set through `rule_change_request`, each with main's own authority chain and escape delay; the receive screen; the receive record `i460`–`i464`; the check for ordinary transfers, retractable parks and approval requests at admission and in the block; the 32-check limit; `RECIPIENT_POLICY_BLOCK` and `RECIPIENT_MAX_HOLD`. Files changed: `tau_defs.py`, `consensus/sender_policy.py`, `consensus/admission.py`, `consensus/approvals.py`, `consensus/engine.py`, `consensus/rule_offers.py`, `consensus/clause_registry.py`, `commands/sendtx.py`, `commands/getruleoffers.py`, `commands/getapprovalslots.py`, `commands/getapprovalpreview.py`, `commands/getgovernance.py`, `chain_state.py`, `tau_testnet_cli/cli.py`, `tau_testnet_cli/tx.py`.

**CI run** [52971504177](https://github.com/nikifers85/tau-testnet/actions/runs/52971504177), branch `ci/b03-receive` (the prototype plus one workflow file):

| Job | Result |
|---|---|
| main's unit suite on this tree, receive parts off | 8,804 passed, 596 skipped |
| receive parts and their chains and delays, mock evaluator | 69 passed |
| receive parts on the real engine (stock parts, the cap, a booted node with the parts on and off) | 35 passed |
| two node processes end to end | 88 checks, all pass |
| main's real-Tau list of `f629ec2` (46 files) on this tree | 689 passed, 17 skipped |

**What changed for #334.** Main's send parts now take the numbers 5 to 8, which the prototype used, so receive parts moved to 129 to 132. Main's chain and delay of a part then apply to them through main's own functions, and the limit of 128 comparisons is counted for each direction. The earlier runs, with the old numbers, were 50890525835 on main `1c552fa` and 50779642077 on `e01457b`.

**On my own machine** (22 Dec; Windows with Docker, the engine compiled there from the same Dockerfile): I ran every step of both jobs on the tree of that day, main `1c552fa`, with no failure and the same counts as its CI run. The tree of 31 Dec has not been run there yet.

**On two nodes** (`scripts/e2e_receive_parts.py`):

| Case | Result |
|---|---|
| #47 case 1: R takes A's payment, refuses C's | C's refused with `RECIPIENT_POLICY_BLOCK`, naming R, part 129, its hash and output 1 |
| #47 case 2: an account without parts takes anything | admitted and sealed |
| #47 case 3: a batch to R and S, S refuses | refused whole; the refusal names S and output 2 |
| #47 case 4: A's outbound part and R's inbound part | both bind |
| #47 case 5 / #76 case 6: before activation | refused with "receive parts are not active on this network" (booted node, parts off) |
| #76 case 1: instant only | a transfer lands; a park and an approval request are refused with `RECIPIENT_MAX_HOLD` and a cap of 0 blocks |
| #76 cases 2 and 4: a park of 40 s under a cap of 10 min | parks, and releases to the receiver without a second ask |
| #76 case 5: a park of 1 h, and of 20 blocks | `RECIPIENT_MAX_HOLD` with `max_hold_seconds: 600`, `max_hold_blocks: 5` |
| a payment that reaches a block without admission | refused in the block whole, reason `recipient_policy_block`, no balance or sequence moves (booted node) |
| an approver of its own for part 129, beside an account-wide one | both judge a change to part 129 (`part 129 R1`, `account-wide R1`): with one vote the old cap still refuses, with both the new part is written and the park it allows is admitted |
| the same approver and send part 1 | not a judge of it: that vote alone writes nothing |
| an account-wide R1 on an account that has only a chain on part 129 | nothing judges it: it is parked with the 1,000-block wait |
| restart | the same parts, approver rules and verdicts |
| replay | a second node follows from genesis: the same head, parts, approver rules and balances |
| reorganisation | a part set on the losing branch is not in force; the payment it refused lands on the winning branch; both nodes agree |

**The refusal, as a wallet receives it** (#76 case 5):

```json
{
  "code": "RECIPIENT_MAX_HOLD",
  "message": "The recipient's receive part 129 refuses this hold; it allows at most 600 seconds.",
  "details": {
    "recipient": "8172c610…86cd6f",
    "part": 129,
    "part_sha256": "57961b7e…063cffeb",
    "transfer": 1,
    "max_hold_seconds": 600
  }
}
```

**One correction to the earlier text.** It said a park near the cap could pass admission and be refused in the block. For a cap that cannot happen: the hold only shrinks between admission and the block. The revised §3 says what can still refuse in the block (a minimum, or a part set in between), and the test above shows that path.

**Limits of the prototype.** The switch is a node setting (`TAU_RECEIVE_PARTS`), not the governance flag of the design. An offer for a receive part cannot name the record yet, because an offer is screened as a send clause when it is made. Main's pre-fee transfer path, which does not decide consensus, is not checked. Stages 4 and 5 are not built: they wait for bounty 01.
