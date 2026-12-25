"""The researcher's LangGraph state machine: act, submit, self-check, and report."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import TypedDict

from langgraph.errors import NodeCancelledError
from langgraph.graph import END, START, StateGraph

import gate
import runlog
from contract import LaneResult, LaneSpec, lane_node
from model_calls import ModelCallError, logged_model_call
from researcher_common import InfraFailure
from researcher_restore import ResumeFailed, restore_workspace
from researcher_tools import SubmitInfo, logged_tool_call, open_mcp_tools
from workspace import SCRATCH

_SYSTEM_PROMPT = (
    "You are an autonomous research engineer working on a coding task in an isolated repository. "
    "Use the provided tools carefully, follow all constraints, and submit your changes when ready."
)
_REMINDER = (
    "Your reply called no tool, and nothing in the repository has changed yet. Use the tool calls themselves: a call "
    "written out as text does nothing. If no change is needed, reply again without a tool call."
)
_SELF_CHECK_PROMPT = (
    "Self-check: use dev_check to grade your submitted patch or fix any problems with tools. "
    "Reply without tool calls if everything is ready."
)
_SELF_CHECK_NO_DEV_PROMPT = (
    "Self-check: review your submitted work and fix any problems with tools (or use dev_check if available). "
    "Reply without tool calls if everything is ready."
)
_BUDGET_NOTE = (
    "Model calls left, counting this one: {left}. The last is kept for the final report, so edit and test early. "
    "You can call several tools in one reply. Token budget left: {tokens}."
)
_NO_CHANGE = hashlib.sha256(b"").hexdigest()
_REPORT_PROMPT = "Write a concise final report summarizing what you tried, what changed, and the results."


class GraphState(TypedDict):
    messages: list[dict]
    step: int
    model_calls: int
    tokens_used: int
    last_tokens: int
    pending_calls: list[dict]
    last_submit: SubmitInfo | None
    prev_submit_ok: bool
    dev_checks: dict[str, str]
    after_submit: str
    route: str
    summary_text: str
    cap: str | None
    tree: str  # hash of the checkout after the last write or run
    submitted_tree: str | None
    reminded: bool


def _initial_messages(spec: LaneSpec) -> list[dict]:
    protected = ", ".join(spec.protected) if spec.protected else "(none)"
    dev_cmd = spec.dev_command if spec.dev_command is not None else "(none)"
    user_text = (
        f"Goal:\n{spec.goal}\n\n"
        f"Lane brief:\n{spec.lane_brief}\n\n"
        f"Protected paths (do not modify): {protected}\n"
        f"Dev command: {dev_cmd}\n"
        f"Name your scratch scripts and their output `{SCRATCH}...`: new files whose path starts with `{SCRATCH}` "
        "are left out of your patch.\n\n"
        f"You have {spec.max_model_calls} model calls in total, including a final report.\n"
        "Say your plan briefly as you start, and call tools from your first reply. "
        "Commands already run at the repository root: use relative paths and do not cd elsewhere. "
        "When you are finished, reply without tool calls to submit."
    )
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_text},
    ]


def _limit_route(state: GraphState, spec: LaneSpec, *, is_report: bool = False) -> dict | None:
    """Enforce token_ceiling and max_model_calls from lower steps only so replay matches."""
    if state["tokens_used"] >= spec.token_ceiling:
        return {
            "cap": "token_ceiling",
            "summary_text": "token ceiling reached",
            "after_submit": END,
            "route": END if state["prev_submit_ok"] else "submit",
        }
    # Calls grow with the history, so one more as big as the last would leave no room for the report.
    short = not is_report and state["tokens_used"] + 2 * state["last_tokens"] >= spec.token_ceiling
    if short or (not is_report and spec.max_model_calls - state["model_calls"] == 1):
        return {
            "cap": "token_ceiling" if short else "max_model_calls",
            "after_submit": "report",
            "route": "report" if state["prev_submit_ok"] else "submit",
        }
    return None


def _token_count(reply: dict, messages: list[dict], schemas: list, max_output_tokens: int) -> int:
    usage = reply.get("usage")
    if usage is not None:
        return usage["prompt_tokens"] + usage["completion_tokens"]
    encoded = json.dumps([messages, schemas], sort_keys=True, separators=(",", ":"))
    return len(encoded) + 1000 + max_output_tokens


def _assistant_message(content: str, pending: list[dict]) -> dict:
    msg: dict = {"role": "assistant", "content": content or "(no text)"}
    if pending:
        msg["tool_calls"] = [
            {
                "id": call["id"],
                "type": "function",
                "function": {
                    "name": call["name"],
                    "arguments": json.dumps(
                        call["args"] if isinstance(call["args"], dict) else {"raw": call["args"]},
                        sort_keys=True,
                    ),
                },
            }
            for call in pending
        ]
    return msg


async def _model_step(
    state: GraphState,
    spec: LaneSpec,
    schemas: list,
    phase: str,
    *,
    extra_user: str | None = None,
    ignore_tools: bool = False,
    on_step: Callable[[int], None] | None = None,
) -> tuple[dict, dict]:
    messages = list(state["messages"])
    if ignore_tools:
        schemas = []  # offered tools get called, and this reply's calls are thrown away with its text
    else:  # from logged state only, so a replay sends the same request
        note = _BUDGET_NOTE.format(left=spec.max_model_calls - state["model_calls"],
                                   tokens=spec.token_ceiling - state["tokens_used"])
        extra_user = note if extra_user is None else f"{extra_user}\n\n{note}"
    if extra_user is not None:
        messages.append({"role": "user", "content": extra_user})
    step = state["step"]
    if on_step is not None:
        on_step(step)
    reply = await logged_model_call(spec, step, phase, messages, schemas)
    tokens = _token_count(reply, messages, schemas, spec.model.max_output_tokens)
    calls = [] if ignore_tools else (reply.get("tool_calls") or [])
    pending = [  # a call without a usable name still gets its logged refusal, not a crash
        {"id": f"call_{step}_{idx}", "name": name if isinstance(name := call.get("name"), str) and name else "unknown",
         "args": call.get("args")}
        for idx, call in enumerate(calls)
    ]
    messages.append(_assistant_message(reply.get("content") or "", pending))
    update = {
        "messages": messages,
        "step": step + 1,
        "model_calls": state["model_calls"] + 1,
        "tokens_used": state["tokens_used"] + tokens,
        "last_tokens": tokens,
        "pending_calls": pending,
        "prev_submit_ok": False,
    }
    return reply, update


def _record_dev_check(dev_checks: dict[str, str], sha256: str, result_text: str | None) -> None:
    try:
        data = json.loads(result_text) if result_text is not None else None
    except ValueError:
        return
    if isinstance(data, dict) and "passed" in data:
        dev_checks[sha256] = "passed" if data["passed"] is True else "failed"


def _dev_check_line(last_submit: SubmitInfo | None, dev_checks: dict[str, str]) -> str:
    if last_submit is not None and last_submit.sha256 in dev_checks:
        return f"dev_check: {dev_checks[last_submit.sha256]}"
    return "dev_check: not run on this patch"


def build_graph(
    spec: LaneSpec, client, schemas: list, *, on_step: Callable[[int], None] | None = None
):
    """Build the uncheckpointed researcher StateGraph; the run log provides replay."""

    async def act(state: GraphState) -> dict:
        if limited := _limit_route(state, spec):
            return limited
        # Only a reply without tools leads back here with the assistant's message last.
        again = state["messages"][-1]["role"] == "assistant"
        _, update = await _model_step(
            state, spec, schemas, "act", extra_user=_REMINDER if again else None, on_step=on_step
        )
        if update["pending_calls"]:
            return {**update, "route": "run_tools"}
        if state["tree"] == _NO_CHANGE and not state["reminded"]:
            return {**update, "reminded": True, "route": "act"}
        return {**update, "after_submit": "self_check", "route": "submit"}

    async def run_tools(state: GraphState) -> dict:
        step = state["step"]
        messages = list(state["messages"])
        last_submit = state["last_submit"]
        dev_checks = dict(state["dev_checks"])
        prev_submit_ok = False
        tree, submitted = state["tree"], state["submitted_tree"]
        checked = False
        for call in state["pending_calls"]:
            if on_step is not None:
                on_step(step)
            resp, last_submit = await logged_tool_call(
                spec, client, step, call["name"], call["args"], last_submit
            )
            if resp["tool"] == "dev_check" and resp["ok"] and last_submit is not None:
                _record_dev_check(dev_checks, last_submit.sha256, resp["result"])
                checked = True
            prev_submit_ok = resp["tool"] == "submit" and bool(resp["ok"])
            if resp["tool"] != "submit":  # all of this is logged, so a replay decides the same
                tree = resp["workspace_sha"] or tree
            elif resp["ok"]:
                submitted = tree
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": json.dumps(
                    {"ok": resp["ok"], "result": resp["result"], "error": resp["error"]},
                    sort_keys=True,
                ),
            })
            step += 1
        return {
            "messages": messages,
            "step": step,
            "pending_calls": [],
            "last_submit": last_submit,
            "prev_submit_ok": prev_submit_ok,
            "dev_checks": dev_checks,
            "tree": tree,
            "submitted_tree": submitted,
            # Passed, with nothing edited since it was submitted: more turns only spend the budget.
            "route": "report" if checked and tree == submitted
            and dev_checks.get(last_submit.sha256) == "passed" else "act",
        }

    async def submit(state: GraphState) -> dict:
        if on_step is not None:
            on_step(state["step"])
        resp, last_submit = await logged_tool_call(
            spec, client, state["step"], "submit", {}, state["last_submit"]
        )
        messages = list(state["messages"])
        payload = json.dumps(
            {"ok": resp["ok"], "result": resp["result"], "error": resp["error"]},
            sort_keys=True,
        )
        messages.append({"role": "user", "content": f"submit: {payload}"})
        return {
            "messages": messages,
            "step": state["step"] + 1,
            "last_submit": last_submit,
            "prev_submit_ok": bool(resp["ok"]),
            "submitted_tree": state["tree"] if resp["ok"] else state["submitted_tree"],
        }

    async def self_check(state: GraphState) -> dict:
        if limited := _limit_route(state, spec):
            return limited
        prompt = _SELF_CHECK_PROMPT if spec.dev_command is not None else _SELF_CHECK_NO_DEV_PROMPT
        _, update = await _model_step(state, spec, schemas, "self_check", extra_user=prompt, on_step=on_step)
        if update["pending_calls"]:
            return {**update, "route": "run_tools"}
        return {**update, "route": "report"}

    async def report(state: GraphState) -> dict:
        if limited := _limit_route(state, spec, is_report=True):
            return limited
        reply, update = await _model_step(
            state, spec, schemas, "report", extra_user=_REPORT_PROMPT, ignore_tools=True, on_step=on_step
        )
        return {**update, "summary_text": reply.get("content") or "", "route": END}

    def _route(state: GraphState) -> str:
        return state["route"]

    builder = StateGraph(GraphState)
    builder.add_node("act", act)
    builder.add_node("run_tools", run_tools)
    builder.add_node("submit", submit)
    builder.add_node("self_check", self_check)
    builder.add_node("report", report)

    builder.add_edge(START, "act")
    builder.add_conditional_edges(
        "act", _route, {"act": "act", "run_tools": "run_tools", "submit": "submit", "report": "report", END: END}
    )
    builder.add_conditional_edges("run_tools", _route, {"act": "act", "report": "report"})
    builder.add_conditional_edges(
        "submit", lambda s: s["after_submit"], {"self_check": "self_check", "report": "report", END: END}
    )
    builder.add_conditional_edges(
        "self_check", _route, {"run_tools": "run_tools", "submit": "submit", "report": "report", END: END}
    )
    builder.add_conditional_edges("report", _route, {"submit": "submit", END: END})
    return builder.compile()


def _resolve_patch(spec: LaneSpec) -> tuple[str | None, str | None, int, bool]:
    """Return (patch_path, patch_sha256, patch_bytes, bad_file) from the run log."""
    node = lane_node(spec.lane_id)
    last_submit_event = None
    for event in spec.store.events(spec.run_id):
        if (
            event["node"] == node
            and event["kind"] == "tool"
            and event["state"] == "done"
            and event["response"].get("tool") == "submit"
            and event["response"].get("ok")
            and (last_submit_event is None or event["step"] > last_submit_event["step"])
        ):
            last_submit_event = event
    if last_submit_event is None:
        return None, None, 0, False

    step = last_submit_event["step"]
    sha256 = last_submit_event["response"]["workspace_sha"]
    path = Path(spec.lane_root).resolve() / "checkpoints" / f"step-{step}.patch"
    try:
        data = path.read_bytes()
    except OSError:
        return str(path), sha256, 0, True
    if hashlib.sha256(data).hexdigest() != sha256:
        return str(path), sha256, 0, True
    return str(path), sha256, len(data), False


def _make_result(
    spec: LaneSpec,
    *,
    outcome: str,
    summary: str = "",
    error: str | None = None,
    cap: str | None = None,
) -> LaneResult:
    if outcome == "stale":
        return LaneResult(
            lane_id=spec.lane_id,
            lane_name=spec.lane_name,
            outcome="stale",
            patch_path=None,
            patch_sha256=None,
            patch_bytes=0,
            summary="",
            error=None,
            cap=None,
        )
    patch_path, patch_sha256, patch_bytes, bad_file = _resolve_patch(spec)
    if bad_file:
        outcome = "infra_error"
        cap = None
        if error is None:
            error = "checkpoint missing or changed"
    return LaneResult(
        lane_id=spec.lane_id,
        lane_name=spec.lane_name,
        outcome=outcome,
        patch_path=patch_path,
        patch_sha256=patch_sha256,
        patch_bytes=patch_bytes,
        summary=summary if outcome == "completed" else "",
        error=error,
        cap=cap,
    )


def _map_exception(spec: LaneSpec, err: Exception, conflict_step: int) -> LaneResult:
    if isinstance(err, runlog.StoreUnavailable):  # no result: the lane is resumed like after a kill
        raise err
    if isinstance(err, gate.CapTripped):
        return _make_result(spec, outcome="out_of_budget", cap=err.cap)
    if isinstance(err, runlog.StaleWriter):
        return _make_result(spec, outcome="stale")
    if isinstance(err, InfraFailure):
        return _make_result(spec, outcome="infra_error", error=str(err))
    if isinstance(err, ModelCallError):
        return _make_result(spec, outcome="failed", error=str(err))
    if isinstance(err, ResumeFailed):
        return _make_result(spec, outcome="failed", error="ResumeFailed")
    if isinstance(err, runlog.Conflict):
        status = spec.store.get(spec.run_id)["status"]
        if status in runlog.FINAL:
            return _make_result(spec, outcome="infra_error", error="run is already final")
        return _make_result(
            spec,
            outcome="infra_error",
            error=f"replay diverged at {lane_node(spec.lane_id)}/{conflict_step}",
        )
    return _make_result(spec, outcome="infra_error", error=type(err).__name__)


async def run_lane(spec: LaneSpec) -> LaneResult:
    """Run one researcher lane to completion (or resume it from the run log)."""
    run = spec.store.get(spec.run_id)
    if run["fence"] != spec.fence:
        return _make_result(spec, outcome="stale")
    if run["status"] in runlog.FINAL:
        return _make_result(spec, outcome="infra_error", error="run is already final")
    if spec.max_model_calls < 2:
        return _make_result(spec, outcome="failed", error="max_model_calls must be at least 2")

    active_step = 0

    def _on_step(step: int) -> None:
        nonlocal active_step
        active_step = step

    try:
        restore_workspace(spec)
        async with open_mcp_tools(spec.workspace, dev_check=spec.dev_command is not None) as (client, schemas):
            try:
                graph = build_graph(spec, client, schemas, on_step=_on_step)
                initial: GraphState = {
                    "messages": _initial_messages(spec),
                    "step": 0,
                    "model_calls": 0,
                    "tokens_used": 0,
                    "last_tokens": 0,
                    "pending_calls": [],
                    "last_submit": None,
                    "prev_submit_ok": False,
                    "dev_checks": {},
                    "after_submit": "self_check",
                    "route": "act",
                    "summary_text": "",
                    "cap": None,
                    "tree": _NO_CHANGE,
                    "submitted_tree": None,
                    "reminded": False,
                }
                final = await graph.ainvoke(initial, config={"recursion_limit": 4 * spec.max_model_calls + 10})
            except NodeCancelledError:
                raise
            except Exception as err:
                return _map_exception(spec, err, active_step)
    except NodeCancelledError:
        raise
    except Exception as err:
        return _map_exception(spec, err, active_step)

    last_submit: SubmitInfo | None = final["last_submit"]
    status_line = _dev_check_line(last_submit, final["dev_checks"])
    return _make_result(
        spec,
        outcome="completed",
        summary=f"{status_line}\n{final['summary_text']}",
        cap=final["cap"],
    )
