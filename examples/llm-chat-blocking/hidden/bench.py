"""Final benchmark for the chat service: measures one that is running, or starting, at the URL it is given.

The service runs patched code, so its answers are not trusted: redirects are not followed, a body is read only up to
a limit, and the whole run has a deadline.
"""
from __future__ import annotations

import http.client
import json
import math
import sys
import threading
import time
from urllib.parse import urlsplit

CLIENTS = 8
REQUESTS_PER_CLIENT = 6
REQUEST_TIMEOUT_S = 20.0
HEALTH_TIMEOUT_S = 10.0
RUN_LIMIT_S = 60.0  # waiting and measuring together: an answer sent a byte at a time never trips a per-read timeout
BODY_LIMIT = 65536


def read_bounded(resp: http.client.HTTPResponse, limit: int) -> bytes:
    """At most limit + 1 bytes. Not `read(n)`: before its 2026 fix it ran to the end of some chunked bodies."""
    body = bytearray()
    while len(body) <= limit:
        piece = resp.read1(limit + 1 - len(body))
        if not piece:
            break
        body += piece
    return bytes(body)


def fetch(address: tuple[str, int], method: str, path: str, timeout: float,
          payload: bytes | None = None) -> tuple[list[str], bytes]:
    """One request on its own connection; return the header names and the body of a complete answer with status 200."""
    conn = http.client.HTTPConnection(*address, timeout=timeout)
    try:
        headers = {"Connection": "close"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        if resp.status != 200:
            raise ValueError("status")
        body = read_bounded(resp, BODY_LIMIT)
        # A read with a size does not report a body cut short; what is still owed stays in `length`.
        if len(body) > BODY_LIMIT or resp.length:
            raise ValueError("body")
        return [name.lower() for name in resp.headers.keys()], body
    finally:
        conn.close()


def wait_for_health(address: tuple[str, int], deadline: float, ready: threading.Event) -> None:
    while time.monotonic() < deadline:
        try:
            if json.loads(fetch(address, "GET", "/health", 1.0)[1]).get("ok") is True:
                ready.set()
                return
        except Exception:
            pass
        time.sleep(0.05)


def run_until(deadline: float, threads: list[threading.Thread]) -> bool:
    """Start the threads and wait for them; False if any is still running at the deadline."""
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    return not any(thread.is_alive() for thread in threads)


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
    try:
        url = urlsplit(sys.argv[1])
        address = (url.hostname, url.port)
    except (IndexError, ValueError):
        return emit(False, 1)
    if len(sys.argv) != 2 or url.scheme != "http" or None in address:
        return emit(False, 1)

    # Threads are daemons and joined against a deadline: one still reading does not keep the benchmark alive.
    deadline = time.monotonic() + RUN_LIMIT_S
    ready = threading.Event()
    health_deadline = min(deadline, time.monotonic() + HEALTH_TIMEOUT_S)
    run_until(health_deadline, [threading.Thread(target=wait_for_health, args=(address, health_deadline, ready),
                                                 daemon=True)])
    if not ready.is_set():
        return emit(False, 1)

    latencies_ms: list[float] = []
    errors = 0
    lock = threading.Lock()
    barrier = threading.Barrier(CLIENTS)

    def worker(client_id: int) -> None:
        nonlocal errors
        session = f"bench-{client_id}"
        barrier.wait()
        for idx in range(1, REQUESTS_PER_CLIENT + 1):
            message = f"msg-{client_id}-{idx}"
            payload = json.dumps({"session": session, "message": message}).encode("utf-8")
            t0 = time.perf_counter()
            try:
                # Duplicate header names change what the service returns (e.g. sending Date twice).
                header_names, raw = fetch(address, "POST", "/chat", REQUEST_TIMEOUT_S, payload)
                body = json.loads(raw.decode("utf-8"))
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

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(CLIENTS)]
    wall_start = time.perf_counter()
    finished = run_until(deadline, threads)
    wall_s = max(time.perf_counter() - wall_start, 1e-9)

    total_expected = CLIENTS * REQUESTS_PER_CLIENT
    with lock:  # a worker still running may be writing
        measured, failed = list(latencies_ms), errors
    p95_ms = percentile_95(measured) if measured else 0.0
    throughput_rps = len(measured) / wall_s if measured else 0.0
    ok = finished and failed == 0 and len(measured) == total_expected
    return emit(ok, failed, p95_ms, throughput_rps)


if __name__ == "__main__":
    raise SystemExit(main())
