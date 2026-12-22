"""When a run ends the wrapper saves the target repo's whole change, so the verdict never depends on what the agent reports."""
import argparse
import subprocess
import sys

import pytest

from conftest import LAB
from helpers import git, make_repo

sys.path.insert(0, str(LAB / "job/wrapper"))
import run  # noqa: E402


@pytest.fixture
def lane(tmp_path, monkeypatch):
    repo, root = tmp_path / "repo", tmp_path / "job"
    base = make_repo(repo)
    (root / ".agent-state").mkdir(parents=True)
    monkeypatch.setattr(run, "ROOT", root)
    monkeypatch.setattr(run, "STATE", root / ".agent-state")
    monkeypatch.setenv("AGENT_REPO", str(repo))
    monkeypatch.setenv("AGENT_BASE", base)
    return repo, root, base


def applied(repo, root, base, tmp_path):
    """The saved patch applied to a clean checkout of the base commit."""
    fresh = tmp_path / "fresh"
    subprocess.run(["git", "clone", "-q", str(repo), str(fresh)], check=True)
    git(fresh, "checkout", "-q", base)
    subprocess.run(["git", "-C", str(fresh), "apply", "--binary", str(root / "final.patch")], check=True)
    return fresh


def test_the_patch_holds_committed_uncommitted_and_new_files(lane, tmp_path):
    repo, root, base = lane
    (repo / "src/app.py").write_text("print('v2')\n")
    git(repo, "commit", "-qam", "v2")
    (repo / "src/app.py").write_text("print('v3')\n")
    (repo / "src/new.py").write_text("new\n")
    (repo / "src/__pycache__").mkdir()
    (repo / "src/__pycache__/app.pyc").write_bytes(b"\0junk")
    before = git(repo, "status", "--porcelain")
    run.write_final_patch()
    fresh = applied(repo, root, base, tmp_path)
    assert (fresh / "src/app.py").read_text() == "print('v3')\n"
    assert (fresh / "src/new.py").read_text() == "new\n"
    assert not (fresh / "src/__pycache__").exists()
    assert git(repo, "status", "--porcelain") == before  # the agent's index is left alone


def test_no_change_writes_an_empty_patch(lane):
    _, root, _ = lane
    run.write_final_patch()
    assert (root / "final.patch").read_bytes() == b""


def test_a_planted_symlink_is_replaced_not_followed(lane, tmp_path):
    _, root, _ = lane
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (root / "final.patch").symlink_to(victim)
    run.write_final_patch()
    assert victim.read_text() == "keep" and not (root / "final.patch").is_symlink()


def test_the_base_can_come_from_the_task_pack(lane, tmp_path, monkeypatch):
    repo, root, base = lane
    (tmp_path / "pack").mkdir()
    (tmp_path / "pack/BASE").write_text(base + "\n")
    monkeypatch.delenv("AGENT_BASE")
    monkeypatch.setenv("AGENT_TASK_PACK", str(tmp_path / "pack"))
    (repo / "src/app.py").write_text("print('v2')\n")
    run.write_final_patch()
    assert b"v2" in (root / "final.patch").read_bytes()


def test_the_patch_is_written_even_when_the_run_fails_its_audit(lane, monkeypatch):
    repo, root, _ = lane
    (repo / "src/app.py").write_text("print('v2')\n")
    seals = iter([[]])
    monkeypatch.setattr(run, "check_seals", lambda: next(seals, ["tampered"]))
    monkeypatch.setattr(run, "preflight", lambda: True)
    monkeypatch.setattr(run, "progress_status", lambda: ("DONE", ""))
    monkeypatch.setattr(run, "early_done", lambda *a: False)
    monkeypatch.setattr(run.job, "stop_all", lambda *a: [])
    monkeypatch.setattr(run, "final_check", lambda: (["tampered"], [], []))
    args = argparse.Namespace(fresh=True, hours=1.0, segment_min=20, max_calls=5, cmd="true", quiet=True)
    assert run.cmd_run(args) == 1
    assert b"v2" in (root / "final.patch").read_bytes()
