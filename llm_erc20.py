# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""
LLM-ERC20 — a contestable token with LLM-adjudicated re-settlement.

A GenLayer intelligent contract (GenVM). Every public method runs under
Optimistic Democracy: the leader proposes an outcome, the validator committee
independently re-runs the same deterministic logic, and the equivalence check
decides finality.

The reusable primitive is the *contestable transfer*. A normal `transfer`
settles optimistically and records its preconditions (sender, recipient,
amount, balances before, pause flag). Any already-settled transfer can later be
challenged with `challenge_transfer`, which asks the GenLayer validators (LLM
consensus) to re-check the recorded preconditions and either CONFIRM the
transfer or ROLL it back (reversing the balances). This is a self-contained,
deterministic adjudication primitive reusable on top of any token.
"""

import json
from datetime import datetime, timezone

from genlayer import *

ERROR_EXPECTED = "[EXPECTED]"
ERROR_LLM = "[LLM_ERROR]"

STATUS_SETTLED = "SETTLED"
STATUS_CONFIRMED = "CONFIRMED"
STATUS_ROLLED_BACK = "ROLLED_BACK"

MAX_SCORE_GAP = 20


def _now() -> int:
    """Transaction time. The stdlib clock is pinned to the tx timestamp (deterministic)."""
    return int(datetime.now(timezone.utc).timestamp())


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

    Transfers settle optimistically and record their preconditions. Any
    settled transfer can be challenged and re-adjudicated after the fact by
    the GenLayer validator committee (LLM consensus), which either confirms
    the transfer or rolls it back.
    """

    name: str
    symbol: str
    decimals: u256
    total_supply: u256
    minter: Address
    paused: u256
    tx_counter: u256
    balances: TreeMap[str, u256]
    allowances: TreeMap[str, u256]
    txs: TreeMap[str, str]

    def __init__(self, initial_supply: int):
        self.name = "LLM-ERC20 Token"
        self.symbol = "LLM20"
        self.decimals = u256(18)
        self.total_supply = u256(initial_supply)
        self.minter = gl.message.sender_address
        self.paused = u256(0)
        self.tx_counter = u256(0)
        self.balances[str(gl.message.sender_address)] = u256(initial_supply)

    # --- internal helpers ---

    def _check_unpaused(self) -> None:
        if int(self.paused) != 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} contract is paused")

    def _balance(self, who: str) -> int:
        try:
            return int(self.balances[who])
        except KeyError:
            return 0

    def _allowance(self, owner: str, spender: str) -> int:
        try:
            return int(self.allowances[owner + ":" + spender])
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

    def _new_tx_id(self) -> str:
        tx_id = "tx-" + str(int(self.tx_counter))
        self.tx_counter = self.tx_counter + u256(1)
        return tx_id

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
        return self._balance(who)

    @gl.public.view
    def get_allowance(self, owner: str, spender: str) -> int:
        return self._allowance(owner, spender)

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
        if str(gl.message.sender_address) != str(self.minter):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} only minter can mint")
        if amount <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount must be positive")
        self._credit(to, amount)
        self.total_supply = u256(int(self.total_supply) + amount)

    @gl.public.write
    def transfer(self, to: str, amount: int) -> str:
        self._check_unpaused()
        owner = str(gl.message.sender_address)
        if amount <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount must be positive")
        if not (isinstance(to, str) and to.startswith("0x") and len(to) == 42):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} invalid recipient")
        if self._balance(owner) < amount:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} insufficient balance")

        preconditions = {
            "sender": owner,
            "recipient": to,
            "amount": amount,
            "sender_balance_before": self._balance(owner),
            "recipient_balance_before": self._balance(to),
            "paused": int(self.paused),
            "timestamp": int(_now()),
        }
        self._debit(owner, amount)
        self._credit(to, amount)

        tx_id = self._new_tx_id()
        record = {
            "from": owner,
            "to": to,
            "amount": amount,
            "status": STATUS_SETTLED,
            "preconditions": preconditions,
            "settled_at": int(_now()),
            "verdict": "",
            "verdict_reason": "",
            "adjudicated_at": 0,
        }
        self.txs[tx_id] = json.dumps(record, sort_keys=True)
        return tx_id

    @gl.public.write
    def approve(self, spender: str, amount: int) -> None:
        self._check_unpaused()
        owner = str(gl.message.sender_address)
        if amount < 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount cannot be negative")
        self.allowances[owner + ":" + spender] = u256(amount)

    @gl.public.write
    def transfer_from(self, sender: str, to: str, amount: int) -> str:
        self._check_unpaused()
        spender = str(gl.message.sender_address)
        if amount <= 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} amount must be positive")
        if not (isinstance(to, str) and to.startswith("0x") and len(to) == 42):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} invalid recipient")
        if self._allowance(sender, spender) < amount:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} insufficient allowance")
        if self._balance(sender) < amount:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} insufficient balance")

        self.allowances[sender + ":" + spender] = u256(self._allowance(sender, spender) - amount)
        self._debit(sender, amount)
        self._credit(to, amount)
        return self._new_tx_id()

    @gl.public.write
    def pause(self) -> None:
        if str(gl.message.sender_address) != str(self.minter):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} only minter can pause")
        self.paused = u256(1)

    @gl.public.write
    def unpause(self) -> None:
        if str(gl.message.sender_address) != str(self.minter):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} only minter can unpause")
        self.paused = u256(0)

    # --- the reusable primitive: contestable transfer ---

    @gl.public.write
    def challenge_transfer(self, tx_id: str) -> str:
        """Re-adjudicate an already-settled transfer via LLM consensus."""
        try:
            record = json.loads(self.txs[tx_id])
        except KeyError:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} unknown tx_id")
        if record["status"] != STATUS_SETTLED:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} tx not in a challengeable state")

        verdict = self._adjudicate(record)
        if verdict["decision"] == "rollback":
            self._debit(record["to"], record["amount"])
            self._credit(record["from"], record["amount"])
            record["status"] = STATUS_ROLLED_BACK
            record["verdict"] = "rollback"
        else:
            record["status"] = STATUS_CONFIRMED
            record["verdict"] = "confirm"
        record["verdict_reason"] = verdict["reason"]
        record["adjudicated_at"] = int(_now())
        self.txs[tx_id] = json.dumps(record, sort_keys=True)
        return record["status"]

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
            prompt = f"""You are an independent adjudicator re-checking a token transfer that already settled onchain. Decide whether to CONFIRM or ROLLBACK it.

TRANSFER:
- sender: {pre["sender"]}
- recipient: {pre["recipient"]}
- amount: {pre["amount"]}
- sender balance before: {pre["sender_balance_before"]}
- recipient balance before: {pre["recipient_balance_before"]}
- contract paused at settlement: {pre["paused"]}

Verification checklist:
1) amount > 0
2) sender had enough balance before (sender_balance_before >= amount)
3) recipient is a valid 0x address
4) contract was not paused at settlement time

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

        return gl.vm.run_nondet_unsafe(leader_fn, validator_fn)
