"""The local entry point, from a submitted pack to a verdict. Only the model is fake."""
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

import run_local
from contract import FakeModel
from helpers import make_repo
from runlog import FirestoreStore
from test_cloud_end_to_end import SCORE, lane_script


def pack(root):
    (root / "hidden").mkdir(parents=True)
    (root / "hidden" / "score.py").write_text(SCORE)
    make_repo(root / "repo", {"value.txt": "100\n"})
    (root / "task.json").write_text(json.dumps({
        "name": "demo", "goal": "Lower the number.", "repo": {"path": "repo"},
        "check": {"dev": {"command": "true"},
                  "final": {"command": "python3 hidden/score.py", "metric": "score", "direction": "down"}},
        "lanes": [{"name": "alpha", "brief": "Try."}],
    }))
    return root


def argv(pack_dir, work, **changed):
    options = {"model": "openai/m", "base-url": "http://127.0.0.1:1/v1", "max-output-tokens": "500",
               "in-usd-per-1m": "1", "out-usd-per-1m": "2", "max-usd": "1", "max-model-calls": "20",
               "token-ceiling": "50000", **changed}
    return [str(pack_dir), str(work), *(part for k, v in options.items() for part in (f"--{k}", v))]


def test_a_pack_reaches_a_verdict_and_leaves_its_log(tmp_path, capsys):
    work = tmp_path / "work"
    model = FakeModel(lane_script("50\n"))
    assert run_local.main(argv(pack(tmp_path / "pack"), work), complete=model) == 0
    assert capsys.readouterr().out.startswith("passed")
    log = json.loads((work / "run.json").read_text())
    assert log["run"]["status"] == "passed" and log["totals"]["model_calls"] == len(model.calls)
    assert log["run"]["caps"]["max_micro_usd"] == 1_000_000
    assert any(e["node"] == "verifier-final" for e in log["events"])


def test_a_crash_still_leaves_the_log(tmp_path):
    class Kill(BaseException):
        pass

    work = tmp_path / "work"
    try:
        run_local.main(argv(pack(tmp_path / "pack"), work), complete=FakeModel(["plan", Kill()]))
    except BaseException:
        pass
    assert json.loads((work / "run.json").read_text())["events"]


# A process of its own: without a handler the signal ends it on the spot, and it would take pytest with it.
STOPPED = """import asyncio, os, signal, sys
import conftest, run_local

async def complete(*args):
    os.kill(os.getpid(), getattr(signal, sys.argv[1]))
    await asyncio.sleep(5)

raise SystemExit(run_local.main(sys.argv[2:], complete=complete))
"""


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_stopped_run_still_leaves_the_log(tmp_path, name):
    work = tmp_path / "work"
    done = subprocess.run([sys.executable, "-c", STOPPED, name, *argv(pack(tmp_path / "pack"), work)],
                          cwd=Path(__file__).parent, capture_output=True, timeout=60)
    assert done.returncode > 0, done.stderr.decode()
    assert json.loads((work / "run.json").read_text())["events"]


def test_bad_input_is_refused_before_anything_runs(tmp_path, capsys):
    source, used = pack(tmp_path / "pack"), tmp_path / "used"
    used.mkdir()
    (used / "run.json").write_text("an earlier run")
    model = FakeModel([])
    assert run_local.main(argv(source, used), complete=model) == 2
    assert run_local.main(argv(source, tmp_path / "w", **{"max-usd": "0"}), complete=model) == 2
    assert run_local.main(argv(tmp_path / "no-pack", tmp_path / "w2"), complete=model) == 2
    assert (used / "run.json").read_text() == "an earlier run" and not model.calls
    assert capsys.readouterr().err


def test_a_run_can_be_kept_in_firestore_and_its_id_is_used_once(tmp_path, capsys, firestore_client, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test")
    source, run_id = pack(tmp_path / "pack"), f"run-{uuid.uuid4().hex}"
    kept = {"store": "firestore", "run-id": run_id}
    model = FakeModel(lane_script("50\n"))
    assert run_local.main(argv(source, tmp_path / "work", **kept), complete=model) == 0
    run = FirestoreStore(firestore_client).get(run_id)
    assert run["status"] == "passed"
    assert json.loads((tmp_path / "work" / "run.json").read_text())["run"] == run

    again = FakeModel([])
    assert run_local.main(argv(source, tmp_path / "again", **kept), complete=again) == 2
    assert not again.calls and run_id in capsys.readouterr().err
    assert not (tmp_path / "again" / "run.json").exists()


def test_a_kept_run_must_be_named(tmp_path, capsys):
    model = FakeModel([])
    assert run_local.main(argv(pack(tmp_path / "pack"), tmp_path / "work", store="firestore"), complete=model) == 2
    assert "--run-id" in capsys.readouterr().err and not (tmp_path / "work").exists() and not model.calls
