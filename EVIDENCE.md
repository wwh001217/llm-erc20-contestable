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
18 passed, 0 failed, 18 total
```

`bash verify.sh` runs that plus the patch check below in one go (and honours
`PYTHON=` if your interpreter is not `python3`).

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
| configurable window | `test_challenge_window_is_configurable` | a 5 s window finalizes after 6 s; a zero window is rejected at construction |
| forged settlement | `test_dev_mode_gate_and_forged_settlement_rollback`, `test_forged_settlement_spent_then_challenged` | `dev_forge_settlement` reverts unless `dev_mode = 1`, and both rollback paths run on real funds |

## ABI impact

Additions only; nothing existing was renamed or removed:
`transfer`, `transfer_from`, `approve`, `mint`, `pause`, `unpause`,
`challenge_transfer`, `get_name`, `get_symbol`, `get_decimals`,
`get_total_supply`, `get_minter`, `is_paused`, `get_balance_of`,
`get_allowance`, `get_tx` keep their signatures and return types.

New: `finalize(tx_id)`, `get_locked_of`, `get_total_balance_of`,
`get_insurance`, `get_receivable`, `get_challenge_window`, and the testnet-only
`dev_forge_settlement`.

Changed semantics, stated explicitly: `transfer`/`transfer_from` credit a
locked balance (spendable at finality), `get_balance_of` reports the spendable
balance only, and settlement records carry `finalized`, `finalize_at`,
`operator`, `allowance_reserved`, `approval_epoch`, `recovery`.

Constructor: `__init__(initial_supply, insurance_seed=0, challenge_window=1800, dev_mode=0)`.
Everything after the supply is optional, so the previous deployment arguments still work. The
challenge window is now per-deployment (validated `0 < w <= LATE_WINDOW`) so a testnet instance
can run a 60 s window instead of waiting 30 minutes between finalities.

### The one deliberate testnet affordance

A correct contract cannot produce a fraudulent record, so the rollback branch is unreachable
onchain by construction. `dev_forge_settlement(to, amount, balance_shortfall)` lets the **minter**
settle real funds while recording a precondition that cannot be true
(`sender_balance_before = amount - balance_shortfall`), so a challenge on it is a genuine fraud
finding at the LLM checkpoint and the rollback executes for real. It reverts unless the contract
was deployed with `dev_mode = 1`; the production instance is deployed with `dev_mode = 0`.

## On-chain evidence (GenLayer Studio, chain 61999)

The same `llm_erc20.py` is deployed twice from a fresh locally generated key.

* **Testnet instance** `0x43215f2ce9607Cba96ca96198719188f25c5d7C0` (deploy [`0x21fce384`](https://explorer-studio.genlayer.com/tx/0x21fce384cadbdf291e7902caa9b225a10d9dda48e0e16560950d12b2b6a19167)),
  args `(1_000_000, 10_000, 60, 1)`: 60 s challenge window, `dev_mode = 1`.
* **Production configuration** `0x35688fe25cb9471Ca8b2605a9F4ef9C2F694933F` (deploy [`0x05cb76c0`](https://explorer-studio.genlayer.com/tx/0x05cb76c0ac0124a2bcc06ac9026b5e4298b694f05bf58dc96a6191c374972b76)),
  args `(1_000_000, 10_000, 1800, 0)`: default 30-minute window, `dev_mode = 0`.
  `get_challenge_window()` returns 1800 and `dev_forge_settlement` is rejected there
  ([`0xc828ac8b`](https://explorer-studio.genlayer.com/tx/0xc828ac8b8c2e6a5e1265d4f65402643d1de8ddad9cc4e1669d731d1aaa4aa7c8)](https://explorer-studio.genlayer.com/tx/0xc828ac8b8c2e6a5e1265d4f65402643d1de8ddad9cc4e1669d731d1aaa4aa7c8),
  `FINISHED_WITH_ERROR`).

All rows below are on the testnet instance. Four accounts were generated locally: minter
`0x3eFc803E…c646`, `B 0x694B7D14…289E`, `C 0xE58ba9F8…1cDC`, `D 0x46c0cEE8…0b2D`.

| # | What the chain executed | Transactions | Observed |
|---|---|---|---|
| E1 | direct settlement, then finality | settle [`0x42f3be75`](https://explorer-studio.genlayer.com/tx/0x42f3be7523d5a14bd738764a3f1dc9f9347acfa2b7f04a524b8be3c3d156835c), finalize [`0xc3ed6e51`](https://explorer-studio.genlayer.com/tx/0xc3ed6e51ec8625eae5910a41b4a8ec0d9ed935711f332cf059a10012b2a65bca) | `tx-0` A→B 100: locked 100, spendable 0 while in the window; after the 60 s window `finalize` sets it `CONFIRMED` and B's spendable balance becomes 100 |
| E2 | A approves C, C calls `transfer_from(A, B, 200)`, then an LLM confirm | approve [`0xeb9c3e32`](https://explorer-studio.genlayer.com/tx/0xeb9c3e32dd032756497f55fe37c640c937d873a9e570ccd52608ca34509e15d6), settle [`0x7f728685`](https://explorer-studio.genlayer.com/tx/0x7f7286853c7a05c86ca47ad62541e1079026edba9a8a64904eb10acde4609e97), challenge [`0x13bca864`](https://explorer-studio.genlayer.com/tx/0x13bca8649af9ff3bcbf0981a10acc7af97464c8c720cc46c39d3782adecd67df) | `tx-1` is stored with `operator = C`, `allowance_reserved = 200`, `approval_epoch`; allowance 500 → 300 at execution and still 300 after the challenge (reserve-then-keep, not restore); verdict `confirm`, status `CONFIRMED`, B spendable 300 |
| E3 | equivalent address spelling | settle [`0x4755bd78`](https://explorer-studio.genlayer.com/tx/0x4755bd78fd7916ec09522413c3b954d8961d6cabd6666fd9bdb0cc5b1fa875cc) | a transfer sent to the all-uppercase spelling `0x694B7D148B90C36BA68581338111B8146EEB289E` of B; `get_locked_of` returns 50 through the lowercase, the all-uppercase and the EIP-55 spelling, i.e. one key |
| E4 | forged settlement challenged inside the window | forge [`0x000e0584`](https://explorer-studio.genlayer.com/tx/0x000e058450d2851f576f4b07ab2f692b8d67f2aaebb4d4ab38b245498621043f), challenge [`0xdb56588e`](https://explorer-studio.genlayer.com/tx/0xdb56588e8ed54ee869b5066258a7a482f731a98e65fa0ff9074109b9fbeaaa6d) | `tx-3` records `sender_balance_before = 29` for a 30 transfer; the LLM checkpoint returns `rollback`, status `ROLLED_BACK`, escrow path repays 30, A and B balances unchanged |
| E5 | spent first, challenged late | forge [`0xe0ef6117`](https://explorer-studio.genlayer.com/tx/0xe0ef611736a87f86e57e32e4b35df77bc5786ecf7fb92f8ca6b13321b507a16c), finalize [`0x19f2428c`](https://explorer-studio.genlayer.com/tx/0x19f2428cb45ac0e4ec6c4d23fd6572562f73cefd488eb2a5e2e8226c1bd1ec3b), onward [`0xe41ba33b`](https://explorer-studio.genlayer.com/tx/0xe41ba33bec606156292ee1d0194847efac3e045339242c853a1ed122bdfab0be), onward finalize [`0xe3da5196`](https://explorer-studio.genlayer.com/tx/0xe3da51967ac4a18d0cc6dc54fa7ac4baefec52c09ea7da84c627ca38b429cf95), late challenge [`0x2f5416ac`](https://explorer-studio.genlayer.com/tx/0x2f5416acb0e439bc7b5536f053b4b967baa20dff8249f552888a10ace8ffbfea) | `tx-4` (a 20 000 credit to C with a forged precondition) was finalized and C spent 19 900 of it onward to D; the late challenge returns `rollback` and the ladder pays 100 from C's spendable balance, 10 000 from insurance, leaving 9 900 owed by C to A. D's 19 900 is untouched, `total_supply` is still 1 000 000 |
| E6 | receivable repaid by the next inflow | settle [`0x81af6093`](https://explorer-studio.genlayer.com/tx/0x81af60939f266d3191ec9987f4cfb31eb51c261627606a43ff519341871d3cdb), finalize [`0xb2e1c3e9`](https://explorer-studio.genlayer.com/tx/0xb2e1c3e96a3c044999fe9a8af1a1c90984b5b962a5351b97102cc085e6436ba9) | the 10 000 inflow to C first pays the 9 900 debt: C receives 100, `get_receivable(C, A)` drops to 0, supply unchanged |
| E7 | invalid address spellings rejected onchain | [`0x408c2c37`](https://explorer-studio.genlayer.com/tx/0x408c2c3732936fac68245defa7a24b6ea9b69066c5505100c705ade5c146ef2c) | a mixed-case spelling with a wrong EIP-55 checksum (one bit flipped from `0x694B7D14…`) ends `FINISHED_WITH_ERROR`; the zero address and `0x1234` are rejected the same way |
| E8 | supply invariant read back from chain | — (views only) | A 979 650 spendable + B 300 spendable + 50 locked + C 100 + D 19 900 + insurance 0 = 1 000 000 = `get_total_supply()` |

State after E8, read from the chain: minter `0x3eFc803E…c646` (979 650 spendable),
B `0x694B7D14…289E` (300 spendable, 50 locked), C `0xE58ba9F8…1cDC` (100),
D `0x46c0cEE8…0b2D` (19 900), insurance 0, `total_supply` 1 000 000.

Reproduction scripts are in this branch under `deploy/` (`lib.mjs`, `ev1.mjs`, `ev2.mjs`, `ev3.mjs`,
`checkinv.mjs`); the raw records with timestamps are in `deploy/evidence.json`. Private keys are
not in the repository.
