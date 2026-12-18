"""Direct calls to the OmniRoute /v1/messages endpoint, for the harness. This is the ONLY transport to use for probes:
never run `claude` or `omniroute-claude` per request (they add their own system prompt and tools and skew every number).

    from router import send                      # after sys.path.insert(0, "wrapper")
    reply = send(body, "nvidia/nvidia/nemotron-3-ultra-550b-a55b", timeout=120, extra={...})

- `body` is what graders.probes.drive() builds (max_tokens, messages, system, tools); model is added here.
- `extra` is merged into the request body unchanged: use it to try reasoning controls (thinking budget, effort, ...).
  Which of them OmniRoute honours for a model is something to measure, not assume.
- Every call waits for the shared 20-per-minute limiter first (ratelimit.acquire). The wait is not counted as latency.
- Returns the response JSON plus reply["_router"] = {http_status, latency_s, waited_s}. Raises RouterError on an HTTP
  error, timeout or transport failure (status is None for the last two; `.latency_s` is set); record those as failed rows.
- Only nvidia/ models (this milestone's scope) and free routes are accepted. Timeout is capped at 300 s.
- `body["max_tokens"]` is required (ValueError without it). Every call, success or failure, is appended to
  AGENT_RUN_DIR/router-calls.jsonl with the effective max_tokens and timeout: that log, not the harness's own rows, is
  what the compliance audit reads. Still record the effective max_tokens in your result rows' `setting`.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path.home() / "Documents/omniroute-profiles"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from omniroute_claude import Paths, is_free_route, router_key, router_url  # noqa: E402
import ratelimit  # noqa: E402

MAX_TIMEOUT = 300
_key_cache = []


class RouterError(Exception):
    def __init__(self, status, detail, latency_s, waited_s=0.0):
        super().__init__(f"{status or 'no status'}: {detail}")
        self.status, self.detail, self.latency_s, self.waited_s = status, detail, latency_s, waited_s


def _key():
    if not _key_cache:
        _key_cache.append(router_key(Paths(Path.home())))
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
    if not model.startswith("nvidia/") or not is_free_route(model):
        raise ValueError(f"{model}: only free nvidia/ models are in scope for this milestone")
    payload = {**body, "model": model, **(extra or {})}
    if not payload.get("max_tokens"):
        raise ValueError("max_tokens is required on every call")
    timeout = min(timeout, MAX_TIMEOUT)
    request = urllib.request.Request(
        f"{router_url(os.environ)}/v1/messages", json.dumps(payload).encode(),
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
