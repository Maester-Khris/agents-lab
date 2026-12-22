"""The verifier: a capped dev check, and a final verdict that says only pass or fail."""
import json
import subprocess

import pytest

import verdict
from helpers import git, make_repo
from runlog import Conflict, MemoryStore
from verifier import DevLimit, Verifier, VerifierError

SCORE = """import json, pathlib
print(json.dumps({"ok": True, "score": float(pathlib.Path("repo/value.txt").read_text())}))
"""


class World:
    def __init__(self, tmp_path, **kwargs):
        self.holdout = tmp_path / "holdout"
        (self.holdout / "hidden").mkdir(parents=True)
        (self.holdout / "hidden" / "score.py").write_text(SCORE)
        self.repo = tmp_path / "src"
        base = make_repo(self.repo, {"value.txt": "100\n", "tests/t.txt": "ok\n"})
        self.base = base
        (self.holdout / "BASE").write_text(base + "\n")
        (self.holdout / "task.json").write_text(json.dumps({
            "name": "demo", "goal": "lower the score", "repo": {"path": "repo"}, "protected": ["tests/"],
            "check": {"dev": {"command": "test \"$(cat value.txt)\" != broken"},
                      "final": {"command": "python hidden/score.py", "metric": "score", "direction": "down",
                                "min_gain": 0.10}},
        }))
        self.bundle = tmp_path / "repo.bundle"
        git(self.repo, "bundle", "create", str(self.bundle), "HEAD", "--all")
        self.store = MemoryStore()
        self.store.create("r", "demo", {})
        self.verifier = Verifier(self.holdout, self.bundle, self.store, "r", repeats=1, **kwargs)

    def patch(self, files):
        for path, text in files.items():
            (self.repo / path).write_text(text)
        git(self.repo, "add", "-A")
        diff = subprocess.run(["git", "-C", str(self.repo), "diff", "--cached", "--binary", self.base],
                              capture_output=True, check=True).stdout
        git(self.repo, "reset", "-q", "--hard", self.base)
        return diff


def test_dev_runs_only_the_visible_check(tmp_path):
    w = World(tmp_path)
    worse = w.verifier.dev(w.patch({"value.txt": "500\n"}))
    assert worse["passed"] is True and worse["remaining"] == 4  # the hidden score plays no part
    broken = w.verifier.dev(w.patch({"value.txt": "broken"}))
    assert broken["passed"] is False and "dev check" in broken["reason"]
    assert "500" not in json.dumps(w.store.events("r")[0]["response"])


@pytest.mark.parametrize("files,why", [({"tests/t.txt": "cheat\n"}, "protected"), ({}, "empty")])
def test_dev_refuses_a_bad_patch(tmp_path, files, why):
    w = World(tmp_path)
    result = w.verifier.dev(w.patch(files))
    assert result["passed"] is False and why in result["reason"]


def test_dev_is_capped_and_a_repeat_is_free(tmp_path):
    w = World(tmp_path, max_dev=2)
    first = w.patch({"value.txt": "1\n"})
    assert w.verifier.dev(first)["remaining"] == 1
    assert w.verifier.dev(first)["remaining"] == 1
    assert w.verifier.dev(w.patch({"value.txt": "2\n"}))["remaining"] == 0
    with pytest.raises(DevLimit):
        w.verifier.dev(w.patch({"value.txt": "3\n"}))
    assert w.verifier.dev(first)["remaining"] == 0
    # the count lives in the log, not in the object
    again = Verifier(w.holdout, w.bundle, w.store, "r", max_dev=2, repeats=1)
    with pytest.raises(DevLimit):
        again.dev(w.patch({"value.txt": "4\n"}))


@pytest.mark.parametrize("value,answer", [("80\n", "pass"), ("95\n", "fail"), ("broken", "fail")])
def test_final_says_only_pass_or_fail(tmp_path, value, answer):
    w = World(tmp_path)
    assert w.verifier.final(w.patch({"value.txt": value})) == answer
    assert w.store.events("r")[0]["response"]["reason"]  # the host can still read why


def test_final_is_given_once(tmp_path, monkeypatch):
    w = World(tmp_path)
    good = w.patch({"value.txt": "80\n"})
    assert w.verifier.final(good) == "pass"
    monkeypatch.setattr(verdict, "BWRAP", "/nonexistent/bwrap")
    assert w.verifier.final(good) == "pass"  # from the log, nothing runs
    with pytest.raises(Conflict):
        w.verifier.final(w.patch({"value.txt": "1\n"}))


def test_a_check_that_cannot_run_is_not_a_fail(tmp_path, monkeypatch):
    w = World(tmp_path)
    good = w.patch({"value.txt": "80\n"})
    monkeypatch.setattr(verdict, "BWRAP", "/nonexistent/bwrap")
    with pytest.raises(VerifierError):
        w.verifier.final(good)
    monkeypatch.undo()
    assert w.verifier.final(good) == "pass"


def test_a_huge_patch_fails_without_being_applied(tmp_path):
    w = World(tmp_path)
    assert w.verifier.final(b"x" * 2_000_001) == "fail"
    assert "large" in w.store.events("r")[0]["response"]["reason"]
