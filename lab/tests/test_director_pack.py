import pytest

import director

pytestmark = pytest.mark.usefixtures("lab_pack")


def test_pack_sets_lanes_namespace_and_caps(lab_pack):
    assert director.LANES == ("alpha", "beta")
    assert director.NAMESPACE == "lab-demo"
    assert director.MAX_CALLS_PER_RUN == 10 and director.MAX_RUNNER_REQUESTS == 300 and director.RUN_MINUTES == 60


def test_state_and_master_ledger_live_under_the_state_dir(tmp_path):
    assert director.MASTER == tmp_path / "state" / "ideas.jsonl"
    assert director.COUNTER_FILE.parent == tmp_path / "state"


def test_prompts_are_built_from_the_pack():
    for prompt in (director.PROMPT, director.REVIEW_PROMPT):
        assert "alpha" in prompt and "beta" in prompt
    assert "Make the demo service faster." in director.PROMPT
    assert "Brief for the alpha lane." in director.PROMPT and "Brief for the beta lane." in director.PROMPT
    assert "json" in director.PROMPT.lower() and "no change" in director.PROMPT


def test_context_is_the_packs_mountable_files_and_never_the_hidden_check(lab_pack):
    names = {p.name for p in director.EXTRA}
    assert "context.md" in names and "task.json" in names
    assert "bench.py" not in names


def test_unknown_or_missing_lane_goes_to_the_first_lane(tmp_path, monkeypatch):
    monkeypatch.setattr(director, "JOB", tmp_path)
    for lane in director.LANES:
        (director.results_dir(lane) / "inbox").mkdir(parents=True)
    director.add_ideas([{"idea": "a", "lane": "beta"}, {"idea": "b"}, {"idea": "c", "lane": "nope"}], "D1")
    first = director.ledger.read(director.results_dir("alpha") / "ledger.jsonl")
    second = director.ledger.read(director.results_dir("beta") / "ledger.jsonl")
    assert [e["id"] for e in second] == ["D1-1"] and [e["id"] for e in first] == ["D1-2", "D1-3"]


def test_review_only_accepts_the_packs_lanes():
    reply = '```json\n{"lanes": {"alpha": "pause", "gamma": "pause"}, "notes": "n"}\n```'
    assert director.parse_review(reply)["lanes"] == {"alpha": "pause"}


def test_kubectl_uses_the_packs_namespace():
    assert director.kubectl_args("get", "job", "research-alpha") == [
        "kubectl", "-n", "lab-demo", "get", "job", "research-alpha"]


def test_cli_takes_a_pack_and_applies_it(lab_pack, monkeypatch):
    seen = {}
    monkeypatch.setattr(director, "_cmd_start", lambda model: seen.update(lanes=director.LANES))
    director.main(["--pack", str(lab_pack), "start"])
    assert seen["lanes"] == ("alpha", "beta")


def test_cli_without_a_pack_refuses(monkeypatch):
    monkeypatch.delenv("AGENT_TASK_PACK", raising=False)
    with pytest.raises(SystemExit):
        director.main(["start"])


def test_no_application_specific_code_remains():
    source = open(director.__file__).read().lower()
    for word in ("triage", "transcripts", "sync_live", "start-repo", "agy-triage", '"rating"', '"questions"', "kb /"):
        assert word not in source
