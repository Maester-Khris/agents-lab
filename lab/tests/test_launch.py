"""One command launches one researcher per lane of a task pack; nothing is edited between runs."""
from datetime import datetime, timezone
import json
import os
import shutil
import sqlite3
import subprocess
import sys

import pytest
import yaml

from conftest import LAB, make_pack
from helpers import banned, make_repo


def render(pack, *args):
    return subprocess.run([str(LAB / "host/launch.sh"), str(pack), *args], capture_output=True, text=True,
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


def test_minutes_reach_every_lane_job(tmp_path):
    pack = make_pack(tmp_path / "pack", lanes=("alpha", "beta", "gamma"))
    out = render(pack, "120").stdout
    docs = [d for d in yaml.safe_load_all(out) if d]
    jobs = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Job"}
    assert sorted(jobs) == ["research-alpha", "research-beta", "research-gamma"]
    for index, lane in enumerate(("alpha", "beta", "gamma")):
        job = jobs[f"research-{lane}"]
        assert job["metadata"]["namespace"] == "lab-demo"
        spec = job["spec"]
        assert spec["activeDeadlineSeconds"] == 8400
        agent = spec["template"]["spec"]["containers"][0]
        assert agent["command"][4] == "2.00"
        env = {e["name"]: e["value"] for e in agent["env"]}
        assert (env["RUN_MINUTES"], env["LANE"]) == ("120", lane)
        assert env["REDIS_URL"].endswith(f"/{index}")
        assert env["AGENT_TASK_PACK"] == "/job/ref/pack" and env["AGENT_REPO"] == "/work/repo"
        assert agent["image"] == "lab-agent:local"
    assert all(d["metadata"].get("namespace") == "lab-demo" for d in docs)
    assert "__" not in out


def test_each_launch_has_its_own_run_id(tmp_path):
    pack = make_pack(tmp_path / "pack")

    def run_ids():
        jobs = [d for d in yaml.safe_load_all(render(pack).stdout) if d and d["kind"] == "Job"]
        ids = [{e["name"]: e["value"] for e in j["spec"]["template"]["spec"]["initContainers"][0]["env"]}["RUN_ID"]
               for j in jobs]
        assert len(set(ids)) == 1 and ids[0]  # all lanes of one launch share it
        return ids[0]

    assert run_ids() != run_ids()


def test_rendered_jobs_name_no_application(tmp_path):
    out = render(make_pack(tmp_path / "pack")).stdout.lower()
    assert out and not any(word in out for word in banned("cluster"))


def test_pack_caps_are_the_defaults_and_arguments_override_them(tmp_path):
    pack = make_pack(tmp_path / "pack")
    jobs = [d for d in yaml.safe_load_all(render(pack).stdout) if d and d["kind"] == "Job"]
    assert jobs[0]["spec"]["activeDeadlineSeconds"] == 60 * 60 + 1200
    jobs = [d for d in yaml.safe_load_all(render(pack, "90").stdout) if d and d["kind"] == "Job"]
    assert jobs[0]["spec"]["activeDeadlineSeconds"] == 90 * 60 + 1200




def test_bad_arguments_are_refused(tmp_path):
    pack = make_pack(tmp_path / "pack")
    for args in ([], [str(tmp_path / "missing")], [str(pack), "abc"], [str(pack), "0"], [str(pack), "1000"],
                 [str(pack), "60", "abc"], [str(pack), "60", "300", "x"]):
        done = subprocess.run([str(LAB / "host/launch.sh"), *args], capture_output=True, text=True,
                              env={**os.environ, "DRY": "1"}, timeout=60)
        assert done.returncode == 2, args


def test_limits_do_not_depend_on_the_run_length(tmp_path, lab_pack):
    import director
    assert director.MAX_CALLS_PER_RUN == 10 and director.MAX_RUNNER_REQUESTS == 300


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


def run_copy(tmp_path, *args, used=0, active="", model="x/paid-model", models=None, verdict_rc=0, leftover=None):
    """Run a copy of the launcher against stubbed kubectl and director, so nothing real is touched."""
    lab = tmp_path / "lab"
    shutil.copytree(LAB / "job/k8s", lab / "job/k8s")
    (lab / "host").mkdir()
    for name in ("launch.sh", "quota.py", "run_config.py", "brief.py"):
        shutil.copy2(LAB / "host" / name, lab / "host" / name)
    (lab / "job/pod").mkdir(parents=True, exist_ok=True)
    (lab / "job/ref").mkdir(parents=True)
    (lab / "job/wrapper").mkdir(parents=True)
    shutil.copy2(LAB / "job/wrapper/taskpack.py", lab / "job/wrapper/taskpack.py")
    shutil.copy2(LAB / "job/wrapper/specgen.py", lab / "job/wrapper/specgen.py")
    shutil.copytree(LAB / "job/templates", lab / "job/templates")
    (lab / "job/run.json").write_text(json.dumps({
        "agent_model": model, "agent_models": models or {}, "segment_min": 20, "max_calls": 400,
        "max_rows_per_hour": 120}))
    (lab / "host/verdict.py").write_text(
        "#!/usr/bin/env python3\nimport os, sys\n"
        "open(os.environ['LOG'], 'a').write('verdict ' + ' '.join(sys.argv[1:]) + '\\n')\n"
        f"sys.exit({verdict_rc})\n")
    (lab / "host/verdict.py").chmod(0o755)
    pack = make_pack(tmp_path / "pack")
    make_repo(pack / "repo")  # staging delivers the target repo as a bundle, so it must be a git checkout
    stub(lab / "host/director.py", 'echo "director $*" >> "$LOG"\n')
    stub(tmp_path / "bin/kubectl",
         'echo "kubectl $*" >> "$LOG"\n'
         'case "$*" in\n'
         '  *"apply -f -"*) cat > "$APPLIED" ;;\n'
         f'  *"get job research-beta"*) printf "%s" "{active}" ;;\n'
         'esac\n')
    call_log(tmp_path / "home/.omniroute/storage.sqlite", today_free(used))
    old = lab / "job/results-alpha"
    old.mkdir()
    (old / "ledger.jsonl").write_text('{"id": "OLD"}\n')
    if leftover:
        stale = lab / "job/results-beta" / leftover
        stale.parent.mkdir(parents=True)
        stale.write_text("stale")
    env = {**os.environ, "HOME": str(tmp_path / "home"), "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
           "LOG": str(tmp_path / "log"), "APPLIED": str(tmp_path / "applied.yaml")}
    env.pop("DRY", None)
    proc = subprocess.run([str(lab / "host/launch.sh"), str(pack), *args], capture_output=True, text=True, env=env,
                          timeout=60)
    log = (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""
    return proc, lab, log


def test_launch_keeps_the_last_run_stages_the_pack_then_starts_director_jobs_watch_and_finish(tmp_path):
    proc, lab, log = run_copy(tmp_path, "30")
    assert proc.returncode == 0, proc.stderr
    steps = [line for line in log.splitlines() if line.startswith("director") or "apply -f -" in line]
    pack_arg = f"--pack {tmp_path / 'pack'}"
    assert steps == [f"director {pack_arg} start", "kubectl -n lab-demo apply -f -",
                     f"director {pack_arg} watch", f"director {pack_arg} finish"]
    applied = (tmp_path / "applied.yaml").read_text()
    assert "name: research-alpha" in applied and "name: research-beta" in applied
    kept = list((lab / "host/runs").glob("*/results-alpha/ledger.jsonl"))
    assert [k.read_text() for k in kept] == ['{"id": "OLD"}\n']
    for lane in ("alpha", "beta"):
        results = lab / f"job/results-{lane}"
        assert (results / "inbox").is_dir() and not (results / "ledger.jsonl").exists()
        assert (results / "progress.md").read_text() == "STATUS: NOT_STARTED\n"
    assert (lab / "job/ref/pack/task.json").is_file() and not (lab / "job/ref/pack/hidden").exists()


def test_launch_refuses_when_too_few_free_requests_are_left(tmp_path):
    proc, lab, log = run_copy(tmp_path, "30", "300", used=401, model="openrouter/meta/m:free")
    assert proc.returncode == 1
    assert "599" in proc.stdout + proc.stderr
    assert "director" not in log and "apply" not in log
    assert (lab / "job/results-alpha/ledger.jsonl").exists()


def test_launch_with_a_paid_researcher_ignores_the_free_quota(tmp_path):
    proc, _, log = run_copy(tmp_path, "30", "300", used=1000)
    assert proc.returncode == 0, proc.stderr
    assert "director" in log


def test_one_free_lane_model_is_enough_to_need_the_quota(tmp_path):
    proc, _, log = run_copy(tmp_path, "30", "300", used=1000, models={"beta": "openrouter/meta/m:free"})
    assert proc.returncode == 1 and "director" not in log


def test_launch_uses_per_lane_models(tmp_path):
    proc, _, log = run_copy(tmp_path, "30", models={"beta": "x/beta-model"})
    assert proc.returncode == 0, proc.stderr
    applied = yaml.safe_load_all((tmp_path / "applied.yaml").read_text())
    models = {}
    for d in applied:
        if d and d["kind"] == "Job":
            env = {e["name"]: e["value"] for e in d["spec"]["template"]["spec"]["containers"][0]["env"]}
            models[env["LANE"]] = env["AGENT_MODEL"]
    assert models == {"alpha": "x/paid-model", "beta": "x/beta-model"}


def test_launch_refuses_while_a_researcher_is_running(tmp_path):
    proc, lab, log = run_copy(tmp_path, "30", active="1")
    assert proc.returncode == 1
    assert "director" not in log and "apply" not in log and "delete" not in log
    assert (lab / "job/results-alpha/ledger.jsonl").exists()


def test_the_cluster_files_name_no_application():
    for path in (LAB / "job/k8s").glob("*.yaml"):
        text = path.read_text().lower()
        assert "namespace: __namespace__" in text or "__namespace__" in text or path.name == "00-namespace.yaml", path.name


def test_the_cluster_files_hold_no_banned_words():
    for path in (LAB / "job/k8s").glob("*.yaml"):
        assert not any(word in path.read_text().lower() for word in banned("cluster")), path.name


@pytest.mark.parametrize("rc", [0, 1, 2])
def test_the_verdict_runs_last_and_decides_the_exit_code(tmp_path, rc):
    proc, _, log = run_copy(tmp_path, "30", verdict_rc=rc)
    assert proc.returncode == rc, proc.stderr
    assert log.splitlines()[-1] == f"verdict {tmp_path / 'pack'}"


@pytest.mark.parametrize("leftover", ["final.patch", "verdict.json", ".agent-state/run.json"])
def test_leftovers_of_a_run_without_a_ledger_cannot_reach_the_next_verdict(tmp_path, leftover):
    proc, lab, _ = run_copy(tmp_path, "30", leftover=leftover)
    assert proc.returncode == 0, proc.stderr
    assert not (lab / "job/results-beta" / leftover).exists()
    assert list((lab / "host/runs").glob(f"*/results-beta/{leftover}"))
