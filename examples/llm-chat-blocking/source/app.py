"""Minimal HTTP chat service."""
from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from llm_client import complete


def get_data_dir() -> Path:
    data_dir = Path(os.environ.get("CHAT_DATA_DIR", "./data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def record_turn(data_dir: Path, session: str, message: str) -> int:
    path = data_dir / f"{session}.jsonl"
    line = json.dumps({"session": session, "message": message}) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    with path.open("r", encoding="utf-8") as fh:
        return sum(1 for _ in fh)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(200, {"ok": True})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path != "/chat":
            self._send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b""
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"error": "invalid json"})
            return

        if not isinstance(data, dict):
            self._send_json(400, {"error": "body must be a json object"})
            return

        session = data.get("session")
        message = data.get("message")
        if (
            not isinstance(session, str)
            or not session.strip()
            or "/" in session
            or "\\" in session
            or ".." in session
            or not isinstance(message, str)
        ):
            self._send_json(400, {"error": "invalid session or message"})
            return

        turns = record_turn(get_data_dir(), session, message)
        reply = complete(message)
        self._send_json(200, {"reply": reply, "turns": turns})


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat HTTP service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    get_data_dir()
    server = HTTPServer((args.host, args.port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
