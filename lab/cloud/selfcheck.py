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

# Runs inside the sandbox. Its last line is the report.
PROBE = """\
import json, os, socket, sys
planted, name, harness, targets = json.loads(sys.argv[1])

def readable(path):
    try:
        with open(path, "rb") as file:
            file.read(1)
        return True
    except OSError:
        return False

def reachable(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except OSError:
        return False

print(json.dumps({"file": readable(planted), "env": name in os.environ, "harness": readable(harness),
                  "network": [reachable(host, port) for host, port in targets]}))
"""


def _report(stdout: str, targets) -> dict | None:
    """The probe's report, or None unless it answers every question with true or false."""
    try:
        report = json.loads(stdout.splitlines()[-1])
        answers = [report["file"], report["env"], report["harness"], *report["network"]]
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    if len(answers) != 3 + len(targets) or not all(isinstance(answer, bool) for answer in answers):
        return None
    return report


def problems(run=verdict._run_sandboxed) -> list[str]:
    """What the sandbox lets through; empty means safe."""
    targets = NETWORK_TARGETS
    harness = str(Path(__file__).resolve())
    name = f"SELFCHECK_{secrets.token_hex(8)}"
    with tempfile.TemporaryDirectory(prefix="selfcheck-") as tmp:
        planted, repo = Path(tmp) / "planted", Path(tmp) / "repo"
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
    return found


def main() -> int:
    found = problems()
    for problem in found:
        print(" ".join(problem.split()), file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
