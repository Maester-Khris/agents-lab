"""One director step: launch or resume one lane, apply the stop rules, grade when done."""
from __future__ import annotations

import dataclasses
import functools
import time
from collections.abc import Callable

from contract import DIRECTOR, OUTCOMES, LaneSpec, Model, lane_node
from director_briefs import lane_briefs
from director_grade import grade_run
from director_start import DirectorConfig
from gate import CapTripped, gate
from runlog import FINAL, Conflict, StaleWriter
from verifier import DevLimit
from workspace import Workspace

_SUMMARY_LIMIT = 1000
_ERROR_LIMIT = 300


def make_dev_check(store, run_id: str, lane_id: str, verifier, *, max_dev: int = 2) -> Callable[[bytes], dict]:
    """Return a per-lane dev check capped by finished dev_check events in the run log."""
    node = lane_node(lane_id)

    def dev_check(patch: bytes) -> dict:
        used = sum(
            1
            for e in store.events(run_id)
            if e["node"] == node
            and e["kind"] == "tool"
            and e["state"] == "done"
            and (e.get("response") or {}).get("tool") == "dev_check"
            and (e.get("response") or {}).get("ok") is True
        )
        if used >= max_dev:
            raise DevLimit(f"all {max_dev} dev checks are used for {lane_id}")
        return {**verifier.dev(patch), "remaining": max_dev - used - 1}

    return dev_check


def _done_launches(store, run_id: str) -> list[dict]:
    return sorted(
        (
            e
            for e in store.events(run_id)
            if e["node"] == DIRECTOR and e["kind"] == "launch" and e["state"] == "done"
        ),
        key=lambda e: e["step"],
    )


async def _apply_stop_rules(store, run_id: str, run: dict, done_launches: list[dict], fence: int, grade) -> str | None:
    for event in done_launches:
        outcome = (event.get("response") or {}).get("outcome")
        if outcome == "infra_error" or outcome not in OUTCOMES:
            store.set_status(run_id, "error", fence=fence)
            return "error"
        if outcome == "out_of_budget":
            return await grade(capped=True)

    done_steps = {e["step"] for e in done_launches}
    if all(i in done_steps for i in range(len(run["task"]["lanes"]))):
        return await grade()
    return None


async def run_step(
    store,
    run_id: str,
    fence: int,
    config: DirectorConfig,
    *,
    verifier,
    run_lane,
    clock=time.time,
    workspace_factory=Workspace,
) -> str:
    """Advance a run by one lane launch or final grading step."""
    run = store.get(run_id)
    if run["status"] in FINAL:
        return run["status"]
    if run["status"] == "created":
        store.set_status(run_id, "running", fence=fence)

    done_launches = _done_launches(store, run_id)
    admit = gate(clock)
    grade = functools.partial(grade_run, store, run_id, verifier, config, fence=fence, admit=admit)
    stopped = await _apply_stop_rules(store, run_id, run, done_launches, fence, grade)
    if stopped is not None:
        return stopped

    task = run["task"]
    done_steps = {e["step"] for e in done_launches}
    step = next(i for i in range(len(task["lanes"])) if i not in done_steps)
    lane = task["lanes"][step]
    name = lane["name"]
    lane_id = f"{name}#1"
    lane_root = config.work_root.resolve() / run_id / name
    # Recorded before the first launch.
    briefs = await lane_briefs(store, run, config, fence=fence, admit=admit, clock=clock)
    try:
        store.begin(
            run_id,
            DIRECTOR,
            step,
            "launch",
            {"lane_id": lane_id, "lane_name": name, "attempt": 1},
            fence=fence,
            admit=admit,
        )
    except CapTripped:
        return await grade(capped=True)
    except Conflict:
        current = store.get(run_id)["status"]
        if current in FINAL:
            return current
        store.set_status(run_id, "error", fence=fence)
        return "error"

    # Built only now: a caller that lost the run is refused by begin before anything touches the lane's folder.
    spec = LaneSpec(
        run_id=run_id,
        lane_name=name,
        lane_id=lane_id,
        fence=fence,
        goal=task["goal"],
        lane_brief=briefs[name],
        protected=tuple(task["protected"]),
        dev_command=task["dev_command"],
        lane_root=lane_root,
        workspace=workspace_factory(config.brief_dir, lane_root),
        model=Model(**task["model"]),
        max_model_calls=task["lane_model_calls"],
        token_ceiling=task["token_ceiling"],
        store=store,
        admit=admit,
        dev_check=make_dev_check(store, run_id, lane_id, verifier),
        complete=config.complete,
    )

    result = await run_lane(spec)
    if result.outcome == "stale":
        raise StaleWriter("lane reported stale writer")

    response = dataclasses.asdict(result)
    if response["summary"] is not None:
        response["summary"] = response["summary"][:_SUMMARY_LIMIT]
    if response["error"] is not None:
        response["error"] = response["error"][:_ERROR_LIMIT]
    store.finish(run_id, DIRECTOR, step, response, fence=fence)

    stopped = await _apply_stop_rules(store, run_id, run, _done_launches(store, run_id), fence, grade)
    return "running" if stopped is None else stopped
