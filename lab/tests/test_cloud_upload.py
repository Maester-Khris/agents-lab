"""What is sent to build the cloud image: the program's own code, and nothing private."""
import os
import shutil
import subprocess
import sys

import pytest

from conftest import LAB

ROOT = LAB.parent
needs_gcloud = pytest.mark.skipif(shutil.which("gcloud") is None, reason="needs gcloud to list the upload")

WANTED = {
    "lab/cloud/run_local.py", "lab/cloud/requirements.txt", "lab/cloud/Dockerfile", "lab/cloud/cloudbuild.yaml",
    "lab/host/verdict.py", "lab/job/wrapper/taskpack.py",
    "examples/llm-chat-blocking/task.json", "examples/llm-chat-blocking/setup.sh",
    "examples/llm-chat-blocking/source/app.py", "examples/llm-chat-blocking/source/tests/test_app.py",
    "examples/llm-chat-blocking/hidden/bench.py",
    "examples/llm-chat-blocking/source/llm_client.py", "examples/llm-chat-blocking/source/README.md",
    "examples/llm-chat-blocking/source/scripts/quick_load.py",
}
PRIVATE = {
    ".env", "artifacts/notes.md", "lab/cloud/.env", "lab/cloud/__pycache__/contract.cpython-312.pyc",
    "lab/tests/banned-words.local.json", "lab/tests/test_gate.py", "lab/host/runs/run.json",
    "lab/host/lab-state/state.json", "lab/host/director-login.sh", "lab/job/SPEC.md", "lab/job/ref/base",
    "lab/job/results-measurement/out.txt", "lab/job/pod/RUN.md", "examples/llm-chat-blocking/repo/app.py",
    "docs/decisions.md", "secret.txt",
    # Left by local runs inside folders that are partly uploaded.
    "lab/cloud/results/run.json", "lab/cloud/run.jsonl", "lab/cloud/work/run.json", "lab/cloud/artifacts/notes.md",
    "lab/cloud/.venv/pyvenv.cfg", "lab/cloud/sa-key.json", "lab/cloud/.netrc",
    "examples/llm-chat-blocking/source/data/session.jsonl", "examples/llm-chat-blocking/source/results/out.json",
    "examples/llm-chat-blocking/source/.venv/pyvenv.cfg", "examples/llm-chat-blocking/hidden/results.json",
}


def _listed(directory):
    done = subprocess.run(["gcloud", "meta", "list-files-for-upload", str(directory)], cwd=directory,
                          capture_output=True, text=True, check=True, timeout=120,
                          env={**os.environ, "CLOUDSDK_CORE_DISABLE_PROMPTS": "1"})
    return set(done.stdout.splitlines())


@needs_gcloud
def test_only_the_program_is_uploaded(tmp_path):
    for name in WANTED | PRIVATE:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    shutil.copy(ROOT / ".gcloudignore", tmp_path / ".gcloudignore")
    assert _listed(tmp_path) == WANTED


@needs_gcloud
def test_every_tracked_file_of_the_example_pack_is_uploaded():
    """The patterns name file types, so a new kind of pack file must not be dropped unnoticed."""
    pack = "examples/llm-chat-blocking"
    tracked = subprocess.run(["git", "ls-files", f"{pack}/source", f"{pack}/hidden"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.split()
    assert tracked and set(tracked) <= _listed(ROOT)


@needs_gcloud
def test_the_uploaded_files_alone_start_the_program(tmp_path):
    for name in _listed(ROOT):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    done = subprocess.run([sys.executable, str(tmp_path / "lab" / "cloud" / "run_local.py"), "--help"],
                          cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


def test_the_image_has_a_pinned_base_and_no_root_user():
    lines = (LAB / "cloud" / "Dockerfile").read_text().splitlines()
    assert any(line.startswith("FROM mirror.gcr.io/library/python:3.12-slim@sha256:") for line in lines)
    users = [line.split()[1] for line in lines if line.startswith("USER ")]
    assert users and users[-1] == "lab"


def test_the_build_log_goes_where_the_build_identity_may_write():
    """The build identity may write to Cloud Logging, not to a log bucket (infra/main.tf)."""
    assert "logging: CLOUD_LOGGING_ONLY" in (ROOT / "lab/cloud/cloudbuild.yaml").read_text(encoding="utf-8")
