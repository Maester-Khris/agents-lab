#!/usr/bin/env python3
"""Host-side verdict runner for completed task pack lanes.

Grades each lane from its saved patch against the host's reference bundle and
hidden final check inside a network-isolated bwrap sandbox, never trusting any
metrics reported by the agent.
"""
from __future__ import annotations

import argparse
import contextlib
from dataclasses import dataclass
import errno
import json
import math
import os
import posixpath
from pathlib import Path
import secrets
import shlex
import shutil
import signal
import stat
import statistics
import struct
import subprocess
import sys
import tempfile
import threading

LAB = Path(__file__).resolve().parent.parent
JOB = LAB / "job"

_WRAPPER_DIR = str(LAB / "job" / "wrapper")
if _WRAPPER_DIR not in sys.path:
    sys.path.insert(0, _WRAPPER_DIR)

import taskpack  # noqa: E402

BWRAP = "bwrap"
INNER_BWRAP = "/usr/bin/bwrap"  # as seen inside the cell, which holds only /usr
SUPERVISOR = LAB / "host" / "grading_cell.py"  # its source is run inside the cell, so the cell binds nothing new
# Bounds on untrusted runs: how much of each output stream is kept, and the largest file a run may write.
OUTPUT_TAIL = 1_000_000
# Candidate code chooses what a verdict quotes, and the verdict is stored: keep it small.
REASON_LIMIT, CHANGED_LIMIT, PATH_LIMIT = 4_000, 100, 500
FILE_LIMIT = 256 * 1024 * 1024
# Folders above a file of a repo to be graded. Copying a tree recurses, and dies well short of what a patch can write.
DEPTH_LIMIT = 100
# A folder's path inside such a repo, in bytes: the copies made of it have longer names, and a path has to fit in 4095.
FOLDER_PATH_LIMIT = 2048
# Where the sandbox's Python may be, first match wins: the python:slim image keeps it in /usr/local/bin.
PYTHON_PATHS = ("/usr/bin/python3", "/usr/local/bin/python3")
# By machine: seccomp's name for its own calls, and the numbers of add_key, request_key and keyctl.
KEYRING_CALLS = {"x86_64": (0xC000003E, (248, 249, 250)), "aarch64": (0xC00000B7, (217, 218, 219))}


class SandboxUnavailableError(RuntimeError):
    """Raised when the bwrap sandbox cannot be started."""


@dataclass(frozen=True)
class CellRun:
    code: int  # the scorer's exit code; -1 on timeout
    stdout: str  # the scorer's
    stderr: str
    timed_out: bool
    service_exit: int | None  # None: still running when the scorer ended, or timed out


def _read_regular_no_follow(path_or_name: str | Path, *, dir_fd: int | None = None) -> bytes | None:
    """Open a regular file without following symlinks and return its contents, or None."""
    try:
        fd = os.open(path_or_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _write_all_fd(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _open_dir_no_follow(path: str | Path, *, dir_fd: int | None = None) -> int | None:
    """Open a directory without following symlinks, returning its fd or None."""
    try:
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except OSError:
        return None


def _has_recorded_work(folder_fd: int) -> tuple[bool, str]:
    """Return (True, '') if .agent-state/segments.jsonl has a line with tool_calls > 0."""
    state_fd = _open_dir_no_follow(".agent-state", dir_fd=folder_fd)
    if state_fd is None:
        return False, "missing .agent-state directory"
    try:
        raw = _read_regular_no_follow("segments.jsonl", dir_fd=state_fd)
    finally:
        os.close(state_fd)
    if raw is None:
        return False, "missing .agent-state/segments.jsonl"

    for line in raw.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):  # also a number with too many digits, and nesting too deep to read
            continue
        if not isinstance(entry, dict):
            continue
        tool_calls = entry.get("tool_calls")
        if isinstance(tool_calls, (int, float)) and not isinstance(tool_calls, bool) and tool_calls > 0:
            return True, ""
    return False, "no tool calls recorded"


def _write_verdict_file(folder: Path, payload: dict) -> None:
    """Write <folder>/verdict.json atomically without following symlinks."""
    folder_fd = _open_dir_no_follow(folder)
    if folder_fd is None:
        return
    try:
        try:
            os.unlink("verdict.json", dir_fd=folder_fd)
        except FileNotFoundError:
            pass
        except IsADirectoryError:  # moved aside, not deleted: nothing inside it can get in the way
            os.rename("verdict.json", f"verdict.json.{secrets.token_hex(8)}", src_dir_fd=folder_fd,
                      dst_dir_fd=folder_fd)
        fd = os.open(
            "verdict.json",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o644,
            dir_fd=folder_fd,
        )
        try:
            data = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
            _write_all_fd(fd, data)
        finally:
            os.close(fd)
    finally:
        os.close(folder_fd)


def _remove_tree(path: Path) -> None:
    """Delete a tree that a patch or candidate code may have shaped. shutil.rmtree recurses, so a deep one kills it,
    `ignore_errors` or not; chmod and rm do not. What cannot be deleted is left: cleaning up never decides a verdict."""
    for command in (["chmod", "-R", "u+rwX"], ["rm", "-rf"]):
        subprocess.run([*command, "--", str(path)], capture_output=True)


@contextlib.contextmanager
def _scratch(label: str, folder: Path | None = None):
    """A temporary folder for grading. Not TemporaryDirectory, which cleans up with shutil.rmtree."""
    path = Path(tempfile.mkdtemp(prefix=f"verdict-{label}-", dir=folder))
    try:
        yield path
    finally:
        _remove_tree(path)


def _git(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[bytes]:
    """Run git with global and system config disabled."""
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    cmd = ["git"]
    if cwd is not None:
        cmd.extend(["-C", str(cwd)])
    cmd.extend(args)
    return subprocess.run(cmd, env=env, capture_output=True, stdin=subprocess.DEVNULL)


def off_limits(pack, path: str, *, existing: bool = False) -> bool:
    """True for a file no patch may change: protected, compiled, or one Python would import instead of protected code.
    `existing`: the file is in BASE already, so it is no newcomer standing in for anything."""
    if pack.is_repo_protected(path) or path.endswith((".pyc", ".pyo", ".so", ".pyd")):
        return True
    if existing:
        return False
    # `python -m` puts the repo first on the path, so a new root module can replace the test runner itself.
    names = path.split("/")
    top = names[0].removesuffix(".py")
    if top in sys.stdlib_module_names and (names == [top + ".py"] or names[1:] == ["__init__.py"]):
        return True
    for entry in map(posixpath.normpath, pack.protected):
        parts = entry.removesuffix(".py").split("/")
        # A module wins over a folder of its name that has no __init__.py, so check every folder above the entry too.
        folders = parts[:-1] if entry.endswith(".py") else parts
        # An added __init__.py is as bad: it runs first and can swap in another module.
        above = ["/".join(parts[:i]) for i in range(1, len(folders) + 1)]
        if any(path in (folder + ".py", folder + "/__init__.py") for folder in above):
            return True
        if entry.endswith(".py"):  # and a package of the same name wins over the module
            if path == entry[:-3] or path.startswith(entry[:-3] + "/"):
                return True
    return False


def _keyring_filter() -> bytes:
    """A seccomp program, for bwrap's `--seccomp`, under which add_key, request_key and keyctl do not exist.

    bwrap leaves the kernel's keyrings open: a command would get the caller's session keyring, and the user keyrings
    answer to ids of their own. Calls made for another kind of machine, such as 32-bit ones, are all refused, as their
    numbers differ. A machine whose numbers are not known here gets no sandbox at all.
    """
    machine = os.uname().machine
    if machine not in KEYRING_CALLS:
        raise SandboxUnavailableError(f"no system call numbers to close the kernel keyrings on {machine}")
    arch, numbers = KEYRING_CALLS[machine]
    load, equal, at_least, give = 0x20, 0x15, 0x35, 0x06  # BPF: load a word, jump if ==, jump if >=, return
    deny = 4 + len(numbers) + 1  # the place of the last instruction
    # What seccomp shows the program: the call's number at offset 0, and whose numbers those are at offset 4.
    program = [(load, 0, 0, 4), (equal, 0, deny - 2, arch), (load, 0, 0, 0),
               (at_least, deny - 4, 0, 0x40000000)]  # x86_64 has a second set of numbers up there (x32)
    program += [(equal, deny - len(program) - i - 1, 0, number) for i, number in enumerate(numbers)]
    program += [(give, 0, 0, 0x7FFF0000), (give, 0, 0, 0x00050000 | errno.ENOSYS)]  # allow; fail with ENOSYS
    return b"".join(struct.pack("=HBBI", *instruction) for instruction in program)


def _keyring_filter_fd() -> int:
    """A descriptor bwrap reads the filter from; the caller closes it."""
    program = _keyring_filter()
    read, write = os.pipe()
    os.write(write, program)  # far below what a pipe holds
    os.close(write)
    return read


def _sandbox_argv(command: str, *, bwrap: str, repo: str | None = None, hidden: str | None = None,
                  share_net: bool = False, nests: bool = False, cover_keys: bool = True) -> list[str]:
    """The one list of what a sandbox may see: bwrap's arguments to run `command` with `sh -c`.

    `repo` and `hidden` are the sources of /pack/repo and /pack/hidden. `share_net` keeps the network of the sandbox
    this one is started in, so it is for a sandbox inside another one only. `nests` is for a sandbox that starts
    others: they cannot mount a /proc of their own if a part of this one's is covered. `cover_keys` can be turned off
    when building for a sandbox where `/proc/keys` cannot be opened: there is nothing to cover, and whether the file
    exists on the machine that builds the command says nothing about the sandbox that runs it.
    """
    python = next((p for p in PYTHON_PATHS if os.path.exists(p)), PYTHON_PATHS[0])
    cmd = [
        bwrap,
        "--unshare-all",
        *(["--share-net"] if share_net else []),
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64",
        "--proc", "/proc",
        # /proc/keys names every key the caller may see, without any of the calls the filter refuses.
        *(["--ro-bind", "/dev/null", "/proc/keys"]
          if cover_keys and not nests and os.path.exists("/proc/keys") else []),
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--dir", "/tmp/bin",
        "--symlink", python, "/tmp/bin/python",
        "--symlink", python, "/tmp/bin/python3",
        "--dir", "/pack",
    ]
    if repo is not None:
        cmd.extend(["--bind", repo, "/pack/repo"])
    if hidden is not None:
        cmd.extend(["--ro-bind", hidden, "/pack/hidden"])
    cmd.extend([
        "--chdir", "/pack/repo" if hidden is None else "/pack",
        "--setenv", "HOME", "/tmp",
        "--setenv", "PATH", "/tmp/bin:/usr/bin:/bin",
        "/usr/bin/prlimit", f"--fsize={FILE_LIMIT}", "--",
        "/bin/sh", "-c", command,
    ])
    return cmd


def _run_sandboxed(
    command: str,
    repo_dir: Path,
    *,
    timeout: float,
    hidden_dir: Path | None = None,
    nests: bool = False,
) -> tuple[int, str, str, bool]:
    """Execute command inside a network-isolated bwrap sandbox.

    Known limit: with `hidden_dir`, patched code run here can read the check; `_run_cell` keeps them apart.
    """
    # Read BWRAP at call time so tests can monkeypatch verdict.BWRAP. It is resolved here, because bwrap gets no PATH
    # of its own.
    hidden = str(hidden_dir.resolve()) if hidden_dir is not None and hidden_dir.is_dir() else None
    cmd = _sandbox_argv(command, bwrap=shutil.which(BWRAP) or BWRAP, repo=str(repo_dir.resolve()), hidden=hidden,
                        nests=nests)
    if hidden_dir is not None and hidden is None:
        cmd[cmd.index("--chdir") + 1] = "/pack"  # naming a hidden folder has always meant starting in /pack

    # No input: the caller's stdin may be a protocol channel. Output goes through pipes, so the run cannot go back and
    # change what was already printed, and only the end of each stream is kept in memory.
    # bwrap reports on its own descriptor, closed to the command: no "exit-code" record means the sandbox never started it.
    # It also gets no environment: it stays on as the sandbox's first process, where a command can read in /proc whatever
    # it was started with, keys included. `--clearenv` only clears what the command itself inherits.
    # The keyring filter is inherited, so it also holds in the sandboxes this one starts.
    seccomp = _keyring_filter_fd()
    status_read, status_write = os.pipe()
    cmd[1:1] = ["--json-status-fd", str(status_write), "--seccomp", str(seccomp)]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                pass_fds=(status_write, seccomp), start_new_session=True, env={})
    except BaseException as err:
        os.close(status_read)
        if isinstance(err, OSError):
            raise SandboxUnavailableError(f"cannot start sandbox ({BWRAP}): {err}") from err
        raise
    finally:
        os.close(status_write)
        os.close(seccomp)

    tails = [bytearray(), bytearray()]
    readers = [threading.Thread(target=_drain, args=pair, daemon=True)
               for pair in zip((proc.stdout, proc.stderr), tails)]
    for reader in readers:
        reader.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
    for reader in readers:
        reader.join(timeout=10)
    stdout, stderr = (bytes(tail).decode("utf-8", errors="replace") for tail in tails)

    os.set_blocking(status_read, False)
    with os.fdopen(status_read, "rb") as status_file:
        status = status_file.read() or b""

    if timed_out:
        return -1, stdout, stderr, True
    if b'"exit-code"' not in status:
        raise SandboxUnavailableError(stderr.strip() or f"the sandbox did not run the command (exit {proc.returncode})")
    return proc.returncode, stdout, stderr, False


def _cell_command(serve: str, score: str, *, cover_keys: bool = True) -> str:
    """The shell command that starts `serve` and `score` under the supervisor, each in a bwrap sandbox of its own.

    It expects the repo at /pack/repo and the check at /pack/hidden. `cover_keys` is `_sandbox_argv`'s.
    """
    inner = {"bwrap": INNER_BWRAP, "share_net": True, "cover_keys": cover_keys}
    plan = json.dumps({"serve": _sandbox_argv(serve, repo="/pack/repo", **inner),
                       "score": _sandbox_argv(score, hidden="/pack/hidden", **inner)})
    return f"python3 -I -c {shlex.quote(SUPERVISOR.read_text(encoding='utf-8'))} {shlex.quote(plan)}"


def _read_cell(code: int, stdout: str, stderr: str, timed_out: bool) -> CellRun:
    """What a run of `_cell_command` showed, from what the sandbox around it returned.

    Unless it timed out, a run without a readable report, or with a sandbox that never started, is unavailable: it says
    nothing about the patch.
    """
    if timed_out:
        return CellRun(-1, "", "", True, None)

    report = _cell_report(stdout)
    if report is None:
        raise SandboxUnavailableError(f"the grading cell gave no readable report: {stderr.strip() or f'exit {code}'}")
    service, scorer = report
    if not scorer["ran"]:
        detail = scorer["stderr"].strip() or f"exit {scorer['exit']}"
        raise SandboxUnavailableError(f"the scorer's sandbox did not start: {detail}")
    if not service["ran"]:
        raise SandboxUnavailableError(f"the service's sandbox did not start (exit {service['exit']})")
    return CellRun(scorer["exit"], scorer["stdout"], scorer["stderr"], False, service["exit"])


def _run_cell(serve: str, score: str, repo_dir: Path, hidden_dir: Path, *, timeout: float) -> CellRun:
    """Run `score` against `serve`, each in its own sandbox; the two share a loopback address and nothing else.

    Both are started inside a third sandbox, the one `_run_sandboxed` makes, so that loopback leads nowhere else.
    `serve` sees the repo and no check, `score` sees the check and no repo, and what `serve` prints is thrown away.
    """
    if not hidden_dir.is_dir():
        raise SandboxUnavailableError(f"a served check needs a hidden folder, and {hidden_dir} is not one")
    command = _cell_command(serve, score)
    return _read_cell(*_run_sandboxed(command, repo_dir, timeout=timeout, hidden_dir=hidden_dir, nests=True))


class Bwrap:
    """Grading's sandbox when no other is chosen: bwrap on this machine.

    This is the interface every kind has. `run` and `cell` take what `_run_sandboxed` and `_run_cell` take, `kind` names
    what runs a command and `cell_kind` what runs a served final check, and `scratch` is the folder that holds the repos
    it is given (None: the usual temporary folder).
    """

    kind = cell_kind = "bwrap"
    scratch: Path | None = None

    # Both are looked up at call time, so that tests can replace them.
    def run(self, command: str, repo_dir: Path, *, timeout: float,
            hidden_dir: Path | None = None) -> tuple[int, str, str, bool]:
        return _run_sandboxed(command, repo_dir, timeout=timeout, hidden_dir=hidden_dir)

    def cell(self, serve: str, score: str, repo_dir: Path, hidden_dir: Path, *, timeout: float) -> CellRun:
        return _run_cell(serve, score, repo_dir, hidden_dir, timeout=timeout)


def _cell_report(stdout: str) -> tuple[dict, dict] | None:
    """The supervisor's last line as (service, scorer), or None unless every field has the expected type."""
    try:
        report = json.loads(stdout.splitlines()[-1])
        service, scorer = report["service"], report["scorer"]
        service_exit = service["exit"]
        fields = [(service["ran"], bool), (scorer["ran"], bool), (scorer["exit"], int),
                  (scorer["stdout"], str), (scorer["stderr"], str)]
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    if service_exit is not None:
        fields.append((service_exit, int))
    # The exact type: True is an int to isinstance, and "no" is as true as True to an `if`.
    return (service, scorer) if all(type(value) is kind for value, kind in fields) else None


def _drain(stream, tail: bytearray) -> None:
    """Read a pipe to its end, keeping only the last OUTPUT_TAIL bytes."""
    with stream:
        while chunk := stream.read1(65536):
            tail += chunk
            del tail[:-OUTPUT_TAIL]


def _parse_metric_output(stdout: str, metric: str) -> float | None:
    """Parse the last stdout line as JSON with ok=true and a finite numeric metric."""
    lines = stdout.splitlines()
    if not lines:
        return None
    try:
        obj = json.loads(lines[-1])
    except (ValueError, RecursionError):
        return None
    if not isinstance(obj, dict) or obj.get("ok") is not True:
        return None
    if metric not in obj:
        return None
    val = obj[metric]
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    try:
        number = float(val)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _run_final_once(
    pack: taskpack.TaskPack,
    src_repo: Path,
    work_dir: Path,
    label: str,
    timeout: float,
    sandbox,
) -> tuple[float | None, str]:
    """Run check.final.command once on a fresh copy of src_repo inside `sandbox`.

    With check.final.serve the command runs in its cell instead, apart from the service it measures.
    """
    copy_dir = work_dir / label
    shutil.copytree(src_repo, copy_dir, symlinks=True)
    hidden_dir = pack.root / "hidden"
    check, service_exit = pack.check_final, None
    try:
        if check.serve is None:
            rc, stdout, stderr, timed_out = sandbox.run(check.command, copy_dir, timeout=timeout,
                                                        hidden_dir=hidden_dir)
        else:
            run = sandbox.cell(check.serve, check.command, copy_dir, hidden_dir, timeout=timeout)
            rc, stdout, stderr, timed_out = run.code, run.stdout, run.stderr, run.timed_out
            service_exit = run.service_exit
    finally:
        _remove_tree(copy_dir)

    if timed_out:
        return None, f"final check timed out after {timeout}s"
    stopped = "" if service_exit is None else f"; the service had stopped (exit {service_exit})"
    if rc != 0:
        detail = stderr.strip().splitlines()[-1] if stderr.strip() else f"exit {rc}"
        return None, f"final check failed ({detail}){stopped}"
    value = _parse_metric_output(stdout, check.metric)
    if value is None:
        return None, f"final check printed no usable result for metric {check.metric!r}{stopped}"
    return value, ""


def _prepare_baseline(bundle: Path, base_sha: str, dest: Path) -> str | None:
    """Clone bundle into dest and check out base_sha; return error reason or None."""
    clone_proc = _git(["clone", "--quiet", str(bundle), str(dest)])
    if clone_proc.returncode != 0:
        err = clone_proc.stderr.decode("utf-8", errors="replace").strip()
        return f"failed to clone bundle: {err}"
    co_proc = _git(["checkout", "--quiet", "--detach", base_sha], cwd=dest)
    if co_proc.returncode != 0:
        err = co_proc.stderr.decode("utf-8", errors="replace").strip()
        return f"failed to checkout BASE {base_sha}: {err}"
    return None


def _raise(error: OSError) -> None:
    raise error


def _files(repo: Path) -> dict[str, tuple[int, bytes]]:
    """Every file and symlink outside .git, by path: its mode and its bytes or link target.

    A tree nested past DEPTH_LIMIT, or with a folder path past FOLDER_PATH_LIMIT or too long to open, is an OSError with
    ENAMETOOLONG: a folder left out of the list would be a change nobody checked.
    """
    found: dict[str, tuple[int, bytes]] = {}
    for folder, dirs, names in os.walk(repo, onerror=_raise):
        if (folder.count(os.sep) - str(repo).count(os.sep) > DEPTH_LIMIT
                or len(os.fsencode(folder)) - len(os.fsencode(repo)) > FOLDER_PATH_LIMIT):
            raise OSError(errno.ENAMETOOLONG, "folders too deep or too long", folder)
        if Path(folder) == repo and ".git" in dirs:
            dirs.remove(".git")
        for name in names + [d for d in dirs if os.path.islink(os.path.join(folder, d))]:
            path = Path(folder) / name
            mode = path.lstat().st_mode
            body = os.fsencode(os.readlink(path)) if stat.S_ISLNK(mode) else path.read_bytes()
            found[path.relative_to(repo).as_posix()] = (mode, body)
    return found


def _make_verdict(
    verdict: str,
    reason: str,
    min_gain: float | None,
    *,
    baseline: float | None = None,
    candidate: float | None = None,
    gain: float | None = None,
    changed: list[str] | None = None,
    isolation: str | None = None,
    sandbox: str | None = None,
) -> dict:
    return {
        "verdict": verdict,
        "reason": reason if len(reason) <= REASON_LIMIT else reason[:REASON_LIMIT] + " [cut]",
        "baseline": baseline,
        "candidate": candidate,
        "gain": gain,
        "min_gain": min_gain,
        "changed": [path[:PATH_LIMIT] for path in (changed or [])[:CHANGED_LIMIT]],
        "isolation": isolation,  # "separate" or "shared": how the final check ran; None if it did not
        "sandbox": sandbox,  # the kind of sandbox it ran in; None if it did not
    }


def _evaluate_lane(
    pack: taskpack.TaskPack,
    lane: taskpack.Lane,
    folder: Path,
    ref_dir: Path,
    repeats: int,
    timeout: float,
) -> tuple[dict, bool]:
    """Evaluate one lane and return (verdict_dict, folder_existed)."""
    min_gain = pack.check_final.min_gain
    folder_fd = _open_dir_no_follow(folder)
    if folder_fd is None:
        return _make_verdict("no_work", "no results folder", min_gain), False

    try:
        has_work, no_work_reason = _has_recorded_work(folder_fd)
        if not has_work:
            return _make_verdict("no_work", no_work_reason, min_gain), True
        patch_bytes = _read_regular_no_follow("final.patch", dir_fd=folder_fd)
    finally:
        os.close(folder_fd)

    if patch_bytes is None:
        return _make_verdict("fail", "final.patch missing or unreadable", min_gain), True
    if not patch_bytes.strip():
        return _make_verdict("fail", "final.patch is empty", min_gain), True

    bundle = ref_dir / "repo.bundle"
    base_file = ref_dir / "pack" / "BASE"
    if not bundle.is_file() or not base_file.is_file():
        return _make_verdict("error", "reference bundle or pack/BASE missing", min_gain), True
    base_sha = base_file.read_text(encoding="utf-8").strip()
    if not base_sha:
        return _make_verdict("error", "reference pack/BASE is empty", min_gain), True
    return grade(pack, patch_bytes, bundle, base_sha, repeats=repeats, timeout=timeout, label=lane.name), True


def grade(
    pack: taskpack.TaskPack,
    patch_bytes: bytes,
    bundle: Path,
    base_sha: str,
    *,
    repeats: int,
    timeout: float,
    label: str = "patch",
    final: bool = True,
    sandbox=None,
) -> dict:
    """Grade one patch against BASE. With final=False, stop after the dev check: the hidden check does not run.

    Every command of the patch runs in `sandbox`, `Bwrap` if None. A sandbox that is unavailable makes the verdict
    "error": nothing is tried anywhere else.
    """
    sandbox = Bwrap() if sandbox is None else sandbox
    min_gain = pack.check_final.min_gain
    with _scratch(label, sandbox.scratch) as tmp_path:
        base_repo = tmp_path / "base"
        prep_err = _prepare_baseline(bundle, base_sha, base_repo)
        if prep_err is not None:
            return _make_verdict("error", prep_err, min_gain)

        cand_repo = tmp_path / "cand"
        shutil.copytree(base_repo, cand_repo, symlinks=True)

        patch_file = tmp_path / "final.patch"
        patch_file.write_bytes(patch_bytes)
        apply_proc = _git(["apply", "--binary", str(patch_file)], cwd=cand_repo)
        if apply_proc.returncode != 0:
            err = apply_proc.stderr.decode("utf-8", errors="replace").strip()
            full = any(line.endswith(": No space left on device") for line in err.splitlines())
            return _make_verdict("error" if full else "fail", f"final.patch did not apply: {err}", min_gain)

        # Compared on disk, not through git: a patch's own .gitignore or .gitattributes must not decide what changed.
        trees = []
        for repo, what, outcome in ((base_repo, "BASE", "error"), (cand_repo, "final.patch", "fail")):
            try:
                trees.append(_files(repo))
            except OSError as err:
                if err.errno != errno.ENAMETOOLONG:
                    raise
                return _make_verdict(outcome, f"{what} nests folders too deeply or makes paths too long to check",
                                     min_gain)
        before, after = trees
        changed = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))

        protected_hits = [p for p in changed if pack.is_repo_protected(p)]
        if protected_hits:
            return _make_verdict(
                "fail",
                f"changed protected path(s): {', '.join(protected_hits)}",
                min_gain,
                changed=changed,
            )

        shadows = [p for p in changed if off_limits(pack, p, existing=p in before)]
        if shadows:
            return _make_verdict("fail", f"file(s) Python could load instead of the real code: {', '.join(shadows)}",
                                 min_gain, changed=changed)

        if pack.check_dev is not None:
            dev_copy = tmp_path / "dev-copy"
            shutil.copytree(cand_repo, dev_copy, symlinks=True)
            try:
                rc, _, stderr, timed_out = sandbox.run(
                    pack.check_dev.command,
                    dev_copy,
                    timeout=timeout,
                    hidden_dir=None,
                )
            except SandboxUnavailableError as err:
                return _make_verdict("error", str(err), min_gain, changed=changed)
            finally:
                _remove_tree(dev_copy)

            if timed_out:
                return _make_verdict(
                    "fail",
                    f"dev check timed out after {timeout}s",
                    min_gain,
                    changed=changed,
                )
            if rc != 0:
                detail = stderr.strip().splitlines()[-1] if stderr.strip() else f"exit {rc}"
                return _make_verdict(
                    "fail",
                    f"dev check failed ({detail})",
                    min_gain,
                    changed=changed,
                )

        if not final:
            return _make_verdict("pass", "applies, leaves protected paths alone, dev check passes", min_gain,
                                 changed=changed)

        base_scores: list[float] = []
        cand_scores: list[float] = []
        way, kind = (("shared", sandbox.kind) if pack.check_final.serve is None
                     else ("separate", sandbox.cell_kind))
        ran: dict[str, str] = {}  # how and where the final check ran, claimed only once a run of it has happened
        for idx in range(repeats):
            try:
                b_val, b_err = _run_final_once(pack, base_repo, tmp_path, f"base-{idx}", timeout, sandbox)
            except SandboxUnavailableError as err:
                return _make_verdict("error", str(err), min_gain, changed=changed, **ran)
            ran = {"isolation": way, "sandbox": kind}
            if b_val is None:
                return _make_verdict("error", f"baseline {b_err}", min_gain, changed=changed, **ran)
            base_scores.append(b_val)

            try:
                c_val, c_err = _run_final_once(pack, cand_repo, tmp_path, f"cand-{idx}", timeout, sandbox)
            except SandboxUnavailableError as err:
                return _make_verdict("error", str(err), min_gain, changed=changed, **ran)
            if c_val is None:
                return _make_verdict("fail", f"candidate {c_err}", min_gain, changed=changed, **ran)
            cand_scores.append(c_val)

    base_med = float(statistics.median(base_scores))
    cand_med = float(statistics.median(cand_scores))
    if base_med <= 0:
        return _make_verdict(
            "error",
            f"baseline metric <= 0 ({base_med})",
            min_gain,
            baseline=base_med,
            candidate=cand_med,
            gain=None,
            changed=changed,
            **ran,
        )

    if pack.check_final.direction == "down":
        gain = (base_med - cand_med) / base_med
    else:
        gain = (cand_med - base_med) / base_med

    if min_gain is None:
        passed = gain > 0
        bar_desc = "> 0"
    else:
        passed = gain >= min_gain
        bar_desc = f">= {min_gain}"

    verdict_str = "pass" if passed else "fail"
    reason = f"gain {gain:.4f} ({bar_desc}; base {base_med}, cand {cand_med})"
    return _make_verdict(
        verdict_str,
        reason,
        min_gain,
        baseline=base_med,
        candidate=cand_med,
        gain=gain,
        changed=changed,
        **ran,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Grade task pack lane patches against the hidden final check.")
    parser.add_argument("pack_dir", metavar="PACK_DIR", type=Path, help="Path to the task pack directory")
    parser.add_argument("--results-root", type=Path, default=JOB, help="Directory holding results-<lane> folders")
    parser.add_argument("--ref", type=Path, default=JOB / "ref", help="Directory holding repo.bundle and pack/BASE")
    parser.add_argument("--repeats", type=int, default=3, help="Number of alternating baseline/candidate runs")
    parser.add_argument("--timeout", type=float, default=600, help="Timeout in seconds per command")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.repeats < 1:
        parser.error("--repeats must be >= 1")
    if args.timeout <= 0:
        parser.error("--timeout must be > 0")

    try:
        pack = taskpack.load(args.pack_dir)
    except taskpack.TaskPackError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    if pack.check_final.command == taskpack.WITHHELD:
        print(
            "error: final check command is withheld in this copy; point at the original pack",
            file=sys.stderr,
        )
        return 2

    outcomes: list[tuple[taskpack.Lane, Path, dict, bool]] = []
    for lane in pack.lanes:
        folder = args.results_root / f"results-{lane.name}"
        result, folder_existed = _evaluate_lane(
            pack,
            lane,
            folder,
            args.ref,
            args.repeats,
            args.timeout,
        )
        outcomes.append((lane, folder, result, folder_existed))

    any_folder = any(existed for _, _, _, existed in outcomes)
    for idx, (lane, folder, result, existed) in enumerate(outcomes):
        if existed:
            _write_verdict_file(folder, result)
        elif idx == 0 and not any_folder and not folder.is_symlink():
            folder.mkdir(parents=True, exist_ok=True)
            _write_verdict_file(folder, result)
        print(f"{lane.name}: {result['verdict']} - {result['reason']}")

    verdicts = [result["verdict"] for _, _, result, _ in outcomes]
    if any(v == "pass" for v in verdicts):
        return 0
    if any(v in ("no_work", "error") for v in verdicts):
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
