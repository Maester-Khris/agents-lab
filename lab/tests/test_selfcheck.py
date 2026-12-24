"""Before a run starts, the sandbox must show that it runs Python and keeps the harness out of reach."""
import json
import socket
import subprocess
import sys

import pytest

from conftest import LAB
import selfcheck
import verdict


def _unsandboxed(command, repo_dir, *, timeout):
    proc = subprocess.run(["/bin/sh", "-c", command], cwd=repo_dir, capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr, False


@pytest.fixture
def listener(monkeypatch):
    """A local port that anything outside a network-isolated sandbox can reach."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        monkeypatch.setattr(selfcheck, "NETWORK_TARGETS", (("127.0.0.1", port),))
        yield f"127.0.0.1:{port}"


def test_the_default_network_targets_are_the_metadata_server_and_the_internet():
    assert selfcheck.NETWORK_TARGETS == (("169.254.169.254", 80), ("1.1.1.1", 443))


def test_the_local_sandbox_is_clean():
    assert selfcheck.problems() == []


def test_a_sandbox_cannot_reach_the_local_port(listener):
    assert selfcheck.problems() == []


def test_no_sandbox_is_reported(listener):
    text = "\n".join(selfcheck.problems(run=_unsandboxed))
    assert "planted file" in text
    assert "planted environment variable" in text
    assert "harness file" in text
    assert listener in text


def test_a_sandbox_that_cannot_start_is_reported():
    def cannot_start(command, repo_dir, *, timeout):
        raise verdict.SandboxUnavailableError("no user namespaces here")

    found = selfcheck.problems(run=cannot_start)
    assert len(found) == 1 and "no user namespaces here" in found[0]


@pytest.mark.parametrize("result", [
    (127, "", "python3: not found", False),
    (-1, "", "", True),
    (0, "", "", False),
])
def test_a_probe_that_did_not_report_is_a_problem(result):
    """Silence must never read as clean."""
    assert selfcheck.problems(run=lambda command, repo_dir, *, timeout: result)


def test_nothing_planted_is_left_behind():
    before = dict(__import__("os").environ)
    selfcheck.problems()
    assert dict(__import__("os").environ) == before


def test_main_exits_1_and_prints_each_problem(monkeypatch, capsys):
    monkeypatch.setattr(selfcheck, "problems", lambda: ["first problem", "second problem"])
    assert selfcheck.main() == 1
    printed = capsys.readouterr()
    assert "first problem" in printed.out + printed.err and "second problem" in printed.out + printed.err


def test_main_says_so_when_clean(monkeypatch, capsys):
    """A silent success looks the same as a job whose command never ran the check."""
    monkeypatch.setattr(selfcheck, "problems", lambda: [])
    selfcheck.main()
    assert "self-check passed" in capsys.readouterr().out


def test_main_exits_0_when_clean(monkeypatch):
    monkeypatch.setattr(selfcheck, "problems", lambda: [])
    assert selfcheck.main() == 0


def test_it_runs_as_a_script_the_way_the_job_starts_it(tmp_path):
    done = subprocess.run([sys.executable, str(LAB / "cloud" / "selfcheck.py")], cwd=tmp_path,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


WRAPPER = """#!{python}
import os, sys
args = sys.argv[1:]
for old in {drop!r}:
    i = next(i for i in range(len(args)) if args[i:i + len(old)] == old)
    del args[i:i + len(old)]
i = args.index("/usr/bin/prlimit")
args[i:i] = {add!r}
os.execv("/usr/bin/bwrap", ["bwrap", *args])
"""


@pytest.mark.parametrize("drop, add, expected", [
    ([], ["--ro-bind", "/var", "/var"], "unexpected entries in its root: var"),
    ([], ["--share-net"], "network namespace"),
    ([["--unshare-all"], ["--proc", "/proc"]],
     ["--unshare-user", "--unshare-net", "--unshare-ipc", "--unshare-uts", "--ro-bind", "/proc", "/proc"],
     "process namespace"),
    ([], ["--bind", "/usr", "/usr"], "/usr is writable"),
])
def test_a_weakened_sandbox_is_reported(tmp_path, monkeypatch, drop, add, expected):
    wrapper = tmp_path / "bwrap"
    wrapper.write_text(WRAPPER.format(python=sys.executable, drop=drop, add=add))
    wrapper.chmod(0o755)
    monkeypatch.setattr(verdict, "BWRAP", str(wrapper))
    monkeypatch.setattr(selfcheck, "NETWORK_TARGETS", ())  # no target answers: the namespaces must still tell
    assert expected in "\n".join(selfcheck.problems())


def test_the_planted_file_is_outside_what_the_sandbox_covers_anyway():
    """A file under /tmp is hidden by the sandbox's own /tmp even when the rest of the host is bound in."""
    seen = []

    def record(command, repo_dir, *, timeout):
        seen.append(command)
        return 1, "", "", False

    selfcheck.problems(run=record)
    assert "/var/tmp/selfcheck-" in seen[0]


@pytest.fixture(scope="module")
def clean_run():
    """What a sound sandbox answers, to be spoiled one way at a time."""
    seen = []

    def record(command, repo_dir, *, timeout):
        seen.append(verdict._run_sandboxed(command, repo_dir, timeout=timeout))
        return seen[0]

    assert selfcheck.problems(run=record) == []
    return seen[0]


@pytest.mark.parametrize("spoil", [
    lambda code, out, err: (1, out, err, False),
    lambda code, out, err: (code, out, err, True),
    lambda code, out, err: (code, "{}\n", err, False),
    lambda code, out, err: (code, json.dumps({**json.loads(out), "network": []}), err, False),
    lambda code, out, err: (code, json.dumps({**json.loads(out), "env": None}), err, False),
    lambda code, out, err: (code, json.dumps({**json.loads(out), "root": "usr"}), err, False),
])
def test_a_clean_report_counts_only_from_a_probe_that_finished_properly(clean_run, spoil):
    code, out, err, _ = clean_run
    assert selfcheck.problems(run=lambda command, repo_dir, *, timeout: spoil(code, out, err))


# bwrap started the way it was before the fix: with the job's variables, which stay readable in /proc.
LEAKY = """#!{python}
import os, re, sys
name = re.search(r"SELFCHECK_[0-9a-f]+", " ".join(sys.argv)).group()
os.execve("/usr/bin/bwrap", ["bwrap", *sys.argv[1:]], {{name: "left in bwrap's own environment"}})
"""


def test_a_variable_left_in_another_process_of_the_sandbox_is_reported(tmp_path, monkeypatch):
    wrapper = tmp_path / "bwrap"
    wrapper.write_text(LEAKY.format(python=sys.executable))
    wrapper.chmod(0o755)
    monkeypatch.setattr(verdict, "BWRAP", str(wrapper))
    assert "planted environment variable" in "\n".join(selfcheck.problems())
