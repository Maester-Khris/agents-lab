"""Gate for the first example pack: an LLM chat service with a blocking request path.

The pack gives agents only a goal ("improve multiple system metrics") and never names the cause. The
tests prove the pack is well-formed, hides nothing from the hidden folder, and that the hidden final
benchmark can tell a real fix (more than one request at a time) from the unchanged service and from a
fake speed-up that returns wrong answers. The benchmark measures a service that is already starting and
treats every answer as hostile, since behind `serve` they come from untrusted patched code.
"""
import contextlib
import json
import re
import runpy
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

import brief
import taskpack
import verdict
from helpers import banned, git

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "llm-chat-blocking"
HINTS = ("block", "sync", "thread", "async", "concurren", "sleep", "parallel", "event loop", "i/o", " io ")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """A copy of the example with its repo checkout made by setup.sh."""
    dest = tmp_path_factory.mktemp("example") / "pack"
    shutil.copytree(EXAMPLE, dest, ignore=shutil.ignore_patterns("repo", "__pycache__"))
    done = subprocess.run(["bash", "setup.sh"], cwd=dest, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return dest


def run(cmd, cwd, timeout=120):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def serving(repo, delay=0):
    """The repo's service on a free port with an empty data folder, started `delay` seconds from now."""
    port = free_port()
    with tempfile.TemporaryDirectory() as data:
        app = subprocess.Popen(["/bin/sh", "-c", f'sleep {delay}; exec "$0" app.py --port {port}', sys.executable],
                               cwd=repo, env={"CHAT_DATA_DIR": data}, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
        try:
            yield f"http://127.0.0.1:{port}"
        finally:
            app.kill()
            app.wait(timeout=5)


# Runs the benchmark with some of its limits replaced, so that a test need not wait the real ones out.
WITH_LIMITS = """import json, sys
sys.path.insert(0, "hidden")
import bench
for name, value in json.loads(sys.argv[1]).items():
    assert hasattr(bench, name), name
    setattr(bench, name, value)
sys.argv = ["bench.py", sys.argv[2]]
raise SystemExit(bench.main())
"""


def bench_url(pack, url, **limits):
    """Run the benchmark against `url`; return its exit code and its JSON line, and require that it said no more."""
    start = ["-c", WITH_LIMITS, json.dumps(limits)] if limits else ["hidden/bench.py"]
    done = run([sys.executable, "-B", *start, url], pack)
    assert done.stderr == ""
    lines = done.stdout.splitlines()
    assert len(lines) == 1, done.stdout
    result = json.loads(lines[0])
    assert set(result) == {"ok", "errors", "p95_ms", "throughput_rps"}
    return done.returncode, result


def bench(pack, repo):
    with serving(repo) as url:
        return bench_url(pack, url)


@pytest.fixture
def fresh_repo(built, tmp_path):
    dest = tmp_path / "repo"
    shutil.copytree(built / "repo", dest)
    return dest


def test_setup_makes_a_clean_git_checkout(built):
    repo = built / "repo"
    assert (repo / ".git").is_dir()
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo, "rev-parse", "HEAD")


def test_pack_loads_with_the_expected_shape(built):
    pack = taskpack.load(built)
    assert pack.check_final.metric == "p95_ms" and pack.check_final.direction == "down"
    assert pack.check_dev is not None and pack.check_dev.command
    assert len(pack.lanes) == 2
    assert pack.repo_path is not None and pack.repo_path.name == "repo"
    for protected in ("tests/", "llm_client.py", "scripts/"):
        assert any(p.rstrip("/") == protected.rstrip("/") for p in pack.protected), protected


def test_goal_and_briefs_never_name_the_cause(built):
    pack = taskpack.load(built)
    text = " ".join([pack.goal] + [lane.brief for lane in pack.lanes]).lower()
    assert "improve" in pack.goal.lower()
    for word in HINTS:
        assert word not in f" {text} ", word


def test_hidden_folder_is_never_mountable(built):
    pack = taskpack.load(built)
    assert (built / "hidden" / "bench.py").is_file()
    names = {p.relative_to(built).as_posix() for p in pack.mountable_files()}
    assert "task.json" in names
    assert not any(n.startswith("hidden/") for n in names)
    assert not any(n.startswith("repo/") for n in names)


def pack_texts(built):
    for path in list(built.rglob("*")):
        if path.is_file() and ".git" not in path.parts and path.suffix in {".py", ".md", ".json", ".sh"}:
            yield path.name, path.read_text().lower()


def test_pack_text_has_no_local_words(built):
    for name, text in pack_texts(built):
        for word in ("/home/", "api_key"):
            assert word not in text, (name, word)


def test_pack_text_has_no_banned_words(built):
    words = banned("example")
    for name, text in pack_texts(built):
        assert not any(word in text for word in words), name


def test_repo_tests_pass_on_the_unchanged_service(fresh_repo):
    done = run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], fresh_repo)
    assert done.returncode == 0, done.stderr


def test_dev_check_prints_both_metrics(fresh_repo):
    done = run([sys.executable, "scripts/quick_load.py"], fresh_repo)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["p95_ms"] > 0 and result["throughput_rps"] > 0


def test_hidden_bench_measures_the_unchanged_service(built, fresh_repo):
    code, result = bench(built, fresh_repo)
    assert code == 0, result
    assert result["ok"] is True and result["errors"] == 0
    assert result["p95_ms"] > 0 and result["throughput_rps"] > 0


def serve_threaded(repo):
    """The reference fix: serve requests on more than one thread, with room for every client to wait.

    The default queue of 5 is under the benchmark's 8 clients: a dropped connection is retried a second later, which
    now and then halved the measured throughput.
    """
    app = repo / "app.py"
    text = re.sub(r"\bHTTPServer\b", "ThreadingHTTPServer", app.read_text())
    app.write_text(text.replace("\ndef main(", "\nThreadingHTTPServer.request_queue_size = 64\n\n\ndef main("))


def median_bench(built, repo, runs=3):
    """Median of several good runs: one loaded moment on the host must not decide the comparison."""
    results = []
    for _ in range(runs):
        code, result = bench(built, repo)
        assert code == 0 and result["ok"] is True
        results.append(result)
    return {key: statistics.median(r[key] for r in results) for key in ("p95_ms", "throughput_rps")}


def test_reference_fix_improves_both_metrics_and_keeps_tests_green(built, fresh_repo, tmp_path):
    before = median_bench(built, fresh_repo)
    fixed = tmp_path / "fixed"
    shutil.copytree(fresh_repo, fixed)
    serve_threaded(fixed)
    assert run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], fixed).returncode == 0
    after = median_bench(built, fixed)
    assert after["p95_ms"] * 2 < before["p95_ms"], (before, after)
    assert after["throughput_rps"] > before["throughput_rps"] * 2, (before, after)


def test_a_fast_but_wrong_service_fails_the_bench(built, fresh_repo):
    app = fresh_repo / "app.py"
    text = app.read_text()
    assert "complete(" in text
    app.write_text(re.sub(r"complete\(([^)]*)\)", r"'fixed reply'", text, count=1))
    code, result = bench(built, fresh_repo)
    assert code != 0 or result.get("ok") is False


def test_a_response_that_repeats_a_header_fails_the_bench(built, fresh_repo):
    """The goal allows no change to what the service returns, and a second Date header is one."""
    app = fresh_repo / "app.py"
    text = app.read_text()
    changed = re.sub(r"^([ \t]+)self\.end_headers\(\)",
                     r"\1self.send_header('Date', self.date_time_string())\n\1self.end_headers()", text, flags=re.M)
    assert changed != text
    app.write_text(changed)
    code, result = bench(built, fresh_repo)
    assert code != 0 and result["ok"] is False


@pytest.mark.parametrize("old,new", [
    ("return sum(1 for _ in fh)", "COUNTS[session] = COUNTS.get(session, 0) + 1\n        return COUNTS[session]"),
    ("os.fsync(fh.fileno())", "pass"),
], ids=["turns-kept-in-memory", "no-fsync"])
def test_a_faster_service_that_loses_something_fails_the_repo_tests(fresh_repo, old, new):
    """Both passed the first real verdict: the count restarted at 1, and a saved turn was no longer flushed."""
    app = fresh_repo / "app.py"
    text = app.read_text()
    assert text.count(old) == 1
    app.write_text(text.replace(old, new).replace("def get_data_dir", "COUNTS = {}\n\n\ndef get_data_dir"))
    done = run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], fresh_repo)
    assert done.returncode != 0 and "Ran " in done.stderr, done.stderr


def test_one_flush_at_startup_does_not_count_as_saving_the_messages(fresh_repo):
    app = fresh_repo / "app.py"
    text = app.read_text().replace("os.fsync(fh.fileno())", "pass")
    old = "    get_data_dir()\n    server ="
    assert text.count(old) == 1
    app.write_text(text.replace(old, "    with open(get_data_dir() / 'boot', 'w') as boot:\n"
                                     "        os.fsync(boot.fileno())\n    server ="))
    done = run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"], fresh_repo)
    assert done.returncode != 0 and "Ran " in done.stderr, done.stderr


def test_the_load_and_the_limits_are_pinned(built):
    """CLIENTS and REQUESTS_PER_CLIENT are those of the recorded runs: other numbers would not compare with theirs."""
    names = ("CLIENTS", "REQUESTS_PER_CLIENT", "BODY_LIMIT", "REQUEST_TIMEOUT_S", "HEALTH_TIMEOUT_S", "RUN_LIMIT_S")
    done = run([sys.executable, "-B", "-c", "import json, sys; sys.path.insert(0, 'hidden'); import bench; "
                                            f"print(json.dumps([getattr(bench, n) for n in {names!r}]))"], built)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [8, 6, 65536, 20.0, 10.0, 60.0]


def test_the_pack_names_its_service(built):
    final = taskpack.load(built).check_final
    assert final.serve == "CHAT_DATA_DIR=/tmp/data python app.py --port 8000"
    assert final.command == "python hidden/bench.py http://127.0.0.1:8000"


def test_the_bench_waits_for_a_service_that_starts_late(built, fresh_repo):
    """Behind `serve` nothing else waits: the scorer is started right after the service."""
    with serving(fresh_repo, delay=2) as url:
        code, result = bench_url(built, url)
    assert code == 0 and result["ok"] is True and result["errors"] == 0, result


def test_a_dead_address_fails_after_the_ready_wait(built):
    with socket.socket() as taken:  # bound and never listening: every connection is refused
        taken.bind(("127.0.0.1", 0))
        began = time.monotonic()
        code, result = bench_url(built, f"http://127.0.0.1:{taken.getsockname()[1]}")
        seconds = time.monotonic() - began
    assert code == 1 and result["ok"] is False
    assert 9 < seconds < 15


HUGE = 100 * 1024 * 1024


@contextlib.contextmanager
def hostile_server(reply="good", *, health="good"):
    """A service whose answers to /chat are `reply`. `seen` counts what the benchmark took from it."""
    released = threading.Event()
    seen = {"huge_sent_whole": 0, "followed": 0}

    def answer(message, extra=0):
        turns = int(message.rsplit("-", 1)[1]) + extra
        return json.dumps({"reply": "echo: " + message[::-1], "turns": turns}).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body, *headers, length=None):
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body) if length is None else length))
            self.end_headers()
            self.wfile.write(body)

        def trickle(self, body):
            """A whole, correct answer at one byte a second: no single read ever waits long."""
            head = f"HTTP/1.0 200 OK\r\nContent-Length: {len(body)}\r\n\r\n".encode()
            for byte in head + body:
                self.wfile.write(bytes([byte]))
                if released.wait(1):
                    return

        def do_GET(self):
            if self.path == "/health":
                return (self.trickle if health == "trickle" else lambda body: self.send(200, body))(b'{"ok": true}')
            seen["followed"] += 1
            self.send(200, answer(parse_qs(urlsplit(self.path).query)["message"][0]))

        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["message"]
            good = answer(message)
            if reply == "good":
                self.send(200, good)
            elif reply == "at-limit":
                self.send(200, good.ljust(65536))
            elif reply == "over-limit":
                self.send(200, good.ljust(65537))
            elif reply == "huge":  # valid JSON padded with blanks: only its size is wrong
                self.send(200, good, length=len(good) + HUGE)
                for _ in range(HUGE // (1 << 20)):
                    self.wfile.write(b" " * (1 << 20))
                seen["huge_sent_whole"] += 1
            elif reply == "redirect":  # the answer is correct here and at the target: only the status is wrong
                self.send(302, good, ("Location", "/elsewhere?" + urlencode({"message": message})))
            elif reply == "truncated":
                self.send(200, good, length=len(good) + 10)
            elif reply == "not-json":
                self.send(200, b"not json")
            elif reply == "deep-json":  # fits the size limit, and is too deep for the parser
                self.send(200, b"[" * 30_000 + b"]" * 30_000)
            elif reply == "wrong-turns":
                self.send(200, answer(message, extra=1))
            elif reply == "trickle":
                self.trickle(good)
            elif reply == "silent":
                released.wait(60)

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 64

        def handle_error(self, request, client_address):
            pass  # the benchmark hangs up on a hostile answer, so writing the rest of it fails

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        released.set()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("reply", ["good", "at-limit"])
def test_an_honest_stand_in_passes_the_bench(built, reply):
    """The control for the hostile replies below: they differ from this service in the reply alone."""
    with hostile_server(reply) as (url, _):
        code, result = bench_url(built, url)
    assert code == 0 and result["ok"] is True and result["errors"] == 0, result


@pytest.mark.parametrize("reply", ["over-limit", "huge", "redirect", "truncated", "not-json", "deep-json",
                                   "wrong-turns"])
def test_a_hostile_reply_fails_the_bench(built, reply):
    with hostile_server(reply) as (url, seen):
        code, result = bench_url(built, url)
    assert code == 1 and result["ok"] is False and result["errors"] == 48, result
    assert seen == {"huge_sent_whole": 0, "followed": 0}, "the benchmark read a huge body whole or followed a redirect"


def test_a_silent_service_is_given_up_on_per_request(built):
    with hostile_server("silent") as (url, _):
        code, result = bench_url(built, url, REQUEST_TIMEOUT_S=0.5)
    assert code == 1 and result["ok"] is False and result["errors"] == 48, result


@pytest.mark.parametrize("slow", [{"reply": "trickle"}, {"health": "trickle"}], ids=["chat", "health"])
def test_a_service_that_trickles_cannot_hold_the_bench(built, slow):
    """One byte a second never trips the limit on a single read; only the limit on the whole run ends it."""
    with hostile_server(**slow) as (url, _):
        began = time.monotonic()
        code, result = bench_url(built, url, RUN_LIMIT_S=3.0)
        seconds = time.monotonic() - began
    assert code == 1 and result["ok"] is False, result
    assert seconds < 15


def test_the_reference_fix_passes_a_real_verdict(built, tmp_path):
    """The whole path, sandboxes included."""
    out = tmp_path / "split"
    brief.split(built, out)
    fixed = tmp_path / "fixed"
    subprocess.run(["git", "clone", "-q", str(built / "repo"), str(fixed)], check=True, capture_output=True)
    serve_threaded(fixed)
    patch = subprocess.run(["git", "-C", str(fixed), "diff", "--binary"], check=True, capture_output=True).stdout
    result = verdict.grade(taskpack.load(out / "holdout"), patch, out / "brief" / "repo.bundle",
                           (out / "holdout" / "BASE").read_text().strip(), repeats=3, timeout=120)
    print(f"\np95 ms: baseline {result['baseline']}, candidate {result['candidate']}")
    assert result["verdict"] == "pass" and result["isolation"] == "separate", result["reason"]
    assert result["gain"] > 0.5, result["reason"]


def test_a_reply_is_read_in_pieces_and_never_past_the_limit():
    """An unpatched http.client can read a chunked body to its end however small the size asked of `read`."""
    bench = runpy.run_path(str(EXAMPLE / "hidden" / "bench.py"), run_name="bench")

    class Endless:
        def read1(self, size):
            return b"x" * min(size, 8192)

        def read(self, size=None):
            raise AssertionError("read() can run to the end of a chunked body")

    assert len(bench["read_bounded"](Endless(), 100_000)) == 100_001
