"""The host decides pass or fail from the saved patch and the hidden check, never from what the agent reports."""
import json
import shutil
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

# The same number for a pack with `serve`: the repo's app answers with it, and the hidden scorer asks over loopback.
SERVED = """import http.server, pathlib

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = pathlib.Path("value.txt").read_bytes()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

http.server.HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
"""
ASK = """import json, os, time, urllib.request

assert not os.path.exists("repo"), "the scorer must not be where the patched code is"
for _ in range(200):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/", timeout=30) as reply:
            value = float(reply.read())
        break
    except OSError:
        time.sleep(0.05)
else:
    raise SystemExit("the service never answered")
print(json.dumps({"ok": True, "score": value}))
"""


class World:
    def __init__(self, tmp_path, min_gain=0.10, direction="down", command="python hidden/score.py", serve=None):
        self.pack, self.results, self.ref = tmp_path / "pack", tmp_path / "job", tmp_path / "ref"
        (self.pack / "hidden").mkdir(parents=True)
        (self.pack / "hidden/score.py").write_text(SCORE)
        (self.pack / "hidden/ask.py").write_text(ASK)
        self.repo = self.pack / "repo"
        self.base = make_repo(self.repo, {"value.txt": "100\n", "tests/t.txt": "ok\n", "app.py": SERVED})
        final = {"command": command, "metric": "score", "direction": direction}
        if serve is not None:
            final["serve"] = serve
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


def served(tmp_path, **kwargs):
    return World(tmp_path, **{"serve": "python app.py", "command": "python hidden/ask.py", **kwargs})


def test_a_served_pack_is_graded_from_outside(tmp_path):
    world = served(tmp_path)
    world.lane({"value.txt": "80\n"})
    code, result = world.run()
    assert code == 0, result
    assert (result["baseline"], result["candidate"]) == (100, 80)
    assert result["isolation"] == "separate"


@pytest.mark.parametrize("value, code", [("80\n", 0), ("95\n", 1)])
def test_the_verdict_says_when_the_check_shared_its_sandbox(tmp_path, value, code):
    world = World(tmp_path)
    world.lane({"value.txt": value})
    got, result = world.run()
    assert (got, result["isolation"]) == (code, "shared"), result


@pytest.mark.parametrize("make, way", [(World, "shared"), (served, "separate")])
@pytest.mark.parametrize("changes, command, verdict_str, says", [
    ({"note.txt": "x\n"}, "exit 3", "error", "baseline final check failed"),
    ({"value.txt": "not a number\n"}, None, "fail", "candidate final check failed"),
    ({"note.txt": "x\n"}, """echo '{"ok": true, "score": 0}'""", "error", "baseline metric <= 0"),
])
def test_every_verdict_after_a_final_run_says_how_it_ran(tmp_path, make, way, changes, command, verdict_str, says):
    world = make(tmp_path, **({"command": command} if command else {}))
    world.lane(changes)
    _, result = world.run()
    assert result["verdict"] == verdict_str and says in result["reason"], result
    assert result["isolation"] == way
    assert "had stopped" not in result["reason"]  # the service, where there is one, was still serving


@pytest.mark.parametrize("breaks_at, isolation", [(1, None), (2, "shared"), (3, "shared")])
def test_a_sandbox_that_breaks_part_way_claims_only_what_ran(tmp_path, monkeypatch, breaks_at, isolation):
    """Runs go base, candidate, base, candidate: the first, the second and the third one are broken here."""
    real, finals = verdict._run_sandboxed, []

    def flaky(command, repo_dir, **kwargs):
        if command == "python hidden/score.py":
            finals.append(command)
            if len(finals) == breaks_at:
                raise verdict.SandboxUnavailableError("gone")
        return real(command, repo_dir, **kwargs)

    monkeypatch.setattr(verdict, "_run_sandboxed", flaky)
    world = World(tmp_path)
    world.lane({"value.txt": "80\n"})
    code, result = world.run()
    assert (code, result["verdict"], result["reason"]) == (2, "error", "gone")
    assert result["isolation"] == isolation


@pytest.mark.parametrize("make", [World, served])
@pytest.mark.parametrize("changes, says", [
    ({"tests/t.txt": "changed\n"}, "protected"),
    ({"logging.py": "x\n"}, "instead of the real code"),
    ({"value.txt": None}, "dev check failed"),
    (None, "missing or unreadable"),
])
def test_no_isolation_is_claimed_if_the_final_check_did_not_run(tmp_path, make, changes, says):
    world = make(tmp_path)
    if changes and changes.get("value.txt", "") is None:  # a patch that deletes it
        folder = world.lane()
        git(world.repo, "rm", "-q", "value.txt")
        diff = subprocess.run(["git", "-C", str(world.repo), "diff", "--cached", "--binary", world.base],
                              capture_output=True, check=True).stdout
        (folder / "final.patch").write_bytes(diff)
        git(world.repo, "reset", "-q", "--hard", world.base)
    else:
        world.lane(changes)
    _, result = world.run()
    assert result["verdict"] == "fail" and says in result["reason"], result
    assert result["isolation"] is None


def test_the_dev_grade_claims_no_isolation(tmp_path):
    world = served(tmp_path)
    patch = (world.lane({"value.txt": "80\n"}) / "final.patch").read_bytes()
    result = verdict.grade(taskpack.load(world.pack), patch, world.ref / "repo.bundle", world.base,
                           repeats=1, timeout=60, final=False)
    assert result["verdict"] == "pass" and result["isolation"] is None


def test_a_service_that_stops_fails_and_the_reason_says_so(tmp_path):
    world = served(tmp_path)
    world.lane({"app.py": "raise SystemExit(3)\n"})
    code, result = world.run()
    assert code == 1 and result["verdict"] == "fail", result
    assert result["reason"].startswith("candidate final check failed (the service never answered)")
    assert result["reason"].endswith("; the service had stopped (exit 3)")
    assert result["isolation"] == "separate"


@pytest.mark.parametrize("command, says", [
    ("sleep 1; exit 1", "final check failed (exit 1)"),
    ("sleep 1; echo nothing", "final check printed no usable result"),
])
def test_a_baseline_whose_service_stopped_is_an_error_that_says_so(tmp_path, command, says):
    world = served(tmp_path, serve="exit 3", command=command)
    world.lane({"value.txt": "80\n"})
    code, result = world.run()
    assert code == 2 and result["verdict"] == "error", result
    assert says in result["reason"] and result["reason"].endswith("; the service had stopped (exit 3)")


SILENT = """import socket, time
server = socket.create_server(("127.0.0.1", 8000))
time.sleep(600)
"""
TRICKLE = """import socket, time
server = socket.create_server(("127.0.0.1", 8000))
client, _ = server.accept()
client.sendall(b"HTTP/1.1 200 OK\\r\\n\\r\\n")
while True:
    client.sendall(b"1")
    time.sleep(0.2)
"""


@pytest.mark.parametrize("app", [SILENT, TRICKLE], ids=["never answers", "a byte at a time"])
def test_a_service_that_never_finishes_its_answer_fails_in_time(tmp_path, app):
    world = served(tmp_path)
    world.lane({"app.py": app})
    code, result = world.run("--timeout", "5", "--repeats", "1")
    assert code == 1 and result["verdict"] == "fail", result
    assert result["reason"] == "candidate final check timed out after 5.0s"
    assert result["baseline"] is None and result["isolation"] == "separate"


def test_a_served_pack_without_a_hidden_folder_is_an_error(tmp_path):
    """The minikube path does not check for the folder, so grading has to."""
    world = served(tmp_path)
    world.lane({"value.txt": "80\n"})
    shutil.rmtree(world.pack / "hidden")
    code, result = world.run()
    assert code == 2 and result["verdict"] == "error", result
    assert str(world.pack / "hidden") in result["reason"]
    assert result["isolation"] is None


def test_a_served_pack_never_falls_back_to_the_shared_sandbox(tmp_path, monkeypatch):
    # This scorer reads the repo's file itself, so in the shared sandbox it would give a number, and a pass.
    world = served(tmp_path, command="python hidden/score.py")
    world.lane({"value.txt": "80\n"})
    monkeypatch.setattr(verdict, "INNER_BWRAP", "/usr/bin/false")
    code, result = world.run()
    assert code == 2 and result["verdict"] == "error", result
    assert "sandbox did not start" in result["reason"] and result["isolation"] is None


def test_a_cell_lost_on_the_candidate_run_is_an_error_not_a_shared_run(tmp_path, monkeypatch):
    # The patched run is the one hostile code could upset. It must not be tried again beside the check.
    world = served(tmp_path)
    world.lane({"value.txt": "80\n"})
    real, calls = verdict._run_cell, []

    def lost_after_the_baseline(*args, **kwargs):
        calls.append(None)
        if len(calls) == 2:
            raise verdict.SandboxUnavailableError("gone")
        return real(*args, **kwargs)

    monkeypatch.setattr(verdict, "_run_cell", lost_after_the_baseline)
    code, result = world.run("--repeats", "1")
    assert len(calls) == 2
    assert (code, result["verdict"], result["reason"], result["isolation"]) == (2, "error", "gone", "separate"), result


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """Where grading keeps its copies, so that a test can see what it leaves behind."""
    folder = tmp_path / "scratch"
    folder.mkdir()
    monkeypatch.setattr(verdict.tempfile, "tempdir", str(folder))
    yield folder
    subprocess.run(["chmod", "-R", "u+rwX", str(tmp_path)], check=True)
    subprocess.run(["rm", "-rf", "--", str(tmp_path)], check=True)  # pytest cannot delete a tree this deep


def adds(path, mode="100644", line="x"):
    """A patch that adds one file, or with mode 160000 one submodule, which leaves an empty folder."""
    return (f"diff --git a/{path} b/{path}\nnew file mode {mode}\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1 @@\n+{line}\n")


def long_path(scratch):
    """A file git can write from inside the repo, whose folder a full path reaches and which it does not."""
    room = 4090 - len(f"{scratch}/verdict-alpha-12345678/cand/tests/")
    folders = ["x" * 200] * (room // 201)
    return "/".join(["tests", *folders, "x" * (room % 201 or 1), "y" * 30])


@pytest.mark.parametrize("extra", [
    lambda scratch: adds("d/" * 1500 + "f"),
    lambda scratch: adds("d/" * 1500 + "s", "160000", "Subproject commit " + "1" * 40),
    lambda scratch: adds(long_path(scratch)),  # in a protected folder, where it must not go unseen
], ids=["file", "submodule", "long-path"])
def test_a_patch_too_deep_to_work_with_fails(tmp_path, scratch, extra):
    world = World(tmp_path)
    folder = world.lane({"value.txt": "80\n"})
    with (folder / "final.patch").open("a") as patch:
        patch.write(extra(scratch))
    code, result = world.run()
    assert (code, result["verdict"]) == (1, "fail"), result
    assert "too deeply" in result["reason"]
    assert not list(scratch.iterdir())


# Far too deep for a recursive delete, with a folder nobody may list and a link that leads out of the copy.
BUILD = """cd repo 2>/dev/null
i=0
while [ $i -lt 1500 ]; do mkdir d && cd d || exit 1; i=$((i+1)); done
ln -s {outside} out
mkdir -p shut/in && chmod 0 shut
"""


@pytest.mark.parametrize("value, code, says", [("80\n", 0, "pass"), ("95\n", 1, "fail")])
def test_a_tree_the_checks_leave_behind_changes_no_verdict(tmp_path, scratch, value, code, says):
    outside = tmp_path / "outside"
    outside.mkdir()
    outside.chmod(0o500)
    world = World(tmp_path, command="test ! -f repo/build.sh || sh repo/build.sh; python hidden/score.py")
    spec = json.loads((world.pack / "task.json").read_text())
    spec["check"]["dev"]["command"] = "test ! -f build.sh || sh build.sh"
    (world.pack / "task.json").write_text(json.dumps(spec))
    world.lane({"value.txt": value, "build.sh": BUILD.format(outside=outside)})
    got, result = world.run()
    assert (got, result["verdict"]) == (code, says), result
    assert not list(scratch.iterdir())
    assert outside.stat().st_mode & 0o777 == 0o500  # the clean-up did not follow the link


def test_a_deep_folder_where_the_verdict_goes_does_not_stop_it(tmp_path, scratch):
    world = World(tmp_path)
    folder = world.lane({"value.txt": "80\n"})
    subprocess.run(["sh", "-c", "mkdir verdict.json && cd verdict.json && "
                    "i=0; while [ $i -lt 1500 ]; do mkdir d && cd d || exit 1; i=$((i+1)); done"],
                   cwd=folder, check=True)
    code, result = world.run()
    assert (code, result["verdict"]) == (0, "pass")


@pytest.mark.parametrize("last", [
    "[" * 100_000, '{"ok": true, "score": ' + "1" * 5000 + "}", '{"ok": true, "score": 1' + "0" * 400 + "}",
], ids=["too-deep", "too-many-digits", "too-big-for-a-float"])
def test_output_that_cannot_be_read_is_no_result(last):
    """Candidate code prints it, in a pack whose check shares its sandbox."""
    assert verdict._parse_metric_output(f"noise\n{last}\n", "score") is None


@pytest.mark.parametrize("line", ["[" * 100_000, "1" * 5000], ids=["too-deep", "too-many-digits"])
def test_a_log_line_that_cannot_be_read_is_skipped(tmp_path, line):
    world = World(tmp_path)
    log = world.lane({"value.txt": "80\n"}) / ".agent-state/segments.jsonl"
    log.write_text(line + "\n" + log.read_text())
    code, result = world.run()
    assert (code, result["verdict"]) == (0, "pass"), result


def test_a_path_that_only_just_fits_still_gets_a_verdict(tmp_path, scratch):
    """The copies the checks run on have longer names than the one the patch is applied to."""
    world = World(tmp_path)
    folder = world.lane({"value.txt": "80\n"})
    room = 4095 - len(f"{scratch}/verdict-alpha-12345678/cand/")
    with (folder / "final.patch").open("a") as patch:
        patch.write(adds("/".join([*["x" * 200] * (room // 201), "y" * (room % 201 or 1)])))
    code, result = world.run()
    assert (code, result["verdict"]) == (1, "fail"), result
    assert not list(scratch.iterdir())


class Recording:
    """A stand-in for a sandbox. It records what it is asked to run, runs nothing, and answers with the repo's number.

    With `breaks_at`, that call and every later one find the sandbox unavailable.
    """
    kind, cell_kind = "stand-in", "stand-in-cell"

    def __init__(self, scratch, breaks_at=None):
        self.scratch, self.breaks_at, self.calls = scratch, breaks_at, []

    def _record(self, way, command, repo_dir, hidden_dir):
        self.calls.append(SimpleNamespace(way=way, command=command, repo=repo_dir, hidden=hidden_dir,
                                          was_there=repo_dir.is_dir()))
        if self.breaks_at is not None and len(self.calls) >= self.breaks_at:
            raise verdict.SandboxUnavailableError("gone")
        return json.dumps({"ok": True, "score": float((repo_dir / "value.txt").read_text())}) + "\n"

    def run(self, command, repo_dir, *, timeout, hidden_dir=None):
        return 0, self._record("run", command, repo_dir, hidden_dir), "", False

    def cell(self, serve, score, repo_dir, hidden_dir, *, timeout):
        return verdict.CellRun(0, self._record("cell", score, repo_dir, hidden_dir), "", False, None)


@pytest.fixture
def no_bwrap(monkeypatch):
    """Any use of this machine's sandbox fails the test."""
    def reached(*args, **kwargs):
        raise AssertionError("bwrap was reached")

    for name in ("_run_sandboxed", "_run_cell"):
        monkeypatch.setattr(verdict, name, reached)


def graded(world, sandbox, value="80\n", **kwargs):
    patch = (world.lane({"value.txt": value}) / "final.patch").read_bytes()
    return verdict.grade(taskpack.load(world.pack), patch, world.ref / "repo.bundle", world.base,
                         timeout=60, sandbox=sandbox, **{"repeats": 2, **kwargs})


@pytest.mark.parametrize("make, way, final_call, kind", [
    (World, "shared", "run", "stand-in"), (served, "separate", "cell", "stand-in-cell"),
])
def test_every_command_goes_to_the_sandbox_that_was_given(tmp_path, no_bwrap, make, way, final_call, kind):
    world, scratch = make(tmp_path), tmp_path / "scratch"
    scratch.mkdir()
    sandbox = Recording(scratch)
    result = graded(world, sandbox)
    assert (result["verdict"], result["isolation"], result["sandbox"]) == ("pass", way, kind), result
    dev, *finals = sandbox.calls
    assert (dev.way, dev.command, dev.hidden) == ("run", "test -f value.txt", None)
    command = "python hidden/score.py" if way == "shared" else "python hidden/ask.py"
    assert [(c.way, c.command, c.hidden) for c in finals] == [(final_call, command, world.pack / "hidden")] * 4


def test_the_copies_are_made_where_the_sandbox_says_and_removed(tmp_path, no_bwrap):
    world, scratch = World(tmp_path), tmp_path / "scratch"
    scratch.mkdir()
    sandbox = Recording(scratch)
    graded(world, sandbox)
    assert [c.was_there for c in sandbox.calls] == [True] * 5
    assert {c.repo.parent.parent for c in sandbox.calls} == {scratch}
    assert not list(scratch.iterdir())


def test_without_the_place_for_the_copies_there_is_no_verdict(tmp_path, no_bwrap):
    """A missing volume is the platform's fault: neither a pass nor a fail may come of it."""
    sandbox = Recording(tmp_path / "missing")
    with pytest.raises(OSError):
        graded(World(tmp_path), sandbox)
    assert sandbox.calls == []


@pytest.mark.parametrize("make, final_kind", [(World, "stand-in"), (served, "stand-in-cell")])
@pytest.mark.parametrize("breaks_at, ran", [(1, False), (2, False), (3, True), (4, True)])
def test_an_unavailable_sandbox_is_an_error_and_nothing_else_is_tried(tmp_path, no_bwrap, make, final_kind,
                                                                      breaks_at, ran):
    """Calls go dev, base, candidate, base, candidate: each of the first four is broken here."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    sandbox = Recording(scratch, breaks_at=breaks_at)
    result = graded(make(tmp_path), sandbox)
    assert (result["verdict"], result["reason"]) == ("error", "gone"), result
    assert result["sandbox"] == (final_kind if ran else None)
    assert len(sandbox.calls) == breaks_at
    assert not list(scratch.iterdir())


def test_the_dev_grade_names_no_sandbox(tmp_path, no_bwrap):
    result = graded(World(tmp_path), Recording(None), final=False)
    assert (result["verdict"], result["sandbox"]) == ("pass", None), result


@pytest.mark.parametrize("make", [World, served])
def test_without_a_choice_the_check_runs_in_bwrap_and_says_so(tmp_path, make):
    world = make(tmp_path)
    world.lane({"value.txt": "80\n"})
    code, result = world.run()
    assert (code, result["sandbox"]) == (0, "bwrap"), result


def test_a_patch_refused_before_any_run_names_no_sandbox(tmp_path):
    world = World(tmp_path)
    world.lane({"tests/t.txt": "changed\n"})
    assert world.run()[1]["sandbox"] is None


def test_bwrap_is_the_default_interface(tmp_path):
    bwrap = verdict.Bwrap()
    assert (bwrap.kind, bwrap.cell_kind, bwrap.scratch) == ("bwrap", "bwrap", None)


def test_a_full_disk_while_applying_is_an_error_not_a_fail(tmp_path, monkeypatch):
    """The copies may sit on a volume the lanes also fill: that must not turn an honest patch into a fail."""
    world = World(tmp_path)
    world.lane({"value.txt": "50\n"})
    real = verdict._git

    def full(args, *, cwd=None):
        if args[0] == "apply":
            err = b"error: unable to write file 'value.txt' mode 100644: No space left on device\n"
            return subprocess.CompletedProcess(args, 1, b"", err)
        return real(args, cwd=cwd)

    monkeypatch.setattr(verdict, "_git", full)
    code, result = world.run()
    assert code != 0 and result["verdict"] == "error" and "No space left" in result["reason"]


def test_git_messages_stay_in_english(monkeypatch):
    """The full-disk rule reads git's own words."""
    monkeypatch.setenv("LC_ALL", "fr_FR.UTF-8")
    seen = {}
    monkeypatch.setattr(verdict.subprocess, "run", lambda cmd, env, **kw: seen.update(env))
    verdict._git(["version"])
    assert seen["LC_ALL"] == "C"
