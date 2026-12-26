"""The director's model writes each lane's brief from the run's goal, when the run asks for it.

One call, before the first lane launches, recorded so that a resume reuses it. Whatever goes wrong, every lane keeps the
pack's brief and the record says why.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from contract import Model
from gate import CapTripped
from model_calls import Caller, logged_model_call
from runlog import StaleWriter, StoreUnavailable

BRIEFS = "director-briefs"
BRIEF_SECONDS = 120
BRIEF_CHARS = 2000  # each brief the model writes
_TEXT_CHARS = 4000  # the goal is cut to this; a longer pack brief is not rewritten at all
_REASON_CHARS = 300
_MONEY_PART = 10  # the call may take at most one part in this many of the run's money
_TIME_PART = 10  # and the wait for it at most one part in this many of the time left

_PROMPT = f"""You direct researchers who will work separately on one goal, one per lane, each in its own copy of the \
repository. Write each lane's instructions.
The user message is JSON: the goal, and each lane's name and current instructions. Keep each lane's focus and every \
limit its instructions set, and keep the lanes' work apart.
Reply with only this JSON, with one entry for each lane and no other: \
{{"briefs": {{"<lane name>": "<instructions, at most {BRIEF_CHARS} characters>"}}}}"""


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]}\n[cut: {len(text) - limit} more characters]"


def _messages(task: dict) -> list[dict]:
    lanes = [{"name": lane["name"], "brief": lane["brief"]} for lane in task["lanes"]]
    return [{"role": "system", "content": _PROMPT},
            {"role": "user", "content": json.dumps({"goal": _cut(task["goal"], _TEXT_CHARS), "lanes": lanes})}]


def _why(err: Exception) -> str:
    return f"{type(err).__name__}: {err}"[:_REASON_CHARS]


def _fallback(reason: str) -> dict:
    return {"briefs": {}, "fallback": True, "reason": reason}


def _read_reply(content: str, names: list[str]) -> dict:
    try:
        reply = json.loads(content[content.find("{"):content.rfind("}") + 1])  # models like to put it in a code fence
        briefs = reply.get("briefs")
        if not isinstance(briefs, dict) or set(briefs) != set(names):
            raise ValueError("the reply does not give a brief to each lane and to no other")
        for name, brief in briefs.items():
            if not isinstance(brief, str) or not brief.strip():
                raise ValueError(f"no brief for {name}")
            if len(brief) > BRIEF_CHARS:
                raise ValueError(f"the brief for {name} is over {BRIEF_CHARS} characters")
            brief.encode()  # a lone surrogate cannot be sent to a model
        return {"briefs": briefs, "fallback": False, "reason": ""}
    except (ValueError, RecursionError) as err:
        return _fallback(_why(err))


def _sparing(admit, task: dict):
    """The run's gate, and on top of it room left for all the lanes' model calls, the pick's and most of the money."""
    lanes = len(task["lanes"])
    kept_calls = lanes * task["lane_model_calls"] + (lanes > 1)  # one lane needs no pick

    def check(run, totals, kind, reserve_micro_usd):
        admit(run, totals, kind, reserve_micro_usd)  # first: it refuses a run whose caps cannot be read
        if totals["model_calls"] + 1 + kept_calls > run["caps"]["max_model_calls"]:
            raise CapTripped("max_model_calls, kept for the lanes and the pick")
        if totals["spent_micro_usd"] + reserve_micro_usd > run["caps"]["max_micro_usd"] // _MONEY_PART:
            raise CapTripped("max_micro_usd, the part the briefs may take")

    return check


def _event(store, run_id: str) -> dict | None:
    return next((e for e in store.events(run_id) if e["node"] == BRIEFS), None)


def _close(store, run_id: str, event: dict, reason: str, fence: int) -> dict:
    """Finish the record with the pack's briefs kept."""
    choice = _fallback(reason)
    store.finish(run_id, BRIEFS, event["step"], choice, cost_micro_usd=event["attempt_micro_usd"], fence=fence)
    return choice


async def _write_briefs(store, run: dict, config, *, fence: int, admit, clock) -> dict:
    """The record of the call: made and written down the first time, read after that."""
    run_id, task = run["run_id"], run["task"]
    event = _event(store, run_id)
    done = event is not None and event["state"] == "done"
    if event is not None and event["kind"] == "tool":  # no call was made, and the event's step is why
        return event["response"] if done else _close(store, run_id, event, event["step"], fence)
    try:
        for lane in task["lanes"]:  # the reply replaces the whole brief, so the director has to be shown all of it
            if len(lane["brief"]) > _TEXT_CHARS:
                raise ValueError(f"the pack's brief of {lane['name']} is over {_TEXT_CHARS} characters")
        names = [lane["name"] for lane in task["lanes"]]
        caller = Caller(run_id, BRIEFS, fence, Path(config.work_root).resolve() / run_id,
                        Model(**task["director_model"]), store, _sparing(admit, task), config.complete)
        # A call already in the log is read back, from its file if it is large, and not made again.
        call = logged_model_call(caller, 0, "briefs", _messages(task), [],
                                 keep=lambda reply: _read_reply(reply["content"], names))
        left = run["caps"]["deadline"] - clock()
        # A recorded call is only read back, and past the deadline the gate refuses at once: neither has a wait to limit.
        wait = None if done or left <= 0 else min(BRIEF_SECONDS, left / _TIME_PART)
        return await asyncio.wait_for(call, wait)
    except (StaleWriter, StoreUnavailable):
        raise
    except Exception as err:  # whatever it was, the lanes still run
        event = _event(store, run_id)
        if event is not None and event["state"] == "done":
            if "pointer" in event["response"]:
                raise  # recorded but unreadable: a lane may already run with it, so the pack's brief would be wrong
            return event["response"]  # written, and only the store's answer was lost
        if event is None:
            # Refused before any call: not a "model" event, which would use up a lane's call. The reason is its step, so
            # that it is written together with the event and a kill cannot part them.
            event = store.begin(run_id, BRIEFS, _why(err), "tool", {"phase": "briefs", "called": False}, fence=fence)
            return _close(store, run_id, event, event["step"], fence)
        return _close(store, run_id, event, _why(err), fence)


async def lane_briefs(store, run: dict, config, *, fence: int, admit, clock=time.time) -> dict[str, str]:
    """Lane name to the brief that lane launches with, which is also what the pick judges it against."""
    briefs = {lane["name"]: lane["brief"] for lane in run["task"]["lanes"]}
    if run["task"].get("director_briefs"):
        briefs |= (await _write_briefs(store, run, config, fence=fence, admit=admit, clock=clock))["briefs"]
    return briefs
