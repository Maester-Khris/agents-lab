"""Preflight and the report gate read the task pack; nothing about the target application is built in."""
import json
import os
import subprocess
import sys

import pytest

from conftest import LAB, make_pack
from helpers import git, make_repo

PREFLIGHT = LAB / "job/pod/preflight.py"
sys.path.insert(0, str(LAB / "job/wrapper"))


def pack_with_repo(tmp_path, dev=None, protected=("tests/",)):
    root = make_pack(tmp_path / "pack")
    repo = tmp_path / "work" / "repo"
    base = make_repo(repo)
    spec = json.loads((root / "task.json").read_text())
    spec["protected"] = list(protected)
    if dev:
        spec["check"]["dev"] = {"command": dev}
    (root / "task.json").write_text(json.dumps(spec))
    (root / "BASE").write_text(base + "\n")
    return root, repo, base


def preflight(root, repo, *args):
    env = {**os.environ, "AGENT_TASK_PACK": str(root), "AGENT_REPO": str(repo)}
    return subprocess.run([sys.executable, str(PREFLIGHT), "--offline", *args], capture_output=True, text=True,
                          env=env, timeout=120)


def test_preflight_passes_on_a_clean_repo_with_a_working_dev_check(tmp_path):
    root, repo, _ = pack_with_repo(tmp_path, dev="python3 -c \"print('p95_ms=12')\"")
    out = preflight(root, repo)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "- OK repo" in out.stdout and "- OK dev check" in out.stdout


def test_preflight_fails_when_the_repo_moved_off_the_base(tmp_path):
    root, repo, _ = pack_with_repo(tmp_path)
    (repo / "src/app.py").write_text("changed")
    git(repo, "commit", "-qam", "drift")
    out = preflight(root, repo)
    assert out.returncode == 1 and "- FAIL repo" in out.stdout


def test_preflight_fails_when_the_dev_check_fails(tmp_path):
    root, repo, _ = pack_with_repo(tmp_path, dev="python3 -c \"import sys; sys.exit(3)\"")
    out = preflight(root, repo)
    assert out.returncode == 1 and "- FAIL dev check" in out.stdout


def test_preflight_never_runs_the_hidden_final_check(tmp_path):
    root, repo, _ = pack_with_repo(tmp_path)
    marker = tmp_path / "ran-final"
    spec = json.loads((root / "task.json").read_text())
    spec["check"]["final"]["command"] = f"touch {marker}"
    (root / "task.json").write_text(json.dumps(spec))
    preflight(root, repo)
    assert not marker.exists()


def fake_git(branch="tmp/agent-work", count="2", names="", log="", diff=""):
    answers = {"rev-parse": branch, "rev-list": count, "log": log}

    def run(*args):
        if args[0] == "diff":
            return 0, names if "--name-only" in args else diff
        return 0, answers[args[0]]
    return run


def test_report_gate_uses_the_packs_protected_paths_and_base(tmp_path):
    import check_report
    found = check_report.check_repo(fake_git(names="tests/test_app.py\nsrc/app.py"),
                                    protected=("tests/",), base="abc123")
    assert any("protected file changed: tests/test_app.py" in p for p in found)
    assert not any("src/app.py" in p for p in found)


def test_report_gate_other_rules_still_hold():
    import check_report
    found = check_report.check_repo(fake_git(branch="main", count="9", log="Co-Authored-By: x"),
                                    protected=(), base="abc123")
    assert any("expected" in p for p in found)
    assert any("commits" in p for p in found)
    assert any("trailer" in p for p in found)


def test_report_gate_reads_the_pack_from_the_environment(tmp_path, monkeypatch):
    import check_report
    root, repo, base = pack_with_repo(tmp_path)
    monkeypatch.setenv("AGENT_TASK_PACK", str(root))
    monkeypatch.setenv("AGENT_REPO", str(repo))
    assert check_report.load_settings() == (("tests/",), base)
