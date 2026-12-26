"""The verifier: a capped dev check, and a final verdict that says only pass or fail."""
import base64
import hashlib
import json
import subprocess

import pytest

import verdict
from helpers import git, make_repo
from runlog import Conflict, MemoryStore, StaleWriter
from verifier import DevLimit, Verifier, VerifierError

SCORE = """import json, pathlib
print(json.dumps({"ok": True, "score": float(pathlib.Path("repo/value.txt").read_text())}))
"""


class World:
    def __init__(self, tmp_path, store=None, **kwargs):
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
        self.store = store or MemoryStore()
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


@pytest.mark.parametrize("files", [
    {".gitignore": "conftest.py\n", "tests/conftest.py": "cheat\n"},
    {"tests/.gitignore": "*\n", "tests/conftest.py": "cheat\n"},
    {".gitattributes": "*.txt text eol=crlf\n", "tests/t.txt": "ok\r\n"},
], ids=["ignored", "nested-ignore", "attributes"])
def test_git_rules_in_the_patch_cannot_hide_a_protected_change(tmp_path, files):
    w = World(tmp_path)
    for path, text in files.items():
        (w.repo / path).write_bytes(text.encode())
    git(w.repo, "-c", "core.autocrlf=false", "add", "-A", "-f")
    patch = subprocess.run(["git", "-C", str(w.repo), "diff", "--cached", "--binary", "--text", w.base],
                           capture_output=True, check=True).stdout
    if ".gitattributes" in files:  # write the CRLF line into the patch, as a hostile researcher would
        patch += (b"diff --git a/tests/t.txt b/tests/t.txt\n--- a/tests/t.txt\n+++ b/tests/t.txt\n"
                  b"@@ -1 +1 @@\n-ok\n+ok\r\n")
    git(w.repo, "reset", "-q", "--hard", w.base)
    git(w.repo, "clean", "-qfdx")
    result = w.verifier.dev(patch)
    assert result["passed"] is False and "protected" in result["reason"]


def test_an_unusable_check_reveals_nothing(tmp_path):
    w = World(tmp_path)
    (w.holdout / "hidden" / "score.py").write_text("raise SystemExit('SECRET-DETAIL')\n")
    with pytest.raises(VerifierError) as err:
        w.verifier.final(w.patch({"value.txt": "80\n"}))
    assert "SECRET" not in str(err.value) and "SECRET" in str(err.value.__cause__)


def test_a_second_verifier_on_the_run_cannot_give_another_final(tmp_path):
    w = World(tmp_path)
    w.verifier.final(w.patch({"value.txt": "80\n"}))
    with pytest.raises(Conflict):
        w.store.begin("r", "verifier-final", "final", "tool", {"patch": "other"})


def test_remaining_counts_a_check_that_could_not_run(tmp_path, monkeypatch):
    w = World(tmp_path)
    monkeypatch.setattr(verdict, "BWRAP", "/nonexistent/bwrap")
    with pytest.raises(VerifierError):
        w.verifier.dev(w.patch({"value.txt": "1\n"}))
    monkeypatch.undo()
    assert w.verifier.dev(w.patch({"value.txt": "2\n"}))["remaining"] == 3


@pytest.mark.parametrize("command", ["mkdir d && touch d/f && chmod 000 d; exit 1", "chmod 000 .; exit 1"],
                         ids=["inner", "root"])
def test_a_locked_folder_still_ends_in_a_verdict(tmp_path, command):
    w = World(tmp_path)
    spec = json.loads((w.holdout / "task.json").read_text())
    spec["check"]["dev"]["command"] = command
    (w.holdout / "task.json").write_text(json.dumps(spec))
    w.verifier = Verifier(w.holdout, w.bundle, w.store, "r", repeats=1)
    assert w.verifier.final(w.patch({"value.txt": "80\n"})) == "fail"


def test_a_new_owner_of_the_run_can_still_verify(tmp_path):
    w = World(tmp_path)
    fence = w.store.take_over("r")
    with pytest.raises(StaleWriter):
        w.verifier.dev(w.patch({"value.txt": "1\n"}))
    again = Verifier(w.holdout, w.bundle, w.store, "r", repeats=1, fence=fence)
    assert again.dev(w.patch({"value.txt": "2\n"}))["passed"] and again.final(w.patch({"value.txt": "80\n"})) == "pass"


def records(w):
    """The run log's entries, by step."""
    return {e["step"]: e for e in w.store.events("r")}


# 899_998 letters are 900_000 bytes once stored as a JSON string: the most that is kept.
@pytest.mark.parametrize("patch,kept", [
    ("-é\n+e\r\n".encode(), {"text": "-é\n+e\r\n"}),
    (b"+caf\xe9\n", {"base64": base64.b64encode(b"+caf\xe9\n").decode()}),
    (b"a" * 899_998, {"text": "a" * 899_998}),
    (b"a" * 899_999, {"not_kept": 899_999}),
    (b"\n" * 500_000, {"not_kept": 500_000}),  # small as a file, too large once escaped
    (b"\xff" * 700_000, {"not_kept": 700_000}),  # the same through base64
], ids=["utf8", "binary", "largest", "too-large", "escaped", "binary-too-large"])
def test_the_run_record_keeps_the_graded_patch(make_store, tmp_path, monkeypatch, patch, kept):
    w = World(tmp_path, store=make_store())
    monkeypatch.setattr(w.verifier, "_grade", lambda patch, final: {"verdict": "pass", "reason": ""})
    assert w.verifier.final(patch) == "pass"
    assert w.verifier.final(patch) == "pass"  # a retry is the same call
    with pytest.raises(Conflict):
        w.verifier.final(patch + b"more")
    assert records(w)["patch"]["response"] == {"patch": hashlib.sha256(patch).hexdigest(), **kept}


def test_the_largest_kept_patch_leaves_room_for_the_largest_verdict(make_store, tmp_path, monkeypatch):
    """Each is under a Firestore document's 1 MiB; together they are not."""
    long = "\U0001f600" * 500  # the most bytes a character takes once stored
    answer = verdict._make_verdict("pass", long, None, changed=[long] * 100)
    w = World(tmp_path, store=make_store())
    monkeypatch.setattr(w.verifier, "_grade", lambda patch, final: answer)
    assert w.verifier.final(b"a" * 899_998) == "pass"


def test_a_final_recorded_without_its_patch_is_replayed_not_refused(make_store, tmp_path):
    """A run graded before patches were kept, or under another limit."""
    w = World(tmp_path, store=make_store())
    patch = b"+x\n"
    w.store.begin("r", "verifier-final", "final", "tool", {"patch": hashlib.sha256(patch).hexdigest()})
    w.store.finish("r", "verifier-final", "final", {"verdict": "pass", "reason": ""})
    assert w.verifier.final(patch) == "pass"


def test_the_patch_is_kept_even_if_the_check_never_ran(tmp_path, monkeypatch):
    w = World(tmp_path)
    good = w.patch({"value.txt": "80\n"})
    monkeypatch.setattr(verdict, "BWRAP", "/nonexistent/bwrap")
    with pytest.raises(VerifierError):
        w.verifier.final(good)
    assert records(w)["patch"]["response"]["text"] == good.decode()
    monkeypatch.undo()
    assert w.verifier.final(good) == "pass"


def test_dev_check_patches_are_not_kept(tmp_path):
    w = World(tmp_path)
    patch = w.patch({"value.txt": "1\n"})
    w.verifier.dev(patch)
    assert list(records(w)) == [hashlib.sha256(patch).hexdigest()]


class Elsewhere:
    """A sandbox that is not bwrap: it records what it is asked to run, and every command succeeds there."""
    kind, cell_kind, scratch = "elsewhere", "elsewhere", None

    def __init__(self, gone=False):
        self.gone, self.calls = gone, []

    def run(self, command, repo_dir, *, timeout, hidden_dir=None):
        self.calls.append((command, hidden_dir is not None))
        if self.gone:
            raise verdict.SandboxUnavailableError("gone")
        return 0, json.dumps({"ok": True, "score": float((repo_dir / "value.txt").read_text())}), "", False


def test_dev_and_final_run_in_the_sandbox_the_verifier_was_given(tmp_path, monkeypatch):
    sandbox = Elsewhere()
    w = World(tmp_path, sandbox=sandbox)
    monkeypatch.setattr(verdict, "BWRAP", "/nonexistent/bwrap")
    good = w.patch({"value.txt": "80\n"})
    assert w.verifier.dev(good)["passed"] is True
    assert w.verifier.final(good) == "pass"
    dev, final = ('test "$(cat value.txt)" != broken', False), ("python hidden/score.py", True)
    assert sandbox.calls == [dev, dev, final, final]  # dev check; then the final grade: dev check, base, candidate
    assert records(w)["final"]["response"]["sandbox"] == "elsewhere"


@pytest.mark.parametrize("ask", ["dev", "final"])
def test_an_unavailable_sandbox_is_not_replaced_by_bwrap(tmp_path, ask):
    sandbox = Elsewhere(gone=True)
    w = World(tmp_path, sandbox=sandbox)
    with pytest.raises(VerifierError):
        getattr(w.verifier, ask)(w.patch({"value.txt": "80\n"}))
    assert len(sandbox.calls) == 1


@pytest.mark.parametrize("patch", [b"", b"x" * 2_000_001], ids=["empty", "huge"])
def test_a_patch_refused_unrun_names_no_sandbox(tmp_path, patch):
    w = World(tmp_path, sandbox=Elsewhere())
    assert w.verifier.final(patch) == "fail"
    assert records(w)["final"]["response"]["sandbox"] is None
