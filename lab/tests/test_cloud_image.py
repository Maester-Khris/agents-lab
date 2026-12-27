"""The two images, read from the files: the sandbox's holds tools only, the job's continues from it. Nothing is built."""
import re

from conftest import LAB

CLOUD = LAB / "cloud"


def _stages():
    """The Dockerfile's stages as (base, name, instructions), comments dropped and continued lines joined."""
    text = (CLOUD / "Dockerfile").read_text(encoding="utf-8")
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#")).replace("\\\n", " ")
    stages = []
    for line in filter(None, map(str.strip, text.splitlines())):
        if line.startswith("FROM "):
            _, base, *rest = line.split()
            stages.append((base, rest[1] if rest else None, []))
        else:
            stages[-1][2].append(line)
    return stages


def test_the_sandbox_stage_holds_tools_and_nothing_of_the_program():
    base, name, lines = _stages()[0]
    assert name == "sandbox"
    assert re.fullmatch(r"mirror\.gcr\.io/library/python:3\.12-slim@sha256:[0-9a-f]{64}", base)
    assert not any(line.startswith(("COPY", "ADD", "USER", "ENV")) for line in lines)
    run = " ".join(line for line in lines if line.startswith("RUN"))
    for needed in ("git", "bubblewrap", "/pack/repo", "/pack/hidden"):
        assert needed in run
    assert "venv" not in run and "pip" not in run


def test_the_jobs_image_is_the_last_stage_and_runs_as_lab():
    stages = _stages()
    assert len(stages) == 2
    base, _, lines = stages[-1]
    assert base == "sandbox"
    assert [line for line in lines if line.startswith("USER")] == ["USER lab"]
    assert any("requirements.txt" in line for line in lines)


def test_the_build_makes_both_images_under_two_names():
    text = (CLOUD / "cloudbuild.yaml").read_text(encoding="utf-8")
    assert "--target, sandbox" in text
    assert text.count('"${_SANDBOX_IMAGE}"') == 2 and text.count('"${_IMAGE}"') == 2  # built and pushed
