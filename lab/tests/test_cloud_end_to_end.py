"""The whole cloud layer on one machine: director, researcher, workspace, sandbox and verifier. Only the model is fake."""
import asyncio
import json

import pytest

import brief
import taskpack
from contract import FakeModel, Model, check_lane_log, LaneResult
from director_adk import Director
from director_start import DirectorConfig
from helpers import make_repo
from researcher import run_lane
from runlog import MemoryStore, StoreUnavailable
from verifier import Verifier

SCORE = """import json, pathlib
print(json.dumps({"ok": True, "score": float(pathlib.Path("repo/value.txt").read_text())}))
"""


MODEL = Model("openai/m", "http://127.0.0.1:1/v1", 500, 1_000_000, 2_000_000)


def write(value):
    return {"name": "write", "args": {"path": "value.txt", "text": value}}


def lane_script(value):
    """plan, clone, write, run, stop (submits), self-check with dev_check, stop (submits), fine, report."""
    return ["plan", {"name": "clone", "args": {}}, write(value),
            {"name": "run", "args": {"command": "cat value.txt"}}, "done",
            {"name": "dev_check", "args": {}}, f"set it to {value}"]


class World:
    def __init__(self, tmp_path, script):
        pack = tmp_path / "pack"
        (pack / "hidden").mkdir(parents=True)
        (pack / "hidden" / "score.py").write_text(SCORE)
        make_repo(pack / "repo", {"value.txt": "100\n", "tests/t.txt": "ok\n"})
        (pack / "task.json").write_text(json.dumps({
            "name": "demo", "goal": "Lower the number.", "repo": {"path": "repo"}, "protected": ["tests/"],
            "check": {"dev": {"command": "test \"$(cat value.txt)\" != broken"},
                      "final": {"command": "python3 hidden/score.py", "metric": "score", "direction": "down",
                                "min_gain": 0.10}},
            "lanes": [{"name": "alpha", "brief": "Try the big step."}, {"name": "beta", "brief": "Try a small one."}],
        }))
        out = tmp_path / "out"
        brief.split(pack, out)
        self.store, self.model = MemoryStore(), FakeModel(script)
        config = DirectorConfig(10**6, 40, MODEL, MODEL, 50_000, out / "brief", tmp_path / "work", complete=self.model)
        self.director = Director(
            self.store, config, run_lane=run_lane,
            verifier_factory=lambda run_id, **kw: Verifier(out / "holdout", out / "brief" / "repo.bundle",
                                                           self.store, run_id, repeats=1, **kw))
        self.director.start("r", taskpack.load(out / "brief"))

    def tick(self, fence=0):
        return asyncio.run(self.director.tick("r", fence))

    def events(self, node):
        return [e for e in self.store.events("r") if e["node"] == node]

    def check_lanes(self):
        for launch in self.events("director"):
            result = LaneResult(**launch["response"])
            assert result.outcome == "completed", result.error
            check_lane_log(self.store.events("r"), result)
            assert result.summary.startswith("dev_check: passed"), result.summary


@pytest.mark.parametrize("pick,fallback", [('{"lane": "beta", "reason": "bigger step"}', False), ("no idea", True)])
@pytest.mark.parametrize("values", [("50\n", "99\n"), ("99\n", "50\n")])
def test_a_run_from_start_to_verdict(tmp_path, values, pick, fallback):
    status = "passed" if values[not fallback] == "50\n" else "failed"  # the fixed rule takes the first lane
    world = World(tmp_path, lane_script(values[0]) + lane_script(values[1]) + [pick])
    assert world.tick() == "running"
    assert world.tick() == status == world.store.get("r")["status"]
    world.check_lanes()
    assert [e["step"] for e in world.events("verifier-final")] == ["final", "patch"]
    assert len(world.events("verifier-dev")) == 2
    assert [e["response"]["fallback"] for e in world.events("director-pick")] == [fallback]
    totals = world.store.totals("r")
    assert totals["model_calls"] == len(world.model.calls) == 15 and 0 < totals["spent_micro_usd"] < 10**6
    shown = json.dumps(world.model.calls) + json.dumps(world.store.get("r")["task"])
    assert "score.py" not in shown and "min_gain" not in shown


class Kill(BaseException):
    pass


def test_a_run_killed_mid_lane_is_resumed_without_paying_twice(tmp_path):
    script = lane_script("50\n") + lane_script("99\n") + ['{"lane": "alpha", "reason": ""}']
    world = World(tmp_path, script)
    assert world.tick() == "running"
    finish = world.store.finish

    def die_before_recording_the_write(run_id, node, step, *args, **kwargs):
        if node == "lane:beta#1" and step == 4:
            raise Kill
        return finish(run_id, node, step, *args, **kwargs)

    world.store.finish = die_before_recording_the_write
    with pytest.raises(BaseException) as err:
        world.tick()
    assert "Kill" in repr(err.value)
    world.store.finish = finish
    fence = world.store.take_over("r")
    done = sum(e["kind"] == "model" and e["state"] == "done" for e in world.store.events("r"))
    world.model.script = script[done:]
    assert world.tick(fence) == "passed"
    world.check_lanes()
    assert [e["attempts"] for e in world.events("lane:alpha#1")] == [1] * len(world.events("lane:alpha#1"))
    assert [e["attempts"] for e in world.events("lane:beta#1")].count(2) == 1
    assert world.store.totals("r")["launches"] == 3


@pytest.mark.parametrize("written", [False, True])  # the outage came before the write, or only the answer was lost
@pytest.mark.parametrize("call", ["begin", "finish"])
@pytest.mark.parametrize("node", ["lane:alpha#1", "verifier-dev", "director-pick", "verifier-final"])
def test_a_store_outage_leaves_the_run_resumable(tmp_path, node, call, written):
    script = lane_script("99\n") + lane_script("50\n") + ['{"lane": "beta", "reason": ""}']
    world = World(tmp_path, script)
    real, down = getattr(world.store, call), []

    def fail_once(run_id, at, *args, **kwargs):
        if at != node or down:
            return real(run_id, at, *args, **kwargs)
        down.append(at)
        if written:
            real(run_id, at, *args, **kwargs)
        raise StoreUnavailable("no route")

    setattr(world.store, call, fail_once)
    status = "running"
    with pytest.raises(StoreUnavailable):
        while status == "running":
            status = world.tick()
    assert world.store.get("r")["status"] == "running"
    launch = world.events("director")[-1]
    assert launch["state"] == ("started" if node in ("lane:alpha#1", "verifier-dev") else "done")

    replies = sum(e["kind"] == "model" and e["state"] == "done" for e in world.store.events("r"))
    world.model.script = script[replies:]
    while status == "running":
        status = world.tick()
    assert status == "passed" and world.events("director-pick")[0]["response"]["fallback"] is False
    world.check_lanes()
