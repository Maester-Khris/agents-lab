"""What the director and the researcher share. Neither imports the other; both import this.

The full rules are in the contract spec: run log nodes and shapes, outcomes, resume.
"""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from runlog import MemoryStore
from workspace import Workspace

DIRECTOR = "director"
OUTCOMES = {"completed", "failed", "out_of_budget", "infra_error", "stale"}
MODEL_RESPONSE = {"content", "tool_calls", "usage", "finish_reason"}
TOOL_RESPONSE = {"ok", "result", "error", "workspace_sha"}
SPILLED = {"pointer", "bytes", "sha256"}

# (messages, tools, max_output_tokens) -> {content, tool_calls: [{name, args}], usage, finish_reason}
Complete = Callable[[list, list, int], Awaitable[dict]]


def lane_node(lane_id: str) -> str:
    return f"lane:{lane_id}"


@dataclass(frozen=True)
class Model:
    model: str
    base_url: str
    max_output_tokens: int
    in_micro_usd_per_1m: int
    out_micro_usd_per_1m: int


@dataclass(frozen=True)
class LaneSpec:
    run_id: str
    lane_name: str
    lane_id: str
    fence: int
    goal: str
    lane_brief: str
    protected: tuple[str, ...]
    dev_command: str | None
    lane_root: Path
    workspace: Workspace
    model: Model
    max_model_calls: int
    token_ceiling: int
    store: MemoryStore
    admit: Callable
    dev_check: Callable[[bytes], dict]
    complete: Complete | None = None  # None: the researcher calls LiteLLM with `model`; tests pass FakeModel


@dataclass(frozen=True)
class LaneResult:
    lane_id: str
    lane_name: str
    outcome: str
    patch_path: str | None
    patch_sha256: str | None
    patch_bytes: int
    summary: str
    error: str | None
    cap: str | None


def micro_usd(prompt: int, output: int, *, in_micro_usd_per_1m: int, out_micro_usd_per_1m: int) -> int:
    return (prompt * in_micro_usd_per_1m + output * out_micro_usd_per_1m + 999_999) // 1_000_000


def reserve_micro_usd(messages: list, tools: list, max_output_tokens: int, **rates: int) -> int:
    """An upper bound before the call: a token is at least one byte, plus room for the provider's own framing."""
    text = json.dumps([messages, tools], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return micro_usd(len(text.encode("utf-8")) + 1000, max_output_tokens, **rates)


class FakeModel:
    """A scripted model. An entry is reply text, one tool call {name, args}, a list of calls, or an exception."""

    def __init__(self, script: list):
        self.script, self.calls = list(script), []

    async def __call__(self, messages: list, tools: list, max_output_tokens: int) -> dict:
        self.calls.append({"messages": messages, "tools": tools, "max_output_tokens": max_output_tokens})
        entry = self.script.pop(0)
        if isinstance(entry, BaseException):
            raise entry
        calls = [entry] if isinstance(entry, dict) else entry if isinstance(entry, list) else []
        content = entry if isinstance(entry, str) else ""
        return {"content": content, "tool_calls": calls, "finish_reason": "tool_calls" if calls else "stop",
                "usage": {"prompt_tokens": 100, "completion_tokens": max(1, len(content) // 4)}}


def check_lane_log(events: list[dict], result: LaneResult) -> None:
    """Both the real researcher and the fake one must leave a log that passes this."""
    assert result.outcome in OUTCOMES, f"unknown outcome {result.outcome!r}"
    mine = [e for e in events if e["node"] == lane_node(result.lane_id)]
    for number, event in enumerate(mine):
        assert type(event["step"]) is int and event["step"] == number, f"step {event['step']!r}, expected {number}"
        assert event["kind"] in ("model", "tool"), f"kind {event['kind']!r} in a lane"
        if event["state"] == "started":
            assert result.outcome != "completed", f"step {number} is still started in a completed lane"
            continue
        response = event["response"]
        want = MODEL_RESPONSE if event["kind"] == "model" else TOOL_RESPONSE
        assert set(response) in (want, SPILLED), f"response of step {number} has {sorted(response)}"
        if event["kind"] == "model":
            assert event["attempt_micro_usd"] > 0 and event["reserved_micro_usd"] > 0, f"no reserve at step {number}"
    if result.patch_sha256 is not None:
        seen = {e["response"].get("workspace_sha") for e in mine if e["state"] == "done" and e["kind"] == "tool"}
        assert result.patch_sha256 in seen, "patch_sha256 is not a snapshot in the log"
