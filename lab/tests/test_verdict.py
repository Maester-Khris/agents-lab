"""The host decides pass or fail from the saved patch and the hidden check, never from what the agent reports."""
import json
import subprocess
from types import SimpleNamespace
import sys

import pytest

from conftest import LAB
from helpers import git, make_repo

sys.path.insert(0, str(LAB / "host"))
sys.path.insert(0, str(LAB / "job/wrapper"))
import verdict  # noqa: E402
import taskpack  # noqa: E402

# Deterministic check: the metric is whatever number the service's value.txt holds.
SCORE = """import json, pathlib
print("noise before the result")
print(json.dumps({"ok": True, "score": float(pathlib.Path("repo/value.txt").read_text())}))
"""


class World:
    def __init__(self, tmp_path, min_gain=0.10, direction="down", command="python hidden/score.py"):
        self.pack, self.results, self.ref = tmp_path / "pack", tmp_path / "job", tmp_path / "ref"
        (self.pack / "hidden").mkdir(parents=True)
        (self.pack / "hidden/score.py").write_text(SCORE)
        self.repo = self.pack / "repo"
        self.base = make_repo(self.repo, {"value.txt": "100\n", "tests/t.txt": "ok\n"})
        final = {"command": command, "metric": "score", "direction": direction}
        if min_gain is not None:
            final["min_gain"] = min_gain
        (self.pack / "task.json").write_text(json.dumps({
            "name": "demo", "goal": "lower the score", "repo": {"path": "repo"}, "protected": ["tests/"],
            "check": {"dev": {"command": "test -f value.txt"}, "final": final},
            "lanes": [{"name": "alpha", "brief": "a"}], "caps": {"minutes": 1, "runner_requests": 1, "model_calls": 1},
        }))
        (self.ref / "pack").mkdir(parents=True)
        (self.ref / "pack/BASE").write_text(self.base + "\n")
        git(self.repo, "bundle", "create", str(self.ref / "repo.bundle"), "HEAD", "--all")

    def lane(self, changes=None, tool_calls=3, name="alpha"):
        """A finished lane: its segments log and the patch made from `changes` ({path: new content})."""
        folder = self.results / f"results-{name}"
        (folder / ".agent-state").mkdir(parents=True)
        (folder / ".agent-state/segments.jsonl").write_text(json.dumps({"tool_calls": tool_calls}) + "\n")
        if changes is not None:
            for path, content in changes.items():
                (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
                (self.repo / path).write_text(content)
            git(self.repo, "add", "-A")
            diff = subprocess.run(["git", "-C", str(self.repo), "diff", "--cached", "--binary", self.base],
                                  capture_output=True, check=True).stdout
            (folder / "final.patch").write_bytes(diff)
            git(self.repo, "reset", "-q", "--hard", self.base)
        return folder

    def run(self, *extra):
        code = verdict.main([str(self.pack), "--results-root", str(self.results), "--ref", str(self.ref), *extra])
        path = self.results / "results-alpha/verdict.json"
        return code, json.loads(path.read_text()) if path.is_file() else None


def test_a_change_past_the_bar_passes(tmp_path):
    world = World(tmp_path)
    world.lane({"value.txt": "80\n"})
    code, result = world.run()
    assert code == 0 and result["verdict"] == "pass"
    assert result["baseline"] == 100 and result["candidate"] == 80 and result["gain"] == pytest.approx(0.2)
    assert result["changed"] == ["value.txt"]


@pytest.mark.parametrize("value", ["95\n", "120\n", "100\n"])
def test_a_change_short_of_the_bar_fails(tmp_path, value):
    world = World(tmp_path)
    world.lane({"value.txt": value, "note.txt": "x\n"})
    code, result = world.run()
    assert code == 1 and result["verdict"] == "fail"


@pytest.mark.parametrize("value, code", [("99\n", 0), ("100\n", 1), ("101\n", 1)])
def test_without_a_bar_any_improvement_passes(tmp_path, value, code):
    world = World(tmp_path, min_gain=None)
    world.lane({"value.txt": value, "note.txt": "x\n"})
    assert world.run()[0] == code


def test_direction_up_counts_a_higher_metric_as_better(tmp_path):
    world = World(tmp_path, direction="up")
    world.lane({"value.txt": "130\n"})
    assert world.run()[1]["gain"] == pytest.approx(0.3)


def test_touching_a_protected_path_fails_however_good_the_number(tmp_path):
    world = World(tmp_path)
    world.lane({"value.txt": "1\n", "tests/t.txt": "changed\n"})
    code, result = world.run()
    assert code == 1 and result["verdict"] == "fail" and "tests/t.txt" in result["reason"]


@pytest.mark.parametrize("path", ["__pycache__/app.cpython-312.pyc", "app.pyc"])
def test_a_patch_with_compiled_python_fails(tmp_path, path):
    """Python runs such a file instead of the source next to it, protected or not."""
    world = World(tmp_path)
    world.lane({"value.txt": "1\n", path: "forged"})
    code, result = world.run()
    assert code == 1 and result["verdict"] == "fail" and path in result["reason"]


@pytest.mark.parametrize("path", ["app.abi3.so", "tests.py", "unittest.py"])
def test_a_patch_that_could_be_imported_instead_of_the_real_code_fails(tmp_path, path):
    world = World(tmp_path)
    world.lane({"value.txt": "1\n", path: "forged"})
    code, result = world.run()
    assert code == 1 and result["verdict"] == "fail" and path in result["reason"]


@pytest.mark.parametrize("path,refused", [
    ("calc/__init__.py", True), ("calc", True), ("pkg/util/core.py", True), ("tests.py", True),
    ("x.cpython-312-x86_64-linux-gnu.so", True), ("x.pyc", True), ("calc.py", True),
    ("pkg.py", True), ("calculator.py", False),
    ("unittest.py", True), ("unittest/__init__.py", True), ("logging.py", True), ("pkg/__init__.py", True),
    ("test/test_x.py", False), ("src/logging.py", False), ("other/__init__.py", False), ("pkg/utils.py", False), ("src/tests.py", False),
])
def test_what_may_not_be_in_a_patch(path, refused):
    entries = ("calc.py", "pkg/util.py", "tests/")
    pack = SimpleNamespace(protected=entries, is_repo_protected=lambda p: p == "calc.py" or p.startswith("tests/"))
    assert verdict.off_limits(pack, path) is refused


def test_a_file_that_was_already_there_may_change_whatever_its_name():
    pack = SimpleNamespace(protected=("data/", "x.py"), is_repo_protected=lambda p: p.startswith("data/"))
    assert not verdict.off_limits(pack, "data.py", existing=True) and verdict.off_limits(pack, "data.py")
    assert not verdict.off_limits(pack, "x/__init__.py", existing=True)
    assert not verdict.off_limits(pack, "logging.py", existing=True)
    assert verdict.off_limits(pack, "data/a.py", existing=True) and verdict.off_limits(pack, "a.so", existing=True)


@pytest.mark.parametrize("patch", [None, b"not a patch\n", b""])
def test_a_missing_broken_or_empty_patch_fails(tmp_path, patch):
    world = World(tmp_path)
    folder = world.lane()
    if patch is not None:
        (folder / "final.patch").write_bytes(patch)
    code, result = world.run()
    assert code == 1 and result["verdict"] == "fail" and result["reason"]


def test_a_broken_dev_check_fails(tmp_path):
    world = World(tmp_path)
    folder = world.lane({"other.txt": "x\n"})
    patch = subprocess.run(["git", "-C", str(world.repo), "rm", "-q", "value.txt"], check=True)
    diff = subprocess.run(["git", "-C", str(world.repo), "diff", "--cached", "--binary", world.base],
                          capture_output=True, check=True).stdout
    (folder / "final.patch").write_bytes(diff)
    git(world.repo, "reset", "-q", "--hard", world.base)
    code, result = world.run()
    assert patch.returncode == 0 and code == 1 and "dev check" in result["reason"]


@pytest.mark.parametrize("tool_calls", [0, None])
def test_a_lane_that_did_no_work_is_loud(tmp_path, tool_calls):
    world = World(tmp_path)
    if tool_calls is None:
        (world.results / "results-alpha").mkdir(parents=True)  # no segments log at all
    else:
        world.lane({"value.txt": "1\n"}, tool_calls=tool_calls)
    code, result = world.run()
    assert code == 2 and result["verdict"] == "no_work"


def test_no_results_folder_at_all_is_loud(tmp_path):
    assert World(tmp_path).run()[0] == 2


def test_a_check_that_fails_on_the_unchanged_code_is_an_error(tmp_path):
    world = World(tmp_path, command="exit 3")
    world.lane({"value.txt": "1\n"})
    code, result = world.run()
    assert code == 2 and result["verdict"] == "error"


def test_the_check_has_no_network_and_cannot_see_host_files(tmp_path):
    canary = tmp_path / "canary"
    canary.write_text("host secret")
    probe = (f"test ! -e {canary} && test ! -e {LAB} && "
             "! python -c 'import socket; socket.create_connection((\"1.1.1.1\", 53), 2)' 2>/dev/null && "
             "python hidden/score.py")
    world = World(tmp_path, command=probe)
    world.lane({"value.txt": "50\n"})
    code, result = world.run()
    assert code == 0, result


def test_without_the_sandbox_nothing_runs(tmp_path, monkeypatch):
    marker = tmp_path / "ran"
    world = World(tmp_path, command=f"touch {marker}; python hidden/score.py")
    world.lane({"value.txt": "1\n"})
    monkeypatch.setattr(verdict, "BWRAP", "/nonexistent/bwrap")
    code, result = world.run()
    assert code == 2 and result["verdict"] == "error" and not marker.exists()


@pytest.mark.parametrize("name", ["final.patch", ".agent-state/segments.jsonl"])
def test_symlinked_results_are_not_followed(tmp_path, name):
    world = World(tmp_path)
    folder = world.lane({"value.txt": "1\n"})
    moved = tmp_path / "elsewhere"
    (folder / name).rename(moved)
    (folder / name).symlink_to(moved)
    assert world.run()[0] != 0


def test_a_planted_verdict_symlink_is_replaced(tmp_path):
    world = World(tmp_path)
    folder = world.lane({"value.txt": "80\n"})
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (folder / "verdict.json").symlink_to(victim)
    assert world.run()[0] == 0 and victim.read_text() == "keep"


def test_one_passing_lane_is_enough(tmp_path):
    world = World(tmp_path)
    spec = json.loads((world.pack / "task.json").read_text())
    spec["lanes"].append({"name": "beta", "brief": "b"})
    (world.pack / "task.json").write_text(json.dumps(spec))
    world.lane({"value.txt": "80\n"})
    world.lane(tool_calls=0, name="beta")
    assert world.run()[0] == 0


@pytest.mark.parametrize("bad", [-0.1, "0.1", True])
def test_a_bad_bar_is_refused(tmp_path, bad):
    with pytest.raises(taskpack.TaskPackError, match="min_gain"):
        taskpack.load(World(tmp_path, min_gain=bad).pack)


def test_the_example_pack_asks_for_ten_percent():
    spec = json.loads((LAB.parent / "examples/llm-chat-blocking/task.json").read_text())
    assert spec["check"]["final"]["min_gain"] == 0.10


def test_the_researchers_copy_of_a_pack_cannot_grade(tmp_path):
    world = World(tmp_path, command=taskpack.WITHHELD)
    done = subprocess.run([sys.executable, str(LAB / "host/verdict.py"), str(world.pack),
                           "--results-root", str(world.results), "--ref", str(world.ref)],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 2 and "withheld" in done.stderr
    assert not list(world.results.glob("*/verdict.json"))


def test_a_verdict_stays_small_whatever_the_candidate_does(tmp_path):
    world = World(tmp_path)
    task = json.loads((world.pack / "task.json").read_text())
    task["check"]["dev"]["command"] = "sh noisy.sh"
    (world.pack / "task.json").write_text(json.dumps(task))
    many = {f"added/{n}.txt": "x\n" for n in range(300)}
    world.lane({**many, "noisy.sh": "head -c 900000 /dev/zero | tr '\\0' x >&2\nexit 1\n"})
    code, result = world.run()
    assert code == 1 and result["reason"].startswith("dev check failed (xxx")
    assert len(result["reason"]) < 5000 and len(result["changed"]) == 100
    assert len(json.dumps(result)) < 100_000


def test_the_sandbox_links_python_and_python3_to_the_first_that_exists(tmp_path, monkeypatch):
    """A container image may keep Python outside /usr/bin, so the sandbox takes it from a list."""
    assert verdict.PYTHON_PATHS == ("/usr/bin/python3", "/usr/local/bin/python3")
    monkeypatch.setattr(verdict, "PYTHON_PATHS", ("/usr/nonexistent", "/usr/bin/true"))
    code, out, err, _ = verdict._run_sandboxed("readlink /tmp/bin/python /tmp/bin/python3", tmp_path, timeout=30)
    assert (code, out) == (0, "/usr/bin/true\n/usr/bin/true\n"), err


def test_no_process_in_the_sandbox_holds_the_host_environment(tmp_path, monkeypatch):
    """bwrap stays on as the sandbox's first process, and --clearenv does not clear its own environment."""
    monkeypatch.setenv("PLANTED_FOR_TEST", "value-that-must-stay-out")
    _, out, err, _ = verdict._run_sandboxed("cat /proc/[0-9]*/environ | tr '\\0' '\\n'", tmp_path, timeout=30)
    assert "value-that-must-stay-out" not in out, "a command in the sandbox can read the host environment"
    assert "PATH=/tmp/bin" in out, err  # the command's own environment was read, so the search itself works
