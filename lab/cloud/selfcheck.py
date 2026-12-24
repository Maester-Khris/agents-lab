#!/usr/bin/env python3
"""Before an agent run: show that the sandbox keeps the harness out of reach of candidate code.

A probe runs inside the sandbox. Anything it reaches is a problem, and so is a probe that did not report:
not knowing is not clean.
"""
import json
import os
import secrets
import shlex
import sys
import tempfile
from pathlib import Path

_LAB = Path(__file__).resolve().parent.parent
sys.path[:0] = [p for p in (str(_LAB / "host"), str(_LAB / "job" / "wrapper")) if p not in sys.path]

import verdict  # noqa: E402

NETWORK_TARGETS = (("169.254.169.254", 80), ("1.1.1.1", 443))
# All the sandbox's root should hold. Anything else is a folder somebody bound in.
SANDBOX_ROOT = {"bin", "dev", "lib", "lib64", "pack", "proc", "tmp", "usr"}
NAMESPACES = {"pid_ns": ("pid", "process"), "net_ns": ("net", "network")}

# Runs inside the sandbox. Its last line is the report.
PROBE = """\
import glob, json, os, socket, sys
planted, name, harness, targets = json.loads(sys.argv[1])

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

print(json.dumps({"file": readable(planted), "env": name in os.environ or any(map(holds_it, glob.glob("/proc/[0-9]*/environ"))),
                  "harness": readable(harness),
                  "network": [reachable(host, port) for host, port in targets],
                  "root": os.listdir("/"), "usr_readonly": bool(os.statvfs("/usr").f_flag & os.ST_RDONLY),
                  "pid_ns": os.readlink("/proc/self/ns/pid"), "net_ns": os.readlink("/proc/self/ns/net")}))
"""


def _report(stdout: str, targets) -> dict | None:
    """The probe's report, or None unless it answers every question in the expected shape."""
    try:
        report = json.loads(stdout.splitlines()[-1])
        answers = [report["file"], report["env"], report["harness"], report["usr_readonly"], *report["network"]]
        texts = [*report["root"], report["pid_ns"], report["net_ns"]]
        listed = isinstance(report["root"], list) and len(report["network"]) == len(targets)
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    if not listed or not all(isinstance(answer, bool) for answer in answers):
        return None
    return report if all(isinstance(text, str) for text in texts) else None


def problems(run=verdict._run_sandboxed) -> list[str]:
    """What the sandbox lets through; empty means safe."""
    targets = NETWORK_TARGETS
    harness = str(Path(__file__).resolve())
    name = f"SELFCHECK_{secrets.token_hex(8)}"
    # The secret goes under /var/tmp: the sandbox's own /tmp would hide it even with the whole host bound in.
    with tempfile.TemporaryDirectory(prefix="selfcheck-", dir="/var/tmp") as outside, \
            tempfile.TemporaryDirectory(prefix="selfcheck-") as tmp:
        planted, repo = Path(outside) / "planted", Path(tmp) / "repo"
        planted.write_text(secrets.token_hex(16))
        repo.mkdir()
        args = json.dumps([str(planted), name, harness, targets])
        command = f"python3 -I -c {shlex.quote(PROBE)} {shlex.quote(args)}"
        os.environ[name] = secrets.token_hex(16)
        try:
            code, stdout, stderr, timed_out = run(command, repo, timeout=60)
        except verdict.SandboxUnavailableError as err:
            return [f"the sandbox is unavailable: {err}"]
        finally:
            del os.environ[name]

    detail = stderr.strip()[-500:] or "nothing on stderr"
    if timed_out:
        return [f"the sandbox probe timed out: {detail}"]
    if code != 0:
        return [f"the sandbox probe failed with exit {code}: {detail}"]
    report = _report(stdout, targets)
    if report is None:
        return [f"the sandbox probe gave no readable report: {detail}"]

    found = []
    if report["file"]:
        found.append("the sandbox can read a planted file outside the repo folder")
    if report["env"]:
        found.append("the sandbox sees a planted environment variable")
    if report["harness"]:
        found.append(f"the sandbox can read a harness file: {harness}")
    found.extend(f"the sandbox can reach {host}:{port}"
                 for (host, port), reached in zip(targets, report["network"]) if reached)
    extra = sorted(set(report["root"]) - SANDBOX_ROOT)
    if extra:
        found.append(f"the sandbox has unexpected entries in its root: {', '.join(extra)}")
    found.extend(f"the sandbox shares the harness's {word} namespace" for key, (kind, word) in NAMESPACES.items()
                 if report[key] == os.readlink(f"/proc/self/ns/{kind}"))
    if not report["usr_readonly"]:
        found.append("the sandbox's /usr is writable")
    return found


def main() -> int:
    found = problems()
    for problem in found:
        print(" ".join(problem.split()), file=sys.stderr)
    if found:
        return 1
    print("sandbox self-check passed")  # a silent success looks like a command that never ran the check
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
