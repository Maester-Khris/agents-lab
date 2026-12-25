import json
from pathlib import Path

import pytest

import taskpack
from taskpack import TaskPackError, load

BASE = {
    "name": "llm-chat",
    "goal": "Make the chat service handle more requests per second and lower p95 latency.",
    "repo": {"path": "repo"},
    "protected": ["tests/", "bench/runner.py"],
    "check": {"final": {"command": "python hidden/bench.py", "metric": "p95_ms", "direction": "down"}},
}


def make(tmp_path, **override):
    spec = {**BASE, **override}
    spec = {k: v for k, v in spec.items() if v is not None}
    (tmp_path / "task.json").write_text(json.dumps(spec))
    return tmp_path


def test_minimal_pack_loads_with_defaults(tmp_path):
    pack = load(make(tmp_path))
    assert pack.name == "llm-chat"
    assert pack.goal.startswith("Make the chat service")
    assert [lane.name for lane in pack.lanes] == ["main"]
    assert pack.namespace == "lab-llm-chat"
    assert pack.check_final.metric == "p95_ms" and pack.check_final.direction == "down"
    assert pack.check_dev is None
    assert 1 <= pack.caps.minutes <= 360 and pack.caps.runner_requests >= 1 and pack.caps.model_calls >= 1
    assert pack.repo_path == tmp_path / "repo"


def test_goal_from_file(tmp_path):
    (tmp_path / "goal.md").write_text("Reduce memory use.\n")
    pack = load(make(tmp_path, goal=None, goal_file="goal.md"))
    assert pack.goal == "Reduce memory use."


def test_goal_inline_and_file_together_is_an_error(tmp_path):
    (tmp_path / "goal.md").write_text("x")
    with pytest.raises(TaskPackError, match="goal"):
        load(make(tmp_path, goal_file="goal.md"))


def test_missing_goal_is_an_error(tmp_path):
    with pytest.raises(TaskPackError, match="goal"):
        load(make(tmp_path, goal=None))


def test_a_pack_without_a_final_check_is_refused(tmp_path):
    with pytest.raises(TaskPackError, match="check.final"):
        load(make(tmp_path, check={"dev": {"command": "python bench.py"}}))


@pytest.mark.parametrize("final", [
    {"metric": "p95_ms", "direction": "down"},
    {"command": "x", "direction": "down"},
    {"command": "x", "metric": "p95_ms"},
    {"command": "x", "metric": "p95_ms", "direction": "sideways"},
])
def test_final_check_needs_command_metric_and_direction(tmp_path, final):
    with pytest.raises(TaskPackError, match="check.final"):
        load(make(tmp_path, check={"final": final}))


def test_dev_check_is_optional_and_read(tmp_path):
    pack = load(make(tmp_path, check={**BASE["check"], "dev": {"command": "python bench.py --quick"}}))
    assert pack.check_dev.command == "python bench.py --quick"


def test_the_final_check_may_name_a_service_to_start(tmp_path):
    final = BASE["check"]["final"]
    assert load(make(tmp_path)).check_final.serve is None
    served = load(make(tmp_path, check={"final": {**final, "serve": "python app.py --port 8000"}}))
    assert served.check_final.serve == "python app.py --port 8000"


@pytest.mark.parametrize("serve", ["", "  ", 8000, None, ["python", "app.py"]])
def test_a_bad_serve_command_is_refused(tmp_path, serve):
    with pytest.raises(TaskPackError, match="check.final.serve must be"):
        load(make(tmp_path, check={"final": {**BASE["check"]["final"], "serve": serve}}))


def test_repo_needs_exactly_one_of_path_or_url_and_a_ref_for_url(tmp_path):
    with pytest.raises(TaskPackError, match="repo"):
        load(make(tmp_path, repo={"path": "r", "url": "https://example.invalid/r.git", "ref": "main"}))
    with pytest.raises(TaskPackError, match="repo"):
        load(make(tmp_path, repo={"url": "https://example.invalid/r.git"}))
    pack = load(make(tmp_path, repo={"url": "https://example.invalid/r.git", "ref": "main"}))
    assert pack.repo_path is None and pack.repo_url == "https://example.invalid/r.git" and pack.repo_ref == "main"


@pytest.mark.parametrize("bad", ["../secrets", "/etc/passwd", "a/../../b", ""])
def test_protected_paths_must_stay_inside_the_repo(tmp_path, bad):
    with pytest.raises(TaskPackError, match="protected"):
        load(make(tmp_path, protected=[bad]))


def test_protected_matching(tmp_path):
    pack = load(make(tmp_path))
    assert pack.is_repo_protected("tests/test_a.py")
    assert pack.is_repo_protected("tests")
    assert pack.is_repo_protected("bench/runner.py")
    assert not pack.is_repo_protected("bench/runner2.py")
    assert not pack.is_repo_protected("src/app.py")
    assert pack.protected_prefixes() == ("tests/", "bench/runner.py")


def test_lanes_validated(tmp_path):
    lanes = [{"name": "async-io", "brief": "Look at blocking calls."}, {"name": "pooling", "brief": "Connections."}]
    assert [l.name for l in load(make(tmp_path, lanes=lanes)).lanes] == ["async-io", "pooling"]
    for bad in ([], [{"name": "Bad Name", "brief": "x"}], [{"name": "a", "brief": "x"}, {"name": "a", "brief": "y"}],
                [{"name": f"l{i}", "brief": "x"} for i in range(5)], [{"name": "a"}]):
        with pytest.raises(TaskPackError, match="lanes"):
            load(make(tmp_path, lanes=bad))


@pytest.mark.parametrize("caps", [{"minutes": 0}, {"minutes": 361}, {"runner_requests": 0}, {"model_calls": 101},
                                  {"minutes": "60"}, {"bogus": 1}])
def test_caps_validated(tmp_path, caps):
    with pytest.raises(TaskPackError, match="caps"):
        load(make(tmp_path, caps=caps))


def test_unknown_top_level_key_and_bad_name_are_errors(tmp_path):
    with pytest.raises(TaskPackError, match="unknown"):
        load(make(tmp_path, surprise=1))
    with pytest.raises(TaskPackError, match="name"):
        load(make(tmp_path, name="Not A Name"))


def test_hidden_folder_is_never_mountable(tmp_path):
    root = make(tmp_path)
    (root / "hidden").mkdir()
    (root / "hidden" / "bench.py").write_text("secret")
    (root / "notes.md").write_text("ok")
    (root / "docs").mkdir()
    (root / "docs" / "app.md").write_text("ok")
    names = {p.relative_to(root).as_posix() for p in load(root).mountable_files()}
    assert "notes.md" in names and "docs/app.md" in names
    assert not any(n == "hidden" or n.startswith("hidden/") for n in names)


def test_missing_or_malformed_file(tmp_path):
    with pytest.raises(TaskPackError, match="task.json"):
        load(tmp_path)
    (tmp_path / "task.json").write_text("{not json")
    with pytest.raises(TaskPackError, match="task.json"):
        load(tmp_path)


def test_the_repo_folder_and_git_data_are_not_mountable_files(tmp_path):
    root = make(tmp_path)
    (root / "repo/.git").mkdir(parents=True)
    (root / "repo/.git/config").write_text("x")
    (root / "repo/app.py").write_text("x")
    (root / "notes/.git").mkdir(parents=True)
    (root / "notes/.git/HEAD").write_text("x")
    (root / "notes/keep.md").write_text("x")
    names = {p.relative_to(root).as_posix() for p in load(root).mountable_files()}
    assert "notes/keep.md" in names
    assert not any(n.startswith("repo/") or "/.git/" in n or n.startswith(".git/") for n in names)


@pytest.mark.parametrize("path", [".", "..", "../outside", "repo/../..", "hidden", "hidden/repo"])
def test_the_repo_stays_inside_the_pack_and_apart_from_the_hidden_folder(tmp_path, path):
    with pytest.raises(TaskPackError, match="repo.path"):
        load(make(tmp_path, repo={"path": path}))


def test_a_repo_folder_need_not_exist_to_load(tmp_path):
    assert load(make(tmp_path, repo={"path": "nowhere/repo"})).repo_path.name == "repo"


@pytest.mark.parametrize("goal_file", ["hidden/goal.md", "task.json", "BASE", "./task.json", "linked.md", "linked/goal.md"])
def test_the_goal_file_cannot_point_at_the_grading_side(tmp_path, goal_file):
    root = make(tmp_path, goal_file=goal_file)
    spec = json.loads((root / "task.json").read_text())
    spec.pop("goal", None)
    (root / "task.json").write_text(json.dumps(spec))
    (root / "hidden").mkdir()
    (root / "hidden/goal.md").write_text("secret")
    (root / "BASE").write_text("x")
    (root / "linked.md").symlink_to(root / "hidden/goal.md")
    (root / "linked").symlink_to(root / "hidden")
    with pytest.raises(TaskPackError, match="goal_file"):
        load(root)
