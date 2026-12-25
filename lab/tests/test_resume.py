"""The checks before a killed run is resumed: the folder lock, the code, and the files a replay reads."""
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

import resume
from resume import Refused
from test_cloud_end_to_end import Kill, World, lane_script

HOLD = """import sys, time
import conftest, resume

resume.lock_folder(sys.argv[1], new=True)
print("held", flush=True)
time.sleep(60)
"""


def tree(folder):
    return {p: p.is_file() and p.read_bytes() for p in Path(folder).rglob("*")}


def test_a_folder_in_use_is_refused(tmp_path):
    work = tmp_path / "work"
    owner = subprocess.Popen([sys.executable, "-B", "-c", HOLD, str(work)], cwd=Path(__file__).parent,
                             stdout=subprocess.PIPE, text=True)
    try:
        assert owner.stdout.readline() == "held\n"
        for new in (True, False):
            with pytest.raises(Refused, match="in use"):
                resume.lock_folder(work, new=new)
    finally:
        owner.send_signal(signal.SIGKILL)
        owner.communicate()
    os.close(resume.lock_folder(work))


def test_a_new_run_needs_a_folder_of_its_own(tmp_path):
    (tmp_path / "notes.txt").write_text("mine")
    with pytest.raises(Refused, match="empty"):
        resume.lock_folder(tmp_path, new=True)
    assert os.listdir(tmp_path) == ["notes.txt"]


def test_a_folder_that_never_held_a_run_is_refused_and_left_alone(tmp_path):
    for folder in (tmp_path, tmp_path / "missing"):
        with pytest.raises(Refused, match="no run"):
            resume.lock_folder(folder)
        with pytest.raises(Refused, match="run-id.json"):
            resume.read_run_id(folder)
    assert not os.listdir(tmp_path)


def test_the_run_id_is_kept_with_the_hash_of_the_code(tmp_path):
    resume.write_run_id(tmp_path, "r")
    assert resume.read_run_id(tmp_path) == ("r", resume.harness_hash())


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"run_id": 1, "harness": "x"}'])
def test_a_torn_run_id_is_refused(tmp_path, text):
    (tmp_path / "run-id.json").write_text(text)
    with pytest.raises(Refused, match="run-id.json"):
        resume.read_run_id(tmp_path)


def test_the_harness_hash_follows_the_code_and_the_mcp_version(tmp_path, monkeypatch):
    for folder in ("cloud", "host", "job/wrapper", "tests"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "a.py").write_text("1")
    monkeypatch.setattr(resume, "_LAB", tmp_path)
    seen = [resume.harness_hash()]
    (tmp_path / "tests" / "a.py").write_text("2")
    assert resume.harness_hash() == seen[0]
    for folder in ("cloud", "host", "job/wrapper"):
        (tmp_path / folder / "a.py").write_text("2")
        seen.append(resume.harness_hash())
    (tmp_path / "cloud" / "a.py").rename(tmp_path / "cloud" / "b.py")
    seen.append(resume.harness_hash())
    monkeypatch.setattr(resume, "version", lambda name: "0")
    seen.append(resume.harness_hash())
    assert len(set(seen)) == len(seen)


ALPHA = lane_script("50\n")
# Steps: 0 a long plan, 1-2 clone, 3-4 write, 5-6 a run with a long output, 7 done, 8 submit, 9-10 dev_check, 11 report.
BETA = ["plan " * 2000, *lane_script("99\n")[1:3], {"name": "run", "args": {"command": "seq 3000"}},
        *lane_script("99\n")[4:]]
PICK = ['{"lane": "alpha", "reason": ""}']


@pytest.fixture
def killed(tmp_path):
    """A run killed in its second lane, after that lane's submit; the first lane is done."""
    world = World(tmp_path, ALPHA + BETA + PICK)
    world.lanes = tmp_path / "work"
    assert world.tick() == "running"
    finish = world.store.finish

    def die(run_id, node, step, *args, **kwargs):
        if (node, step) == ("lane:beta#1", 10):
            raise Kill
        return finish(run_id, node, step, *args, **kwargs)

    world.store.finish = die
    with pytest.raises(BaseException) as err:
        world.tick()
    assert "Kill" in repr(err.value)
    world.store.finish = finish
    return world


def check(world, harness=None):
    resume.check_replay(world.store, "r", harness or resume.harness_hash(), world.lanes)


def refused(world, match, **changed):
    def state():
        return world.store.get("r"), world.store.totals("r"), world.store.events("r"), tree(world.lanes)

    before = state()
    with pytest.raises(Refused, match=match):
        check(world, **changed)
    assert state() == before


@pytest.mark.parametrize("name", [
    "beta/checkpoints/step-6.patch",  # the last checkpoint, which the checkout is restored from
    "beta/checkpoints/step-8.patch",  # a submitted patch
    "beta/artifacts/lane:beta#1-0",  # a spilled model reply
    "beta/artifacts/lane:beta#1-6",  # a spilled command output
    "alpha/checkpoints/step-8.patch",  # the patch of a lane that is done
])
def test_a_missing_or_changed_file_is_named(killed, name):
    file = killed.lanes / "r" / name
    file.write_bytes(file.read_bytes() + b"x")
    refused(killed, f"{name} changed")
    file.unlink()
    refused(killed, f"{name}: No such file")


def test_changed_code_is_refused(killed):
    refused(killed, "code", harness="0" * 64)


def test_the_check_covers_every_file_the_resumed_run_reads(killed, monkeypatch):
    kept = {p for p in killed.lanes.rglob("*") if p.parent.name in ("checkpoints", "artifacts")}
    read, read_bytes = set(), Path.read_bytes

    def spy(path):
        read.add(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", spy)
    check(killed)
    checked = read & kept
    read.clear()
    done = sum(e["kind"] == "model" and e["state"] == "done" for e in killed.store.events("r"))
    killed.model.script = (ALPHA + BETA + PICK)[done:]
    fence = killed.store.take_over("r")
    assert killed.tick(fence) == "passed"
    assert read & kept == checked and len(checked) == 5


def test_a_file_no_replay_reads_may_be_gone(killed):
    for name in ("alpha/checkpoints/step-4.patch", "beta/checkpoints/step-4.patch"):
        (killed.lanes / "r" / name).unlink()
    check(killed)


def test_a_run_killed_before_its_first_lane_has_nothing_to_check(tmp_path):
    world = World(tmp_path, [])
    world.lanes = tmp_path / "work"
    check(world)


def test_a_missing_or_edited_pack_file_is_refused(tmp_path):
    """The hidden check is read only at the very end: unnoticed there, it would end the run in `error` for good."""
    hidden = tmp_path / "pack" / "holdout" / "hidden"
    hidden.mkdir(parents=True)
    (hidden / "score.py").write_text("print(1)\n")
    resume.write_run_id(tmp_path, "r")
    (hidden / "__pycache__").mkdir()
    (hidden / "__pycache__" / "score.pyc").write_bytes(b"compiled")
    resume.check_pack(tmp_path)  # compiled files are no change
    for damage in (lambda: (hidden / "score.py").write_text("print(2)\n"), (hidden / "score.py").unlink):
        damage()
        with pytest.raises(Refused, match="pack"):
            resume.check_pack(tmp_path)
