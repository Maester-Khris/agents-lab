"""Starting a run: caps and everything a resume needs are fixed once, in the run record."""
import dataclasses
import json
from pathlib import Path

import pytest

import taskpack
from conftest import make_pack
from contract import Model
from director_start import DirectorConfig, compute_caps, start, task_record
from runlog import MemoryStore

MODEL = Model("openai/m", "http://x/v1", 100, 3, 4)
DIRECTOR = Model("openai/d", "http://y/v1", 100, 5, 6)


def config(**over):
    values = dict(max_micro_usd=5000, max_model_calls=20, model=MODEL, director_model=DIRECTOR, token_ceiling=999,
                  brief_dir=Path("/b"), work_root=Path("/w"))
    return DirectorConfig(**{**values, **over})


def pack(tmp_path):
    return taskpack.load(make_pack(tmp_path / "pack"))


def test_a_run_is_created_with_its_caps_and_task(tmp_path):
    p = pack(tmp_path)
    run, created = start(MemoryStore(), "run-1", p, config(), clock=lambda: 1000.0)
    assert created and run["status"] == "created" and run["fence"] == 0
    assert run["caps"] == {"deadline": 4600.0, "max_micro_usd": 5000, "max_model_calls": 20, "max_launches": 4,
                           "max_calls": 324}
    assert run["caps"] == compute_caps(p, config(), clock=lambda: 1000.0)
    assert run["task"] == task_record(p, config()) == {
        "name": "demo", "goal": "Make the demo service faster.", "protected": ["tests/"], "dev_command": None,
        "lanes": [{"name": "alpha", "brief": "Brief for the alpha lane."},
                  {"name": "beta", "brief": "Brief for the beta lane."}],
        "lane_model_calls": 10, "model": dataclasses.asdict(MODEL),
        "director_model": dataclasses.asdict(DIRECTOR), "token_ceiling": 999}
    assert "bench.py" not in json.dumps(run["task"]) and "hidden" not in json.dumps(run["task"])


def test_a_dev_command_is_kept(tmp_path):
    p = dataclasses.replace(pack(tmp_path), check_dev=taskpack.DevCheck("pytest -q"))
    assert task_record(p, config())["dev_command"] == "pytest -q"


def test_starting_again_returns_the_stored_run_unchecked(tmp_path):
    store, p = MemoryStore(), pack(tmp_path)
    first, _ = start(store, "r", p, config(), clock=lambda: 1000.0)
    again, created = start(store, "r", p, config(max_micro_usd=0, token_ceiling=1), clock=lambda: 2000.0)
    assert not created and again == first


@pytest.mark.parametrize("field", ["max_micro_usd", "max_model_calls", "token_ceiling"])
@pytest.mark.parametrize("value", [None, 0, -1, True, float("nan"), 1.5])
def test_a_missing_or_wrong_limit_creates_nothing(tmp_path, field, value):
    store = MemoryStore()
    with pytest.raises(ValueError):
        start(store, "r", pack(tmp_path), config(**{field: value}))
    with pytest.raises(KeyError):
        store.get("r")


@pytest.mark.parametrize("run_id", ["../x", "", "-a", "a/b", "a.b", "a\n"])
def test_a_run_id_that_could_be_a_path_is_refused(tmp_path, run_id):
    store = MemoryStore()
    with pytest.raises(ValueError):
        start(store, run_id, pack(tmp_path), config())
    with pytest.raises(KeyError):
        store.get(run_id)


def test_an_existing_run_is_returned_before_anything_is_checked(tmp_path):
    store, p, times = MemoryStore(), pack(tmp_path), []
    store.create("a/b", {"t": 1}, {})
    run, created = start(store, "a/b", p, config(), clock=lambda: times.append(1) or 0.0)
    assert not created and run["task"] == {"t": 1} and not times
