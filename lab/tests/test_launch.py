"""One command launches both researchers; nothing is edited between runs."""
from datetime import datetime, timezone
import json
import os
import shutil
import sqlite3
import subprocess
import sys

import yaml

from conftest import LAB


def render(*args):
    return subprocess.run([str(LAB / "host/launch.sh"), *args], capture_output=True, text=True,
                          env={**os.environ, "DRY": "1"}, timeout=60)


def call_log(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("create table call_logs (timestamp text, model text, requested_model text, status integer)")
    db.executemany("insert into call_logs values (?, ?, ?, 200)", rows)
    db.commit()
    db.close()


def today_free(count):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return [(stamp, "meta/x:free", "openrouter/meta/x:free")] * count


def test_minutes_reach_both_jobs():
    out = render("120").stdout
    jobs = {d["metadata"]["name"]: d for d in yaml.safe_load_all(out) if d and d["kind"] == "Job"}
    assert sorted(jobs) == ["research-questions", "research-rating"]
    for lane, redis_db in (("rating", 0), ("questions", 1)):
        spec = jobs[f"research-{lane}"]["spec"]
        assert spec["activeDeadlineSeconds"] == 8400
        agent = spec["template"]["spec"]["containers"][0]
        assert agent["command"][4] == "2.00"
        env = {e["name"]: e["value"] for e in agent["env"]}
        assert (env["RUN_MINUTES"], env["LANE"]) == ("120", lane)
        assert env["UPSTASH_REDIS_URL"].endswith(f"/{redis_db}")
    assert "__" not in out


def test_bad_arguments_are_refused():
    for args in ([], ["abc"], ["10"], ["1000"], ["60", "abc"], ["60", "300", "x"]):
        assert render(*args).returncode == 2, args


def test_limits_do_not_depend_on_the_run_length():
    code = ("import sys; sys.path[:0]=['host','job/pod']; import director, lab;"
            "print(director.MAX_CALLS_PER_RUN, director.MAX_RUNNER_REQUESTS,"
            " lab.guard(6599, 0, 999), bool(lab.guard(6600, 0, 0)), bool(lab.guard(0, 0, 1000)))")
    env = {**os.environ, "RUN_MINUTES": "120", "MAX_RUNNER_REQUESTS": "600", "PYTHONDONTWRITEBYTECODE": "1"}
    out = subprocess.run([sys.executable, "-c", code], cwd=LAB, capture_output=True, text=True, env=env, timeout=60)
    assert out.stdout.strip() == "10 600 None True True", out.stderr[-500:]


def test_only_todays_free_openrouter_calls_count(tmp_path):
    sys.path.insert(0, str(LAB / "host"))
    import quota
    call_log(tmp_path / "s.sqlite", [
        ("2026-12-13T00:00:00.000Z", "meta/x:free", "openrouter/meta/x:free"),
        ("2026-12-13T11:00:00.000Z", "openrouter/meta/y:free", ""),
        ("2026-12-13T11:00:00.000Z", "openrouter/meta/y:free", None),
        ("2026-12-12T23:59:59.999Z", "meta/x:free", "openrouter/meta/x:free"),
        ("2026-12-13T11:00:00.000Z", "openai/gpt", "openrouter/openai/gpt"),
        ("2026-12-13T11:00:00.000Z", "nvidia/x:free", "nvidia/x:free"),
    ])
    assert quota.used_today(tmp_path / "s.sqlite", datetime(2026, 12, 13, 12, tzinfo=timezone.utc)) == 3


def test_quota_exits_1_and_prints_both_numbers_when_too_few_are_left(tmp_path):
    call_log(tmp_path / "s.sqlite", today_free(5))

    def quota(limit):
        return subprocess.run(
            [sys.executable, str(LAB / "host/quota.py"), "--need", "600", "--limit", limit,
             "--db", str(tmp_path / "s.sqlite")],
            capture_output=True, text=True, timeout=60,
        )

    short = quota("604")
    assert short.returncode == 1
    assert "599" in short.stdout + short.stderr and "600" in short.stdout + short.stderr
    assert quota("605").returncode == 0


def stub(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def run_copy(tmp_path, *args, used=0, active="", free_muse=False):
    """Run a copy of the launcher against stubbed kubectl and director, so nothing real is touched."""
    lab = tmp_path / "lab"
    shutil.copytree(LAB / "job/k8s", lab / "job/k8s")
    (lab / "host").mkdir()
    for name in ("launch.sh", "quota.py", "run_config.py"):
        shutil.copy2(LAB / "host" / name, lab / "host" / name)
    (lab / "job/pod/lanes").mkdir(parents=True)
    shutil.copy2(LAB / "job/run.json", lab / "job/run.json")
    shutil.copy2(LAB / "job/pod/eval-env.sh", lab / "job/pod/eval-env.sh")
    shutil.copy2(LAB / "job/SPEC.md", lab / "job/SPEC.md")
    shutil.copy2(LAB / "job/START.md", lab / "job/START.md")
    shutil.copy2(LAB / "job/pod/rules.md", lab / "job/pod/rules.md")
    for lane in (LAB / "job/pod/lanes").glob("*.md"):
        shutil.copy2(lane, lab / "job/pod/lanes" / lane.name)
    if (LAB / "job/pod/RUN.md").exists():
        shutil.copy2(LAB / "job/pod/RUN.md", lab / "job/pod/RUN.md")
    if free_muse:
        run_json = lab / "job/run.json"
        config = json.loads(run_json.read_text())
        config["agent_model"] = "openrouter/meta/muse-ember-1.1:free"
        run_json.write_text(json.dumps(config, indent=2) + "\n")
    stub(lab / "host/director.py", 'echo "director $1" >> "$LOG"\n')
    stub(tmp_path / "bin/kubectl",
         'echo "kubectl $*" >> "$LOG"\n'
         'case "$*" in\n'
         '  *"apply -f -"*) cat > "$APPLIED" ;;\n'
         f'  *"get job research-questions"*) printf "%s" "{active}" ;;\n'
         'esac\n')
    call_log(tmp_path / "home/.omniroute/storage.sqlite", today_free(used))
    old = lab / "job/results-rating"
    old.mkdir()
    (old / "ledger.jsonl").write_text('{"id": "OLD"}\n')
    env = {**os.environ, "HOME": str(tmp_path / "home"), "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
           "LOG": str(tmp_path / "log"), "APPLIED": str(tmp_path / "applied.yaml")}
    env.pop("DRY", None)
    proc = subprocess.run([str(lab / "host/launch.sh"), *args], capture_output=True, text=True, env=env, timeout=60)
    log = (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""
    return proc, lab, log


def test_launch_keeps_the_last_run_then_starts_director_jobs_watch_and_finish(tmp_path):
    proc, lab, log = run_copy(tmp_path, "30")
    assert proc.returncode == 0, proc.stderr
    steps = [line for line in log.splitlines() if line.startswith("director") or "apply -f -" in line]
    assert steps == ["director start", "kubectl apply -f -", "director watch", "director finish"]
    applied = (tmp_path / "applied.yaml").read_text()
    assert "name: research-rating" in applied and "name: research-questions" in applied
    kept = list((lab / "host/runs").glob("*/results-rating/ledger.jsonl"))
    assert [k.read_text() for k in kept] == ['{"id": "OLD"}\n']
    for lane in ("rating", "questions"):
        results = lab / f"job/results-{lane}"
        assert (results / "inbox").is_dir() and not (results / "ledger.jsonl").exists()
        assert (results / "progress.md").read_text() == "STATUS: NOT_STARTED\n"


def test_launch_refuses_when_too_few_free_requests_are_left(tmp_path):
    proc, lab, log = run_copy(tmp_path, "30", "300", used=401, free_muse=True)
    assert proc.returncode == 1
    assert "599" in proc.stdout + proc.stderr
    assert "director" not in log and "apply" not in log
    assert (lab / "job/results-rating/ledger.jsonl").exists()


def test_launch_with_a_paid_researcher_ignores_the_free_quota(tmp_path):
    proc, _, log = run_copy(tmp_path, "30", "300", used=1000)
    assert proc.returncode == 0, proc.stderr
    assert "director start" in log


def test_launch_refuses_while_a_researcher_is_running(tmp_path):
    proc, lab, log = run_copy(tmp_path, "30", active="1")
    assert proc.returncode == 1
    assert "director" not in log and "apply" not in log and "delete" not in log
    assert (lab / "job/results-rating/ledger.jsonl").exists()
