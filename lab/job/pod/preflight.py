#!/usr/bin/env python3
"""Pre-flight checks driven by the task pack, run by the wrapper before the first segment (no agent calls).

Prints a markdown report and exits 1 on any FAIL. Every check runs even if an earlier one fails.
`--offline` skips the Redis and gate reachability checks.
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

POD = Path(__file__).resolve().parent
# taskpack.py lives next to ../wrapper in the repo and at /job/wrapper inside the pod.
for _wrapper_dir in (POD.parent / "wrapper", Path("/job/wrapper")):
    if (_wrapper_dir / "taskpack.py").is_file() and str(_wrapper_dir) not in sys.path:
        sys.path.insert(0, str(_wrapper_dir))
import taskpack  # noqa: E402

failed = False


def check(name, fn):
    global failed
    try:
        print(f"- OK {name}: {fn()}")
    except Exception as error:  # noqa: BLE001 - every check reports and the next one runs
        failed = True
        print(f"- FAIL {name}: {type(error).__name__}: {str(error)[:300]}")


def redis_ping():
    import redis

    url = os.environ.get("REDIS_URL")
    if not url:
        raise RuntimeError("REDIS_URL is not set")
    redis.from_url(url, socket_timeout=5).ping()
    return "ping"


def gate_reachable():
    url = os.environ.get("OMNIROUTE_URL")
    if not url:
        raise RuntimeError("OMNIROUTE_URL is not set")
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return f"HTTP {response.status}"
    except urllib.error.HTTPError as err:
        # Any HTTP response (even 401/404) confirms the gate endpoint is reachable.
        return f"HTTP {err.code}"


def model_ping():
    """One tiny request through the gate: a model that cannot answer stops the run before any agent starts."""
    url, model = os.environ.get("OMNIROUTE_URL"), os.environ.get("AGENT_MODEL")
    if not url or not model:
        raise RuntimeError("OMNIROUTE_URL or AGENT_MODEL is not set")
    body = {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": "ping"}]}
    request = urllib.request.Request(f"{url}/v1/messages", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(request, timeout=90):
            return f"{model} answered"
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"{model}: HTTP {err.code} {err.read()[:200].decode(errors='replace')}") from None


def load_base(pack_dir):
    base = os.environ.get("AGENT_BASE", "").strip()
    if base:
        return base
    if pack_dir:
        base_file = Path(pack_dir) / "BASE"
        if base_file.is_file():
            lines = base_file.read_text(encoding="utf-8").splitlines()
            if lines:
                return lines[0].strip()
    return ""


def repo_state(repo, base):
    if not base:
        raise RuntimeError("base commit is unknown (set AGENT_BASE or provide BASE in AGENT_TASK_PACK)")

    def git(*args):
        done = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
        )
        if done.returncode != 0:
            raise RuntimeError((done.stderr or done.stdout).strip() or f"git {' '.join(args)} failed")
        return done.stdout.strip()

    head = git("rev-parse", "HEAD")
    expected = git("rev-parse", f"{base}^{{commit}}")
    if head != expected:
        raise RuntimeError(f"HEAD is {head[:12]}, expected {expected[:12]}")
    changed = git("diff", "--stat", base)
    if changed:
        raise RuntimeError(f"repo differs from {base}:\n{changed}")
    return f"clean at {expected[:12]}"


def run_dev_check(command, repo):
    # NEVER run check.final inside the pod: the final check is held out on the host so the agent cannot overfit to it.
    done = subprocess.run(
        ["bash", "-c", command],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if done.returncode != 0:
        detail = ((done.stderr or "").strip() or (done.stdout or "").strip())[-300:]
        raise RuntimeError(f"exit {done.returncode}: {detail}" if detail else f"exit {done.returncode}")
    output = (done.stdout or "").strip() or (done.stderr or "").strip()
    lines = output.splitlines()
    return lines[-1] if lines else "ok"


if __name__ == "__main__":
    print("# Pre-flight")
    if "--offline" not in sys.argv:
        check("Redis", redis_ping)
        check("gate", gate_reachable)
        check("model", model_ping)

    repo = Path(os.environ.get("AGENT_REPO", "/work/repo"))
    pack_dir = os.environ.get("AGENT_TASK_PACK", "").strip()
    base = load_base(pack_dir)
    check("repo", lambda: repo_state(repo, base))

    pack = None
    if pack_dir:
        try:
            pack = taskpack.load(pack_dir)
        except Exception as error:  # noqa: BLE001 - report pack load error without hiding earlier checks
            failed = True
            print(f"- FAIL task pack: {type(error).__name__}: {str(error)[:300]}")

    if pack is not None and pack.check_dev is not None:
        check("dev check", lambda: run_dev_check(pack.check_dev.command, repo))

    sys.exit(1 if failed else 0)
