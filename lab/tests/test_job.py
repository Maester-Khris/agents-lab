"""The lab job is a copy of the old job with these changes; see the plan, task 6."""
import json
import shutil
import subprocess
import sys

from conftest import LAB

JOB = LAB / "job"
MUSE = "openrouter/meta/muse-ember"


def text(rel):
    return (JOB / rel).read_text()


def test_job_manifest():
    job = text("k8s/60-job.yaml")
    for want in ("name: research-__LANE__", "workspace-__LANE__", '"--hours", "__HOURS__"', '"--advisor-max", "0"',
                 '"--segment-min", "__SEGMENT_MIN__"', '"--max-calls", "__MAX_CALLS__"', "__AGENT_MODEL__"):
        assert want in job, want
    config = json.loads(text("run.json"))
    assert config["agent_model"] == MUSE
    assert config["segment_min"] == 45
    assert config["max_calls"] == 150
    assert "ref/a6" not in job and "triage-loop" not in job
    assert "workspace-rating" in text("k8s/10-storage.yaml")


def test_starting_commit():
    assert "9a45eb9" in text("pod/init-workspace.sh") and "a6-05" not in text("pod/init-workspace.sh")
    assert 'BASE = "9a45eb9"' in text("wrapper/check_report.py")
    assert 'BASE = "9a45eb9"' in text("pod/preflight.py")


def test_runner_and_no_advisor():
    agent = text("pod/pod-agent")
    assert MUSE in agent and "--effort" in agent
    for rel in ("pod/rules.md", "START.md", "SPEC.md", "pod/pod-agent"):
        body = text(rel).lower()
        assert "advisor.py" not in body and "ask-advisor" not in body, rel


def test_prompts_name_the_loop():
    for rel in ("START.md", "pod/rules.md"):
        for want in ("lab.py", "ledger.py", "inbox", "REPORT.md", "eval_runner.py"):
            assert want in text(rel), (rel, want)


def test_router_limit_is_twenty():
    assert "RATE_LIMIT, RATE_WINDOW, MAX_TIMEOUT = 20," in text("wrapper/run.py")
    assert "limit=20" in text("wrapper/router.py")


def test_preflight_runs_one_replay():
    assert "lab.py" in text("pod/preflight.py") and "dev.jsonl" in text("pod/preflight.py")


def check_root(tmp_path, ledger_entries, report=True):
    """Runs the job's own gate on a fake results folder, with the repo checks stubbed."""
    wrapper = tmp_path / "wrapper"
    wrapper.mkdir(exist_ok=True)
    shutil.copy(JOB / "wrapper" / "check_report.py", wrapper)
    if report:
        (tmp_path / "REPORT.md").write_text("\n".join(f"## {n}. x" for n in range(1, 8)))
    (tmp_path / "results.jsonl").write_text('{"label": "urgent"}\n')
    (tmp_path / "ledger.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ledger_entries))
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import check_report as c; from pathlib import Path; "
            "print(c.check(Path(sys.argv[2]), lambda: []))")
    out = subprocess.run([sys.executable, "-c", code, str(wrapper), str(tmp_path)], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_gate_needs_a_new_tested_idea(tmp_path):
    seeded = {"id": "L1", "source": "seed", "status": "refuted"}
    assert check_root(tmp_path, [seeded]) != "[]"
    assert check_root(tmp_path, [seeded, {"id": "D1-1", "source": "director", "status": "proposed"}]) != "[]"
    assert check_root(tmp_path, [seeded, {"id": "D1-1", "source": "director", "status": "refuted"}]) == "[]"


def test_gate_demo():
    done = subprocess.run([sys.executable, str(JOB / "wrapper" / "check_report.py"), "--demo"], capture_output=True, text=True)
    assert done.returncode == 0 and "demo ok" in done.stdout, done.stderr


def test_wait_blocks_until_the_job_exits(tmp_path):
    def job(*args):
        return subprocess.run([sys.executable, str(JOB / "wrapper/job.py"), *args], capture_output=True, text=True,
                              env={"AGENT_RUN_DIR": str(tmp_path)}, timeout=60).stdout

    job("start", "short", "--", sys.executable, "-c", "import time; time.sleep(2); print('finished')")
    out = job("wait", "short")
    assert "short: exited" in out and "finished" in out
    job("start", "long", "--", sys.executable, "-c", "import time; time.sleep(30)")
    assert "long: running" in job("wait", "long", "1")
    job("stop", "long")
    assert 'BASH_DEFAULT_TIMEOUT_MS=600000' in text("pod/pod-agent")


def test_done_with_time_left_is_not_the_end(monkeypatch):
    monkeypatch.syspath_prepend(str(JOB / "wrapper"))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    import run

    assert run.early_done("DONE", 90 * 60)
    assert not run.early_done("DONE", 10 * 60)   # too little time for another test
    assert not run.early_done("BLOCKED", 90 * 60)


def test_every_launch_starts_from_the_base_commit(tmp_path):
    env = {"PATH": "/usr/bin:/bin", "WORK": str(tmp_path / "work"), "REF": str(JOB / "ref"), "RESULTS": str(tmp_path)}
    repo = tmp_path / "work" / "repo"
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True).stdout.strip()
    init = lambda: subprocess.run(["sh", str(JOB / "pod/init-workspace.sh")], env=env, check=True, capture_output=True, timeout=120)
    init()
    base = git("rev-parse", "HEAD")
    (repo / "left-over.txt").write_text("x")
    (repo / "backend/llm/prompts.py").write_text("edited")
    git("commit", "-qam", "earlier run")
    (repo / "backend/llm/prompts.py").write_text("not committed")
    init()
    assert git("rev-parse", "HEAD") == base and git("status", "--porcelain") == ""
    assert "earlier run" in (tmp_path / "earlier-commits.patch").read_text()
    assert "not committed" in (tmp_path / "earlier-uncommitted.patch").read_text()
