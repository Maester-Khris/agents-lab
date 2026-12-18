import json
import subprocess

import pytest

import director
from director import build_pack, call_agy, count_runner_requests, parse_ideas, sandbox_prefix, write_note


def results_dir(tmp_path):
    results = tmp_path / "results"
    (results / "inbox").mkdir(parents=True)
    (results / "ledger.jsonl").write_text("{}\n")
    return results


def all_text(folder):
    return "".join(p.read_text() for p in folder.rglob("*") if p.is_file())


def test_pack_copies_results_and_extras(tmp_path):
    results = results_dir(tmp_path)
    (results / "REPORT.md").write_text("REPORTTEXT")
    extra = tmp_path / "llm_agent.py"
    extra.write_text("CODETEXT")
    build_pack(results, tmp_path / "pack", [extra])
    assert "REPORTTEXT" in all_text(tmp_path / "pack") and "CODETEXT" in all_text(tmp_path / "pack")


def test_pack_refuses_links(tmp_path):
    results = results_dir(tmp_path)
    secret = tmp_path / "secret"
    secret.write_text("SECRET")
    (results / "REPORT.md").symlink_to(secret)
    build_pack(results, tmp_path / "pack", [])
    assert "SECRET" not in all_text(tmp_path / "pack")


def test_pack_over_cap(tmp_path):
    results = results_dir(tmp_path)
    (results / "REPORT.md").write_text("x" * 100)
    with pytest.raises(ValueError):
        build_pack(results, tmp_path / "pack", [], cap=50)


def test_note_never_follows_a_link(tmp_path):
    results = results_dir(tmp_path)
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (results / "inbox" / "NOTE-1.md").symlink_to(victim)
    with pytest.raises(OSError):
        write_note(results, 1, "x")
    assert victim.read_text() == "keep"


def test_note_refuses_a_linked_inbox(tmp_path):
    results = results_dir(tmp_path)
    (results / "inbox").rmdir()
    (tmp_path / "elsewhere").mkdir()
    (results / "inbox").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):
        write_note(results, 1, "x")
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_note_is_not_overwritten(tmp_path):
    results = results_dir(tmp_path)
    assert write_note(results, 1, "first").read_text() == "first"
    with pytest.raises(FileExistsError):
        write_note(results, 1, "second")


def fake_run(code=0, out="", error=None, seen=None):
    def run(cmd, **kwargs):
        if seen is not None:
            seen.append((cmd, kwargs))
        if error:
            raise error
        return subprocess.CompletedProcess(cmd, code, out, "")
    return run


def test_call_agy_command(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(director, "DIRECTOR_HOME", tmp_path / "dhome")
    monkeypatch.setattr(director.subprocess, "run", fake_run(out="ideas", seen=seen))
    assert call_agy(tmp_path, "gemini-4-neon-high") == "ideas"
    cmd, kwargs = seen[0]
    assert cmd[0] == "bwrap" and "/opt/agy" in cmd and "--sandbox" in cmd and "--clearenv" in cmd and "gemini-4-neon-high" in cmd
    assert not any("dangerously" in part for part in cmd)
    assert str(tmp_path) in cmd and kwargs["timeout"] == 600


@pytest.mark.parametrize("run", [fake_run(code=1, out="x"), fake_run(out="  \n"),
                                 fake_run(error=subprocess.TimeoutExpired("agy", 1)),
                                 fake_run(error=FileNotFoundError("agy"))])
def test_failed_call_returns_none(tmp_path, monkeypatch, run):
    monkeypatch.setattr(director, "DIRECTOR_HOME", tmp_path / "dhome")
    monkeypatch.setattr(director.subprocess, "run", run)
    assert call_agy(tmp_path, "m") is None


def test_parse_ideas():
    assert parse_ideas('text\n```json\n[{"idea":"x"}]\n```') == [{"idea": "x"}]
    assert parse_ideas("no change") == [] == parse_ideas("```json\n{bad\n```")
    assert parse_ideas('```json\n{"idea":"x"}\n```') == []


def test_count_runner_requests():
    log = ("OK 200 /v1/messages?beta=true rating\nOK 429 /v1/messages questions\nOK 200 /v1/messages rating\n"
           "OK 200 /v1/messages/count_tokens rating\nOK 200 /v1/chat/completions questions\n"
           "OK 200 /v1/messages -\nBLOCK POST /v1/messages model is not a free route\n")
    assert count_runner_requests(log) == {"rating": 2, "questions": 1}


def test_sandbox_really_hides_the_owners_files(tmp_path):
    pack, secret = tmp_path / "pack", tmp_path / "secret"
    pack.mkdir()
    (pack / "note").write_text("VISIBLE")
    secret.write_text("SECRET")
    prefix = sandbox_prefix(pack, tmp_path / "dhome")
    done = subprocess.run([*prefix, "sh", "-c", f"cat note; cat {secret}; ls /home"], capture_output=True, text=True)
    assert "VISIBLE" in done.stdout and "SECRET" not in done.stdout
    assert done.stdout.split()[-1].endswith("director")


def test_job_not_yet_active_is_not_over():
    assert not director.job_over("")
    assert director.job_over("1")

def record(case="18", expected="emergent", arm="enforce", repeat=0):
    return {"arm": arm, "case_id": case, "repeat": repeat, "expected": expected, "final_severity": "urgent",
            "patient_turns": ["a", "b"], "system_responses": ["q", "VERDICT"]}


def lanes(tmp_path, monkeypatch):
    monkeypatch.setattr(director, "JOB", tmp_path)
    rating, questions = director.results_dir("rating"), director.results_dir("questions")
    for folder in (rating, questions):
        (folder / "inbox").mkdir(parents=True)
    return rating, questions


def put_run(questions, name, records, tail=""):
    run = questions / "runs" / name
    run.mkdir(parents=True)
    path = run / "records-enforce.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records) + tail)
    (run / "records-enforce.jsonl.manifest.json").write_text(json.dumps({"harness_git_commit": "abcdef1234567"}))
    return path


def test_lanes_and_their_folders(tmp_path, monkeypatch):
    rating, questions = lanes(tmp_path, monkeypatch)
    assert director.LANES == ("rating", "questions")
    assert rating == tmp_path / "results-rating" and questions == tmp_path / "results-questions"
    assert director.MAX_CALLS_PER_RUN == 10


def test_live_rows_reach_rating_without_held_out_cases(tmp_path, monkeypatch):
    rating, questions = lanes(tmp_path, monkeypatch)
    put_run(questions, "r1", [record("18"), record("17"), record("17", "urgent")], tail='{"arm": "enf')
    assert director.sync_live(questions, rating) == 2
    live = rating / "inbox" / "live.jsonl"
    first = live.read_text()
    rows = [json.loads(line) for line in first.splitlines()]
    assert {(r["case_id"], r["expected"]) for r in rows} == {("18", "emergent"), ("17", "urgent")}
    assert all(r["id"].startswith("live-r1-abcdef1:enforce:") for r in rows)
    assert "VERDICT" not in first
    assert director.sync_live(questions, rating) == 2 and live.read_text() == first


def test_live_sync_never_follows_a_link(tmp_path, monkeypatch):
    rating, questions = lanes(tmp_path, monkeypatch)
    secret = tmp_path / "secret.jsonl"
    secret.write_text(json.dumps(record("18")) + "\n")
    path = put_run(questions, "r1", [])
    path.unlink()
    path.symlink_to(secret)
    (questions / "runs" / "linked").symlink_to(tmp_path)
    assert director.sync_live(questions, rating) == 0


def test_live_sync_refuses_a_linked_output(tmp_path, monkeypatch):
    rating, questions = lanes(tmp_path, monkeypatch)
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (rating / "inbox" / "live.jsonl").symlink_to(victim)
    put_run(questions, "r1", [record("18")])
    director.sync_live(questions, rating)
    assert victim.read_text() == "keep"


def test_when_to_call_the_director():
    assert director.should_call(600, 0, True, False) and director.should_call(600, 0, False, True)
    assert not director.should_call(599, 0, True, True)
    assert not director.should_call(5000, 0, False, False)


def test_ideas_go_to_their_lane(tmp_path, monkeypatch):
    rating, questions = lanes(tmp_path, monkeypatch)
    director.add_ideas([{"idea": "a", "lane": "questions"}, {"idea": "b"}, {"idea": "c", "lane": "nope"}], "D1")
    q = director.ledger.read(questions / "ledger.jsonl")
    r = director.ledger.read(rating / "ledger.jsonl")
    assert [e["id"] for e in q] == ["D1-1"] and [e["id"] for e in r] == ["D1-2", "D1-3"]
    assert all(e["status"] == "proposed" and e["source"] == "director" for e in q + r)


def test_a_note_reaches_both_inboxes(tmp_path, monkeypatch):
    rating, questions = lanes(tmp_path, monkeypatch)
    director.write_notes(1, "look at case 18")
    for folder in (rating, questions):
        assert (folder / "inbox" / "NOTE-1.md").read_text() == "look at case 18"


def test_merging_two_lanes_loses_nothing():
    master = [{"id": "L1", "status": "proposed"}, {"id": "R1-D1-1", "status": "proposed"}]
    runs = {"rating": [{"id": "L1", "status": "supported"}, {"id": "R1-D1-1", "status": "proposed"},
                       {"id": "LAB-1", "status": "refuted"}],
            "questions": [{"id": "L1", "status": "proposed"}, {"id": "R1-D1-1", "status": "refuted"},
                          {"id": "LAB-1", "status": "supported"}]}
    merged = {e["id"]: e["status"] for e in director.merge_ledgers(master, runs)}
    assert merged == {"L1": "supported", "R1-D1-1": "refuted",
                      "R2-rating-LAB-1": "refuted", "R2-questions-LAB-1": "supported"}
