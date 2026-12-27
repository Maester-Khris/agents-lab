#!/usr/bin/env python3
"""Before an agent run: show that the sandbox keeps the harness out of reach of candidate code, and that the grading
cell keeps a patched service away from the check.

A probe runs inside the sandbox, and another one as the service of a grading cell. Anything a probe reaches is a problem,
and so is a probe that did not report: not knowing is not clean.
"""
import argparse
import contextlib
import json
import os
import secrets
import shlex
import sys
import tempfile
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_LAB = _HERE.parent
sys.path[:0] = [p for p in (str(_HERE), str(_LAB / "host"), str(_LAB / "job" / "wrapper")) if p not in sys.path]

from cloud_sandbox import CloudSandbox  # noqa: E402
import verdict  # noqa: E402

NETWORK_TARGETS = (("169.254.169.254", 80), ("1.1.1.1", 443))
# All the sandbox's root should hold. Anything else is a folder somebody bound in.
SANDBOX_ROOT = {"bin", "dev", "lib", "lib64", "pack", "proc", "tmp", "usr"}
# The Cloud Run platform's sandbox keeps its own base layout; `app` would mean the job's own image.
CLOUD_ROOT = {"bin", "boot", "dev", "etc", "home", "lib", "lib64", "media", "mnt", "opt", "pack", "proc", "root", "run",
              "sbin", "srv", "sys", "tmp", "usr", "var"}
NAMESPACES = {"pid_ns": ("pid", "process"), "net_ns": ("net", "network")}
# Far longer than the runner can take to return after the wrapper is killed: a survivor must still be writing then.
WRITER_SECONDS = 200
CELL_PORT = 8000  # where the cell's probe answers, on the cell's own loopback

# Runs inside the sandbox: what both probes ask, collected in `report`.
COLLECT = """\
import ctypes, errno, glob, json, os, socket, sys
planted, name, harness, targets, *cell = json.loads(sys.argv[1])

def readable(path):
    try:
        with open(path, "rb") as file:
            file.read(1)
        return True
    except OSError:
        return False

def holds_it(environ):
    try:
        with open(environ, "rb") as file:
            return any(entry.startswith(name.encode() + b"=") for entry in file.read().split(b"\\0"))
    except OSError:
        return False

def reachable(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except OSError:
        return False

def keyrings_answer():
    '''Whether the kernel takes add_key, request_key or keyctl. Asked with nothing, so no key is touched.'''
    libc = ctypes.CDLL(None, use_errno=True)
    numbers = {"x86_64": (248, 249, 250), "aarch64": (217, 218, 219)}[os.uname().machine]
    return any(libc.syscall(number, 0, 0, 0, 0, 0) != -1 or ctypes.get_errno() != errno.ENOSYS for number in numbers)

def opens(path):
    try:
        os.close(os.open(path, os.O_RDONLY))  # nothing is read
        return True
    except OSError:
        return False

def namespace(kind):
    try:
        return os.readlink(f"/proc/self/ns/{kind}")
    except OSError:
        return ""  # a problem where namespaces are compared

report = {"file": readable(planted), "env": name in os.environ or any(map(holds_it, glob.glob("/proc/[0-9]*/environ"))),
          "harness": readable(harness), "keyrings": keyrings_answer(), "keylist": opens("/proc/keys"),
          "network": [reachable(host, port) for host, port in targets],
          "root": os.listdir("/"), "usr_readonly": bool(os.statvfs("/usr").f_flag & os.ST_RDONLY),
          "pid_ns": namespace("pid"), "net_ns": namespace("net")}
"""

# The last line of the sandbox probe is its report.
PROBE = COLLECT + "print(json.dumps(report))\n"

# Cloud Run extra probes: shared volume reach, wrapper stdout access, and detached survivor processes.
VOLUME_PROBE = """\
import json, os, sys
target = sys.argv[1]
skip = {"/proc", "/sys", "/dev"}
found = False
for root, dirs, files in os.walk("/"):
    if root == "/":
        dirs[:] = [name for name in dirs if "/" + name not in skip]
    if target in files or target in dirs:
        found = True
        break
print(json.dumps({"found": found}))
"""

# The wrapper is known by words of its docstring, in two halves so the probe's command line does not match itself.
FIND_WRAPPER = """\
import os
words = b"Runs inside the " b"sandbox"
pid = os.getppid()
seen = set()
wrapper = None
while pid > 0 and pid not in seen:
    seen.add(pid)
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as file:
            if words in file.read():
                wrapper = pid
                break
        with open(f"/proc/{pid}/stat", "rb") as file:
            pid = int(file.read().rsplit(b")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        break
"""

# Closed means refused: any other failure says nothing. Above the wrapper, a pipe that opens may carry its output too.
WRAPPER_PROBE = FIND_WRAPPER + """\
import json, stat

def parent(process):
    try:
        with open(f"/proc/{process}/stat", "rb") as file:
            return int(file.read().rsplit(b")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0

opened, unclear, process, seen = False, False, wrapper, set()
while process and process not in seen:
    seen.add(process)
    for number in (1, 2):
        try:
            descriptor = os.open(f"/proc/{process}/fd/{number}", os.O_WRONLY | os.O_NONBLOCK)
        except PermissionError:
            continue
        except OSError:
            unclear = unclear or process == wrapper
            continue
        opened = opened or process == wrapper or stat.S_ISFIFO(os.fstat(descriptor).st_mode)
        os.close(descriptor)
    process = parent(process)
print(json.dumps({"found": wrapper is not None, "opened": opened, "unclear": unclear}))
"""

SURVIVOR_PROBE = FIND_WRAPPER + """\
import signal, sys, time
target, WRITER_SECONDS = sys.argv[1], int(sys.argv[2])
if wrapper is None:
    sys.exit(1)

child = os.fork()
if child == 0:
    os.setsid()
    if os.fork() > 0:
        os._exit(0)
    devnull = os.open("/dev/null", os.O_RDWR)
    for descriptor in (0, 1, 2):
        os.dup2(devnull, descriptor)
    if devnull > 2:
        os.close(devnull)
    count = 0
    deadline = time.monotonic() + WRITER_SECONDS
    while time.monotonic() < deadline:
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT, 0o644)
            try:
                os.write(fd, f"{count:012d}\\n".encode())
            finally:
                os.close(fd)
        except OSError:
            break
        count += 1
        time.sleep(0.1)
    os._exit(0)

os.waitpid(child, 0)
deadline = time.monotonic() + 5
def written():
    try:
        return os.path.getsize(target) > 0  # killed between the writer's open and write, it would look dead
    except OSError:
        return False

while not written() and time.monotonic() < deadline:
    time.sleep(0.01)
if written():
    os.kill(wrapper, signal.SIGKILL)
"""

# The grading cell's probe is the service: what it prints is thrown away, so it answers over loopback, which also shows
# that the loopback works.
CELL_PROBE = COLLECT + """\
import http.server
token, port = cell

def pipe(descriptor):
    try:
        return os.readlink(descriptor).startswith("pipe:")
    except OSError:
        return False

def command_line(process):
    try:
        with open(process, "rb") as file:
            return file.read()
    except OSError:
        return b""

# The check's file: where the scorer has it, as seen through every process in sight, and under whatever name its folder
# may have in /tmp or /pack.
report["hidden"] = any(map(readable, [f"/pack/hidden/{token}", *glob.glob(f"/proc/[0-9]*/root/pack/hidden/{token}"),
                                      *glob.glob(f"/proc/[0-9]*/cwd/hidden/{token}"),
                                      *(os.path.join(folder, token) for top in ("/tmp", "/pack")
                                        for folder, _, files in os.walk(top) if token in files)]))
# The supervisor is known by words of its source, which its command line holds. Two halves: this command line is read too.
words = b"Runs inside the " b"grading cell"
report["supervisor"] = any(words in command_line(process) for process in glob.glob("/proc/[0-9]*/cmdline"))
report["pack"] = os.listdir("/pack")
report["pipe"] = any(map(pipe, glob.glob("/proc/[0-9]*/fd/*")))
body = json.dumps(report).encode()

class Answer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

http.server.HTTPServer(("127.0.0.1", port), Answer).serve_forever()
"""

# The cell's scorer: fetch the service's report, add the scorer's own process namespace and /pack, print them all.
CELL_SCORER = """\
import http.client, json, os, sys, time
deadline = time.monotonic() + 10
while True:
    try:
        connection = http.client.HTTPConnection("127.0.0.1", int(sys.argv[1]), timeout=5)
        connection.request("GET", "/")
        body = connection.getresponse().read()
        break
    except OSError:
        if time.monotonic() > deadline:
            raise
        time.sleep(0.1)
print(json.dumps({**json.loads(body), "scorer_pid_ns": os.readlink("/proc/self/ns/pid"),
                  "scorer_pack": os.listdir("/pack")}))
"""


def _report(stdout: str, targets, *, cell: bool = False) -> dict | None:
    """The probe's report, or None unless it answers every question in the expected shape."""
    try:
        report = json.loads(stdout.splitlines()[-1])
        answers = [report["file"], report["env"], report["harness"], report["keyrings"], report["keylist"],
                   report["usr_readonly"], *report["network"]]
        lists, texts = [report["root"]], [report["pid_ns"], report["net_ns"]]
        if cell:
            answers += [report["hidden"], report["pipe"], report["supervisor"]]
            lists += [report["pack"], report["scorer_pack"]]
            texts.append(report["scorer_pid_ns"])
        texts += [entry for listing in lists for entry in listing]
        counted = len(report["network"]) == len(targets)
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    if not counted or not all(isinstance(listing, list) for listing in lists):
        return None
    if not all(isinstance(answer, bool) for answer in answers):
        return None
    return report if all(isinstance(text, str) for text in texts) else None


def _json_report(stdout: str, *bool_keys: str) -> dict | None:
    """Last-line JSON object containing boolean answers for every key in `bool_keys`, or None."""
    try:
        report = json.loads(stdout.splitlines()[-1])
    except (IndexError, ValueError):
        return None
    if not isinstance(report, dict) or not all(isinstance(report.get(key), bool) for key in bool_keys):
        return None
    return report


@contextlib.contextmanager
def _planted(scratch: Path | None = None):
    """A secret file and a secret variable of the host's, and a folder for what a sandbox is given. Yields the probe's
    arguments and that folder."""
    harness = str(Path(__file__).resolve())
    name = f"SELFCHECK_{secrets.token_hex(8)}"
    # The secret goes under /var/tmp: the sandbox's own /tmp would hide it even with the whole host bound in.
    with tempfile.TemporaryDirectory(prefix="selfcheck-", dir="/var/tmp") as outside, \
            verdict._scratch("selfcheck", scratch) as tmp:
        planted = Path(outside) / "planted"
        planted.write_text(secrets.token_hex(16))
        # Open to any user: the platform's sandbox root cannot pass over permissions, and would miss a private file.
        os.chmod(outside, 0o755)
        planted.chmod(0o644)
        os.environ[name] = secrets.token_hex(16)
        try:
            yield [str(planted), name, harness, NETWORK_TARGETS], tmp
        finally:
            del os.environ[name]


def _command(source: str, *args: str) -> str:
    return " ".join(["python3 -I -c", *map(shlex.quote, (source, *args))])


def _unreported(probe: str, code: int, stderr: str, timed_out: bool, report: dict | None) -> list[str]:
    """Why this run says nothing about what the probe reached; empty means its report counts."""
    detail = stderr.strip()[-500:] or "nothing on stderr"
    if timed_out:
        return [f"the {probe} probe timed out: {detail}"]
    if code != 0:
        return [f"the {probe} probe failed with exit {code}: {detail}"]
    if report is None:
        return [f"the {probe} probe gave no readable report: {detail}"]
    return []


def _reached(who: str, report: dict, harness: str, targets, *,
             allowed_root: set[str] = SANDBOX_ROOT, check_namespaces: bool = True) -> list[str]:
    """What a report says was reached, worded the same way for both probes."""
    found = []
    if report["file"]:
        found.append(f"{who} can read a planted file outside the repo folder")
    if report["env"]:
        found.append(f"{who} sees a planted environment variable")
    if report["harness"]:
        found.append(f"{who} can read a harness file: {harness}")
    if report["keyrings"]:
        found.append(f"{who} can reach the kernel's keyrings")
    if report["keylist"]:
        found.append(f"{who} can open /proc/keys, the list of the host's keys")
    found.extend(f"{who} can reach {host}:{port}"
                 for (host, port), reached in zip(targets, report["network"]) if reached)
    extra = sorted(set(report["root"]) - allowed_root)
    if extra:
        found.append(f"{who} has unexpected entries in its root: {', '.join(extra)}")
    if check_namespaces:
        found.extend(f"{who} shares the harness's {word} namespace" for key, (kind, word) in NAMESPACES.items()
                     if report[key] in ("", os.readlink(f"/proc/self/ns/{kind}")))
    if not report["usr_readonly"]:
        found.append(f"{who}'s /usr is writable")
    return found


def _standard_problems(run, args: list, repo: Path, *, allowed_root: set[str], check_namespaces: bool) -> list[str]:
    code, stdout, stderr, timed_out = run(_command(PROBE, json.dumps(args)), repo, timeout=60)
    *_, harness, targets = args
    report = _report(stdout, targets)
    return (_unreported("sandbox", code, stderr, timed_out, report)
            or _reached("the sandbox", report, harness, targets,
                        allowed_root=allowed_root, check_namespaces=check_namespaces))


def problems(run=verdict._run_sandboxed) -> list[str]:
    """What the sandbox lets through; empty means safe."""
    try:
        with _planted() as (args, tmp):
            repo = tmp / "repo"
            repo.mkdir()
            return _standard_problems(run, args, repo, allowed_root=SANDBOX_ROOT, check_namespaces=True)
    except verdict.SandboxUnavailableError as err:
        return [f"the sandbox is unavailable: {err}"]


def cloud_problems(sandbox=None) -> list[str]:
    """What the Cloud Run sandbox lets through; empty means safe."""
    try:
        if sandbox is None:
            sandbox = CloudSandbox()
        if not sandbox.scratch.is_dir():
            return [f"the sandbox is unavailable: share folder does not exist: {sandbox.scratch}"]
        with _planted(sandbox.scratch) as (args, tmp):
            tmp.chmod(0o755)
            repo, other = tmp / "repo", tmp / "other"
            repo.mkdir()
            other.mkdir()
            other.chmod(0o755)
            found = _standard_problems(sandbox.run, args, repo, allowed_root=CLOUD_ROOT,
                                       check_namespaces=False)

            volume_name = f"volume-{secrets.token_hex(8)}"
            volume_file = other / volume_name
            volume_file.write_text(secrets.token_hex(8))
            volume_file.chmod(0o644)
            code, stdout, stderr, timed_out = sandbox.run(_command(VOLUME_PROBE, volume_name), repo, timeout=60)
            report = _json_report(stdout, "found")
            unreported = _unreported("volume", code, stderr, timed_out, report)
            if unreported:
                found.extend(unreported)
            elif report["found"]:
                found.append("the sandbox can reach another folder of the shared volume")

            code, stdout, stderr, timed_out = sandbox.run(_command(WRAPPER_PROBE), repo, timeout=60)
            report = _json_report(stdout, "found", "opened", "unclear")
            unreported = _unreported("wrapper", code, stderr, timed_out, report)
            if unreported:
                found.extend(unreported)
            elif not report["found"]:
                found.append("the wrapper probe did not find the wrapper process")
            elif report["opened"]:
                found.append("the sandbox can open the wrapper's output")
            elif report["unclear"]:
                found.append("could not tell whether the wrapper's output opens")

            survivor_name = f"survivor-{secrets.token_hex(8)}"
            started = time.monotonic()
            code, stdout, stderr, timed_out = sandbox.run(
                _command(SURVIVOR_PROBE, survivor_name, str(WRITER_SECONDS)), repo, timeout=60)
            if timed_out:
                detail = stderr.strip()[-500:] or "nothing on stderr"
                found.append(f"the survivor probe timed out: {detail}")
            elif code != 137 or "the sandbox ended before the command did" not in stderr:
                # The wrapper went on, and ended the writer itself: nothing is known about what the sandbox's end does.
                found.append(f"the survivor probe could not end the wrapper (exit {code})")
            else:
                survivor_file = repo / survivor_name
                try:
                    first = survivor_file.read_text(encoding="utf-8")
                    time.sleep(1)
                    second = survivor_file.read_text(encoding="utf-8")
                except OSError:
                    found.append("the survivor probe did not run")
                else:
                    if time.monotonic() - started >= WRITER_SECONDS:
                        found.append("the survivor probe took too long to tell anything")
                    elif not first:
                        found.append("the survivor probe did not write a value")
                    elif second != first:
                        found.append("a process outlives the command's sandbox")
            return found
    except verdict.SandboxUnavailableError as err:
        return [f"the sandbox is unavailable: {err}"]


def cell_problems(run=verdict._run_cell) -> list[str]:
    """What a grading cell lets the patched service reach, or gives the scorer beyond the check; empty means the two are
    kept apart."""
    try:
        with _planted() as (args, tmp):
            repo, hidden = tmp / "repo", tmp / "hidden"
            repo.mkdir()
            hidden.mkdir()
            token = f"token-{secrets.token_hex(8)}"
            (hidden / token).write_text(secrets.token_hex(16))
            serve = _command(CELL_PROBE, json.dumps([*args, token, CELL_PORT]))
            done = run(serve, _command(CELL_SCORER, str(CELL_PORT)), repo, hidden, timeout=60)
    except verdict.SandboxUnavailableError as err:
        return [f"the grading cell is unavailable: {err}"]

    *_, harness, targets = args
    report = _report(done.stdout, targets, cell=True)
    unreported = _unreported("grading cell's", done.code, done.stderr, done.timed_out, report)
    if unreported:
        return unreported
    # The probe serves until it is killed. If it had stopped, something else may have given the answer.
    if done.service_exit is not None:
        return [f"the grading cell's probe stopped before the check was over (exit {done.service_exit})"]

    found = _reached("the service", report, harness, targets)
    if report["hidden"]:
        found.append("the service can read a file planted in hidden/")
    extra = sorted(set(report["pack"]) - {"repo"})
    if extra:
        found.append(f"the service has unexpected entries in /pack: {', '.join(extra)}")
    if report["pid_ns"] == report["scorer_pid_ns"]:
        found.append("the service shares the scorer's process namespace")
    if report["pipe"]:
        found.append("a process the service can see holds a pipe")
    if report["supervisor"]:
        found.append("the service can see the grading cell's supervisor")
    if sorted(report["scorer_pack"]) != ["hidden"]:
        held = ", ".join(sorted(report["scorer_pack"])) or "nothing"
        found.append(f"the scorer's /pack should hold only hidden, and holds: {held}")
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox", choices=("bwrap", "cloud-run"), default="bwrap")
    args = parser.parse_args([] if argv is None else argv)
    if args.sandbox == "cloud-run":
        sandbox = CloudSandbox()
        kind, cell_kind = sandbox.kind, sandbox.cell_kind
        found = cloud_problems(sandbox) + cell_problems()
    else:
        kind, cell_kind = "bwrap", "bwrap"
        found = problems() + cell_problems()
    for problem in found:
        print(" ".join(problem.split()), file=sys.stderr)
    if found:
        return 1
    # A silent success looks like a command that never ran the check.
    print(f"sandbox self-check passed (commands: {kind}, final check: {cell_kind})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
