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

1. `transfer()` settles optimistically and records its **preconditions**: sender, recipient,
   amount, both balances before, pause flag, timestamp.
2. `challenge_transfer(tx_id)` re-adjudicates a settled transfer. The LLM evaluates a fixed
   4-point checklist:
   - amount > 0
   - sender had sufficient balance at settlement
   - recipient is a valid `0x` + 40 hex address
   - contract was not paused at settlement
3. The verdict (`confirm` / `rollback`) plus its reasoning string are stored **onchain**.
   A `rollback` restores the balances; `confirm` marks the transfer final.
4. Validators re-run the identical prompt logic and only accept when decisions match —
   equivalence checking keeps the LLM from being a single point of trust.

## Reusable primitive

The **contestable-transfer pattern** — *record preconditions at settlement → re-adjudicate later
via LLM consensus → roll back on failure* — is token-agnostic. It drops onto any asset, escrow,
or accounting primitive that would otherwise need a human dispute process.

## Evidence

- Deployed on GenLayer Studio (chain 61999): `0x8B0C3DFC27e7710A7B68f1fE81838C1006B1d0a5`
- Studio explorer: https://explorer-studio.genlayer.com/address/0x8B0C3DFC27e7710A7B68f1fE81838C1006B1d0a5
- Import into Studio: https://studio.genlayer.com/?import-contract=0x8B0C3DFC27e7710A7B68f1fE81838C1006B1d0a5
- Live test run: 22/24 checks passed across 8 reads + 8 writes, including a real
  `challenge_transfer` whose committee verdict (`confirm`) and reasoning are stored onchain;
  the 2 expected-negative tests (over-balance transfer, transfer while paused) correctly reverted.

## Files

- `llm_erc20.py` — the contract
