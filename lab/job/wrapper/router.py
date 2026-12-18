"""Direct calls to an OmniRoute /v1/messages endpoint, for a test harness that needs no system prompt or tools around
the request.

    from router import send                      # after sys.path.insert(0, "wrapper")
    reply = send(body, "nvidia/<model id>", timeout=120, extra={...})

- `body` holds max_tokens, messages, system and tools; the model is added here.
- `extra` is merged into the request body unchanged.
- Configuration: OMNIROUTE_URL (default http://localhost:20128) and KEY_FILE (a file holding the router key).
- Every call waits for the shared 20-per-minute limiter first (ratelimit.acquire). The wait is not counted as latency.
- Returns the response JSON plus reply["_router"] = {http_status, latency_s, waited_s}. Raises RouterError on an HTTP
  error, timeout or transport failure (status is None for the last two; `.latency_s` is set).
- Only nvidia/ models (free routes) are accepted. Timeout is capped at 300 s.
- `body["max_tokens"]` is required (ValueError without it). Every call, success or failure, is appended to
  AGENT_RUN_DIR/router-calls.jsonl with the effective max_tokens and timeout: that log is what the compliance audit reads.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ratelimit  # noqa: E402

DEFAULT_URL = "http://localhost:20128"
MAX_TIMEOUT = 300
_key_cache = []


class RouterError(Exception):
    def __init__(self, status, detail, latency_s, waited_s=0.0):
        super().__init__(f"{status or 'no status'}: {detail}")
        self.status, self.detail, self.latency_s, self.waited_s = status, detail, latency_s, waited_s


def _key():
    if not _key_cache:
        path = os.environ.get("KEY_FILE")
        if not path:
            raise ValueError("KEY_FILE is not set: point it at a file holding the router key")
        _key_cache.append(Path(path).read_text().strip())
    return _key_cache[0]


def _log(model, payload, timeout, status, latency):
    folder = Path(os.environ.get("AGENT_RUN_DIR") or os.environ.get("AGENT_STATE_DIR") or ".agent-state")
    folder.mkdir(parents=True, exist_ok=True)
    row = {"ts": time.time(), "model": model, "max_tokens": payload.get("max_tokens"), "timeout_s": timeout,
           "status": status, "latency_s": round(latency, 2)}
    with open(folder / "router-calls.jsonl", "a") as handle:  # O_APPEND writes this small are atomic
        handle.write(json.dumps(row) + "\n")


def send(body, model, timeout=120, extra=None, limit=20):
    try:
        reply = _send(body, model, timeout, extra, limit)
    except RouterError as error:
        _log(model, {**body, **(extra or {})}, min(timeout, MAX_TIMEOUT), error.status, error.latency_s)
        raise
    _log(model, {**body, **(extra or {})}, min(timeout, MAX_TIMEOUT), reply["_router"]["http_status"], reply["_router"]["latency_s"])
    return reply


def _send(body, model, timeout, extra, limit):
    if not model.startswith("nvidia/"):
        raise ValueError(f"{model}: only free nvidia/ models are allowed")
    payload = {**body, "model": model, **(extra or {})}
    if not payload.get("max_tokens"):
        raise ValueError("max_tokens is required on every call")
    timeout = min(timeout, MAX_TIMEOUT)
    request = urllib.request.Request(
        f"{os.environ.get('OMNIROUTE_URL') or DEFAULT_URL}/v1/messages", json.dumps(payload).encode(),
        {"Authorization": f"Bearer {_key()}", "Content-Type": "application/json", "anthropic-version": "2023-06-01"})
    waited = ratelimit.acquire(limit=limit)
    started = time.monotonic()
    # ponytail: urllib's timeout is per socket wait, which for a non-streaming reply is the whole wait for the answer.
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            reply = json.load(response)
            status = response.status
    except urllib.error.HTTPError as error:
        raise RouterError(error.code, error.read()[:300].decode(errors="replace"), time.monotonic() - started, waited) from None
    except (TimeoutError, OSError) as error:
        raise RouterError(None, type(error).__name__, time.monotonic() - started, waited) from None
    except ValueError as error:
        raise RouterError(None, f"bad JSON in reply: {error}", time.monotonic() - started, waited) from None
    reply["_router"] = {"http_status": status, "latency_s": round(time.monotonic() - started, 2), "waited_s": round(waited, 2)}
    return reply
