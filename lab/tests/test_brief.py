"""A submitted pack is checked first, then split: researchers never get the grading side."""
import json
import subprocess
import sys

import pytest

from conftest import LAB
from helpers import git, make_repo

import brief
import taskpack

FINAL = {"command": "python hidden/bench.py repo", "metric": "p95_ms", "direction": "down", "min_gain": 0.25,
         "serve": "python app.py --port 8123"}


def submission(root, goal_file=False, **override):
    spec = {"name": "demo", "repo": {"path": "repo"}, "protected": ["tests/"],
            "check": {"dev": {"command": "true"}, "final": FINAL},
            "lanes": [{"name": "alpha", "brief": "a"}]}
    spec.update({"goal_file": "GOAL.md"} if goal_file else {"goal": "Make it faster."})
    spec.update(override)
    root.mkdir(parents=True, exist_ok=True)
    (root / "task.json").write_text(json.dumps(spec))
    if goal_file:
        (root / "GOAL.md").write_text("Make it faster.")
    make_repo(root / "repo")
    (root / "hidden/data").mkdir(parents=True)
    (root / "hidden/bench.py").write_text("HIDDEN FINAL CHECK")
    (root / "hidden/data/cases.txt").write_text("HIDDEN CASE")
    (root / "README.md").write_text("run python hidden/bench.py repo")
    (root / "extra").mkdir()
    (root / "extra/notes.md").write_text("notes")
    return root


def files(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


@pytest.mark.parametrize("goal_file", [False, True])
def test_split_gives_researchers_an_allowlist_and_the_verifier_the_rest(tmp_path, goal_file):
    pack, out = submission(tmp_path / "pack", goal_file), tmp_path / "out"
    assert brief.problems(pack) == []
    brief.split(pack, out)
    goal = ["GOAL.md"] if goal_file else []
    assert files(out / "brief") == sorted(["BASE", "repo.bundle", "task.json", *goal])
    assert files(out / "holdout") == sorted(["BASE", "task.json", "hidden/bench.py", "hidden/data/cases.txt", *goal])

    seen = json.loads((out / "brief/task.json").read_text())
    original = json.loads((pack / "task.json").read_text())
    assert seen["check"]["final"] == {"command": "withheld", "metric": "p95_ms", "direction": "down"}
    seen["check"]["final"] = original["check"]["final"]
    assert seen == original
    assert (out / "holdout/task.json").read_text() == (pack / "task.json").read_text()

    base = git(pack / "repo", "rev-parse", "HEAD")
    assert (out / "brief/BASE").read_text().strip() == base == (out / "holdout/BASE").read_text().strip()
    subprocess.run(["git", "clone", "-q", str(out / "brief/repo.bundle"), str(tmp_path / "clone")], check=True)
    assert git(tmp_path / "clone", "rev-parse", "HEAD") == base
    taskpack.load(out / "brief"), taskpack.load(out / "holdout")


def no_hidden(root):
    for path in sorted((root / "hidden").rglob("*"), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()


BROKEN = {
    "hidden": no_hidden,
    "symlink": lambda root: (root / "extra/link").symlink_to(root / "task.json"),
    "symlinked folder": lambda root: (root / "linkdir").symlink_to(root / "extra"),
    "repo": lambda root: (root / "repo").rename(root / "moved"),
    ".git": lambda root: ((root / "repo/.git").rename(root / "gitdir"),
                          (root / "repo/.git").write_text("gitdir: ../gitdir\n")),
    "commit": lambda root: subprocess.run(["git", "-C", str(root / "repo"), "update-ref", "-d", "refs/heads/main"],
                                          check=True),
}


@pytest.mark.parametrize("word", BROKEN)
def test_a_bad_submission_is_refused_and_nothing_is_written(tmp_path, word):
    pack, out = submission(tmp_path / "pack"), tmp_path / "out"
    BROKEN[word](pack)
    found = brief.problems(pack)
    assert any(word.split()[0] in line for line in found), found
    with pytest.raises(taskpack.TaskPackError):
        brief.split(pack, out)
    assert not out.exists()


def test_a_repo_url_and_a_withheld_command_are_refused(tmp_path):
    pack = submission(tmp_path / "a", repo={"url": "https://example.invalid/x.git", "ref": "main"})
    assert any("repo" in line for line in brief.problems(pack))
    pack = submission(tmp_path / "b", check={"final": {**FINAL, "command": "withheld"}})
    assert any("withheld" in line for line in brief.problems(pack))


def test_symlinks_inside_the_repo_are_left_to_git(tmp_path):
    pack = submission(tmp_path / "pack")
    (pack / "repo/link").symlink_to("src/app.py")
    assert brief.problems(pack) == []


def test_the_loader_error_and_the_other_problems_come_together(tmp_path):
    pack = submission(tmp_path / "pack", check={})
    no_hidden(pack)
    found = " | ".join(brief.problems(pack))
    assert "check" in found and "hidden" in found


def test_the_output_folder_must_be_empty_and_outside_the_pack(tmp_path):
    pack = submission(tmp_path / "pack")
    used = tmp_path / "used"
    used.mkdir()
    (used / "old").write_text("x")
    for out in (used, pack / "out"):
        with pytest.raises(taskpack.TaskPackError):
            brief.split(pack, out)
    assert files(used) == ["old"] and not (pack / "out").exists()


def test_the_command_line(tmp_path):
    pack = submission(tmp_path / "pack")
    run = lambda *a: subprocess.run([sys.executable, str(LAB / "host/brief.py"), *map(str, a)],
                                    capture_output=True, text=True, timeout=120)
    assert run(pack, tmp_path / "out").returncode == 0 and (tmp_path / "out/brief/task.json").is_file()
    no_hidden(pack)
    done = run(pack, tmp_path / "again")
    assert done.returncode == 2 and "hidden" in done.stderr and not (tmp_path / "again").exists()
