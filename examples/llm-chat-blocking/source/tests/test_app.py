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


# Runs app.py, noting in FLUSH_LOG what each flushed file held. The note is written late, so a flush that happens
# after the reply, or in the background, is not there yet when the reply arrives.
NOTE_FLUSHES = """
import os, runpy, stat, sys, time
def noted(real, log_path=os.environ.pop("FLUSH_LOG")):
    def flush(fd):
        fd = fd if isinstance(fd, int) else fd.fileno()
        real(fd)
        if stat.S_ISREG(os.fstat(fd).st_mode):
            with open("/proc/self/fd/%d" % fd, "rb") as flushed:
                held = flushed.read()
            time.sleep(0.2)
            with open(log_path, "ab") as log:
                log.write(held)
    return flush
for name in ("fsync", "fdatasync"):
    if hasattr(os, name):
        setattr(os, name, noted(getattr(os, name)))
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(sys.argv[0]))
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class TestSavedTurns(unittest.TestCase):
    """What the service was sent stays: on disk before the reply, and counted after a restart."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.flush_log = Path(tmp.name) / "flushes"
        self.env = dict(os.environ, CHAT_DATA_DIR=str(Path(tmp.name) / "data"), FLUSH_LOG=str(self.flush_log))

    def chat_once(self, message: str = "hi") -> dict:
        """Start the service, send one message, and kill it: nothing gets a chance to save on the way out."""
        port = find_free_port()
        base_url = f"http://127.0.0.1:{port}"
        proc = subprocess.Popen(
            [sys.executable, "-c", NOTE_FLUSHES, str(REPO_DIR / "app.py"), "--port", str(port)],
            cwd=str(REPO_DIR), env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        try:
            wait_for_health(base_url, proc)
            data = json.dumps({"session": "kept", "message": message}).encode("utf-8")
            with urllib.request.urlopen(urllib.request.Request(f"{base_url}/chat", data=data), timeout=10.0) as resp:
                reply = json.loads(resp.read().decode("utf-8"))
            self.flushed = self.flush_log.read_bytes() if self.flush_log.is_file() else b""
            return reply
        finally:
            proc.kill()
            proc.wait(timeout=5)
            proc.stderr.close()

    def test_a_turn_is_flushed_to_disk_before_the_reply(self) -> None:
        self.chat_once("flush-me-7f3a")  # the flush log is read after the reply, before anything else can happen
        self.assertIn(b"flush-me-7f3a", self.flushed, "the message was not flushed to disk before the reply")

    def test_turns_are_counted_across_a_restart(self) -> None:
        self.assertEqual(self.chat_once()["turns"], 1)
        self.assertEqual(self.chat_once()["turns"], 2)


if __name__ == "__main__":
    unittest.main()
