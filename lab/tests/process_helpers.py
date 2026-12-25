"""Real processes for the resume tests: run_local.py as a user starts it, and a model provider that outlives it."""
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from helpers import make_repo

SCRIPT = Path(__file__).resolve().parent.parent / "cloud" / "run_local.py"
# The same entry point with a lease that is not worth a minute's wait.
SHORT_LEASE = ["-c", "import run_local; run_local.LEASE_SECONDS, run_local.RENEW_SECONDS = 4, 1; "
                     "raise SystemExit(run_local.main())"]
SCORE = """import json, pathlib, time
time.sleep(0.5)
print(json.dumps({"ok": True, "score": float(pathlib.Path("repo/value.txt").read_text())}))
"""
# Not the same when run twice on one checkout: a resume that does not restore it first ends at 500.
COMMAND = "printf 0 >> value.txt; sleep 5"


def _call(name, **args):
    return {"name": name, "args": args}


REPLIES = {  # a lane's reply number n; the other lane is behind the fixed rule, so only the pick can choose beta
    "alpha": ["plan", _call("clone"), _call("write", path="value.txt", text="90"),
              _call("run", command="cat value.txt"), "done", _call("dev_check"), "set it to 90"],
    "beta": ["plan " * 2000, _call("clone"), _call("write", path="value.txt", text="5"),
             _call("run", command=COMMAND), "done", _call("dev_check"), "set it to 50"],
    "pick": ['{"lane": "beta", "reason": "bigger step"}'],
}


def make_pack(root):
    (root / "hidden").mkdir(parents=True)
    (root / "hidden" / "score.py").write_text(SCORE)
    make_repo(root / "repo", {"value.txt": "100"})
    (root / "task.json").write_text(json.dumps({
        "name": "demo", "goal": "Lower the number.", "repo": {"path": "repo"},
        "check": {"dev": {"command": "true"},
                  "final": {"command": "python3 hidden/score.py", "metric": "score", "direction": "down"}},
        "lanes": [{"name": "alpha", "brief": "Take the first way."}, {"name": "beta", "brief": "Take the second way."}],
    }))
    return root


class Provider(ThreadingHTTPServer):
    """The OpenAI chat shape on 127.0.0.1. The reply follows from the request alone; each request is written down first.

    The first request named `hold`, such as "alpha-2", gets no reply until `release` is set.
    """
    daemon_threads = True

    def __init__(self, file, hold=None):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.file, self.hold = Path(file), hold
        self.held, self.release, self.lock = threading.Event(), threading.Event(), threading.Lock()
        self.file.touch()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/v1"

    def requests(self):
        return self.file.read_text().splitlines()

    def __enter__(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.shutdown()
        super().__exit__(*exc)


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = request["messages"]
        asked = messages[1]["content"]
        lane = "pick" if messages[0]["content"].startswith("You direct") else \
            "alpha" if "Take the first way." in asked else "beta"
        number = sum(m["role"] == "assistant" for m in messages)
        server = self.server
        with server.lock:
            with server.file.open("a") as file:
                file.write(json.dumps(request, sort_keys=True) + "\n")
            wait = server.hold == f"{lane}-{number}" and not server.held.is_set()
            if wait:
                server.held.set()
        if wait:
            server.release.wait()
        reply = REPLIES[lane][number]
        message = {"role": "assistant", "content": reply if isinstance(reply, str) else None}
        if not isinstance(reply, str):
            message["tool_calls"] = [{"id": "c", "type": "function", "function": {
                "name": reply["name"], "arguments": json.dumps(reply["args"])}}]
        body = json.dumps({
            "id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            pass  # the caller was killed

    def log_message(self, *args):
        pass


def start(*args, code=(str(SCRIPT),)):
    """Start run_local.py with these arguments; its output is read with `communicate`."""
    env = {**os.environ, "GOOGLE_CLOUD_PROJECT": "test", "MY_GATEWAY_KEY": "not-a-key",
           "PYTHONPATH": str(SCRIPT.parent), "LITELLM_LOCAL_MODEL_COST_MAP": "True"}  # no price list from the web
    return subprocess.Popen([sys.executable, "-B", *code, *map(str, args)], env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def new_run(pack, work, provider, run_id):
    return [pack, work, "--model", "openai/m", "--base-url", provider.url, "--key-env", "MY_GATEWAY_KEY",
            "--in-usd-per-1m", 1, "--out-usd-per-1m", 2, "--max-output-tokens", 500, "--max-usd", 1,
            "--max-model-calls", 40, "--token-ceiling", 50000, "--store", "firestore", "--run-id", run_id]


def ended(process, timeout=240):
    """The process's exit code and all it printed."""
    try:
        out, err = process.communicate(timeout=timeout)
    finally:
        process.kill()  # nothing if it ended
    return process.returncode, out + err


def wait_for(process, seen, seconds=120):
    """Return as soon as `seen()` is true, while the process is alive."""
    end = time.monotonic() + seconds
    while not seen():
        assert process.poll() is None, f"it ended first: {ended(process)}"
        assert time.monotonic() < end, "never seen"
        time.sleep(0.02)


def runs_below(pid, *argv):
    """Whether a descendant of `pid` is running exactly this command line."""
    parents, wanted = {}, "\0".join([*argv, ""]).encode()
    matches = []
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            parents[int(folder.name)] = int((folder / "stat").read_text().rpartition(")")[2].split()[1])
            if (folder / "cmdline").read_bytes() == wanted:
                matches.append(int(folder.name))
        except OSError:
            continue  # it ended meanwhile
    for match in matches:
        while match in parents:
            match = parents[match]
            if match == pid:
                return True
    return False
