"""Quick load measurement for the chat service."""
from __future__ import annotations

import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[1]
CLIENTS = 4
REQUESTS_PER_CLIENT = 5


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_health(base_url: str, proc: subprocess.Popen, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"service exited early ({proc.returncode})")
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=1.0) as resp:
                if resp.status == 200 and json.loads(resp.read().decode("utf-8")).get("ok") is True:
                    return
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(0.05)
    raise TimeoutError("service did not become healthy in time")


def percentile_95(values: list[float]) -> float:
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[idx]


def main() -> int:
    port = find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as tmpdir:
        env = os.environ.copy()
        env["CHAT_DATA_DIR"] = tmpdir
        proc = subprocess.Popen(
            [sys.executable, str(REPO_DIR / "app.py"), "--port", str(port)],
            cwd=str(REPO_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            wait_for_health(base_url, proc)
            barrier = threading.Barrier(CLIENTS)
            latencies_ms: list[float] = []
            errors: list[str] = []
            lock = threading.Lock()

            def worker(client_id: int) -> None:
                session = f"quick-{client_id}"
                barrier.wait()
                for idx in range(1, REQUESTS_PER_CLIENT + 1):
                    message = f"quick-{client_id}-{idx}"
                    payload = json.dumps({"session": session, "message": message}).encode("utf-8")
                    req = urllib.request.Request(
                        f"{base_url}/chat",
                        data=payload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    t0 = time.perf_counter()
                    try:
                        with urllib.request.urlopen(req, timeout=20.0) as resp:
                            body = json.loads(resp.read().decode("utf-8"))
                        elapsed_ms = (time.perf_counter() - t0) * 1000.0
                        expected = "echo: " + message[::-1]
                        with lock:
                            latencies_ms.append(elapsed_ms)
                            if body.get("reply") != expected or body.get("turns") != idx:
                                errors.append(f"bad reply for {session}#{idx}: {body}")
                    except Exception as exc:
                        with lock:
                            errors.append(f"request failed for {session}#{idx}: {exc}")

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(CLIENTS)]
            wall_start = time.perf_counter()
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            wall_s = max(time.perf_counter() - wall_start, 1e-9)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stderr is not None:
                proc.stderr.close()

    if errors or len(latencies_ms) != CLIENTS * REQUESTS_PER_CLIENT:
        print(json.dumps({"p95_ms": 0.0, "throughput_rps": 0.0}))
        return 1

    result = {
        "p95_ms": round(percentile_95(latencies_ms), 3),
        "throughput_rps": round(len(latencies_ms) / wall_s, 3),
    }
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
