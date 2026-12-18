"""Shared rolling-window limiter for NIM calls, across threads, processes and segments.

The harness calls acquire() before EVERY router request. State lives in AGENT_RUN_DIR (or AGENT_STATE_DIR) / rate.json.
Default 30 requests per 60 s: the NIM free endpoint allows ~40 RPM and the agent's own session needs headroom.
"""
import fcntl
import json
import os
import time
from pathlib import Path


def acquire(limit=30, window=60.0, state_dir=None, now=time.time, sleep=time.sleep):
    """Blocks until a slot is free. Returns seconds spent waiting."""
    folder = Path(state_dir or os.environ.get("AGENT_RUN_DIR") or os.environ.get("AGENT_STATE_DIR") or ".agent-state")
    folder.mkdir(parents=True, exist_ok=True)
    waited = 0.0
    while True:
        with open(folder / "rate.json", "a+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.seek(0)
            stamps = [t for t in json.loads(handle.read() or "[]") if t > now() - window]
            if len(stamps) < limit:
                stamps.append(now())
                handle.seek(0)
                handle.truncate()
                handle.write(json.dumps(stamps))
                return waited
            pause = stamps[0] + window - now() + 0.05
        sleep(pause)
        waited += pause
