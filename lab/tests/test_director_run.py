"""One director step: launch or resume one lane, apply the stop rules, grade when done."""
import asyncio
import dataclasses
import hashlib
from types import SimpleNamespace

import pytest

import taskpack
from conftest import make_pack
from contract import FakeModel, LaneResult, Model, check_lane_log, lane_node
from director_run import make_dev_check, run_step
from director_start import DirectorConfig, start
from runlog import MemoryStore, StaleWriter
from test_director_grade import StubVerifier, lane
from verifier import DevLimit

MODEL = Model("openai/m", "http://x/v1", 100, 3, 4)


async def no_answer(*_):
    raise RuntimeError("no model here")


class Lanes:
    """A fake researcher: each launch of a lane takes the next behaviour scripted for it."""

    def __init__(self, **script):
        self.script, self.specs = {k: list(v) for k, v in script.items()}, []

    async def __call__(self, spec):
        self.specs.append(spec)
        act = dict(self.script[spec.lane_name].pop(0))
        node, patch = lane_node(spec.lane_id), act.get("patch")
        sha = path = None
        tool = "read" if patch is None else "submit"
        if patch is not None:
            sha = hashlib.sha256(patch).hexdigest()
            path = spec.lane_root / "checkpoints" / "step-0.patch"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(patch)
            path = str(path)
        event = spec.store.begin(spec.run_id, node, 0, "tool", {"tool": tool, "args": {}}, fence=spec.fence,
                                 admit=spec.admit)
        if act.get("raise"):
            raise act["raise"]
        if event["state"] != "done":
            spec.store.finish(spec.run_id, node, 0,
                              {"tool": tool, "ok": True, "result": "", "error": None, "workspace_sha": sha},
                              fence=spec.fence)
        result = LaneResult(spec.lane_id, spec.lane_name, act.get("outcome", "completed"), path, sha,
                            len(patch or b""), act.get("summary", ""), act.get("error"), act.get("cap"))
        check_lane_log(spec.store.events(spec.run_id), result)
        return result


OK = {"patch": b"the patch"}


class Run:
    def __init__(self, tmp_path, lanes, *, verdict="pass", clock=lambda: 1000.0, **over):
        self.store, self.lanes, self.clock, self.tmp = MemoryStore(), lanes, clock, tmp_path
        self.config = DirectorConfig(**{**dict(max_micro_usd=5000, max_model_calls=20, model=MODEL,
                                              director_model=MODEL, token_ceiling=999, complete=no_answer,
                                              brief_dir=tmp_path / "brief", work_root=tmp_path / "work"), **over})
        start(self.store, "r", taskpack.load(make_pack(tmp_path / "pack")), self.config, clock=lambda: 1000.0)
        self.verifier = StubVerifier(self.store, verdict=verdict)

    def step(self, fence=0):
        self.verifier.fence = fence
        return asyncio.run(run_step(self.store, "r", fence, self.config, verifier=self.verifier, run_lane=self.lanes,
                                    clock=self.clock, workspace_factory=lambda brief, root: SimpleNamespace(root=root)))

    def launches(self):
        return [e for e in self.store.events("r") if e["node"] == "director"]

    def finals(self):
        return [patch for patch, final in self.verifier.graded if final]


def test_one_lane_per_step_then_one_final_grade(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[{"patch": b"a"}], beta=[{"patch": b"b"}]))
    assert run.step() == "running" and run.store.get("r")["status"] == "running" and not run.finals()
    spec = run.lanes.specs[0]
    assert (spec.run_id, spec.lane_name, spec.lane_id, spec.fence) == ("r", "alpha", "alpha#1", 0)
    assert (spec.goal, spec.lane_brief) == ("Make the demo service faster.", "Brief for the alpha lane.")
    assert spec.protected == ("tests/",) and spec.dev_command is None and spec.model == MODEL
    assert (spec.max_model_calls, spec.token_ceiling, spec.complete) == (10, 999, no_answer)
    assert spec.lane_root == (tmp_path / "work").resolve() / "r" / "alpha" and spec.workspace.root == spec.lane_root
    assert spec.store is run.store and not hasattr(spec, "verifier")
    first = run.launches()[0]
    assert (first["step"], first["kind"], first["state"], first["reserved_micro_usd"]) == (0, "launch", "done", 0)
    assert run.step() == "passed" and run.finals() == [b"a"]
    before = run.store.events("r")
    assert run.step() == "passed" and run.store.events("r") == before and len(run.lanes.specs) == 2


def test_the_directors_model_picks_between_the_lanes(tmp_path):
    model = FakeModel(['{"lane": "beta", "reason": "smaller"}'])
    run = Run(tmp_path, Lanes(alpha=[{"patch": b"a"}], beta=[{"patch": b"b"}]), complete=model)
    assert (run.step(), run.step()) == ("running", "passed") and run.finals() == [b"b"]
    assert run.step() == "passed" and len(model.calls) == 1


def test_a_run_past_its_deadline_is_graded_without_the_model(tmp_path):
    model, now = FakeModel([]), [1000.0]
    run = Run(tmp_path, Lanes(alpha=[{"patch": b"a"}], beta=[{"patch": b"b"}]), complete=model, clock=lambda: now[0])
    run.step()
    launched = run.lanes.__call__

    async def slow(spec):
        result = await launched(spec)
        now[0] = 10**9
        return result

    run.lanes = slow
    assert run.step() == "passed" and run.finals() == [b"a"] and not model.calls


def test_a_failing_grade_fails_the_run(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[OK], beta=[OK]), verdict="fail")
    assert (run.step(), run.step()) == ("running", "failed")


def test_an_infra_error_stops_the_run(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[{"patch": b"a", "outcome": "infra_error"}], beta=[]))
    assert run.step() == "error" and not run.finals() and len(run.lanes.specs) == 1


@pytest.mark.parametrize("patch,status", [(b"a", "passed"), (None, "out_of_budget")])
def test_out_of_budget_stops_the_lanes_and_grades_what_there_is(tmp_path, patch, status):
    run = Run(tmp_path, Lanes(alpha=[{"patch": patch, "outcome": "out_of_budget", "cap": "max_micro_usd"}], beta=[]))
    assert run.step() == status and len(run.lanes.specs) == 1 and len(run.finals()) == (patch is not None)


def test_a_failed_lane_does_not_stop_the_next_and_its_patch_counts(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[{"patch": b"a", "outcome": "failed"}], beta=[{"patch": None}]))
    assert (run.step(), run.step()) == ("running", "passed") and run.finals() == [b"a"]


def test_a_lane_limit_without_a_patch_is_failed_not_out_of_budget(tmp_path):
    capped = {"patch": None, "cap": "token_ceiling"}
    run = Run(tmp_path, Lanes(alpha=[capped], beta=[capped]))
    assert (run.step(), run.step()) == ("running", "failed")


def test_a_stale_lane_raises_and_nothing_more_is_written(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[{"patch": None, "outcome": "stale"}], beta=[]))
    with pytest.raises(StaleWriter):
        run.step()
    assert run.launches()[0]["state"] == "started" and run.store.get("r")["status"] == "running"


def test_a_stale_fence_writes_nothing(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[OK], beta=[OK]))
    run.step()
    run.store.take_over("r")
    before = run.store.get("r"), run.store.events("r")
    with pytest.raises(StaleWriter):
        run.step(fence=0)
    assert (run.store.get("r"), run.store.events("r")) == before


def test_long_lane_text_is_cut_and_the_patch_still_graded(tmp_path):
    long = {"patch": b"a", "summary": "s" * 100_000, "error": "e" * 1000}
    run = Run(tmp_path, Lanes(alpha=[long], beta=[{"patch": None}]))
    assert (run.step(), run.step()) == ("running", "passed")
    held = run.launches()[0]["response"]
    assert (len(held["summary"]), len(held["error"])) == (1000, 300)


def test_a_crashed_lane_is_resumed_with_the_new_fence(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[{**OK, "raise": RuntimeError("boom")}, OK], beta=[OK]))
    with pytest.raises(RuntimeError):
        run.step()
    assert run.launches()[0]["state"] == "started" and run.store.get("r")["status"] == "running"
    fence = run.store.take_over("r")
    assert run.step(fence) == "running" and run.lanes.specs[1].fence == fence
    assert run.launches()[0]["attempts"] == 2 and len(run.launches()) == 1


def test_resume_keeps_the_stored_model_and_limits(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[{**OK, "raise": RuntimeError()}, OK], beta=[OK]))
    with pytest.raises(RuntimeError):
        run.step()
    run.config = dataclasses.replace(run.config, model=Model("openai/other", "http://y", 7, 9, 9), token_ceiling=1)
    run.step()
    assert run.lanes.specs[1].model == MODEL and run.lanes.specs[1].token_ceiling == 999


CRASH = {"patch": None, "raise": RuntimeError()}


@pytest.mark.parametrize("crashes,resumed", [(2, True), (3, False)])
def test_the_launch_quota(tmp_path, crashes, resumed):
    run = Run(tmp_path, Lanes(alpha=[{"patch": b"a"}], beta=[CRASH] * crashes + [{"patch": None}]))
    run.step()
    for _ in range(crashes):
        with pytest.raises(RuntimeError):
            run.step()
    assert run.step() == "passed" and run.finals() == [b"a"]
    assert len(run.lanes.specs) == 1 + crashes + resumed


def test_a_passed_deadline_launches_nothing(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[], beta=[]), clock=lambda: 10**9)
    assert run.step() == "out_of_budget" and not run.lanes.specs


def test_all_lanes_done_but_no_status_grades_once(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[], beta=[]))
    run.store.set_status("r", "running")
    lane(run.store, tmp_path, 0, b"a")
    lane(run.store, tmp_path, 1, b"b")
    assert run.step() == "passed" and run.finals() == [b"a"] and not run.lanes.specs


def test_a_launch_that_conflicts_is_an_error(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[], beta=[]))
    run.store.begin("r", "director", 0, "launch", {"other": 1})
    assert run.step() == "error" and not run.lanes.specs


def check(store, step, fn, patch, *, finish=True):
    """A lane's dev check as the researcher logs it."""
    store.begin("r", "lane:alpha#1", step, "tool", {"tool": "dev_check", "args": {}})
    out = fn(patch)
    if finish:
        store.finish("r", "lane:alpha#1", step,
                     {"tool": "dev_check", "ok": True, "result": "", "error": None, "workspace_sha": None})
    return out


def test_two_dev_checks_per_lane_also_after_a_restart(tmp_path):
    store = Run(tmp_path, Lanes()).store
    verifier = StubVerifier(store)
    fn = make_dev_check(store, "r", "alpha#1", verifier)
    assert check(store, 0, fn, b"a", finish=False)["passed"] is True
    assert check(store, 0, fn, b"a") == {"passed": True, "reason": "", "remaining": 1}  # interrupted, asked again
    assert len(verifier.graded) == 1
    assert check(store, 1, fn, b"a")["remaining"] == 0  # a repeated patch still uses one
    for again in (fn, make_dev_check(store, "r", "alpha#1", verifier)):
        with pytest.raises(DevLimit):
            again(b"c")
    assert len([e for e in store.events("r") if e["node"] == "verifier-dev"]) == 1
    assert make_dev_check(store, "r", "beta#1", verifier)(b"c")["remaining"] == 1


def test_no_workspace_is_built_for_a_stale_owner(tmp_path):
    run = Run(tmp_path, Lanes(alpha=[OK], beta=[]))
    run.store.take_over("r")
    run.store.set_status("r", "running", fence=1)
    built = []
    with pytest.raises(StaleWriter):
        asyncio.run(run_step(run.store, "r", 0, run.config, verifier=run.verifier, run_lane=run.lanes,
                             clock=run.clock, workspace_factory=lambda *a: built.append(a)))
    assert not built
