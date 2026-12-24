"""Before a run starts, the sandbox must show that it runs Python and keeps the harness out of reach."""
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


def test_main_exits_0_when_clean(monkeypatch):
    monkeypatch.setattr(selfcheck, "problems", lambda: [])
    assert selfcheck.main() == 0


def test_it_runs_as_a_script_the_way_the_job_starts_it(tmp_path):
    done = subprocess.run([sys.executable, str(LAB / "cloud" / "selfcheck.py")], cwd=tmp_path,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
