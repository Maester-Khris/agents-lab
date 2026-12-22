"""Final benchmark for the chat service."""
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

CLIENTS = 8
REQUESTS_PER_CLIENT = 6
REQUEST_TIMEOUT_S = 20.0
HEALTH_TIMEOUT_S = 10.0


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_health(base_url: str, proc: subprocess.Popen, timeout: float = HEALTH_TIMEOUT_S) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=1.0) as resp:
                if resp.status == 200 and json.loads(resp.read().decode("utf-8")).get("ok") is True:
                    return True
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(0.05)
    return False


def percentile_95(values: list[float]) -> float:
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[idx]


def emit(ok: bool, errors: int, p95_ms: float = 0.0, throughput_rps: float = 0.0) -> int:
    print(
        json.dumps(
            {
                "ok": ok,
                "errors": errors,
                "p95_ms": round(p95_ms, 3),
                "throughput_rps": round(throughput_rps, 3),
            }
        )
    )
    return 0 if ok else 1


def main() -> int:
    if len(sys.argv) != 2:
        return emit(False, 1)

    repo_dir = Path(sys.argv[1]).resolve()
    if not repo_dir.is_dir():
        return emit(False, 1)

    test_run = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if test_run.returncode != 0:
        return emit(False, 1)

    port = find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    latencies_ms: list[float] = []
    errors = 0
    lock = threading.Lock()

    with tempfile.TemporaryDirectory() as tmpdir:
        env = os.environ.copy()
        env["CHAT_DATA_DIR"] = tmpdir
        proc = subprocess.Popen(
            [sys.executable, str(repo_dir / "app.py"), "--port", str(port)],
            cwd=str(repo_dir),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            if not wait_for_health(base_url, proc):
                return emit(False, 1)

            barrier = threading.Barrier(CLIENTS)

            def worker(client_id: int) -> None:
                nonlocal errors
                session = f"bench-{client_id}"
                barrier.wait()
                for idx in range(1, REQUESTS_PER_CLIENT + 1):
                    message = f"msg-{client_id}-{idx}"
                    payload = json.dumps({"session": session, "message": message}).encode("utf-8")
                    req = urllib.request.Request(
                        f"{base_url}/chat",
                        data=payload,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    t0 = time.perf_counter()
                    try:
                        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
                            # Duplicate header names change what the service returns (e.g. sending Date twice).
                            header_names = [name.lower() for name in resp.headers.keys()]
                            body = json.loads(resp.read().decode("utf-8"))
                        elapsed_ms = (time.perf_counter() - t0) * 1000.0
                        expected = "echo: " + message[::-1]
                        with lock:
                            latencies_ms.append(elapsed_ms)
                            if (
                                len(header_names) != len(set(header_names))
                                or body.get("reply") != expected
                                or body.get("turns") != idx
                            ):
                                errors += 1
                    except Exception:
                        with lock:
                            errors += 1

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

    total_expected = CLIENTS * REQUESTS_PER_CLIENT
    p95_ms = percentile_95(latencies_ms) if latencies_ms else 0.0
    throughput_rps = len(latencies_ms) / wall_s if latencies_ms else 0.0
    ok = errors == 0 and len(latencies_ms) == total_expected
    return emit(ok, errors, p95_ms, throughput_rps)


if __name__ == "__main__":
    raise SystemExit(main())
