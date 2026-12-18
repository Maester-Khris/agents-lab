"""Unit tests for the chat service."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[1]


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for_health(base_url: str, proc: subprocess.Popen, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
            raise RuntimeError(f"service exited early ({proc.returncode}): {stderr}")
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=1.0) as resp:
                if resp.status == 200 and json.loads(resp.read().decode("utf-8")).get("ok") is True:
                    return
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(0.05)
    raise TimeoutError("service did not become healthy in time")


class TestChatApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls.port = find_free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        env["CHAT_DATA_DIR"] = cls._tmpdir.name
        cls.proc = subprocess.Popen(
            [sys.executable, str(REPO_DIR / "app.py"), "--port", str(cls.port)],
            cwd=str(REPO_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            wait_for_health(cls.base_url, cls.proc)
        except Exception:
            cls._stop_server()
            raise

    @classmethod
    def _stop_server(cls) -> None:
        if getattr(cls, "proc", None) is not None:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait(timeout=5)
            if cls.proc.stderr is not None:
                cls.proc.stderr.close()
        if getattr(cls, "_tmpdir", None) is not None:
            cls._tmpdir.cleanup()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop_server()

    def _post_raw(self, raw: bytes) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"{self.base_url}/chat",
            data=raw,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_health(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/health", timeout=5.0) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(resp.read().decode("utf-8")), {"ok": True})

    def test_two_chats_in_one_session(self) -> None:
        first_msg = "hello world"
        status1, body1 = self._post_raw(
            json.dumps({"session": "s1", "message": first_msg}).encode("utf-8")
        )
        self.assertEqual(status1, 200)
        self.assertEqual(body1, {"reply": "echo: " + first_msg[::-1], "turns": 1})

        second_msg = "second turn"
        status2, body2 = self._post_raw(
            json.dumps({"session": "s1", "message": second_msg}).encode("utf-8")
        )
        self.assertEqual(status2, 200)
        self.assertEqual(body2, {"reply": "echo: " + second_msg[::-1], "turns": 2})

    def test_bad_body_returns_400(self) -> None:
        status, body = self._post_raw(b"not-json")
        self.assertEqual(status, 400)
        self.assertIn("error", body)

        status2, body2 = self._post_raw(json.dumps({"session": "s2"}).encode("utf-8"))
        self.assertEqual(status2, 400)
        self.assertIn("error", body2)


if __name__ == "__main__":
    unittest.main()
