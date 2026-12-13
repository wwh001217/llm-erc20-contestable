"""Minimal stand-in for the GenVM `genlayer` module, for local unit tests only.

It is NOT a blockchain: no storage proofs, no consensus, no real nondeterminism.
It reproduces the API surface the contract touches so the state machine can be
exercised deterministically on a laptop.
"""

import json

_decision = {"decision": "confirm", "score": 90, "reason": "stub"}


def set_decision(decision: str, score: int = 90, reason: str = "stub"):
    _decision.update(decision=decision, score=score, reason=reason)


class u256(int):
    def __new__(cls, value=0):
        return super().__new__(cls, int(value))


class Address(str):
    pass


class TreeMap(dict):
    pass


class DynArray(list):
    pass


class UserError(Exception):
    def __init__(self, message=""):
        super().__init__(message)
        self.message = message


class Return:
    def __init__(self, calldata=None):
        self.calldata = calldata


def _default_for(annotation):
    origin = getattr(annotation, "__origin__", annotation)
    if origin is TreeMap:
        return TreeMap()
    if origin is DynArray:
        return DynArray()
    if origin is u256 or origin is int:
        return u256(0)
    if origin is str:
        return ""
    if origin is Address:
        return Address("0x" + "00" * 20)
    return None


class Contract:
    """Emulates GenVM's declared-storage initialisation."""

    def __new__(cls, *args, **kwargs):
        obj = super().__new__(cls)
        for klass in reversed(cls.__mro__):
            for name, annotation in getattr(klass, "__annotations__", {}).items():
                if name not in obj.__dict__:
                    obj.__dict__[name] = _default_for(annotation)
        return obj


def set_sender(addr: str):
    gl.message.sender_address = Address(addr)


class _Public:
    def view(self, fn):
        return fn

    def write(self, fn):
        return fn


class _Message:
    def __init__(self):
        self.sender_address = Address("0x" + "00" * 20)


class _Vm:
    UserError = UserError
    Return = Return

    @staticmethod
    def run_nondet_unsafe(leader_fn, validator_fn=None):
        result = leader_fn()
        if validator_fn is not None and not validator_fn(Return(calldata=result)):
            raise UserError("[LLM_ERROR] nondeterministic result rejected by validator")
        return result


class _Nondet:
    @staticmethod
    def exec_prompt(prompt, response_format=None):
        return json.dumps(_decision)


class _Gl:
    Contract = Contract
    public = _Public()
    message = _Message()
    vm = _Vm()
    nondet = _Nondet()


gl = _Gl()
