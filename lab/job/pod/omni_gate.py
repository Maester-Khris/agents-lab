#!/usr/bin/env python3
"""Free-model gate. The only holder of the OmniRoute key: the agent pod talks to this, never to the router.

Forwards /v1/messages, /v1/chat/completions, /v1/models (+ count_tokens) to OmniRoute with the real key, but only when the
request's model is a free route or listed in PAID_MODELS. Anything else gets 403. One log line per request on stdout (model, path, status).
Env: OMNIROUTE_URL (upstream), KEY_FILE, PORT (default 8080), PAID_MODELS. Stdlib only.
"""
import http.client
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

# The free-route rule lives here so the pod needs nothing from the host.
FREE_PREFIXES = ("nvidia/", "groq/", "mistral/")
FREE_GEMINI = {"gemini/gemini-4-hydrogen", "gemini/gemini-3.8-flash", "gemini/gemini-3.6-flash",
               "gemini/gemini-3.5-flash-lite", "gemini/gemini-3.1-flash-lite", "gemini/gemini-3-flash-preview",
               "gemini/gemini-2.5-flash-lite", "gemini/gemma-4-31b-it", "gemini/gemma-4-26b-a4b-it"}
PATHS = ("/v1/messages", "/v1/messages/count_tokens", "/v1/chat/completions", "/v1/models")
LANE_RE = re.compile(r"[a-z][a-z0-9-]{0,40}")  # same shape as a task pack lane name
# Paid routes the owner allows, as exact ids in PAID_MODELS. Everything else must be free.
PAID = frozenset(m.strip() for m in os.environ.get("PAID_MODELS", "").split(",") if m.strip())


def log_line(status: int, path: str, headers) -> str:
    """Format an OK request log line, allowing only well-formed lane names."""
    lane = headers.get("X-Lane") if headers else None
    return f"OK {status} {path} {lane if lane and LANE_RE.fullmatch(lane) else '-'}"


def is_free_route(model):
    return (model.startswith(FREE_PREFIXES) or model in FREE_GEMINI
            or (model.startswith("openrouter/") and model.endswith(":free")))


def verdict(method, path, body):
    """None to allow, else (status, message)."""
    clean = path.split("?")[0].rstrip("/")
    if clean not in PATHS:
        return 403, f"path {clean} is not allowed"
    if method == "GET":
        return None if clean == "/v1/models" else (405, "GET only on /v1/models")
    try:
        model = json.loads(body or b"{}").get("model", "")
    except ValueError:
        return 400, "body is not JSON"
    return None if isinstance(model, str) and (is_free_route(model) or model in PAID) else (403, f"model '{model}' is not a free route")


class Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # body is close-delimited, so streamed replies need no chunking

    def log_message(self, *args):
        pass

    def _send(self, status, message):
        data = json.dumps({"error": {"type": "gate", "message": message}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def _handle(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        blocked = verdict(self.command, self.path, body)
        if blocked:
            print(f"BLOCK {self.command} {self.path} {blocked[1]}", flush=True)
            return self._send(*blocked)
        up = urlparse(os.environ["OMNIROUTE_URL"])
        key = open(os.environ["KEY_FILE"]).read().strip()
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in ("host", "authorization", "x-api-key", "content-length", "connection")}
        headers["Authorization"] = f"Bearer {key}"
        conn = http.client.HTTPConnection(up.hostname, up.port or 80, timeout=600)
        try:
            conn.request(self.command, self.path, body or None, headers)
            reply = conn.getresponse()
            self.send_response(reply.status)
            for k, v in reply.getheaders():
                if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                    self.send_header(k, v)
            self.end_headers()
            while chunk := reply.read(4096):
                self.wfile.write(chunk)
                self.wfile.flush()
            print(log_line(reply.status, self.path, self.headers), flush=True)
        except OSError as error:
            print(f"UPSTREAM-ERROR {error}", flush=True)
            self._send(502, "router unreachable")
        finally:
            conn.close()

    do_GET = do_POST = _handle


def demo():
    assert verdict("POST", "/v1/messages", b'{"model":"nvidia/nvidia/nemotron-3-ultra-550b-a55b"}') is None
    assert verdict("POST", "/v1/messages", b'{"model":"gemini/gemini-4-hydrogen"}') is None
    assert verdict("POST", "/v1/messages", b'{"model":"openrouter/openai/gpt-5"}')[0] == 403
    assert verdict("POST", "/v1/messages", b'{"model":"gemini/gemini-3.1-pro"}')[0] == 403
    assert verdict("POST", "/v1/messages", b'{}')[0] == 403
    assert verdict("POST", "/v1/keys", b'{}')[0] == 403
    assert verdict("GET", "/v1/models", b"") is None
    assert verdict("POST", "/v1/chat/completions", b"nope")[0] == 400
    print("demo ok")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo()
    else:
        ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Gate).serve_forever()
