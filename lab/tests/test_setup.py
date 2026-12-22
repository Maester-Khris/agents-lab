"""One command prepares the cluster for a pack. It never reads or creates the key secret."""
import os
import shutil
import subprocess

import pytest

from conftest import LAB, make_pack

LANES = ("request-path", "measurement")


def run_setup(tmp_path, lanes=LANES, secret=True, dry=False, mounted=False):
    lab = tmp_path / "lab"
    for part in ("job/k8s", "job/pod"):
        shutil.copytree(LAB / part, lab / part)
    (lab / "job/wrapper").mkdir()
    shutil.copy2(LAB / "job/wrapper/taskpack.py", lab / "job/wrapper/taskpack.py")
    (lab / "host").mkdir()
    shutil.copy2(LAB / "host/setup.sh", lab / "host/setup.sh")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "minikube": 'echo "minikube $*" >> "$LOG"\n',
        "docker": 'echo "docker $*" >> "$LOG"\necho 10.1.2.3\n',
        "pgrep": f"exit {0 if mounted else 1}\n",
        "kubectl": ('echo "kubectl $*" >> "$LOG"\n'
                    'case "$*" in\n'
                    '  *"apply -f -"*) cat >> "$APPLIED"; echo "---" >> "$APPLIED" ;;\n'
                    f'  *"get secret omniroute-key"*) exit {0 if secret else 1} ;;\n'
                    'esac\n'),
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text("#!/bin/sh\n" + body)
        (bin_dir / name).chmod(0o755)
    pack = make_pack(tmp_path / "pack", lanes=lanes)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"),
           "APPLIED": str(tmp_path / "applied.yaml")}
    env.pop("DRY", None)
    env.pop("PROFILE", None)
    if dry:
        env["DRY"] = "1"
    done = subprocess.run(["bash", str(lab / "host/setup.sh"), str(pack)], capture_output=True, text=True, env=env,
                          timeout=60)
    read = lambda name: (tmp_path / name).read_text() if (tmp_path / name).exists() else ""
    return done, lab, read("log"), read("applied.yaml")


def test_it_starts_mounts_builds_and_applies_for_the_pack(tmp_path):
    done, lab, log, applied = run_setup(tmp_path)
    assert done.returncode == 0, done.stderr
    assert "minikube start -p agent" in log
    assert f"{lab}/job:/mnt/job" in log and "mount -p agent" in log
    assert "minikube image build -p agent -t lab-agent:local" in log and "image load -p agent redis:7-alpine" in log
    assert log.count("apply -f -") == 6 + len(LANES)
    assert "name: lab-demo" in applied and "10.1.2.3" in applied
    assert "__NAMESPACE__" not in applied and "__HOST_IP__" not in applied and "__LANE__" not in applied
    for lane in LANES:
        assert (lab / f"job/results-{lane}/inbox").is_dir()


def test_a_running_mount_is_reused(tmp_path):
    _, _, log, _ = run_setup(tmp_path, mounted=True)
    assert "mount -p agent" not in log


def test_a_missing_secret_is_reported_never_created(tmp_path):
    done, _, log, _ = run_setup(tmp_path, secret=False)
    assert done.returncode == 3
    assert "create secret generic omniroute-key" in done.stdout
    assert "create secret" not in log


def test_dry_run_prints_the_steps_and_runs_nothing(tmp_path):
    done, lab, log, _ = run_setup(tmp_path, dry=True)
    assert done.returncode == 0, done.stderr
    assert "minikube start" in done.stdout and "apply" in done.stdout
    assert log == "" and not (lab / "job/results-measurement").exists()


def test_any_pack_gets_storage_for_its_own_lanes(tmp_path):
    done, lab, log, applied = run_setup(tmp_path, lanes=("alpha", "beta", "gamma"))
    assert done.returncode == 0, done.stderr
    assert log.count("apply -f -") == 6 + 3
    for lane in ("alpha", "beta", "gamma"):
        assert f"name: results-{lane}," in applied and f"name: workspace-{lane}," in applied
        assert (lab / f"job/results-{lane}/inbox").is_dir()
    assert "request-path" not in applied


def test_the_script_never_touches_a_key_file():
    text = (LAB / "host/setup.sh").read_text()
    assert ".secrets" not in text and "--from-literal" not in text
