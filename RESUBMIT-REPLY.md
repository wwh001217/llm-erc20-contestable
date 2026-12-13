# Reply for the Steward (paste into "Edit / Resubmit")

Thanks for the review. All four points are implemented in `llm_erc20.py` on branch
`fix/steward-round2` (code commit `399130e`). `EVIDENCE.md` maps each point to the
change and to the test that proves it, and `llm_erc20.patch` is the diff.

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
becomes spendable at `finalize()` after the 1800 s challenge window.
- pre-finality challenge → reversal from escrow, which cannot fail for lack of funds;
- post-finality challenge within 7 days → recovery ladder: the debtor's spendable
  balance, then the insurance reserve, then an on-chain receivable that future
  inflows pay down automatically (`get_receivable(debtor, creditor)`).

No path mints or burns: `total_supply == Σ spendable + Σ locked + insurance` after
every operation, and the invariant is asserted after every step of every test,
including 200 randomized operations.

**4. Evidence.**
`EVIDENCE.md` §4 is the matrix: direct and delegated settlements each reaching
confirm and rollback, equivalent address spellings sharing one key, and a
rollback filed after the recipient already spent 95 of a 100 credit — the exact
balances are tabulated (sender 890 → 905, debtor 5 → 0, onward recipient keeps 95,
insurance 10 → 0, receivable 85, `total_supply` unchanged at 1000), followed by the
next inflow repaying the receivable 85 and delivering 15.

Reproduce: `python tests/test_llm_erc20.py` → 15 passed, 0 failed.

**Still coming, before 2026-12-27:** the round-2 build redeployed on Studio
(chain 61999) and the transaction trail with explorer links — direct and delegated
settlement, confirm, rollback, an equivalent-spelling transfer, and a
spent-then-challenged rollback with its receivable repayment.
