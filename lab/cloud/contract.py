"""What the director and the researcher share. Neither imports the other; both import this.

The full rules are in the contract spec: run log nodes and shapes, outcomes, resume.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from runlog import MemoryStore
from workspace import Workspace

DIRECTOR = "director"
OUTCOMES = {"completed", "failed", "out_of_budget", "infra_error", "stale"}
MODEL_RESPONSE = {"content", "tool_calls", "usage", "finish_reason"}
TOOL_RESPONSE = {"tool", "ok", "result", "error", "workspace_sha"}
SPILLED = {"pointer", "bytes", "sha256"}
# A spilled tool response keeps what resume and the log check read.
SPILLED_TOOL = SPILLED | {"tool", "ok", "workspace_sha"}
CHANGES_FILES = {"write", "run", "submit"}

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
    key_env: str = ""  # the name of the variable holding the key, never the key: this is kept in the run log

    def __post_init__(self):
        # A free or unlimited model would make the reserve meaningless; give a free one a nominal price.
        if min(self.max_output_tokens, self.in_micro_usd_per_1m, self.out_micro_usd_per_1m) <= 0:
            raise ValueError("max_output_tokens and both prices must be above 0")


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

    @property
    def node(self) -> str:
        return lane_node(self.lane_id)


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
    # Escaped to ASCII: never shorter than the text a provider counts, and it cannot fail on a lone surrogate.
    text = json.dumps([messages, tools], sort_keys=True, separators=(",", ":"))
    return micro_usd(len(text) + 1000, max_output_tokens, **rates)


class FakeModel:
    """A scripted model. An entry is reply text, one tool call {name, args}, a list of calls, a dict of response fields
    to override (such as usage), or an exception."""

    def __init__(self, script: list):
        self.script, self.calls = list(script), []

    async def __call__(self, messages: list, tools: list, max_output_tokens: int) -> dict:
        self.calls.append(copy.deepcopy(
            {"messages": messages, "tools": tools, "max_output_tokens": max_output_tokens}))
        entry = self.script.pop(0)
        if isinstance(entry, BaseException):
            raise entry
        override = entry if isinstance(entry, dict) and "name" not in entry else {}
        calls = [entry] if isinstance(entry, dict) and not override else entry if isinstance(entry, list) else []
        content = entry if isinstance(entry, str) else ""
        return {"content": content, "tool_calls": calls, "finish_reason": "tool_calls" if calls else "stop",
                "usage": {"prompt_tokens": 100, "completion_tokens": max(1, len(content) // 4)}, **override}


def check_lane_log(events: list[dict], result: LaneResult) -> None:
    """Both the real researcher and the fake one must leave a log that passes this."""
    assert result.outcome in OUTCOMES, f"unknown outcome {result.outcome!r}"
    mine = [e for e in events if e["node"] == lane_node(result.lane_id)]
    assert mine or result.outcome != "completed", "a completed lane has no events"
    submitted = None
    for number, event in enumerate(mine):
        assert type(event["step"]) is int and event["step"] == number, f"step {event['step']!r}, expected {number}"
        assert event["kind"] in ("model", "tool"), f"kind {event['kind']!r} in a lane"
        if event["kind"] == "model":
            assert event["attempt_micro_usd"] > 0 and event["reserved_micro_usd"] > 0, f"no reserve at step {number}"
        if event["state"] == "started":
            assert result.outcome != "completed" and number == len(mine) - 1, f"step {number} is still started"
            continue
        response = event["response"]
        shapes = (MODEL_RESPONSE, SPILLED) if event["kind"] == "model" else (TOOL_RESPONSE, SPILLED_TOOL)
        assert set(response) in shapes, f"response of step {number} has {sorted(response)}"
        if event["kind"] == "tool":
            if response["tool"] in CHANGES_FILES:
                assert response["workspace_sha"], f"no snapshot after step {number}"
            if response["tool"] == "submit" and response["ok"]:
                submitted = response["workspace_sha"]
    patch = (result.patch_path, result.patch_sha256)
    assert (None in patch) == (patch == (None, None)) and (result.patch_bytes > 0) <= (None not in patch), \
        "patch path, hash and size disagree"
    if result.outcome != "stale":  # a new owner may have gone further
        assert result.patch_sha256 == submitted, "the patch is not the last successful submit"
