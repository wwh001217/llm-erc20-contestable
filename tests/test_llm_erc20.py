"""State-machine tests for the patched GenVM contract (local, shim-backed).

Run:  python test_llm_erc20.py
Each test prints PASS/FAIL; the process exits non-zero on any failure.
"""

import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import genlayer as G
try:
    import llm_erc20 as M
except ImportError:
    import llm_erc20_patched as M
LlmErc20 = M.LlmErc20

A = "0x1111111111111111111111111111111111111111"
B = "0x2222222222222222222222222222222222222222"
C = "0x3333333333333333333333333333333333333333"
D = "0x4444444444444444444444444444444444444444"
ZERO = "0x" + "00" * 20
MIXED = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"

CLOCK = {"t": 1_800_000_000}
M._now = lambda: CLOCK["t"]


def bump(seconds):
    CLOCK["t"] += seconds


def new_token(supply=1000, seed=0, minter=A, window=1800, dev=0):
    G.set_sender(minter)
    return LlmErc20(supply, seed, window, dev)


def bal(token, who):
    return token.get_balance_of(who)


def locked(token, who):
    return token.get_locked_of(who)


def check_supply(token, where=""):
    spendable = sum(int(v) for v in token.balances.values())
    in_flight = sum(int(v) for v in token.locked.values())
    total = spendable + in_flight + int(token.insurance)
    assert total == int(token.total_supply), (
        f"supply invariant broken {where}: {total} != {int(token.total_supply)}"
    )


def expect_error(fn, needle, where=""):
    try:
        fn()
    except G.UserError as exc:
        assert needle in str(exc), f"{where}: wrong error {str(exc)!r}, wanted {needle!r}"
        return
    raise AssertionError(f"{where}: expected UserError containing {needle!r}")


# --------------------------------------------------------------------------
# Steward point 3: provisional settlement + finality
# --------------------------------------------------------------------------

def test_direct_settlement_is_provisional_then_final():
    token = new_token()
    G.set_sender(A)
    tx = token.transfer(B, 100)
    assert tx == "tx-0"
    assert bal(token, A) == 900
    assert bal(token, B) == 0, "recipient must not be able to spend before finality"
    assert locked(token, B) == 100
    check_supply(token, "after settle")

    expect_error(lambda: token.finalize(tx), "challenge window", "early finalize")
    bump(M.CHALLENGE_WINDOW + 1)
    assert token.finalize(tx) == "CONFIRMED"
    assert bal(token, B) == 100 and locked(token, B) == 0
    rec = json.loads(token.get_tx(tx))
    assert rec["status"] == "CONFIRMED" and rec["finalized"] is True
    check_supply(token, "after finalize")


def test_direct_rollback_before_finality_is_escrow():
    token = new_token()
    G.set_sender(A)
    tx = token.transfer(B, 100)
    G.set_decision("rollback", 95, "forged settlement")
    G.set_sender(C)
    assert token.challenge_transfer(tx) == "ROLLED_BACK"
    assert bal(token, A) == 1000 and bal(token, B) == 0 and locked(token, B) == 0
    rec = json.loads(token.get_tx(tx))
    assert rec["status"] == "ROLLED_BACK"
    assert rec["recovery"]["mode"] == "escrow" and rec["recovery"]["paid"] == 100
    check_supply(token, "after escrow rollback")
    expect_error(lambda: token.challenge_transfer(tx), "already rolled back", "double challenge")


# --------------------------------------------------------------------------
# Steward point 1: transfer_from recorded, delegated, challengeable, allowance defined
# --------------------------------------------------------------------------

def test_delegated_transfer_is_recorded_and_challengeable():
    token = new_token()
    G.set_sender(A)
    token.approve(C, 500)
    assert token.get_allowance(A, C) == 500

    G.set_sender(C)
    tx = token.transfer_from(A, B, 200)
    rec = json.loads(token.get_tx(tx))
    assert rec["operator"] == C, "operator must be recorded on the settlement"
    assert rec["allowance_reserved"] == 200
    assert rec["amount"] == 200 and rec["from"] == A and rec["to"] == B
    assert token.get_allowance(A, C) == 300, "allowance must be reserved at execution"
    assert bal(token, A) == 800 and locked(token, B) == 200
    check_supply(token, "after delegated settle")

    G.set_decision("rollback", 90, "delegated transfer disputed")
    assert token.challenge_transfer(tx) == "ROLLED_BACK"
    assert token.get_allowance(A, C) == 500, "rollback must restore the reserved allowance"
    assert bal(token, A) == 1000 and locked(token, B) == 0
    check_supply(token, "after delegated rollback")

    # the confirmed path goes through the same adjudication
    G.set_decision("confirm", 95, "settlement matches ledger")
    tx2 = token.transfer_from(A, B, 100)
    assert token.challenge_transfer(tx2) == "CONFIRMED"
    assert bal(token, B) == 100 and locked(token, B) == 0
    check_supply(token, "after delegated confirm")


def test_allowance_cannot_be_double_spent():
    token = new_token()
    G.set_sender(A)
    token.approve(C, 100)
    G.set_sender(C)
    token.transfer_from(A, B, 60)
    assert token.get_allowance(A, C) == 40
    expect_error(lambda: token.transfer_from(A, B, 60), "insufficient allowance", "over-reserve")
    assert token.get_allowance(A, C) == 40
    check_supply(token, "after rejected over-reserve")


def test_revoked_approval_is_not_resurrected():
    token = new_token()
    G.set_sender(A)
    token.approve(C, 500)                      # epoch 1
    G.set_sender(C)
    tx = token.transfer_from(A, B, 100)
    G.set_sender(A)
    token.approve(C, 0)                        # epoch 2: owner revoked
    G.set_decision("rollback", 90, "disputed")
    G.set_sender(C)
    token.challenge_transfer(tx)
    assert token.get_allowance(A, C) == 0, "a revoked approval must not come back"
    assert bal(token, A) == 1000

    # re-approving afterwards must not be bumped by a stale rollback either
    token2 = new_token()
    G.set_sender(A)
    token2.approve(C, 500)
    G.set_sender(C)
    tx2 = token2.transfer_from(A, B, 100)
    G.set_sender(A)
    token2.approve(C, 300)                     # new intent: exactly 300
    G.set_decision("rollback", 90, "disputed")
    G.set_sender(C)
    token2.challenge_transfer(tx2)
    assert token2.get_allowance(A, C) == 300, "later approval must win over stale rollback"


def test_infinite_allowance_is_never_restored():
    token = new_token()
    G.set_sender(A)
    token.approve(C, M.UINT256_MAX)
    G.set_sender(C)
    tx = token.transfer_from(A, B, 100)
    assert token.get_allowance(A, C) == M.UINT256_MAX
    G.set_decision("rollback", 90, "disputed")
    token.challenge_transfer(tx)
    assert token.get_allowance(A, C) == M.UINT256_MAX, "infinite approval must stay put"
    assert bal(token, A) == 1000


# --------------------------------------------------------------------------
# Steward point 2: address validation and canonicalization
# --------------------------------------------------------------------------

def test_address_spellings_share_one_key():
    token = new_token()
    G.set_sender(A)
    lower = MIXED.lower()
    upper = "0x" + MIXED[2:].upper()

    token.transfer(MIXED, 10)                  # EIP-55 mixed case is accepted
    assert locked(token, lower) == 10, "checksummed spelling must hit the canonical key"
    assert locked(token, upper) == 10
    token.transfer(upper, 5)                   # uppercase spelling, same account
    assert locked(token, lower) == 15
    assert token.get_locked_of(MIXED) == 15
    assert token.get_balance_of(upper) == 0
    check_supply(token, "after spelling transfers")


def test_bad_addresses_are_rejected():
    token = new_token()
    G.set_sender(A)
    bad = [
        (ZERO, "zero address"),
        ("0x1234", "40 hex"),
        ("1234", "start with 0x"),
        ("0x" + "zz" * 20, "non-hex"),
        ("0x5AAeb6053F3E94C9b9A09f33669435E7Ef1BeAed", "EIP-55"),
    ]
    for value, needle in bad:
        expect_error(lambda v=value: token.transfer(v, 1), needle, f"transfer({value})")
        expect_error(lambda v=value: token.get_balance_of(v), needle, f"get_balance_of({value})")
    assert bal(token, A) == 1000
    expect_error(lambda: token.transfer(A, 1), "self-transfer", "self transfer")
    expect_error(lambda: token.transfer(B, 0), "must be positive", "zero amount")


# --------------------------------------------------------------------------
# Steward point 3 (hard case): challenge after the recipient already spent it
# --------------------------------------------------------------------------

def _spent_scenario():
    token = new_token(1000, 10)                # A=990, insurance=10
    G.set_sender(A)
    tx = token.transfer(B, 100)
    bump(M.CHALLENGE_WINDOW + 1)
    token.finalize(tx)                         # B has 100 spendable

    G.set_sender(B)
    tx2 = token.transfer(C, 95)
    bump(M.CHALLENGE_WINDOW + 1)
    token.finalize(tx2)                        # B keeps 5, C has 95
    assert bal(token, B) == 5 and bal(token, C) == 95
    check_supply(token, "after onward spend")
    return token, tx


def test_rollback_after_recipient_spent_uses_recovery_ladder():
    token, tx = _spent_scenario()
    bump(60)                                   # late challenge, inside LATE_WINDOW
    G.set_decision("rollback", 92, "recipient double-spent the provisional credit")
    G.set_sender(D)
    assert token.challenge_transfer(tx) == "ROLLED_BACK"

    rec = json.loads(token.get_tx(tx))
    ladder = rec["recovery"]
    assert ladder["mode"] == "ladder"
    assert ladder["from_debtor"] == 5
    assert ladder["from_insurance"] == 10
    assert ladder["shortfall"] == 85

    assert bal(token, A) == 905, "creditor gets debtor balance + pool payout"
    assert bal(token, B) == 0
    assert bal(token, C) == 95, "an innocent onward recipient keeps their balance"
    assert int(token.insurance) == 0
    assert token.get_receivable(B, A) == 85, "shortfall is booked as a receivable, not minted"
    check_supply(token, "after late rollback")


def test_receivable_is_paid_by_the_next_inflow():
    token, tx = _spent_scenario()
    bump(60)
    G.set_decision("rollback", 92, "disputed")
    G.set_sender(D)
    token.challenge_transfer(tx)

    G.set_sender(A)
    tx3 = token.transfer(B, 100)               # A: 905 -> 805, B locked 100
    bump(M.CHALLENGE_WINDOW + 1)
    token.finalize(tx3)

    assert bal(token, A) == 890, "receivable 85 paid to A out of B's inflow"
    assert bal(token, B) == 15, "only the remainder reaches B"
    assert token.get_receivable(B, A) == 0
    check_supply(token, "after receivable settled")


# --------------------------------------------------------------------------
# Guards and invariants
# --------------------------------------------------------------------------

def test_unknown_tx_rejected():
    token = new_token()
    expect_error(lambda: token.finalize("tx-99"), "unknown tx_id", "finalize unknown")
    expect_error(lambda: token.challenge_transfer("tx-99"), "unknown tx_id", "challenge unknown")


def test_pause_blocks_settlement_but_not_views():
    token = new_token()
    G.set_sender(A)
    token.pause()
    expect_error(lambda: token.transfer(B, 1), "paused", "paused transfer")
    assert token.get_balance_of(A) == 1000
    G.set_sender(B)
    expect_error(lambda: token.unpause(), "only minter", "non-minter unpause")
    G.set_sender(A)
    token.unpause()
    token.transfer(B, 1)
    check_supply(token, "after pause cycle")


def test_crypto_vectors():
    assert M._keccak256(b"").hex() == (
        "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    )
    assert M._keccak256(b"abc").hex() == (
        "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"
    )
    vectors = [
        "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed",
        "0xfB6916095ca1df60bB79Ce92cE3Ea74c37c5d359",
        "0xdbF03B407c01E7cD3CBea99509d93f8DDDC8C6FB",
        "0xD1220A0cf47c7B9Be7A2E6BA89F429762e7b9aDb",
    ]
    for addr in vectors:
        assert "0x" + M._eip55(addr[2:].lower()) == addr, f"EIP-55 mismatch for {addr}"


def test_supply_invariant_under_mixed_load():
    token = new_token(1000, 50)
    check_supply(token, "genesis")
    G.set_sender(A)
    token.approve(C, 400)
    tx = token.transfer(B, 120)
    check_supply(token, "after direct settle")
    bump(M.CHALLENGE_WINDOW + 1)
    token.finalize(tx)
    check_supply(token, "after finalize")

    G.set_sender(C)
    tx2 = token.transfer_from(A, D, 200)
    check_supply(token, "after delegated settle")
    G.set_decision("rollback", 90, "disputed")
    token.challenge_transfer(tx2)
    check_supply(token, "after delegated rollback")

    G.set_sender(B)
    tx3 = token.transfer(C, 100)
    bump(M.CHALLENGE_WINDOW + 1)
    token.finalize(tx3)
    check_supply(token, "after onward spend")
    G.set_decision("rollback", 90, "late dispute")
    G.set_sender(D)
    token.challenge_transfer(tx)
    check_supply(token, "after late rollback")
    assert int(token.total_supply) == 1000


def test_challenge_window_is_configurable():
    token = new_token(1000, 0, window=5)
    assert token.get_challenge_window() == 5
    G.set_sender(A)
    tx = token.transfer(B, 10)
    expect_error(lambda: token.finalize(tx), "challenge window", "short window still open")
    bump(6)
    assert token.finalize(tx) == "CONFIRMED"
    assert bal(token, B) == 10
    expect_error(lambda: LlmErc20(1000, 0, 0, 0), "invalid challenge window", "zero window rejected")


def test_dev_mode_gate_and_forged_settlement_rollback():
    token = new_token(1000, 10)
    G.set_sender(A)
    expect_error(lambda: token.dev_forge_settlement(B, 50), "dev_mode is disabled", "forge without dev mode")

    dev = new_token(1000, 10, dev=1)
    G.set_sender(A)
    tx = dev.dev_forge_settlement(B, 50)
    rec = json.loads(dev.get_tx(tx))
    assert rec["dev_forged"] == 1
    assert rec["preconditions"]["sender_balance_before"] == 49, "forged precondition must be impossible"
    assert locked(dev, B) == 50, "funds really move"

    G.set_decision("rollback", 97, "sender_balance_before < amount")
    G.set_sender(C)
    assert dev.challenge_transfer(tx) == "ROLLED_BACK"
    assert locked(dev, B) == 0 and bal(dev, A) == 990
    check_supply(dev, "after forged escrow rollback")


def test_forged_settlement_spent_then_challenged():
    dev = new_token(1000, 10, dev=1)
    G.set_sender(A)
    tx = dev.dev_forge_settlement(B, 100)
    bump(1801)
    dev.finalize(tx)                      # B now holds 100 spendable
    G.set_sender(B)
    tx2 = dev.transfer(C, 95)
    bump(1801)
    dev.finalize(tx2)                     # B 5, C 95

    bump(60)
    G.set_decision("rollback", 97, "forged precondition")
    G.set_sender(D)
    assert dev.challenge_transfer(tx) == "ROLLED_BACK"
    assert bal(dev, A) == 905 and bal(dev, B) == 0 and bal(dev, C) == 95
    assert int(dev.insurance) == 0
    assert dev.get_receivable(B, A) == 85
    check_supply(dev, "after forged late rollback")


def test_fuzz_supply_invariant():
    import random

    rng = random.Random(20261213)
    token = new_token(1000, 40)
    actors = [A, B, C, D]
    G.set_sender(A)
    token.approve(C, M.UINT256_MAX)

    def challengeable_ids():
        out = []
        for key in list(token.txs.keys()):
            rec = json.loads(token.txs[key])
            if rec["status"] in ("SETTLED", "CONFIRMED") and not rec.get("confirmed_by_verdict"):
                out.append(key)
        return out

    for step in range(200):
        action = rng.choice(["transfer", "deleg", "finalize", "rollback", "confirm", "warp"])
        try:
            if action == "transfer":
                G.set_sender(rng.choice(actors))
                token.transfer(rng.choice(actors), rng.randint(1, 60))
            elif action == "deleg":
                G.set_sender(C)
                token.transfer_from(rng.choice(actors), rng.choice(actors), rng.randint(1, 60))
            elif action == "finalize":
                ids = [k for k in token.txs if json.loads(token.txs[k])["status"] == "SETTLED"]
                if ids:
                    bump(M.CHALLENGE_WINDOW + 1)
                    token.finalize(rng.choice(ids))
            elif action in ("rollback", "confirm"):
                G.set_decision("rollback" if action == "rollback" else "confirm", 90, "fuzz")
                ids = challengeable_ids()
                if ids:
                    token.challenge_transfer(rng.choice(ids))
            else:
                bump(rng.randint(1, 3600))
        except G.UserError:
            pass
        check_supply(token, f"fuzz step {step} ({action})")
    assert int(token.total_supply) == 1000


def main():
    tests = [(name, fn) for name, fn in sorted(globals().items()) if name.startswith("test_")]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception:
            failed += 1
            print(f"FAIL  {name}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed} passed, {failed} failed, {len(tests)} total")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
