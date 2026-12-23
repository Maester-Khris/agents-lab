"""Gate for the first example pack: an LLM chat service with a blocking request path.

The pack gives agents only a goal ("improve multiple system metrics") and never names the cause. The
tests prove the pack is well-formed, hides nothing from the hidden folder, and that the hidden final
benchmark can tell a real fix (more than one request at a time) from the unchanged service and from a
fake speed-up that returns wrong answers.
"""
import json
import re
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

import pytest

import taskpack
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


def bench(pack, repo):
    done = run([sys.executable, "hidden/bench.py", str(repo)], pack)
    lines = [ln for ln in done.stdout.splitlines() if ln.strip()]
    result = json.loads(lines[-1]) if lines else {}
    return done.returncode, result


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
    """The reference fix: serve requests on more than one thread."""
    app = repo / "app.py"
    app.write_text(re.sub(r"\bHTTPServer\b", "ThreadingHTTPServer", app.read_text()))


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
