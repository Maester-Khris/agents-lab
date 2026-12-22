"""The in-pod job: supervisor, gate, workspace start and job runner, independent of any one application."""
import json
import shutil
import subprocess
import sys

from conftest import LAB
from helpers import banned, git, make_repo

JOB = LAB / "job"


def text(rel):
    return (JOB / rel).read_text()


def test_job_manifest_has_the_launch_placeholders():
    job = text("k8s/60-job.yaml")
    for want in ("name: research-__LANE__", "workspace-__LANE__", '"--hours", "__HOURS__"',
                 '"--segment-min", "__SEGMENT_MIN__"', '"--max-calls", "__MAX_CALLS__"', "__AGENT_MODEL__"):
        assert want in job, want
    assert "workspace-alpha" not in text("k8s/10-storage.yaml")


def test_no_private_helpers_in_the_pod():
    for rel in ("pod/rules.md", "templates/START.md", "templates/SPEC.md", "pod/pod-agent"):
        body = text(rel).lower()
        assert not any(word in body for word in banned("private_tools")), rel


def test_router_limit_is_twenty():
    assert "RATE_LIMIT, RATE_WINDOW, MAX_TIMEOUT = 20," in text("wrapper/run.py")
    assert "limit=20" in text("wrapper/router.py")


def test_supervisor_preflight_does_not_source_an_application_env_file():
    source = text("wrapper/run.py")
    assert "graders/seal.sh" in source  # graders are optional: only checked if present
    assert not any(word in source for word in banned("supervisor"))


def check_root(tmp_path, ledger_entries, report=True):
    """Runs the job's own gate on a fake results folder, with the repo checks stubbed."""
    wrapper = tmp_path / "wrapper"
    wrapper.mkdir(exist_ok=True)
    shutil.copy(JOB / "wrapper" / "check_report.py", wrapper)
    shutil.copy(JOB / "wrapper" / "taskpack.py", wrapper)
    if report:
        (tmp_path / "REPORT.md").write_text("\n".join(f"## {n}. x" for n in range(1, 8)))
    (tmp_path / "results.jsonl").write_text('{"p95_ms": 12, "idea": "D1-1"}\n')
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


def bundle(repo, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "bundle", "create", str(out), "--all")


def test_every_launch_starts_from_the_base_commit(tmp_path):
    source = tmp_path / "source"
    base = make_repo(source)
    ref = tmp_path / "ref"
    bundle(source, ref / "repo.bundle")
    (ref / "pack").mkdir()
    (ref / "pack" / "BASE").write_text(base + "\n")
    env = {"PATH": "/usr/bin:/bin", "WORK": str(tmp_path / "work"), "REF": str(ref), "RESULTS": str(tmp_path / "out")}
    (tmp_path / "out").mkdir()
    repo = tmp_path / "work" / "repo"
    init = lambda: subprocess.run(["sh", str(JOB / "pod/init-workspace.sh")], env=env, check=True,
                                  capture_output=True, timeout=120)
    init()
    assert git(repo, "rev-parse", "HEAD") == base and git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "tmp/agent-work"
    (repo / "src/app.py").write_text("edited")
    git(repo, "commit", "-qam", "earlier run")
    (repo / "src/app.py").write_text("not committed")
    init()
    assert git(repo, "rev-parse", "HEAD") == base and git(repo, "status", "--porcelain") == ""
    assert "earlier run" in (tmp_path / "out/earlier-commits.patch").read_text()
    assert "not committed" in (tmp_path / "out/earlier-uncommitted.patch").read_text()
    assert "origin" not in git(repo, "remote")  # no remote, so no push is possible


def test_a_new_run_inherits_nothing_from_the_workspace(tmp_path):
    source = tmp_path / "source"
    base = make_repo(source)
    ref, work, out = tmp_path / "ref", tmp_path / "work", tmp_path / "out"
    bundle(source, ref / "repo.bundle")
    (ref / "pack").mkdir()
    (ref / "pack" / "BASE").write_text(base + "\n")
    out.mkdir()
    repo = work / "repo"
    env = {"PATH": "/usr/bin:/bin", "WORK": str(work), "REF": str(ref), "RESULTS": str(out)}
    init = lambda run_id: subprocess.run(["sh", str(JOB / "pod/init-workspace.sh")], env={**env, "RUN_ID": run_id},
                                         check=True, capture_output=True, timeout=120)
    init("run-1")
    (repo / "src/app.py").write_text("not committed")
    init("run-1")  # a restart inside one run still saves the leftover work
    assert "not committed" in (out / "earlier-uncommitted.patch").read_text()

    (out / "earlier-uncommitted.patch").unlink()
    (repo / "src/app.py").write_text("committed answer")
    git(repo, "commit", "-qam", "earlier run")
    git(repo, "stash", "list")
    (repo / "src/app.py").write_text("uncommitted answer")
    (work / "home/memory.md").write_text("answer")
    (work / ".notes").write_text("answer")
    (repo / ".git/hooks/post-checkout").write_text("#!/bin/sh\ntouch hooked\n")
    (repo / ".git/hooks/post-checkout").chmod(0o755)
    (work / "locked").mkdir()
    (work / "locked/answer").write_text("answer")
    (work / "locked").chmod(0o500)
    init("run-2")
    assert git(repo, "rev-parse", "HEAD") == base and git(repo, "status", "--porcelain") == ""
    assert not list(out.iterdir())  # nothing from the earlier run is handed to the new one
    for gone in ("home/memory.md", ".notes", "locked", "repo/hooked", "repo/.git/hooks/post-checkout"):
        assert not (work / gone).exists(), gone
    assert "answer" not in git(repo, "log", "--all", "--format=%s%n", "-p")


def test_no_application_words_in_the_pod_runtime():
    for rel in ("pod/init-workspace.sh", "pod/preflight.py", "pod/Dockerfile", "wrapper/check_report.py",
                "wrapper/run.py", "pod/plugin/.claude-plugin/plugin.json", "../host/director-login.sh"):
        body = text(rel).lower()
        for word in banned("pod_runtime"):
            assert word not in body, (rel, word)
