"""Preflight asks the researcher model to answer once, so an unavailable model stops the run before any agent starts."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from conftest import LAB

sys.path.insert(0, str(LAB / "job/pod"))
import preflight  # noqa: E402


@pytest.fixture
def gate(monkeypatch):
    seen = {"status": 200}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            seen["path"] = self.path
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(seen["status"])
            self.end_headers()
            self.wfile.write(b'{"error":"cooling down"}' if seen["status"] != 200 else b"{}")

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OMNIROUTE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("AGENT_MODEL", "openrouter/x/y:free")
    yield seen
    server.shutdown()


def test_a_model_that_answers_passes(gate):
    assert "openrouter/x/y:free" in preflight.model_ping()
    assert gate["path"] == "/v1/messages" and gate["body"]["model"] == "openrouter/x/y:free"


@pytest.mark.parametrize("status", [404, 429])
def test_a_model_that_does_not_answer_fails_with_the_reason(gate, status):
    gate["status"] = status
    with pytest.raises(RuntimeError, match=rf"{status}.*cooling down"):
        preflight.model_ping()
