# LLM-ERC20 — contestable ERC20 with LLM-adjudicated re-settlement

A GenLayer Intelligent Contract (GenVM / Python) that turns every token transfer into an
**contestable claim**: transfers settle optimistically, and any settled transfer can later be
re-adjudicated by an LLM validator committee that either confirms it or rolls it back onchain.

## Why it matters

Most "AI + token" contracts bolt an LLM onto an offchain bot. Here the LLM verdict *is* consensus:
the leader proposes a verdict against a strict, deterministic checklist, and validators must
reproduce the same decision (within a bounded score gap) before the transfer is confirmed or
reverted. No offchain state, no external services, no trusted oracle.

## Mechanism

1. `transfer()` and `transfer_from()` share one settlement path (`_settle`). Both record their
   **preconditions**: sender, recipient, operator, amount, allowance reserved, both balances
   before, the recipient's locked balance before, pause flag, timestamp.
2. The credit lands in the recipient's **locked** balance and becomes spendable at
   `finalize(tx_id)` once `CHALLENGE_WINDOW` (1800 s) has elapsed.
3. `challenge_transfer(tx_id)` re-adjudicates a settlement against a fixed checklist (amount,
   pre-settlement balance, canonical addresses, operator/allowance consistency, pause flag,
   record self-consistency). The verdict (`confirm` / `rollback`) plus its reasoning string are
   stored **onchain**.
4. Reversal never depends on the recipient still holding the money: before finality the credit
   is still escrowed, so the rollback always executes; after finality (inside `LATE_WINDOW`,
   7 days) the **recovery ladder** runs — the debtor's spendable balance, then the insurance
   reserve, then an onchain receivable that future inflows pay down automatically.
5. Validators re-run the identical prompt logic and only accept when decisions match —
   equivalence checking keeps the LLM from being a single point of trust.

## Allowances and addresses

- A delegated transfer reserves the allowance at execution and records the operator on the
  settlement, so it is challengeable on exactly the same terms as a direct one.
- A rollback restores the reserved allowance only if the owner has not re-approved since
  (`approve` bumps a per-pair `approval_epoch`); `approve(spender, 0)` followed by a rollback
  cannot resurrect a revoked approval. An unlimited approval is never decremented or restored.
- Every address input is validated and canonicalized to lowercase `0x` + 40 hex: lowercase,
  uppercase and correctly EIP-55 checksummed spellings of one account hit the same balance and
  allowance keys, while the zero address, bad length, non-hex and bad checksums are rejected.

## Guarantees

`total_supply == Σ spendable + Σ locked + insurance` holds after every operation: no rollback
path mints or burns, and a shortfall is carried as a receivable rather than printed.

## Reusable primitive

The **contestable-transfer pattern** — *record preconditions at settlement → re-adjudicate later
via LLM consensus → roll back on failure, with escrow and a recovery ladder behind the
reversal* — is token-agnostic. It drops onto any asset, escrow, or accounting primitive that
would otherwise need a human dispute process.

## Evidence

- Round-1 deployment on GenLayer Studio (chain 61999):
  `0x8B0C3DFC27e7710A7B68f1fE81838C1006B1d0a5`
- Round-2 review: branch `fix/steward-round2` — `EVIDENCE.md` carries the change log, the
  point-by-point mapping to the review and the evidence matrix.
- Round-2 build, testnet instance: `0x43215f2ce9607Cba96ca96198719188f25c5d7C0`
  (deploy `0x21fce384…19167`, constructor `(1_000_000, 10_000, 60, 1)` — 60 s challenge window,
  `dev_mode = 1` so the rollback branch can be exercised inside one session).
- Round-2 build, production configuration: `0x35688fe25cb9471Ca8b2605a9F4ef9C2F694933F`
  (deploy `0x05cb76c0…972b76`, constructor `(1_000_000, 10_000, 1800, 0)` — the default
  30-minute window; `dev_forge_settlement` is rejected there).
- Local state-machine tests: `python tests/test_llm_erc20.py` → 18 passed, 0 failed. Direct and
  delegated settlements reach both confirm and rollback, equivalent address spellings share one
  key, a rollback filed after the recipient spent the credit goes through the recovery ladder,
  the receivable is repaid by the next inflow, and 200 randomized operations stay inside the
  supply invariant.
- Transaction trail with explorer links: `EVIDENCE.md` § "On-chain evidence" — direct settlement
  and finality, delegated settlement confirmed by the LLM checkpoint, rollback of a forged
  settlement, rollback of a settled-and-spent credit through the recovery ladder, receivable
  repayment, rejected address spellings, and Σ spendable + Σ locked + insurance read back as
  `total_supply`. Raw records and the scripts that produced them: `deploy/`.

## Files

- `llm_erc20.py` — the contract
- `tests/test_llm_erc20.py`, `tests/genlayer.py` — state-machine tests and the GenVM shim they
  run against
- `EVIDENCE.md` — round-2 change log and evidence
- `llm_erc20.patch` — the cumulative diff against the pre-review revision
- `verify.sh` — one command: the tests, then a check that the patch rebuilds this exact
  `llm_erc20.py`
- `deploy/` — the Studio scripts (`ev1.mjs`…`checkinv.mjs`), `evidence.json` with the recorded
  runs, and the two deployment records (no keys)
