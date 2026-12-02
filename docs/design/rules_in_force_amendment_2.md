## Bounty 02: amendment 2, the five points of the review of 2 Dec

@andrei-idni thank you for the review. This amends [my design](https://github.com/IDNI/tau-testnet/issues/42) on each point you listed, against main at 95ad719. Everything else in the design is unchanged.

### 1. An answer at an earlier block

`getactiverules <address | all> [<block_hash> | <height>]`, with the canonical tip as the default.

- **Source.** The answer at block B comes from a fresh worker that reconstructs the evaluator from the committed journal prefix ending at B's anchor. It uses the same journal, allocator snapshot and representation plan that `tau_reconstruction` uses at startup, and it reads no node-local `rule_effects`. Two nodes that hold the same canonical chain therefore give the same answer for B. The answer carries B's hash and height and the anchor it was built from.
- **Registry clauses at B.** They come from the committed clause registry at B, which is part of the state at B, not from receipts.
- **Limits.**
  - A block that is not on the canonical chain returns `not_canonical` with the current tip.
  - A block below the last journal `RESET` is answered from the reset baseline and says so.
  - Blocks from before the journal existed (`REBUILD_MISSING`) return `not_recorded` rather than a guess.

### 2. The authority rules now on main

The registry part of the answer lists the account's whole chain, not only the o5 clause:

- **R0 to R(top).** R0 is the o5 policy at index 5, and R1–R4 sit at `0xFFFFFFFF − (L−1)`. For each level the answer gives its body, sha256 and the block and transaction that registered it.
- **The judge of each change kind.** Per `docs/approvals.md`, the judge is `R(min(target + 1, top))`, or `none` when no authority rule exists.
- **Open requests.** Any open `rule_change_request` with its current failure reason. That reason is labelled node-local, as the docs say.

The chain is read from the committed registry at the requested block. Shared-spec units are reported separately: authority rules never enter the shared spec.

### 3. During a rebuild and after a reorganisation

- **Separate worker.** The view never borrows the authority's worker, so its state (`UNINITIALIZED`, `LENT`, `UNAVAILABLE`) does not change the answer. The view builds its own worker from a committed anchor.
- **Verified before serving.** A reconstruction whose descriptor shows mismatches against the anchor is discarded, and the call returns `unavailable` with the reason. Nothing partial is served.
- **During a chain switch.** While the canonical head is being swapped (a reorg in progress), the call returns `VIEW_UNAVAILABLE` and the client retries. The read takes the same lock the block swap holds, so it never mixes two tips.
- **After a reorganisation.**
  - Answers are cached per anchor id and are never served for another anchor.
  - A request pinned to a block that is no longer canonical gets `not_canonical`.
  - The tip answer is rebuilt from the new branch's journal. A unit whose displacing block was orphaned reports `in_force` again, and the reorg test checks exactly that.

### 4. What the live check compares

The sha256 of the text is not compared. You are right that the authority's worker feeds address streams at another width than a fresh interpreter, so the runtime texts can legitimately differ. Two changes:

- **The answer shows the canonical text only**, never the runtime (shrunk) text, per the invariant in `tau_shrink`.
- **Agreement is proven on semantic fingerprints.** The reconstruction replays every committed journal entry and checks each recorded `result_fingerprint` with `tau_journal.compare`. Those fingerprints are representation-independent by design. The answer reports `verified: {entries, matched, anchor_id}`, and a single divergence makes it `unavailable` (`DivergenceError`). That is the evidence that the view describes the state the network executed, without reading the live interpreter.

### 5. Numbers on the pinned engine

All measurements in the design were taken on c3ea334. I am rebuilding the native module at the pin 6ea436e8, and I will post as a follow-up, before asking for approval:

- the per-unit timings again;
- the status table of the probe and the resend on that engine;
- the two-node run.

Questions: (a) Is replaying the committed journal prefix the source you want for answers at earlier blocks, or should earlier blocks be limited to a recent window? (b) For an answer below a `RESET`, is reporting from the reset baseline acceptable?
