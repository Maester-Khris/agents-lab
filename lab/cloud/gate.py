"""Caps and the admission gate: the real limit on spend, checked before every call.

`gate()` returns the `admit` hook of the run log, so the check and the write happen in one atomic step and parallel
callers cannot pass a cap together. It fails closed: a cap that is missing or not a finite number refuses the
call, and a model call must reserve money. A replay of a finished
call is never gated. Actual cost above the reserve is recorded and refuses the calls that follow.
"""
import math
import time


class CapTripped(Exception):
    """A call was refused; `cap` names the limit."""

    def __init__(self, cap: str):
        super().__init__(f"cap reached: {cap}")
        self.cap = cap


def gate(clock=time.time):
    def admit(run, totals, kind, reserve_micro_usd):
        caps = run["caps"]
        if kind == "model" and reserve_micro_usd <= 0:
            raise ValueError("a model call must reserve its projected cost")

        def cap(name):
            value = caps.get(name)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise CapTripped(name)
            return value

        def check(name, would_be):
            if would_be > cap(name):
                raise CapTripped(name)

        calls = totals["model_calls"] + totals["tool_calls"] + totals["launches"]
        if clock() >= cap("deadline"):
            raise CapTripped("deadline")
        check("max_calls", calls + 1)
        check("max_model_calls", totals["model_calls"] + (kind == "model"))
        check("max_launches", totals["launches"] + (kind == "launch"))
        check("max_micro_usd", totals["spent_micro_usd"] + reserve_micro_usd)

    return admit
