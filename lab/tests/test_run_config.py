"""run.json is the single run configuration; launch refuses when files disagree."""
import shutil
import subprocess
import sys

from conftest import LAB


def run_config(root, *args):
    return subprocess.run(
        [sys.executable, str(root / "host/run_config.py"), *args],
        capture_output=True, text=True, timeout=60,
    )


def make_copy(tmp_path):
    root = tmp_path / "lab"
    (root / "host").mkdir(parents=True)
    shutil.copy2(LAB / "host/run_config.py", root / "host/run_config.py")
    (root / "job/pod/lanes").mkdir(parents=True)
    shutil.copy2(LAB / "job/run.json", root / "job/run.json")
    shutil.copy2(LAB / "job/pod/eval-env.sh", root / "job/pod/eval-env.sh")
    shutil.copy2(LAB / "job/SPEC.md", root / "job/SPEC.md")
    shutil.copy2(LAB / "job/START.md", root / "job/START.md")
    shutil.copy2(LAB / "job/pod/rules.md", root / "job/pod/rules.md")
    for lane in (LAB / "job/pod/lanes").glob("*.md"):
        shutil.copy2(lane, root / "job/pod/lanes" / lane.name)
    out = run_config(root, "render")
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout == ""
    return root


def test_real_repo_passes_check_after_render():
    render = subprocess.run(
        [sys.executable, str(LAB / "host/run_config.py"), "render"],
        capture_output=True, text=True, timeout=60,
    )
    assert render.returncode == 0, render.stdout + render.stderr
    assert render.stdout == ""
    check = subprocess.run(
        [sys.executable, str(LAB / "host/run_config.py"), "check"],
        capture_output=True, text=True, timeout=60,
    )
    assert check.returncode == 0, check.stdout + check.stderr
    assert check.stdout == ""


def test_changed_floor_name_fails(tmp_path):
    root = make_copy(tmp_path)
    spec = root / "job/SPEC.md"
    spec.write_text(spec.read_text() + "\nFloor: floor-other.jsonl\n")
    out = run_config(root, "check")
    assert out.returncode == 1
    assert "floor-other" in out.stdout + out.stderr


def test_changed_system_model_fails(tmp_path):
    root = make_copy(tmp_path)
    env = root / "job/pod/eval-env.sh"
    text = env.read_text()
    assert "openrouter/openai/gpt-oss-120b" in text
    env.write_text(text.replace("openrouter/openai/gpt-oss-120b", "openrouter/openai/other-model"))
    out = run_config(root, "check")
    assert out.returncode == 1
    assert "SYSTEM_MODEL" in out.stdout + out.stderr


def test_stale_run_md_fails(tmp_path):
    root = make_copy(tmp_path)
    run_md = root / "job/pod/RUN.md"
    run_md.write_text(run_md.read_text() + "\nstale\n")
    out = run_config(root, "check")
    assert out.returncode == 1
    assert "RUN.md" in out.stdout + out.stderr
