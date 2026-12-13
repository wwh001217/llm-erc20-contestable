# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""
LLM-ERC20 — a contestable token with LLM-adjudicated re-settlement.

A GenLayer intelligent contract (GenVM). Every public method runs under
Optimistic Democracy: the leader proposes an outcome, the validator committee
independently re-runs the same deterministic logic, and the equivalence check
decides finality.

The reusable primitive is the *contestable transfer*. `transfer` and
`transfer_from` share one settlement path, so every direct and every delegated
transfer leaves a challengeable record. Settlement is *provisional*: the credit
lands in the recipient's locked balance and only becomes spendable at finality
(`finalize`, after CHALLENGE_WINDOW). A challenge filed before finality rolls
back from escrow, which always executes. A challenge filed after finality
(within LATE_WINDOW) settles through the recovery ladder — the debtor's
spendable balance, then the insurance reserve, then an on-chain receivable that
future inflows pay down. A rollback never mints or burns:

    total_supply == sum(spendable) + sum(locked) + insurance

Addresses are validated and canonicalized, so equivalent spellings of one
account can never become two different balance or allowance keys.
"""

import json
from datetime import datetime, timezone

from genlayer import *

ERROR_EXPECTED = "[EXPECTED]"
ERROR_LLM = "[LLM_ERROR]"

STATUS_SETTLED = "SETTLED"          # provisional: challengeable, not yet spendable
STATUS_CONFIRMED = "CONFIRMED"
STATUS_ROLLED_BACK = "ROLLED_BACK"

MAX_SCORE_GAP = 20
MIN_CONFIRM_SCORE = 60              # a "confirm" below this confidence is a rollback

CHALLENGE_WINDOW = 1800             # seconds a settlement stays provisional
LATE_WINDOW = 7 * 24 * 3600         # seconds after finality in which fraud is still challengeable

ZERO_ADDRESS = "0x" + "00" * 20
UINT256_MAX = (1 << 256) - 1


def _now() -> int:
    """Transaction time. The stdlib clock is pinned to the tx timestamp (deterministic)."""
    return int(datetime.now(timezone.utc).timestamp())


# ---------------------------------------------------------------------------
# Keccak-256 in pure Python (deterministic inside GenVM) — used only for EIP-55.
# ---------------------------------------------------------------------------

_RC = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)

_ROT = (
    0, 1, 62, 28, 27,
    36, 44, 6, 55, 20,
    3, 10, 43, 25, 39,
    41, 45, 15, 21, 8,
    18, 2, 61, 56, 14,
)

_MASK = (1 << 64) - 1


def _rol(value: int, shift: int) -> int:
    if shift == 0:
        return value & _MASK
    return ((value << shift) | (value >> (64 - shift))) & _MASK


def _keccak_f(state: list) -> None:
    for rnd in range(24):
        col = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
        d = [col[(x - 1) % 5] ^ _rol(col[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] ^= d[x]
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(state[x + 5 * y], _ROT[x + 5 * y])
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = b[x + 5 * y] ^ ((~b[(x + 1) % 5 + 5 * y]) & _MASK & b[(x + 2) % 5 + 5 * y])
        state[0] ^= _RC[rnd]


def _keccak256(data: bytes) -> bytes:
    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != 0:
        padded.append(0x00)
    padded[-1] |= 0x80

    state = [0] * 25
    for offset in range(0, len(padded), rate):
        for i in range(rate // 8):
            state[i] ^= int.from_bytes(padded[offset + 8 * i:offset + 8 * i + 8], "little")
        _keccak_f(state)

    out = bytearray()
    for i in range(4):
        out += state[i].to_bytes(8, "little")
    return bytes(out)


def _eip55(lower_hex: str) -> str:
    """EIP-55 checksum of a 40-character lowercase hex string (no 0x prefix)."""
    digest = _keccak256(lower_hex.encode("ascii")).hex()
    out = []
    for i, ch in enumerate(lower_hex):
        if ch in "0123456789":
            out.append(ch)
        else:
            out.append(ch.upper() if int(digest[i], 16) >= 8 else ch)
    return "".join(out)


def _canon(value) -> str:
    """Validate an address and canonicalize it to lowercase `0x` + 40 hex digits.

    Accepts lowercase, uppercase, and correctly EIP-55 checksummed mixed case.
    Rejects the zero address, wrong length and non-hex input, so two spellings
    of one account can never reach two different balance or allowance keys.
    """
    if isinstance(value, Address):
        value = str(value)
    if not isinstance(value, str):
        raise gl.vm.UserError(f"{ERROR_EXPECTED} address must be a string")
    text = value.strip()
    if len(text) < 2 or text[:2].lower() != "0x":
        raise gl.vm.UserError(f"{ERROR_EXPECTED} address must start with 0x")
    body = text[2:]
    if len(body) != 40:
        raise gl.vm.UserError(f"{ERROR_EXPECTED} address must be 40 hex digits")
    for ch in body:
        if ch not in "0123456789abcdefABCDEF":
            raise gl.vm.UserError(f"{ERROR_EXPECTED} address has a non-hex character")
    lower = body.lower()
    if lower == ZERO_ADDRESS[2:]:
        raise gl.vm.UserError(f"{ERROR_EXPECTED} zero address is not an account")
    has_upper = any(c in "ABCDEF" for c in body)
    has_lower = any(c in "abcdef" for c in body)
    if has_upper and has_lower and body != _eip55(lower):
        raise gl.vm.UserError(f"{ERROR_EXPECTED} mixed-case address fails the EIP-55 checksum")
    return "0x" + lower


def _parse_verdict(raw) -> dict:
    """Extract the stable verdict fields from an LLM response, defensively."""
    if isinstance(raw, str):
        first = raw.find("{")
        last = raw.rfind("}")
        if first == -1 or last == -1:
            raise gl.vm.UserError(f"{ERROR_LLM} No JSON object in response")
        raw = json.loads(raw[first:last + 1])
    if not isinstance(raw, dict):
        raise gl.vm.UserError(f"{ERROR_LLM} Non-dict response: {type(raw)}")

    decision = None
    for key in ("decision", "verdict", "outcome", "result"):
        if key in raw:
            decision = str(raw[key]).strip().lower()
            break
    if decision not in ("confirm", "rollback"):
        raise gl.vm.UserError(f"{ERROR_LLM} Invalid decision: {decision}")

    try:
        score = max(0, min(100, int(round(float(str(raw.get("score", 0)).strip())))))
    except (ValueError, TypeError):
        raise gl.vm.UserError(f"{ERROR_LLM} Non-numeric score")

    return {"decision": decision, "score": score, "reason": str(raw.get("reason", ""))[:600]}


class LlmErc20(gl.Contract):
    """Contestable ERC20 token with LLM-adjudicated re-settlement.

    A settlement is provisional until finality, so it can always be reversed:
    before finality the credit sits in escrow, after finality the recovery
    ladder makes the creditor whole without minting.
    """

    name: str
    symbol: str
    decimals: u256
    total_supply: u256
    minter: Address
    paused: u256
    tx_counter: u256
    insurance: u256
    challenge_window: u256
    dev_mode: u256
    balances: TreeMap[str, u256]
    locked: TreeMap[str, u256]
    allowances: TreeMap[str, u256]
    approval_epoch: TreeMap[str, u256]
    receivables: TreeMap[str, str]
    txs: TreeMap[str, str]

    def __init__(self, initial_supply: int, insurance_seed: int = 0,
                 challenge_window: int = CHALLENGE_WINDOW, dev_mode: int = 0):
        if initial_supply <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} initial supply must be positive")
        if insurance_seed < 0 or insurance_seed > initial_supply:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} invalid insurance seed")
        if challenge_window <= 0 or challenge_window > LATE_WINDOW:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} invalid challenge window")
        self.name = "LLM-ERC20 Token"
        self.symbol = "LLM20"
        self.decimals = u256(18)
        self.total_supply = u256(initial_supply)
        self.minter = gl.message.sender_address
        self.paused = u256(0)
        self.tx_counter = u256(0)
        self.insurance = u256(insurance_seed)
        self.challenge_window = u256(challenge_window)
        self.dev_mode = u256(1 if int(dev_mode) != 0 else 0)
        self.balances[_canon(str(gl.message.sender_address))] = u256(initial_supply - insurance_seed)

    # --- internal helpers ---

    def _check_unpaused(self) -> None:
        if int(self.paused) != 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} contract is paused")

    def _balance(self, who: str) -> int:
        try:
            return int(self.balances[who])
        except KeyError:
            return 0

    def _locked(self, who: str) -> int:
        try:
            return int(self.locked[who])
        except KeyError:
            return 0

    def _allowance(self, owner: str, spender: str) -> int:
        try:
            return int(self.allowances[owner + ":" + spender])
        except KeyError:
            return 0

    def _epoch(self, owner: str, spender: str) -> int:
        try:
            return int(self.approval_epoch[owner + ":" + spender])
        except KeyError:
            return 0

    def _credit(self, who: str, amount: int) -> None:
        self.balances[who] = u256(self._balance(who) + amount)

    def _debit(self, who: str, amount: int) -> None:
        cur = self._balance(who)
        if cur < amount:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} insufficient balance")
        if cur == amount:
            del self.balances[who]
        else:
            self.balances[who] = u256(cur - amount)

    def _lock(self, who: str, amount: int) -> None:
        self.locked[who] = u256(self._locked(who) + amount)

    def _unlock(self, who: str, amount: int) -> None:
        cur = self._locked(who)
        if cur < amount:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} locked balance underflow")
        if cur == amount:
            del self.locked[who]
        else:
            self.locked[who] = u256(cur - amount)

    def _new_tx_id(self) -> str:
        tx_id = "tx-" + str(int(self.tx_counter))
        self.tx_counter = self.tx_counter + u256(1)
        return tx_id

    def _load_tx(self, tx_id: str) -> dict:
        try:
            record = json.loads(self.txs[tx_id])
        except KeyError:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} unknown tx_id")
        except ValueError:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} corrupted tx record")
        if not isinstance(record, dict):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} corrupted tx record")
        return record

    def _store_tx(self, tx_id: str, record: dict) -> None:
        self.txs[tx_id] = json.dumps(record, sort_keys=True)

    # --- allowance: reserved at execution, restored on rollback (epoch-guarded)

    def _reserve_allowance(self, owner: str, spender: str, amount: int) -> int:
        current = self._allowance(owner, spender)
        if current == UINT256_MAX:
            return 0                       # infinite approval: neither decremented nor restored
        if current < amount:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} insufficient allowance")
        left = current - amount
        if left == 0:
            del self.allowances[owner + ":" + spender]
        else:
            self.allowances[owner + ":" + spender] = u256(left)
        return amount

    def _restore_allowance(self, record: dict) -> None:
        reserved = int(record.get("allowance_reserved") or 0)
        operator = record.get("operator") or ""
        if reserved == 0 or operator == "":
            return
        owner = record["from"]
        if self._epoch(owner, operator) != int(record.get("approval_epoch") or 0):
            record["allowance_restored"] = 0
            return                          # the owner re-approved or revoked meanwhile
        current = self._allowance(owner, operator)
        if current == UINT256_MAX:
            record["allowance_restored"] = 0
            return
        total = current + reserved
        if total > UINT256_MAX:
            total = UINT256_MAX
        self.allowances[owner + ":" + operator] = u256(total)
        record["allowance_restored"] = reserved

    # --- receivables: recovery shortfall carried onchain, never minted ---

    def _receivable_map(self, debtor: str) -> dict:
        try:
            raw = self.receivables[debtor]
        except KeyError:
            return {}
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _set_receivable(self, debtor: str, creditor: str, amount: int) -> None:
        table = self._receivable_map(debtor)
        if amount <= 0:
            table.pop(creditor, None)
        else:
            table[creditor] = amount
        if not table:
            try:
                del self.receivables[debtor]
            except KeyError:
                pass
            return
        self.receivables[debtor] = json.dumps(table, sort_keys=True)

    def _pay_receivables(self, debtor: str, amount: int) -> int:
        """Pay a debtor's outstanding receivables out of an inflow; return the rest."""
        left = amount
        table = self._receivable_map(debtor)
        if not table or left <= 0:
            return left
        for creditor in sorted(table.keys()):
            if left <= 0:
                break
            owed = int(table[creditor])
            pay = owed if owed < left else left
            self._credit(creditor, pay)
            table[creditor] = owed - pay
            left -= pay
        for creditor in [k for k, v in table.items() if int(v) <= 0]:
            table.pop(creditor, None)
        if table:
            self.receivables[debtor] = json.dumps(table, sort_keys=True)
        else:
            try:
                del self.receivables[debtor]
            except KeyError:
                pass
        return left

    # --- one settlement path for direct and delegated transfers ---

    def _settle(self, sender: str, to: str, amount: int, operator: str, reserved: int,
                approval_epoch: int) -> str:
        sender_balance_before = self._balance(sender)
        recipient_balance_before = self._balance(to)
        recipient_locked_before = self._locked(to)
        now = int(_now())

        self._debit(sender, amount)
        self._lock(to, amount)

        tx_id = self._new_tx_id()
        record = {
            "from": sender,
            "to": to,
            "operator": operator,
            "amount": amount,
            "allowance_reserved": reserved,
            "approval_epoch": approval_epoch,
            "status": STATUS_SETTLED,
            "finalized": False,
            "preconditions": {
                "sender": sender,
                "recipient": to,
                "operator": operator,
                "allowance_reserved": reserved,
                "amount": amount,
                "sender_balance_before": sender_balance_before,
                "recipient_balance_before": recipient_balance_before,
                "recipient_locked_before": recipient_locked_before,
                "paused": int(self.paused),
                "timestamp": now,
            },
            "settled_at": now,
            "finalize_at": now + int(self.challenge_window),
            "verdict": "",
            "verdict_reason": "",
            "adjudicated_at": 0,
            "allowance_restored": 0,
            "recovery": {},
        }
        self._store_tx(tx_id, record)
        return tx_id

    def _finalize(self, tx_id: str, record: dict) -> dict:
        amount = int(record["amount"])
        to = record["to"]
        self._unlock(to, amount)
        self._credit(to, self._pay_receivables(to, amount))
        record["status"] = STATUS_CONFIRMED
        record["finalized"] = True
        record["finalized_at"] = int(_now())
        self._store_tx(tx_id, record)
        return record

    def _make_whole(self, debtor: str, creditor: str, owed: int) -> dict:
        """Recovery ladder: debtor's spendable balance -> insurance -> receivable."""
        remaining = owed
        from_debtor = 0
        available = self._balance(debtor)
        take = available if available < remaining else remaining
        if take > 0:
            self._debit(debtor, take)
            self._credit(creditor, take)
            from_debtor = take
            remaining -= take

        from_insurance = 0
        pool = int(self.insurance)
        if remaining > 0 and pool > 0:
            take = pool if pool < remaining else remaining
            self.insurance = u256(pool - take)
            self._credit(creditor, take)
            from_insurance = take
            remaining -= take

        if remaining > 0:
            already = int(self._receivable_map(debtor).get(creditor, 0))
            self._set_receivable(debtor, creditor, already + remaining)

        return {"from_debtor": from_debtor, "from_insurance": from_insurance, "shortfall": remaining}

    def _rollback(self, tx_id: str, record: dict) -> dict:
        amount = int(record["amount"])
        sender = record["from"]
        recipient = record["to"]
        if not record.get("finalized"):
            # escrow path: the credit never reached the recipient's spendable balance
            self._unlock(recipient, amount)
            self._credit(sender, amount)
            record["recovery"] = {"mode": "escrow", "paid": amount}
        else:
            # post-finality path: the recipient may already have spent it
            plan = self._make_whole(recipient, sender, amount)
            plan["mode"] = "ladder"
            record["recovery"] = plan

        record["status"] = STATUS_ROLLED_BACK
        record["verdict"] = "rollback"
        record["adjudicated_at"] = int(_now())
        self._restore_allowance(record)
        self._store_tx(tx_id, record)
        return record

    # --- public views ---

    @gl.public.view
    def get_name(self) -> str:
        return self.name

    @gl.public.view
    def get_symbol(self) -> str:
        return self.symbol

    @gl.public.view
    def get_decimals(self) -> int:
        return int(self.decimals)

    @gl.public.view
    def get_total_supply(self) -> int:
        return int(self.total_supply)

    @gl.public.view
    def get_minter(self) -> str:
        return str(self.minter)

    @gl.public.view
    def is_paused(self) -> int:
        return int(self.paused)

    @gl.public.view
    def get_balance_of(self, who: str) -> int:
        return self._balance(_canon(who))

    @gl.public.view
    def get_locked_of(self, who: str) -> int:
        return self._locked(_canon(who))

    @gl.public.view
    def get_total_balance_of(self, who: str) -> int:
        account = _canon(who)
        return self._balance(account) + self._locked(account)

    @gl.public.view
    def get_allowance(self, owner: str, spender: str) -> int:
        return self._allowance(_canon(owner), _canon(spender))

    @gl.public.view
    def get_insurance(self) -> int:
        return int(self.insurance)

    @gl.public.view
    def get_receivable(self, debtor: str, creditor: str) -> int:
        return int(self._receivable_map(_canon(debtor)).get(_canon(creditor), 0))

    @gl.public.view
    def get_challenge_window(self) -> int:
        return int(self.challenge_window)

    @gl.public.view
    def get_tx(self, tx_hash: str) -> str:
        try:
            return self.txs[tx_hash]
        except KeyError:
            return ""

    # --- public writes ---

    @gl.public.write
    def mint(self, to: str, amount: int) -> None:
        self._check_unpaused()
        if _canon(str(gl.message.sender_address)) != _canon(str(self.minter)):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} only minter can mint")
        if amount <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount must be positive")
        self._credit(_canon(to), amount)
        self.total_supply = u256(int(self.total_supply) + amount)

    @gl.public.write
    def approve(self, spender: str, amount: int) -> None:
        self._check_unpaused()
        owner = _canon(str(gl.message.sender_address))
        target = _canon(spender)
        if amount < 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount cannot be negative")
        if target == owner:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} cannot approve yourself")
        key = owner + ":" + target
        if amount == 0:
            try:
                del self.allowances[key]
            except KeyError:
                pass
        else:
            self.allowances[key] = u256(amount)
        # a new approval invalidates any pending rollback holding the old allowance
        self.approval_epoch[key] = u256(self._epoch(owner, target) + 1)

    @gl.public.write
    def transfer(self, to: str, amount: int) -> str:
        self._check_unpaused()
        sender = _canon(str(gl.message.sender_address))
        recipient = _canon(to)
        if amount <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount must be positive")
        if recipient == sender:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} self-transfer is not a settlement")
        return self._settle(sender, recipient, amount, "", 0, 0)

    @gl.public.write
    def transfer_from(self, sender: str, to: str, amount: int) -> str:
        """Delegated transfer. The allowance is reserved here and the operator is
        recorded on the settlement, so a delegated transfer is challengeable on
        exactly the same terms as a direct one."""
        self._check_unpaused()
        operator = _canon(str(gl.message.sender_address))
        owner = _canon(sender)
        recipient = _canon(to)
        if amount <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount must be positive")
        if recipient == owner:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} self-transfer is not a settlement")
        epoch = self._epoch(owner, operator)
        reserved = self._reserve_allowance(owner, operator, amount)
        return self._settle(owner, recipient, amount, operator, reserved, epoch)

    @gl.public.write
    def pause(self) -> None:
        if _canon(str(gl.message.sender_address)) != _canon(str(self.minter)):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} only minter can pause")
        self.paused = u256(1)

    @gl.public.write
    def unpause(self) -> None:
        if _canon(str(gl.message.sender_address)) != _canon(str(self.minter)):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} only minter can unpause")
        self.paused = u256(0)

    @gl.public.write
    def finalize(self, tx_id: str) -> str:
        """Make a provisional settlement spendable once its challenge window elapsed."""
        record = self._load_tx(tx_id)
        if record["status"] != STATUS_SETTLED:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} settlement is {record['status']}")
        if int(_now()) < int(record["finalize_at"]):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} challenge window is still open")
        self._finalize(tx_id, record)
        return STATUS_CONFIRMED

    # --- the reusable primitive: contestable transfer ---

    @gl.public.write
    def challenge_transfer(self, tx_id: str) -> str:
        """Re-adjudicate a settlement via LLM consensus.

        Before finality the reversal comes out of escrow; after finality it goes
        through the recovery ladder, so the challenge still executes even when
        the recipient already spent the credit.
        """
        record = self._load_tx(tx_id)
        status = record["status"]
        now = int(_now())

        if status == STATUS_ROLLED_BACK:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} already rolled back")
        if record.get("confirmed_by_verdict"):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} already adjudicated as confirmed")
        if status not in (STATUS_SETTLED, STATUS_CONFIRMED):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} tx not in a challengeable state")
        if status == STATUS_CONFIRMED and now > int(record["finalize_at"]) + LATE_WINDOW:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} late challenge window closed")

        verdict = self._adjudicate(record)
        record["verdict_reason"] = verdict["reason"]
        record["adjudicated_at"] = now
        record["challenger"] = _canon(str(gl.message.sender_address))
        record["challenge_status_at"] = status
        record["score"] = verdict["score"]

        if verdict["decision"] == "rollback":
            self._rollback(tx_id, record)
            return STATUS_ROLLED_BACK

        if status == STATUS_SETTLED:
            self._finalize(tx_id, record)
        record["verdict"] = "confirm"
        record["confirmed_by_verdict"] = True
        self._store_tx(tx_id, record)
        return STATUS_CONFIRMED

    # --- testnet affordance: exercise the rollback branch with real funds ---

    @gl.public.write
    def dev_forge_settlement(self, to: str, amount: int, balance_shortfall: int = 1) -> str:
        """Minter-only, and only on a contract deployed with dev_mode = 1.

        Settles real funds but records a precondition that cannot be true, so a
        challenge on it is a genuine fraud finding and the rollback branch can be
        exercised onchain. A default deployment (dev_mode = 0) reverts here.
        """
        if int(self.dev_mode) == 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} dev_mode is disabled")
        self._check_unpaused()
        sender = _canon(str(gl.message.sender_address))
        if sender != _canon(str(self.minter)):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} only minter can forge a dev settlement")
        recipient = _canon(to)
        if amount <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount must be positive")
        if int(balance_shortfall) <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} balance shortfall must be positive")

        tx_id = self._settle(sender, recipient, amount, "", 0, 0)
        record = self._load_tx(tx_id)
        record["preconditions"]["sender_balance_before"] = int(amount) - int(balance_shortfall)
        record["dev_forged"] = 1
        self._store_tx(tx_id, record)
        return tx_id

    def _handle_leader_error(self, leaders_res, leader_fn) -> bool:
        leader_msg = leaders_res.message if hasattr(leaders_res, "message") else ""
        try:
            leader_fn()
            return False  # leader errored, validator succeeded
        except gl.vm.UserError as e:
            validator_msg = e.message if hasattr(e, "message") else str(e)
            if validator_msg.startswith(ERROR_EXPECTED) or validator_msg.startswith(ERROR_LLM):
                return validator_msg == leader_msg
            return False
        except Exception:
            return False

    def _adjudicate(self, record: dict) -> dict:
        def leader_fn() -> dict:
            pre = record["preconditions"]
            prompt = f"""You are an independent adjudicator re-checking a token settlement onchain. Decide whether to CONFIRM or ROLLBACK it.

SETTLEMENT:
- sender: {pre["sender"]}
- recipient: {pre["recipient"]}
- operator (delegated spender, empty when direct): {pre.get("operator", "")}
- allowance reserved at execution: {pre.get("allowance_reserved", 0)}
- amount: {pre["amount"]}
- sender balance before: {pre["sender_balance_before"]}
- recipient balance before: {pre["recipient_balance_before"]}
- recipient locked before: {pre.get("recipient_locked_before", 0)}
- contract paused at settlement: {pre["paused"]}
- status now: {record["status"]} (finalized: {record.get("finalized", False)})

Verification checklist:
1) amount > 0
2) sender had enough balance before (sender_balance_before >= amount)
3) sender, recipient and operator are canonical addresses: 0x plus 40 lowercase hex digits, never the zero address
4) a direct settlement records no operator and reserves no allowance; a delegated one records its operator and, unless the approval was unlimited, a positive reservation
5) contract was not paused at settlement time
6) the record is internally consistent: preconditions must repeat the settlement's sender, recipient, operator, allowance_reserved and amount exactly, and finalize_at must not precede settled_at

Decision rules:
- "confirm": every check passes.
- "rollback": any check fails.
Respond only with JSON: {{"decision": "confirm" or "rollback", "score": 0-100, "reason": "checklist result"}}"""
            raw = gl.nondet.exec_prompt(prompt, response_format="json")
            return _parse_verdict(raw)

        def validator_fn(leaders_res) -> bool:
            if not isinstance(leaders_res, gl.vm.Return):
                return self._handle_leader_error(leaders_res, leader_fn)
            candidate = leader_fn()
            leader = leaders_res.calldata
            if not isinstance(leader, dict):
                return False
            if leader.get("decision") != candidate["decision"]:
                return False
            try:
                return abs(int(leader.get("score", -999)) - candidate["score"]) <= MAX_SCORE_GAP
            except (TypeError, ValueError):
                return False

        verdict = _parse_verdict(gl.vm.run_nondet_unsafe(leader_fn, validator_fn))
        if verdict["decision"] == "confirm" and verdict["score"] < MIN_CONFIRM_SCORE:
            verdict = {
                "decision": "rollback",
                "score": verdict["score"],
                "reason": "confirm below confidence floor: " + verdict["reason"],
            }
        return verdict
