"""Run long work OUTSIDE your session so it survives the segment ending, and wait for it in one call.

    python3 wrapper/job.py start NAME -- python3 harness/runner.py --stage 2 ...   # detached, returns at once
    python3 wrapper/job.py wait NAME [SECS]   # block until it exits (at most 540 s), then show status. Use this, not polling
    python3 wrapper/job.py status [NAME]      # running/exited + last lines of its log
    python3 wrapper/job.py tail NAME [N]      # last N log lines (default 40)
    python3 wrapper/job.py stop NAME

A job with the same NAME that is still running is not started twice. The wrapper stops every job when the run ends.
Never poll in a loop and never use sleep: start a job, write progress.md, then `wait` once.
Make the job resumable: skip work whose rows already exist in results/.
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

DIR = Path(os.environ.get("AGENT_RUN_DIR") or ".agent-state") / "jobs"


def _meta(name):
    path = DIR / f"{name}.json"
    return json.loads(path.read_text()) if path.exists() else None


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0] != "Z"


def start(name, cmd):
    meta = _meta(name)
    if meta and alive(meta["pid"]):
        return f"{name} already running (pid {meta['pid']})"
    DIR.mkdir(parents=True, exist_ok=True)
    log = open(DIR / f"{name}.log", "a")
    log.write(f"--- started {time.strftime('%H:%M:%S')}: {' '.join(cmd)}\n")
    log.flush()
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    (DIR / f"{name}.json").write_text(json.dumps({"pid": proc.pid, "cmd": cmd, "started": time.time()}))
    return f"{name} started (pid {proc.pid}); check with: python3 wrapper/job.py status {name}"


def tail(name, n=40):
    path = DIR / f"{name}.log"
    return "".join(path.read_text().splitlines(True)[-n:]) if path.exists() else "(no log)"


def status(name):
    meta = _meta(name)
    if not meta:
        return f"{name}: unknown"
    state = "running" if alive(meta["pid"]) else "exited"
    return f"{name}: {state}, {int(time.time() - meta['started'])} s since start\n{tail(name, 8)}"


def wait(name, limit=540):
    meta, end = _meta(name), time.time() + min(limit, 540)
    while meta and alive(meta["pid"]) and time.time() < end:
        time.sleep(1)
    return status(name)


def stop(name):
    meta = _meta(name)
    if not meta or not alive(meta["pid"]):
        return f"{name}: not running"
    os.killpg(meta["pid"], signal.SIGTERM)
    return f"{name}: stopped"


def stop_all(run_dir):
    global DIR
    DIR = Path(run_dir) / "jobs"
    return [stop(p.stem) for p in DIR.glob("*.json")]


def main(argv):
    if len(argv) >= 4 and argv[0] == "start" and argv[2] == "--":
        print(start(argv[1], argv[3:]))
    elif argv[:1] == ["status"]:
        names = argv[1:] or [p.stem for p in DIR.glob("*.json")]
        print("\n".join(status(n) for n in names) or "no jobs")
    elif argv[:1] == ["wait"] and len(argv) >= 2:
        print(wait(argv[1], int(argv[2]) if len(argv) > 2 else 540))
    elif argv[:1] == ["tail"] and len(argv) >= 2:
        print(tail(argv[1], int(argv[2]) if len(argv) > 2 else 40))
    elif argv[:1] == ["stop"] and len(argv) == 2:
        print(stop(argv[1]))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
