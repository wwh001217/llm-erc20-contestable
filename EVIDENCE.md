# LLM-ERC20 — Steward round-2 review: changes and evidence

Submission `8c146cd3…`, repository `wwh001217/llm-erc20-contestable`,
branch `fix/steward-round2`, file `llm_erc20.py` (GenVM Python, chain 61999).

Everything below is reproducible from the repository: `tests/test_llm_erc20.py`
runs the contract against a small API-faithful GenVM shim (`tests/genlayer.py`,
no chain, no consensus, deterministic clock and LLM verdict injected by the
test). Patches: `llm_erc20.patch` applies to the previous revision of
`llm_erc20.py` and reproduces the current file byte for byte.

```
python tests/test_llm_erc20.py
15 passed, 0 failed, 15 total
```

## 1. `transfer_from` returns a txid but stores no record — fixed

The previous code debited the sender, credited the recipient and returned
`self._new_tx_id()` without ever writing `self.txs[tx_id]`. The txid pointed at
nothing, so a delegated transfer could not be challenged, and the allowance was
decremented before settlement with no stated policy for a reversal.

`transfer` and `transfer_from` now share one settlement path, `_settle()`. A
delegated settlement records `operator`, `allowance_reserved`,
`approval_epoch` and the operator inside `preconditions`, so it is
challengeable on exactly the same terms as a direct one.

Allowance policy (explicit, and enforced in code, not by the model):

* reserved at execution time, the ERC20 semantic — `_reserve_allowance()`
  decrements before the transfer and never after;
* restored on rollback only when the owner has not re-approved in the
  meantime — `approve()` bumps a per-`(owner, spender)` `approval_epoch`, and
  `_restore_allowance()` refuses to restore into a different epoch, so
  `approve(spender, 0)` followed by a rollback cannot resurrect a revoked
  approval;
* an unlimited approval (`2^256-1`) is neither decremented nor restored.

Tests: `test_delegated_transfer_is_recorded_and_challengeable`,
`test_allowance_cannot_be_double_spent`, `test_revoked_approval_is_not_resurrected`,
`test_infinite_allowance_is_never_restored`.

## 2. Address inputs are validated and canonicalized — fixed

`_canon()` is applied to every address input and to every address read out of
storage unless it is already canonical: `transfer`, `transfer_from`, `approve`,
`mint`, `pause`/`unpause` (minter comparison), and the views `get_balance_of`,
`get_locked_of`, `get_total_balance_of`, `get_allowance`, `get_receivable`.

It accepts lowercase, uppercase and correctly EIP-55 checksummed mixed case,
and rejects: missing `0x`, wrong length, non-hex characters, the zero address,
and a mixed-case spelling whose checksum does not verify. EIP-55 needs
keccak-256, so the contract carries a small pure-Python keccak-f[1600]
implementation (`_keccak256`), verified against the standard vectors for `""`
and `"abc"` and against four published EIP-55 examples.

Every accepted spelling maps to one lowercase key, so `0xAbC…`, `0xabc…` and the
checksummed spelling are the same balance and the same allowance.

Tests: `test_address_spellings_share_one_key`, `test_bad_addresses_are_rejected`,
`test_crypto_vectors`.

## 3. Rollback after the recipient already spent it — fixed

Settlement is now provisional, which is what makes the rollback unconditional:

* `transfer`/`transfer_from` credit the recipient's `locked` balance, not its
  spendable balance. The credit becomes spendable at `finalize(tx_id)` once
  `CHALLENGE_WINDOW` (1800 s) has elapsed.
* A challenge before finality reverses from escrow. This path cannot fail for
  lack of funds: the money is still locked.
* A challenge after finality, inside `LATE_WINDOW` (7 days), runs the recovery
  ladder in `_make_whole()`: the debtor's spendable balance, then the insurance
  reserve, then an on-chain receivable (`get_receivable(debtor, creditor)`) that
  future inflows pay down automatically in `_pay_receivables()`.
* No path mints or burns. `total_supply == Σ spendable + Σ locked + insurance`
  holds after every operation; the test harness asserts it after every step,
  including 200 randomized operations in `test_fuzz_supply_invariant`.

Worked example asserted in `test_rollback_after_recipient_spent_uses_recovery_ladder`
(supply 1000, insurance seed 10 → minter 990):

| step | A (sender) | B (recipient) | C (onward) | insurance | receivable B→A |
|---|---|---|---|---|---|
| A→B 100, finalized | 890 | 100 | 0 | 10 | 0 |
| B→C 95, finalized | 890 | 5 | 95 | 10 | 0 |
| late challenge on A→B | 905 | 0 | 95 | 0 | 85 |

B's 5 and the 10 in the pool pay 15; the remaining 85 is booked as a receivable
instead of being minted, and C — an innocent onward recipient — keeps its 95.
`test_receivable_is_paid_by_the_next_inflow` then shows the next inflow to B
paying A 85 and delivering only the remaining 15 to B, with `total_supply`
still 1000.

## 4. Evidence matrix: direct/delegated × confirm/rollback

| path | test | asserted outcome |
|---|---|---|
| direct → confirm | `test_direct_settlement_is_provisional_then_final` | `SETTLED` + locked 100 → `finalize` → `CONFIRMED`, B spendable 100 |
| direct → rollback | `test_direct_rollback_before_finality_is_escrow` | `ROLLED_BACK`, escrow paid 100, A 1000, B 0 |
| delegated → confirm | `test_delegated_transfer_is_recorded_and_challengeable` | record has `operator=C`, `allowance_reserved=200`; challenge → `CONFIRMED`; allowance 500→300 |
| delegated → rollback | same test | `ROLLED_BACK`; allowance 300→500; A 1000 |
| equivalent spellings | `test_address_spellings_share_one_key` | lowercase, uppercase and EIP-55 spellings all read `locked = 15` |
| illegal address | `test_bad_addresses_are_rejected` | zero, short, non-hex, bad checksum rejected on writes and views |
| spent-then-challenged | `test_rollback_after_recipient_spent_uses_recovery_ladder` | table above; supply unchanged |
| shortfall repaid | `test_receivable_is_paid_by_the_next_inflow` | receivable 85 → 0, B receives 15 |
| invariant under load | `test_supply_invariant_under_mixed_load`, `test_fuzz_supply_invariant` | `total_supply` constant across mixed and 200 random operations |

## ABI impact

Additions only; nothing existing was renamed or removed:
`transfer`, `transfer_from`, `approve`, `mint`, `pause`, `unpause`,
`challenge_transfer`, `get_name`, `get_symbol`, `get_decimals`,
`get_total_supply`, `get_minter`, `is_paused`, `get_balance_of`,
`get_allowance`, `get_tx` keep their signatures and return types.

New: `finalize(tx_id)`, `get_locked_of`, `get_total_balance_of`,
`get_insurance`, `get_receivable`, `get_challenge_window`.

Changed semantics, stated explicitly: `transfer`/`transfer_from` credit a
locked balance (spendable at finality), `get_balance_of` reports the spendable
balance only, the constructor takes an optional second argument
`insurance_seed` (defaults to 0, i.e. previous behaviour), and settlement
records carry `finalized`, `finalize_at`, `operator`, `allowance_reserved`,
`approval_epoch`, `recovery`.

## Still to do on-chain

The code and the state machine are verified locally. The Studio deployment and
the transaction trail (direct and delegated settlement, confirm, rollback,
equivalent-spelling transfer, spent-then-challenged rollback, receivable
repayment) with explorer links will be posted on this submission before the
2026-12-27 deadline.
