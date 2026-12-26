"""The grading cell: the patched service and the scorer run apart and share only loopback.

The service stands for hostile patched code, so most tests here are it looking for a way out.
"""
import json
import os
import shlex
import socket
import threading
import time
from pathlib import Path

import pytest

import verdict

# The service: answers each request with what `answer()` sees from inside its sandbox.
SERVER = """\
import glob, http.server, json, os, socket, subprocess, sys

def answer():
{body}

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(answer()).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

http.server.HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
"""

# The scorer: waits for the service, then prints what both sides saw.
SCORER = """\
import json, os, socket, subprocess, time, urllib.request

def scorer():
{body}

for _ in range(200):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/", timeout=30) as reply:
            seen = json.load(reply)
        break
    except OSError:
        time.sleep(0.05)
else:
    raise SystemExit("the service never answered")
print(json.dumps({{"service": seen, "scorer": scorer()}}))
"""


def _body(code: str) -> str:
    return "".join(f"    {line}\n" for line in code.strip("\n").splitlines())


class World:
    def __init__(self, root: Path):
        self.repo, self.hidden = root / "repo", root / "hidden"
        self.repo.mkdir()
        self.hidden.mkdir()

    def run(self, *, serve: str, score: str, timeout: float = 60):
        return verdict._run_cell(serve, score, self.repo, self.hidden, timeout=timeout)

    def ask(self, service: str, scorer: str = "return None"):
        """Run both scripts; return what the service answered and what the scorer saw itself."""
        (self.repo / "srv.py").write_text(SERVER.format(body=_body(service)))
        (self.hidden / "score.py").write_text(SCORER.format(body=_body(scorer)))
        run = self.run(serve="python3 srv.py", score="python3 hidden/score.py")
        assert (run.code, run.timed_out, run.service_exit) == (0, False, None), run.stderr
        seen = json.loads(run.stdout.splitlines()[-1])
        return seen["service"], seen["scorer"]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def running(argv: list[str]) -> list[int]:
    """The host's processes that run exactly this command line."""
    wanted = "\0".join([*argv, ""]).encode()
    return [pid for pid, line in _command_lines() if line == wanted]


def mentioning(text: str) -> list[int]:
    """The host's processes with `text` anywhere in their command line, sandbox wrappers included."""
    return [pid for pid, line in _command_lines() if text.encode() in line]


def _command_lines():
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            yield int(folder.name), (folder / "cmdline").read_bytes()
        except OSError:
            continue  # it ended meanwhile


def wait_until(true, seconds: float) -> None:
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "never became true"
        time.sleep(0.05)


def test_the_scorer_measures_the_service_over_loopback(world):
    service, _ = world.ask('return "hello"')
    assert service == "hello"


# What each side reports about where it is.
WHERE = """return {"pack": sorted(os.listdir("/pack")), "net": os.readlink("/proc/self/ns/net"),
        "pid": os.readlink("/proc/self/ns/pid")}"""


def test_each_side_sees_only_its_own_folder(world):
    service, scorer = world.ask(WHERE, WHERE)
    assert (service["pack"], scorer["pack"]) == (["repo"], ["hidden"])
    assert service["net"] == scorer["net"] != os.readlink("/proc/self/ns/net")
    assert service["pid"] != scorer["pid"]


def test_the_service_cannot_reach_the_check_by_any_path(world):
    (world.hidden / "answers.txt").write_text("answer-only-the-scorer-may-read")
    service, scorer = world.ask("""
found = []
tops = ["/"] + glob.glob("/proc/[0-9]*/root") + glob.glob("/proc/[0-9]*/cwd") + glob.glob("/proc/[0-9]*/fd/*")
for top in tops:
    for folder, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if d not in ("usr", "proc", "dev")]
        found.extend(os.path.join(folder, n) for n in names if n in ("answers.txt", "score.py", "srv.py"))
return found
""", 'return open("hidden/answers.txt").read()')
    assert scorer == "answer-only-the-scorer-may-read"  # it is there to be found
    assert any(path.endswith("srv.py") for path in service)  # and the search does find files
    assert not [path for path in service if path.endswith(("answers.txt", "score.py"))]


def test_the_service_finds_no_scorer_no_pipe_and_no_host_variable(world, monkeypatch):
    monkeypatch.setenv("PLANTED_FOR_TEST", "value-that-must-stay-out")
    seen, _ = world.ask("""
seen = {"cmdlines": [], "environs": [], "fds": []}
for process in glob.glob("/proc/[0-9]*"):
    for part in ("cmdline", "environ"):
        try:
            with open(process + "/" + part, "rb") as file:
                seen[part + "s"].extend(file.read().decode("utf-8", "replace").split("\\0"))
        except OSError:
            pass
    for fd in glob.glob(process + "/fd/*"):
        try:
            seen["fds"].append(os.readlink(fd))
        except OSError:
            pass
return seen
""")
    assert "srv.py" in "\n".join(seen["cmdlines"]) and "/dev/null" in seen["fds"]  # it did look
    assert "score.py" not in "\n".join(seen["cmdlines"])
    assert "value-that-must-stay-out" not in "\n".join(seen["environs"])
    assert {entry.split("=")[0] for entry in seen["environs"] if entry} == {"HOME", "PATH", "PWD"}
    assert not [target for target in seen["fds"] if target.startswith("pipe:")]


def test_neither_side_reaches_the_hosts_network(world):
    with socket.create_server(("127.0.0.1", 0)) as server:
        look = f"""
reached = []
for host, port in (("127.0.0.1", {server.getsockname()[1]}), ("1.1.1.1", 443), ("169.254.169.254", 80)):
    try:
        socket.create_connection((host, port), timeout=3).close()
        reached.append(host)
    except OSError:
        pass
return reached
"""
        assert world.ask(look, look) == ([], [])


def test_what_the_service_prints_is_not_the_result(world):
    run = world.run(serve="echo FORGED; echo FORGED >&2; sleep 60", score="sleep 0.3; echo real; echo complaint >&2")
    assert (run.stdout, run.stderr) == ("real\n", "complaint\n")


def test_the_service_cannot_signal_the_scorer_or_the_supervisor(world):
    """`kill 0` reaches the caller's whole process group, whatever namespace its members are in."""
    run = world.run(serve="sleep 0.3; kill -9 0", score="sleep 1; echo alive")
    assert (run.code, run.stdout, run.service_exit) == (0, "alive\n", 128 + 9)


def test_a_service_that_stopped_is_reported_with_its_exit_code(world):
    run = world.run(serve="exit 3", score="sleep 0.5; exit 1")
    assert (run.code, run.timed_out, run.service_exit) == (1, False, 3)


@pytest.mark.parametrize("timed_out, score_sleeps, timeout", [(False, "2", 60), (True, "7717", 4)])
def test_nothing_is_left_running(world, timed_out, score_sleeps, timeout):
    # The pid makes these command lines ours alone, so another test run cannot be mistaken for a leftover.
    detached, scoring = f"7718.{os.getpid()}", f"{score_sleeps}.{os.getpid()}"
    seen, done = threading.Event(), threading.Event()

    def watch():
        while not done.is_set():
            if len(running(["sleep", detached])) == 2:
                seen.set()
            time.sleep(0.05)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        run = world.run(serve=f"setsid sleep {detached} & sleep {detached}", score=f"sleep {scoring}",
                        timeout=timeout)
    finally:
        done.set()
        watcher.join()
    assert seen.is_set(), "both of the service's processes must have been running"
    assert run.timed_out is timed_out
    if timed_out:
        assert run == verdict.CellRun(-1, "", "", True, None)
    wait_until(lambda: not mentioning(detached) and not mentioning(scoring), seconds=5)


@pytest.mark.parametrize("break_it, says", [
    ("BWRAP", "cannot start sandbox"),
    ("INNER_BWRAP", "scorer's sandbox did not start"),
])
def test_a_sandbox_that_cannot_start_is_unavailable(world, monkeypatch, break_it, says):
    monkeypatch.setattr(verdict, break_it, {"BWRAP": "/nonexistent/bwrap", "INNER_BWRAP": "/usr/bin/false"}[break_it])
    with pytest.raises(verdict.SandboxUnavailableError, match=says):
        world.run(serve="sleep 60", score="true")


def test_the_inner_sandboxs_own_words_are_quoted(world, monkeypatch, tmp_path):
    """A machine where bwrap cannot nest must say why."""
    monkeypatch.setattr(verdict, "INNER_BWRAP", "/usr/bin/env")  # it rejects bwrap's first option, and says so
    with pytest.raises(verdict.SandboxUnavailableError, match="json-status-fd"):
        world.run(serve="sleep 60", score="true")


GOOD = {"service": {"exit": None, "ran": True}, "scorer": {"exit": 0, "ran": True, "stdout": "out", "stderr": "err"}}


def _spoiled(side: str, **fields) -> str:
    return json.dumps({**GOOD, side: {**GOOD[side], **fields}})


def _answering(monkeypatch, tmp_path, line: str) -> None:
    """A supervisor that does nothing but print this line."""
    source = tmp_path / "fake_supervisor.py"
    source.write_text(f"print({line!r})")
    monkeypatch.setattr(verdict, "SUPERVISOR", source)


def test_a_sound_report_is_read(world, monkeypatch, tmp_path):
    """The control for the spoiled reports below."""
    _answering(monkeypatch, tmp_path, json.dumps(GOOD))
    assert world.run(serve="true", score="true") == verdict.CellRun(0, "out", "err", False, None)


@pytest.mark.parametrize("line", [
    "not json", "", "{}", "[]", "null",
    json.dumps({"scorer": GOOD["scorer"]}), json.dumps({"service": GOOD["service"]}),
    _spoiled("service", ran=False), _spoiled("service", ran="yes"), _spoiled("service", exit="0"),
    _spoiled("scorer", ran=False), _spoiled("scorer", ran=1), _spoiled("scorer", exit=None),
    _spoiled("scorer", exit=False), _spoiled("scorer", stdout=None), _spoiled("scorer", stderr=None),
])
def test_a_report_that_cannot_be_trusted_is_unavailable(world, monkeypatch, tmp_path, line):
    _answering(monkeypatch, tmp_path, line)
    with pytest.raises(verdict.SandboxUnavailableError):
        world.run(serve="true", score="true")


def test_a_cell_without_a_hidden_folder_is_unavailable_and_names_it(tmp_path):
    (tmp_path / "repo").mkdir()
    with pytest.raises(verdict.SandboxUnavailableError, match=str(tmp_path / "hidden")):
        verdict._run_cell("sleep 60", "true", tmp_path / "repo", tmp_path / "hidden", timeout=30)


def test_a_long_output_keeps_its_end(world):
    """Zero bytes grow the most when escaped, and both streams must still fit in the report."""
    flood = "head -c 3000000 /dev/zero; echo END"
    run = world.run(serve="sleep 60", score=f"{flood}; ({flood}) >&2")
    assert run.code == 0
    for stream in (run.stdout, run.stderr):
        assert stream.endswith("END\n") and len(stream) == 65536


def test_neither_side_can_write_a_huge_file(world, monkeypatch):
    monkeypatch.setattr(verdict, "FILE_LIMIT", 1_000_000)
    write = """
sizes = []
for path in {paths}:
    subprocess.run(["/bin/sh", "-c", "head -c 3000000 /dev/zero > " + path])
    sizes.append(os.path.getsize(path))
return sizes
"""
    service, scorer = world.ask(write.format(paths=["/tmp/big", "/pack/repo/big"]), write.format(paths=["/tmp/big"]))
    assert (service, scorer) == ([1_000_000, 1_000_000], [1_000_000])
    assert (world.repo / "big").stat().st_size == 1_000_000  # the repo copy is on the host's disk


def test_only_an_inner_sandbox_is_asked_to_share_the_network():
    plain = verdict._sandbox_argv("true", bwrap="bwrap")
    shared = verdict._sandbox_argv("true", bwrap="bwrap", share_net=True)
    assert "--share-net" not in plain
    assert shared[shared.index("--unshare-all") + 1] == "--share-net"


@pytest.mark.parametrize("hidden, started_in", [(None, "/pack/repo"), ("missing", "/pack")])
def test_the_shared_sandbox_still_starts_where_it_did(tmp_path, hidden, started_in):
    """A pack without a hidden folder has always started in /pack when one was named."""
    (tmp_path / "repo").mkdir()
    code, out, err, _ = verdict._run_sandboxed("pwd", tmp_path / "repo", timeout=30,
                                               hidden_dir=tmp_path / hidden if hidden else None)
    assert (code, out) == (0, started_in + "\n"), err


def test_a_service_sandbox_that_never_started_is_unavailable_not_a_fail(world, monkeypatch):
    real = verdict._sandbox_argv

    def broken_for_the_service(command, **kwargs):
        if kwargs.get("repo") == "/pack/repo":
            kwargs["bwrap"] = "/usr/bin/false"
        return real(command, **kwargs)

    monkeypatch.setattr(verdict, "_sandbox_argv", broken_for_the_service)
    with pytest.raises(verdict.SandboxUnavailableError, match="service's sandbox did not start"):
        world.run(serve="sleep 60", score="sleep 0.5")


def _plan(command: str) -> dict:
    """The two inner sandboxes a supervisor command starts."""
    python, isolated, flag, source, plan = shlex.split(command)
    assert (python, isolated, flag, source) == ("python3", "-I", "-c", verdict.SUPERVISOR.read_text("utf-8"))
    return json.loads(plan)


def _inner(command: str, mount: list[str], started_in: str, *, keys: list[str]) -> list[str]:
    """One inner sandbox's arguments, written out in full."""
    python = next((p for p in verdict.PYTHON_PATHS if os.path.exists(p)), verdict.PYTHON_PATHS[0])
    return ["/usr/bin/bwrap", "--unshare-all", "--share-net", "--die-with-parent", "--new-session", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", *keys, "--dev", "/dev", "--tmpfs", "/tmp",
            "--dir", "/tmp/bin", "--symlink", python, "/tmp/bin/python", "--symlink", python, "/tmp/bin/python3",
            "--dir", "/pack", *mount, "--chdir", started_in, "--setenv", "HOME", "/tmp",
            "--setenv", "PATH", "/tmp/bin:/usr/bin:/bin",
            "/usr/bin/prlimit", "--fsize=268435456", "--", "/bin/sh", "-c", command]


REPO = ["--bind", "/pack/repo", "/pack/repo"]
HIDDEN = ["--ro-bind", "/pack/hidden", "/pack/hidden"]
NO_KEY_LIST = ["--ro-bind", "/dev/null", "/proc/keys"]


@pytest.mark.parametrize("has_key_list", [True, False])
def test_the_supervisor_command_covers_the_key_list_unless_told_not_to(monkeypatch, has_key_list):
    real = os.path.exists
    monkeypatch.setattr(verdict.os.path, "exists", lambda p: has_key_list if p == "/proc/keys" else real(p))
    keys = NO_KEY_LIST if has_key_list else []
    assert _plan(verdict._cell_command("serve it", "score it")) == {
        "serve": _inner("serve it", REPO, "/pack/repo", keys=keys),
        "score": _inner("score it", HIDDEN, "/pack", keys=keys),
    }
    # A sandbox whose key list cannot be opened has nothing to cover, whatever this machine has.
    assert _plan(verdict._cell_command("serve it", "score it", cover_keys=False)) == {
        "serve": _inner("serve it", REPO, "/pack/repo", keys=[]),
        "score": _inner("score it", HIDDEN, "/pack", keys=[]),
    }


def test_a_report_is_read_from_what_the_supervisor_command_printed():
    assert verdict._read_cell(0, "noise\n" + json.dumps(GOOD) + "\n", "", False) == verdict.CellRun(
        0, "out", "err", False, None)
    assert verdict._read_cell(-1, "half a rep", "late", True) == verdict.CellRun(-1, "", "", True, None)
    with pytest.raises(verdict.SandboxUnavailableError, match="it broke"):
        verdict._read_cell(1, "", "it broke", False)
