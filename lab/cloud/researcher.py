"""The researcher's LangGraph state machine: plan, act, submit, self-check, and report."""
from __future__ import annotations

import json
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from contract import LaneResult, LaneSpec
from researcher_calls import logged_model_call
from researcher_tools import SubmitInfo, logged_tool_call, open_mcp_tools

_SYSTEM_PROMPT = (
    "You are an autonomous research engineer working on a coding task in an isolated repository. "
    "Use the provided tools carefully, follow all constraints, and submit your changes when ready."
)
_ACT_PROMPT = "Implement your plan using the available tools. When finished, reply without tool calls to submit."
_SELF_CHECK_PROMPT = (
    "Self-check: use dev_check to grade your submitted patch or fix any problems with tools. "
    "Reply without tool calls if everything is ready."
)
_SELF_CHECK_NO_DEV_PROMPT = (
    "Self-check: review your submitted work and fix any problems with tools (or use dev_check if available). "
    "Reply without tool calls if everything is ready."
)
_REPORT_PROMPT = "Write a concise final report summarizing what you tried, what changed, and the results."


class GraphState(TypedDict):
    messages: list[dict]
    step: int
    model_calls: int
    tokens_used: int
    pending_calls: list[dict]
    last_submit: SubmitInfo | None
    prev_submit_ok: bool
    dev_checks: dict[str, str]
    after_submit: str
    route: str
    summary_text: str
    cap: str | None


def _initial_messages(spec: LaneSpec) -> list[dict]:
    protected = ", ".join(spec.protected) if spec.protected else "(none)"
    dev_cmd = spec.dev_command if spec.dev_command is not None else "(none)"
    user_text = (
        f"Goal:\n{spec.goal}\n\n"
        f"Lane brief:\n{spec.lane_brief}\n\n"
        f"Protected paths (do not modify): {protected}\n"
        f"Dev command: {dev_cmd}\n\n"
        "First, outline your plan without calling tools."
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
    if not is_report and spec.max_model_calls - state["model_calls"] == 1:
        return {
            "cap": "max_model_calls",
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
) -> tuple[dict, dict]:
    messages = list(state["messages"])
    if extra_user is not None:
        messages.append({"role": "user", "content": extra_user})
    step = state["step"]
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


def build_graph(spec: LaneSpec, client, schemas: list):
    """Build the uncheckpointed researcher StateGraph; the run log provides replay."""

    async def plan(state: GraphState) -> dict:
        if limited := _limit_route(state, spec):
            return limited
        _, update = await _model_step(state, spec, schemas, "plan", ignore_tools=True)
        return {**update, "route": "act"}

    async def act(state: GraphState) -> dict:
        if limited := _limit_route(state, spec):
            return limited
        # Avoid ending the request with an assistant message on the transition from plan.
        extra = _ACT_PROMPT if state["messages"][-1]["role"] == "assistant" else None
        _, update = await _model_step(state, spec, schemas, "act", extra_user=extra)
        if update["pending_calls"]:
            return {**update, "route": "run_tools"}
        return {**update, "after_submit": "self_check", "route": "submit"}

    async def run_tools(state: GraphState) -> dict:
        step = state["step"]
        messages = list(state["messages"])
        last_submit = state["last_submit"]
        dev_checks = dict(state["dev_checks"])
        prev_submit_ok = False
        for call in state["pending_calls"]:
            resp, last_submit = await logged_tool_call(
                spec, client, step, call["name"], call["args"], last_submit
            )
            if resp["tool"] == "dev_check" and resp["ok"] and last_submit is not None:
                _record_dev_check(dev_checks, last_submit.sha256, resp["result"])
            prev_submit_ok = resp["tool"] == "submit" and bool(resp["ok"])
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
        }

    async def submit(state: GraphState) -> dict:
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
        }

    async def self_check(state: GraphState) -> dict:
        if limited := _limit_route(state, spec):
            return limited
        prompt = _SELF_CHECK_PROMPT if spec.dev_command is not None else _SELF_CHECK_NO_DEV_PROMPT
        _, update = await _model_step(state, spec, schemas, "self_check", extra_user=prompt)
        if update["pending_calls"]:
            return {**update, "route": "run_tools"}
        return {**update, "route": "report"}

    async def report(state: GraphState) -> dict:
        if limited := _limit_route(state, spec, is_report=True):
            return limited
        reply, update = await _model_step(
            state, spec, schemas, "report", extra_user=_REPORT_PROMPT, ignore_tools=True
        )
        return {**update, "summary_text": reply.get("content") or "", "route": END}

    def _route(state: GraphState) -> str:
        return state["route"]

    builder = StateGraph(GraphState)
    builder.add_node("plan", plan)
    builder.add_node("act", act)
    builder.add_node("run_tools", run_tools)
    builder.add_node("submit", submit)
    builder.add_node("self_check", self_check)
    builder.add_node("report", report)

    builder.add_edge(START, "plan")
    builder.add_conditional_edges("plan", _route, {"act": "act", "submit": "submit", END: END})
    builder.add_conditional_edges(
        "act", _route, {"run_tools": "run_tools", "submit": "submit", "report": "report", END: END}
    )
    builder.add_edge("run_tools", "act")
    builder.add_conditional_edges(
        "submit", lambda s: s["after_submit"], {"self_check": "self_check", "report": "report", END: END}
    )
    builder.add_conditional_edges(
        "self_check", _route, {"run_tools": "run_tools", "submit": "submit", "report": "report", END: END}
    )
    builder.add_conditional_edges("report", _route, {"submit": "submit", END: END})
    return builder.compile()


async def run_lane(spec: LaneSpec) -> LaneResult:
    """Run one researcher lane to completion (or resume it from the run log)."""
    if spec.max_model_calls < 2:
        return LaneResult(
            lane_id=spec.lane_id,
            lane_name=spec.lane_name,
            outcome="failed",
            patch_path=None,
            patch_sha256=None,
            patch_bytes=0,
            summary="",
            error="max_model_calls must be at least 2",
            cap=None,
        )

    async with open_mcp_tools(spec.workspace, dev_check=spec.dev_command is not None) as (client, schemas):
        graph = build_graph(spec, client, schemas)
        initial: GraphState = {
            "messages": _initial_messages(spec),
            "step": 0,
            "model_calls": 0,
            "tokens_used": 0,
            "pending_calls": [],
            "last_submit": None,
            "prev_submit_ok": False,
            "dev_checks": {},
            "after_submit": "self_check",
            "route": "plan",
            "summary_text": "",
            "cap": None,
        }
        final = await graph.ainvoke(initial, config={"recursion_limit": 4 * spec.max_model_calls + 10})

    last_submit: SubmitInfo | None = final["last_submit"]
    status_line = _dev_check_line(last_submit, final["dev_checks"])
    return LaneResult(
        lane_id=spec.lane_id,
        lane_name=spec.lane_name,
        outcome="completed",
        patch_path=last_submit.path if last_submit is not None else None,
        patch_sha256=last_submit.sha256 if last_submit is not None else None,
        patch_bytes=last_submit.bytes if last_submit is not None else 0,
        summary=f"{status_line}\n{final['summary_text']}",
        error=None,
        cap=final["cap"],
    )
