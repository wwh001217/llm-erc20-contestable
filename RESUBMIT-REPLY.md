# Reply for the Steward (paste into "Edit / Resubmit")

Thanks for the review. All four points are implemented in `llm_erc20.py` on branch
`fix/steward-round2` (code commit `399130e`, extended by `84bf90d` with the
deployment parameters used below). `EVIDENCE.md` maps each point to the change and
to the evidence that proves it, and `llm_erc20.patch` is the cumulative diff
against the pre-review revision.

**1. `transfer_from` now records its settlement, and the allowance policy is defined.**
It goes through the same `_settle()` path as `transfer()` and stores the full
record: `operator`, `allowance_reserved`, `approval_epoch`, plus the preconditions
(sender, recipient, operator, amount, balances before, pause flag, timestamp). The
allowance is reserved at execution (ERC20 semantics) and restored on rollback only
while the approval epoch is unchanged — `approve()` bumps that epoch, so
`approve(spender, 0)` followed by a rollback cannot resurrect a revoked approval,
and an unlimited approval is never decremented or restored.

**2. Addresses are validated and canonicalized.**
`_canon()` runs on every address input and on every address read out of storage:
lowercase, uppercase and correctly EIP-55 checksummed spellings collapse to one
key, so equivalent spellings hit the same balance and the same allowance. The zero
address, wrong length, non-hex and bad-checksum spellings are rejected. EIP-55
needs keccak-256, so the contract carries a pure-Python keccak-f[1600] checked
against the standard `""`/`"abc"` vectors and four published EIP-55 examples.

**3. Rollback still executes after the recipient spent the credit.**
Settlement is provisional: the credit lands in the recipient's `locked` balance and
becomes spendable at `finalize()` after the challenge window (1800 s by default,
a constructor argument).
- pre-finality challenge → reversal from escrow, which cannot fail for lack of funds;
- post-finality challenge within 7 days → recovery ladder: the debtor's spendable
  balance, then the insurance reserve, then an on-chain receivable that future
  inflows pay down automatically (`get_receivable(debtor, creditor)`).

No path mints or burns: `total_supply == Σ spendable + Σ locked + insurance` after
every operation, and the invariant is asserted after every step of every test,
including 200 randomized operations.

**4. Evidence, locally and on chain.**

Locally, `python tests/test_llm_erc20.py` → 18 passed, 0 failed. The matrix in
`EVIDENCE.md` §4 covers direct and delegated settlements each reaching confirm and
rollback, equivalent address spellings sharing one key, a configurable window, and
a rollback filed after the recipient already spent 95 of a 100 credit — the exact
balances are tabulated (sender 890 → 905, debtor 5 → 0, onward recipient keeps 95,
insurance 10 → 0, receivable 85, `total_supply` unchanged at 1000), followed by the
next inflow repaying the receivable 85 and delivering 15.

On Studio (chain 61999) the build is deployed twice; every row of `EVIDENCE.md`
§ "On-chain evidence" links its transactions to the explorer:

- testnet instance `0x43215f2ce9607Cba96ca96198719188f25c5d7C0`, constructor
  `(1000000, 10000, 60, 1)` — a 60 s window so a finality fits in one session;
- `tx-0` (direct transfer, A→B 100) settled with the credit locked, then
  `finalize()` after the window → `CONFIRMED`, spendable 100;
- `tx-1` delegated `transfer_from(A, B, 200)` through operator C, after A approved C 500: the record carries
  `operator = C`, `allowance_reserved = 200`, `approval_epoch`; the allowance goes
  500 → 300 at execution and is still 300 after the challenge, and the LLM
  checkpoint returns `confirm`;
- `tx-3` a forged settlement (recorded pre-balance 29 for a 30 transfer) is
  adjudicated `rollback` and refunded from escrow, balances unchanged;
- `tx-4`/`tx-5` a 20 000 credit (forged precondition) finalized, 19 900 of it spent onward to D, then challenged
  late: `rollback`, the ladder pays 100 from the debtor and 10 000 from insurance
  and leaves C owing A 9 900, D's 19 900 untouched, `total_supply` still 1 000 000;
  the next 10 000 inflow pays the receivable (9 900 to A, 100 to C, receivable 0);
- an address spelling with a wrong EIP-55 checksum, the zero address and `0x1234`
  all end `FINISHED_WITH_ERROR`;
- Σ spendable + Σ locked + insurance reads back from the deployed contract as
  `total_supply` (979 650 + 300 + 50 + 100 + 19 900 + 0 = 1 000 000);
- the production configuration `0x35688fe25cb9471Ca8b2605a9F4ef9C2F694933F`
  (window 1800, `dev_mode = 0`) rejects `dev_forge_settlement`.

One affordance deserves to be stated plainly rather than buried: a correct
contract cannot produce a fraudulent record, so the rollback branch is unreachable
onchain by construction. `dev_forge_settlement` (minter-only, `dev_mode = 1` only)
settles real funds while recording a precondition that cannot be true
(`sender_balance_before = amount - balance_shortfall`); a challenge on it is a
genuine fraud finding at the LLM checkpoint and the rollback executes for real. It
cannot be called on the production instance, which is deployed with `dev_mode = 0`.

Reproduce: `python tests/test_llm_erc20.py` → 18 passed, 0 failed; the chain scripts
and their recorded output are in `deploy/` (`deploy/README.md` has the commands).
