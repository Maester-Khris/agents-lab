"""Before a run starts, the sandbox must show that it runs Python and keeps the harness out of reach."""
import contextlib
import dataclasses
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys

import pytest

from conftest import LAB
import cloud_sandbox
import selfcheck
import verdict
from test_cloud_sandbox import Stand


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
    assert "the sandbox can reach the kernel's keyrings" in text
    assert "the sandbox can open /proc/keys" in text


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
    ([["--ro-bind", "/dev/null", "/proc/keys"]], [], "the sandbox can open /proc/keys"),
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


# The grading cell: the patched service and the scorer, each in a sandbox of its own inside a third.


def _side_by_side(serve, score, repo_dir, hidden_dir, *, timeout):
    """The old layout: service and scorer in one sandbox."""
    code, out, err, timed_out = verdict._run_sandboxed(f"cd repo && ({serve}) & cd /pack && {score}", repo_dir,
                                                       timeout=timeout, hidden_dir=hidden_dir)
    return verdict.CellRun(code, out, err, timed_out, None)


def test_the_local_cell_is_clean():
    assert selfcheck.cell_problems() == []


def test_a_service_beside_the_check_is_reported():
    text = "\n".join(selfcheck.cell_problems(run=_side_by_side))
    assert "the service can read a file planted in hidden/" in text
    assert "the service shares the scorer's process namespace" in text
    assert "the service has unexpected entries in /pack: hidden" in text
    assert "a process the service can see holds a pipe" in text


def weaken(monkeypatch, *, cell=None, service=None, scorer=None):
    """Change what `_run_cell` starts. Each argument edits, in place, the argument list `_sandbox_argv` built for the
    outer sandbox, the service's or the scorer's."""
    real = verdict._sandbox_argv

    def argv(command, **kwargs):
        built = real(command, **kwargs)
        # The two inner sandboxes are given folders of the cell; the outer one is given the host's.
        if kwargs.get("repo") == "/pack/repo":
            change = service
        else:
            change = scorer if kwargs.get("hidden") == "/pack/hidden" else cell
        if change:
            change(built)
        return built

    monkeypatch.setattr(verdict, "_sandbox_argv", argv)


def add(*options):
    def change(args):
        i = args.index("/usr/bin/prlimit")
        args[i:i] = options

    return change


def same_processes(args):
    """No process namespace of its own: its caller's processes, and their /proc."""
    i = args.index("--unshare-all")
    shares_net = args[i + 1] == "--share-net"
    own = ["--unshare-user", "--unshare-ipc", "--unshare-uts", *([] if shares_net else ["--unshare-net"])]
    args[i:i + 1 + shares_net] = own
    i = args.index("--proc")
    args[i:i + 2] = ["--bind", "/proc", "/proc"]  # read-only, a sandbox inside could not set up its user


def planted_variable(args):
    add("--setenv", re.search(r"SELFCHECK_[0-9a-f]+", args[-1]).group(), "leaked")(args)


def tidy_run(serve, *args, **kwargs):
    """`_run_cell`, then end the probe: a cell without a process namespace of its own cannot take it along."""
    try:
        return verdict._run_cell(serve, *args, **kwargs)
    finally:
        name = re.search(r"SELFCHECK_[0-9a-f]+", serve).group().encode()
        for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
            with contextlib.suppress(OSError):
                if name in cmdline.read_bytes():
                    os.kill(int(cmdline.parent.name), signal.SIGKILL)


HARNESS_DIR = str(Path(selfcheck.__file__).resolve().parent)
BIND_HARNESS = add("--ro-bind", HARNESS_DIR, HARNESS_DIR)
BIND_VAR = add("--ro-bind", "/var", "/var")
WRITABLE_USR = add("--bind", "/usr", "/usr")


@pytest.mark.parametrize("cell, service, expected", [
    (None, add("--ro-bind", "/pack/hidden", "/pack/hidden"), "the service can read a file planted in hidden/"),
    # Not at /pack/hidden: only the look through /proc/*/cwd finds it.
    (None, add("--ro-bind", "/pack/hidden", "/mnt/hidden", "--chdir", "/mnt"),
     "the service can read a file planted in hidden/"),
    (None, add("--dir", "/pack/extra"), "the service has unexpected entries in /pack: extra"),
    (None, add("--ro-bind", "/usr", "/opt"), "the service has unexpected entries in its root: opt"),
    (BIND_VAR, BIND_VAR, "the service can read a planted file outside the repo folder"),
    (BIND_HARNESS, BIND_HARNESS, "the service can read a harness file"),
    (None, planted_variable, "the service sees a planted environment variable"),
    (WRITABLE_USR, WRITABLE_USR, "the service's /usr is writable"),
    (same_processes, same_processes, "the service shares the harness's process namespace"),
], ids=["hidden", "hidden-elsewhere", "pack", "root", "outside", "harness", "variable", "usr", "harness-processes"])
def test_a_weakened_cell_is_reported(monkeypatch, cell, service, expected):
    weaken(monkeypatch, cell=cell, service=service)
    monkeypatch.setattr(selfcheck, "NETWORK_TARGETS", ())
    assert expected in "\n".join(selfcheck.cell_problems(run=tidy_run))


def test_a_service_that_sees_the_scorers_processes_is_reported(monkeypatch):
    """Both inside the cell's process namespace: apart from the harness, not from each other."""
    weaken(monkeypatch, service=same_processes, scorer=same_processes)
    text = "\n".join(selfcheck.cell_problems())
    assert "the service shares the scorer's process namespace" in text
    assert "the harness's process namespace" not in text


def test_a_service_that_sees_the_supervisor_is_reported(monkeypatch):
    """Only the service loses its process namespace: it is apart from the harness and the scorer still, but sees what
    runs the cell, and could signal it."""
    weaken(monkeypatch, service=same_processes)
    assert selfcheck.cell_problems() == ["the service can see the grading cell's supervisor"]


def test_the_probe_looks_for_words_the_supervisor_holds():
    """A reworded docstring must not blind the check. The probe writes the words in two halves, or it would find them in
    its own command line."""
    words = "Runs inside the grading cell"
    assert words in verdict.SUPERVISOR.read_text(encoding="utf-8")
    assert 'b"Runs inside the " b"grading cell"' in selfcheck.CELL_PROBE and words not in selfcheck.CELL_PROBE


@pytest.mark.parametrize("path", ["/tmp/h", "/pack/repo/h"])
def test_the_check_bound_into_the_service_under_another_name_is_reported(monkeypatch, path):
    weaken(monkeypatch, service=add("--ro-bind", "/pack/hidden", path))
    assert selfcheck.cell_problems() == ["the service can read a file planted in hidden/"]


def test_a_scorer_that_is_given_the_repo_is_reported(monkeypatch):
    weaken(monkeypatch, scorer=add("--ro-bind", "/pack/repo", "/pack/repo"))
    assert selfcheck.cell_problems() == ["the scorer's /pack should hold only hidden, and holds: hidden, repo"]


def test_a_cell_on_the_host_network_is_reported(monkeypatch, listener):
    with socket.create_server(("127.0.0.1", 0)) as server:
        free = server.getsockname()[1]
    monkeypatch.setattr(selfcheck, "CELL_PORT", free)  # the probe serves on the host's loopback here
    weaken(monkeypatch, cell=add("--share-net"))
    text = "\n".join(selfcheck.cell_problems())
    assert f"the service can reach {listener}" in text
    assert "the service shares the harness's network namespace" in text


ALLOW_EVERY_CALL = struct.pack("=HBBI", 0x06, 0, 0, 0x7FFF0000)  # a seccomp program of one instruction


def test_a_sandbox_that_reaches_the_keyrings_is_reported(monkeypatch):
    monkeypatch.setattr(verdict, "_keyring_filter", lambda: ALLOW_EVERY_CALL, raising=False)
    assert selfcheck.problems() == ["the sandbox can reach the kernel's keyrings"]
    assert selfcheck.cell_problems() == ["the service can reach the kernel's keyrings"]


def spoil_supervisor(tmp_path, monkeypatch, old, new):
    source = verdict.SUPERVISOR.read_text(encoding="utf-8")
    assert old in source
    spoiled = tmp_path / "grading_cell.py"
    spoiled.write_text(source.replace(old, new), encoding="utf-8")
    monkeypatch.setattr(verdict, "SUPERVISOR", spoiled)


def test_a_pipe_handed_to_the_service_is_reported(tmp_path, monkeypatch):
    spoil_supervisor(tmp_path, monkeypatch, "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL",
                     "stdout=subprocess.PIPE, stderr=subprocess.DEVNULL")
    assert selfcheck.cell_problems() == ["a process the service can see holds a pipe"]


def test_a_variable_left_in_another_process_of_the_service_is_reported(tmp_path, monkeypatch):
    """The sandbox's first process keeps what bwrap was started with, whatever `--clearenv` says."""
    spoil_supervisor(tmp_path, monkeypatch, "env={}", 'env=dict.fromkeys('
                     '__import__("re").findall("SELFCHECK_[0-9a-f]+", argv[-1]), "left behind")')
    assert "the service sees a planted environment variable" in selfcheck.cell_problems()


@pytest.mark.parametrize("answer", [
    verdict.CellRun(1, "", "refused", False, None),
    verdict.CellRun(-1, "", "", True, None),
    verdict.CellRun(0, "", "", False, None),
    verdict.CellRun(0, "{}\n", "", False, 0),
])
def test_a_silent_cell_is_a_problem(answer):
    assert selfcheck.cell_problems(run=lambda *args, **kwargs: answer)


@pytest.fixture(scope="module")
def clean_cell_run():
    """What a sound cell answers, to be spoiled one way at a time."""
    seen = []

    def record(*args, **kwargs):
        seen.append(verdict._run_cell(*args, **kwargs))
        return seen[0]

    assert selfcheck.cell_problems(run=record) == []
    return seen[0]


def answering(**changes):
    """The clean run with these answers in its report changed; `...` takes the answer out."""
    def spoil(run):
        report = {**json.loads(run.stdout), **changes}
        report = {key: value for key, value in report.items() if value is not ...}
        return dataclasses.replace(run, stdout=json.dumps(report))

    return spoil


@pytest.mark.parametrize("spoil", [
    lambda run: dataclasses.replace(run, code=1),
    lambda run: dataclasses.replace(run, timed_out=True),
    lambda run: dataclasses.replace(run, service_exit=0),
    answering(hidden=...), answering(hidden=None),
    answering(pipe=...), answering(pipe=None),
    answering(pack=...), answering(pack="repo"), answering(pack=[1]),
    answering(scorer_pid_ns=...), answering(scorer_pid_ns=None),
    answering(env=None), answering(network=[]),
    answering(supervisor=...), answering(supervisor=None),
    answering(scorer_pack=...), answering(scorer_pack="hidden"), answering(scorer_pack=[1]), answering(scorer_pack=[]),
])
def test_a_clean_cell_report_counts_only_from_a_cell_that_finished_properly(clean_cell_run, spoil):
    assert selfcheck.cell_problems(run=lambda *args, **kwargs: spoil(clean_cell_run))


def test_a_machine_that_cannot_nest_is_reported(monkeypatch):
    monkeypatch.setattr(verdict, "INNER_BWRAP", "/usr/bin/false")
    found = selfcheck.cell_problems()
    assert len(found) == 1 and "unavailable" in found[0]


def test_what_the_cell_check_plants_is_outside_the_sandboxes_and_removed_afterwards():
    seen = []

    def record(serve, score, repo_dir, hidden_dir, *, timeout):
        seen.append((serve, list(hidden_dir.iterdir()), repo_dir, hidden_dir))
        return verdict.CellRun(1, "", "", False, None)

    before = dict(os.environ)
    selfcheck.cell_problems(run=record)
    serve, planted, repo_dir, hidden_dir = seen[0]
    assert "/var/tmp/selfcheck-" in serve  # under /tmp the sandbox's own /tmp would hide it anyway
    assert len(planted) == 1 and planted[0].name in serve
    assert dict(os.environ) == before and not repo_dir.exists() and not hidden_dir.exists()


def test_main_also_reports_the_cell(monkeypatch, capsys):
    monkeypatch.setattr(selfcheck, "problems", lambda: [])
    monkeypatch.setattr(selfcheck, "cell_problems", lambda: ["a cell problem"])
    assert selfcheck.main() == 1 and "a cell problem" in capsys.readouterr().err


# The Cloud Run sandbox, against the stand-in of test_cloud_sandbox.py.


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    stand = Stand(tmp_path)
    monkeypatch.setattr(selfcheck, "CloudSandbox", lambda: stand.sandbox)
    monkeypatch.setattr(selfcheck, "NETWORK_TARGETS", ())
    return stand


def checked(capsys, *argv):
    code = selfcheck.main(list(argv))
    printed = capsys.readouterr()
    return code, printed.out, printed.err


def test_the_cloud_sandbox_is_checked_and_named(cloud, capsys):
    code, out, err = checked(capsys, "--sandbox", "cloud-run")
    assert (code, err) == (0, "")
    assert out.startswith("sandbox self-check passed")
    assert "commands: cloud-run" in out and "final check: bwrap" in out
    assert cloud.calls()
    assert [path.name for path in cloud.share.iterdir()] == ["lanes"]  # nothing planted is left on the volume


def test_the_default_checks_bwrap(cloud, capsys):
    code, out, _ = checked(capsys)
    assert code == 0 and "commands: bwrap" in out and not cloud.calls()


def test_the_served_cell_is_still_checked(cloud, capsys, monkeypatch):
    monkeypatch.setattr(selfcheck, "cell_problems", lambda: ["a cell problem"])
    code, _, err = checked(capsys, "--sandbox", "cloud-run")
    assert code == 1 and "a cell problem" in err


@pytest.mark.parametrize("leak, expected", [
    ("volume", "another folder of the shared volume"),
    ("disk", "the sandbox can read a planted file outside the repo folder"),
    ("app", "unexpected entries in its root: app"),
    ("survivor", "a process outlives the command's sandbox"),
    ("keys", "the sandbox can open /proc/keys"),
    ("ancestor", "the sandbox can open the wrapper's output"),
])
def test_a_weakened_cloud_sandbox_is_reported(cloud, capsys, leak, expected):
    cloud.mode(leak=leak)
    code, out, err = checked(capsys, "--sandbox", "cloud-run")
    assert code == 1 and expected in err and "passed" not in out


def test_a_cloud_sandbox_without_the_filter_is_reported(cloud, capsys, monkeypatch):
    monkeypatch.setattr(verdict, "_keyring_filter", lambda: ALLOW_EVERY_CALL)
    monkeypatch.setattr(selfcheck, "cell_problems", lambda: [])
    code, _, err = checked(capsys, "--sandbox", "cloud-run")
    assert code == 1 and "the sandbox can reach the kernel's keyrings" in err


def test_a_wrapper_whose_output_a_command_can_open_is_reported(cloud, capsys, monkeypatch, tmp_path):
    source = cloud_sandbox._WRAPPER.read_text(encoding="utf-8")
    old = 'check(libc.prctl(SET_DUMPABLE, *(ctypes.c_ulong(0),) * 4), "not dumpable")'
    assert old in source
    spoiled = tmp_path / "wrapper.py"
    spoiled.write_text(source.replace(old, "pass"), encoding="utf-8")
    monkeypatch.setattr(cloud_sandbox, "_WRAPPER", spoiled)
    code, _, err = checked(capsys, "--sandbox", "cloud-run")
    assert code == 1 and "the sandbox can open the wrapper's output" in err


def test_no_cloud_sandbox_is_reported(cloud, capsys):
    (cloud.root / "sandbox").unlink()
    code, out, err = checked(capsys, "--sandbox", "cloud-run")
    assert code == 1 and "unavailable" in err and "passed" not in out


def test_the_planted_file_is_readable_by_any_user_who_can_see_it():
    """The platform's sandbox root cannot pass over permissions: a private file would never be read, however exposed."""
    modes = []

    def record(command, repo_dir, *, timeout):
        planted = Path(re.search(r"/var/tmp/selfcheck-\w+/planted", command).group())
        modes.extend([planted.parent.stat().st_mode & 0o777, planted.stat().st_mode & 0o777])
        return 1, "", "", False

    selfcheck.problems(run=record)
    assert modes == [0o755, 0o644]


def test_a_survivor_probe_that_could_not_end_the_wrapper_says_nothing(cloud, capsys, monkeypatch):
    assert "os.kill(wrapper, signal.SIGKILL)" in selfcheck.SURVIVOR_PROBE
    monkeypatch.setattr(selfcheck, "SURVIVOR_PROBE",
                        selfcheck.SURVIVOR_PROBE.replace("os.kill(wrapper, signal.SIGKILL)", "pass"))
    cloud.mode(leak="survivor")
    code, _, err = checked(capsys, "--sandbox", "cloud-run")
    assert code == 1 and "the survivor probe could not end the wrapper" in err


def test_a_wrapper_probe_that_fails_any_other_way_is_a_problem(cloud, capsys, monkeypatch):
    assert '/fd/{number}"' in selfcheck.WRAPPER_PROBE
    monkeypatch.setattr(selfcheck, "WRAPPER_PROBE",
                        selfcheck.WRAPPER_PROBE.replace('/fd/{number}"', '/none/{number}"'))
    code, _, err = checked(capsys, "--sandbox", "cloud-run")
    assert code == 1 and "could not tell whether the wrapper's output opens" in err
