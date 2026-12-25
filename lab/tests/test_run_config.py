"""run.json holds the lab-wide run settings; render writes RUN.md from it; check refuses when they disagree."""
import json
import shutil
import subprocess
import sys

import pytest

from conftest import LAB, make_pack
from helpers import banned


def run_config(root, *args):
    return subprocess.run([sys.executable, str(root / "host/run_config.py"), *args],
                          capture_output=True, text=True, timeout=60)


def make_copy(tmp_path, **override):
    root = tmp_path / "lab"
    (root / "host").mkdir(parents=True)
    (root / "job/pod").mkdir(parents=True)
    shutil.copy2(LAB / "host/run_config.py", root / "host/run_config.py")
    shutil.copy2(LAB / "host/brief.py", root / "host/brief.py")
    shutil.copy2(LAB / "job/run.json", root / "job/run.json")
    (root / "job/wrapper").mkdir(parents=True)
    shutil.copy2(LAB / "job/wrapper/taskpack.py", root / "job/wrapper/taskpack.py")
    shutil.copy2(LAB / "job/wrapper/specgen.py", root / "job/wrapper/specgen.py")
    shutil.copytree(LAB / "job/templates", root / "job/templates")
    if override:
        config = json.loads((root / "job/run.json").read_text())
        config.update(override)
        (root / "job/run.json").write_text(json.dumps(config))
    return root


def test_real_repo_passes_check_after_render():
    for command in ("render", "check"):
        out = run_config(LAB, command)
        assert out.returncode == 0, out.stdout + out.stderr
        assert out.stdout == ""


def test_render_lists_every_setting_and_per_lane_models(tmp_path):
    root = make_copy(tmp_path, agent_models={"beta": "x/other-model"})
    assert run_config(root, "render").returncode == 0
    text = (root / "job/pod/RUN.md").read_text()
    for key in ("agent_model", "segment_min", "max_calls", "max_rows_per_hour"):
        assert f"- {key}:" in text
    assert "beta" in text and "x/other-model" in text


@pytest.mark.parametrize("key", ["agent_model", "segment_min", "max_calls", "max_rows_per_hour"])
def test_missing_setting_fails(tmp_path, key):
    root = make_copy(tmp_path)
    config = json.loads((root / "job/run.json").read_text())
    del config[key]
    (root / "job/run.json").write_text(json.dumps(config))
    for command in ("render", "check"):
        out = run_config(root, command)
        assert out.returncode == 1 and key in out.stdout + out.stderr


def test_wrong_types_fail(tmp_path):
    for bad in ({"segment_min": "20"}, {"max_calls": 0}, {"agent_model": ""}, {"agent_models": ["x"]}):
        out = run_config(make_copy(tmp_path / str(len(str(bad))), **bad), "check")
        assert out.returncode == 1, bad


def test_stale_run_md_fails(tmp_path):
    root = make_copy(tmp_path)
    assert run_config(root, "render").returncode == 0
    run_md = root / "job/pod/RUN.md"
    run_md.write_text(run_md.read_text() + "\nstale\n")
    out = run_config(root, "check")
    assert out.returncode == 1 and "RUN.md" in out.stdout + out.stderr


def test_a_model_override_for_an_unknown_lane_fails_when_a_pack_is_given(tmp_path):
    root = make_copy(tmp_path, agent_models={"gamma": "x/y"})
    pack = make_pack(tmp_path / "pack")
    assert run_config(root, "render").returncode == 0
    out = run_config(root, "check", "--pack", str(pack))
    assert out.returncode == 1 and "gamma" in out.stdout + out.stderr


def test_stage_hands_researchers_an_allowlist_of_the_pack(tmp_path):
    from helpers import git, make_repo
    root = make_copy(tmp_path)
    pack = make_pack(tmp_path / "pack")
    spec = json.loads((pack / "task.json").read_text())
    spec["check"]["final"] = {"command": "python hidden/bench.py", "metric": "p95_ms", "direction": "down",
                              "min_gain": 0.4321, "serve": "python app.py --port 8123"}
    del spec["goal"]
    spec["goal_file"] = "GOAL.md"
    (pack / "task.json").write_text(json.dumps(spec))
    (pack / "GOAL.md").write_text("Make the demo service faster.")
    (pack / "README.md").write_text("grade with python hidden/bench.py, bar 0.4321")
    make_repo(pack / "repo")
    (root / "job/ref").mkdir()

    out = run_config(root, "stage", str(pack))
    assert out.returncode == 0, out.stdout + out.stderr
    staged = root / "job/ref/pack"
    assert sorted(p.name for p in staged.iterdir()) == ["BASE", "GOAL.md", "task.json"]
    final = json.loads((staged / "task.json").read_text())["check"]["final"]
    assert final == {"command": "withheld", "metric": "p95_ms", "direction": "down"}

    # nothing the pod mounts, repo history included, names the grading side
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(root / "job/ref/repo.bundle"), str(clone)], check=True)
    seen = [git(clone, "log", "--all", "-p")]
    seen += [p.read_text(errors="replace") for p in (root / "job").rglob("*") if p.is_file() and p.suffix != ".bundle"]
    for secret in ("hidden/bench.py", "0.4321", "--port 8123", "HIDDEN FINAL CHECK"):
        assert not any(secret in text for text in seen), secret

    (staged / "stale").write_text("x")
    assert run_config(root, "stage", str(pack)).returncode == 0, "restaging must replace the earlier copy"
    assert not (staged / "stale").exists()


def test_no_application_specific_words_remain():
    source = (LAB / "host/run_config.py").read_text().lower()
    for word in banned("run_config"):
        assert word not in source


def test_stage_delivers_the_repo_as_a_bundle_with_its_base_commit(tmp_path):
    from helpers import git, make_repo
    root = make_copy(tmp_path)
    pack = make_pack(tmp_path / "pack")
    base = make_repo(pack / "repo")
    (root / "job/ref").mkdir()
    out = run_config(root, "stage", str(pack))
    assert out.returncode == 0, out.stdout + out.stderr
    assert (root / "job/ref/pack/BASE").read_text().strip() == base
    assert (root / "job/ref/repo.bundle").is_file()
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(root / "job/ref/repo.bundle"), str(clone)], check=True)
    assert git(clone, "rev-parse", "HEAD") == base
    # the repo travels only inside the bundle, never as loose files in the staged pack
    assert not (root / "job/ref/pack/repo").exists()


def test_stage_refuses_a_repo_that_is_not_a_git_checkout(tmp_path):
    root = make_copy(tmp_path)
    pack = make_pack(tmp_path / "pack")
    (root / "job/ref").mkdir()
    out = run_config(root, "stage", str(pack))
    assert out.returncode == 1 and "repo" in out.stdout + out.stderr


def test_stage_writes_the_spec_and_start_documents(tmp_path):
    from helpers import make_repo
    root = make_copy(tmp_path)
    pack = make_pack(tmp_path / "pack")
    make_repo(pack / "repo")
    (root / "job/ref").mkdir()
    assert run_config(root, "stage", str(pack)).returncode == 0
    spec = (root / "job/SPEC.md").read_text()
    assert "Make the demo service faster." in spec and "$goal" not in spec
    assert (root / "job/START.md").is_file()
    assert "HIDDEN FINAL CHECK" not in spec and "hidden/bench.py" not in spec


def test_stage_reseals_the_control_files_when_the_supervisor_is_present(tmp_path):
    from helpers import make_repo
    root = make_copy(tmp_path)
    (root / "job/wrapper/run.py").write_text(
        "import sys, pathlib\npathlib.Path(__file__).parent.parent.joinpath('sealed').write_text(' '.join(sys.argv[1:]))\n")
    pack = make_pack(tmp_path / "pack")
    make_repo(pack / "repo")
    (root / "job/ref").mkdir()
    assert run_config(root, "stage", str(pack)).returncode == 0
    assert (root / "job/sealed").read_text() == "init"
    (root / "job/wrapper/run.py").write_text("import sys\nsys.exit(4)\n")
    out = run_config(root, "stage", str(pack))
    assert out.returncode == 1 and "seal" in (out.stdout + out.stderr).lower()
