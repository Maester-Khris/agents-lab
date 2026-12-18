import json

import hook
from taskpack import load


def write_pack(tmp_path):
    (tmp_path / "task.json").write_text(json.dumps({
        "name": "demo", "goal": "Be faster.", "repo": {"path": "repo"},
        "protected": ["tests/", "bench/runner.py"],
        "check": {"final": {"command": "x", "metric": "m", "direction": "down"}},
    }))
    (tmp_path / "repo").mkdir()
    return tmp_path


def env_for(tmp_path):
    return {"AGENT_TASK_PACK": str(write_pack(tmp_path)), "AGENT_REPO": str(tmp_path / "repo")}


def edit(path):
    return {"tool_name": "Edit", "tool_input": {"file_path": path}, "cwd": "/"}


def test_pack_protected_paths_block_writes(tmp_path):
    env = env_for(tmp_path)
    repo = tmp_path / "repo"
    assert "protected" in hook.decide(edit(str(repo / "tests" / "test_a.py")), env=env)
    assert hook.decide(edit(str(repo / "src" / "app.py")), env=env) is None


def test_no_pack_means_no_repo_paths_are_protected(tmp_path):
    env = {"AGENT_REPO": str(tmp_path / "repo")}
    assert hook.decide(edit(str(tmp_path / "repo" / "tests" / "test_a.py")), env=env) is None


def test_bash_redirect_into_pack_protected_path_is_blocked(tmp_path):
    env = env_for(tmp_path)
    cmd = f"echo x > {tmp_path / 'repo' / 'bench' / 'runner.py'}"
    payload = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": "/"}
    assert hook.decide(payload, env=env)


def test_lab_control_files_stay_protected_without_a_pack():
    payload = {"tool_name": "Edit", "tool_input": {"file_path": str(hook.ROOT / "wrapper" / "run.py")}, "cwd": "/"}
    assert hook.decide(payload, env={}) is not None


def test_no_application_specific_paths_remain_in_the_hook():
    source = open(hook.__file__).read().lower()
    for word in ("triage", "red_flags", "symptom", "medicoord", "backend/scripts"):
        assert word not in source
