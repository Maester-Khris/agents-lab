import json
import subprocess

import pytest

import director

pytestmark = pytest.mark.usefixtures("lab_pack")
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
    extra = tmp_path / "service.py"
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
    assert kwargs["env"] == {}  # bwrap stays on inside the sandbox, holding whatever it was started with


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
    log = ("OK 200 /v1/messages?beta=true alpha\nOK 429 /v1/messages beta\nOK 200 /v1/messages alpha\n"
           "OK 200 /v1/messages/count_tokens alpha\nOK 200 /v1/chat/completions beta\n"
           "OK 200 /v1/messages -\nBLOCK POST /v1/messages model is not a free route\n")
    assert count_runner_requests(log) == {"alpha": 2, "beta": 1}


def test_sandbox_really_hides_the_owners_files(tmp_path):
    pack, secret = tmp_path / "pack", tmp_path / "secret"
    pack.mkdir()
    (pack / "note").write_text("VISIBLE")
    secret.write_text("SECRET")
    prefix = sandbox_prefix(pack, tmp_path / "dhome")
    done = subprocess.run([*prefix, "sh", "-c", f"cat note; cat {secret}; ls /home"], capture_output=True, text=True, env={})
    assert "VISIBLE" in done.stdout and "SECRET" not in done.stdout
    assert done.stdout.split()[-1].endswith("director")


def test_job_not_yet_active_is_not_over():
    assert not director.job_over("")
    assert director.job_over("1")

def lanes(tmp_path, monkeypatch):
    monkeypatch.setattr(director, "JOB", tmp_path)
    alpha, beta = director.results_dir("alpha"), director.results_dir("beta")
    for folder in (alpha, beta):
        (folder / "inbox").mkdir(parents=True)
    return alpha, beta


def test_lanes_and_their_folders(tmp_path, monkeypatch):
    alpha, beta = lanes(tmp_path, monkeypatch)
    assert director.LANES == ("alpha", "beta")
    assert alpha == tmp_path / "results-alpha" and beta == tmp_path / "results-beta"
    assert director.MAX_CALLS_PER_RUN == 10


def test_when_to_call_the_director():
    assert director.should_call(600, 0, True, False) and director.should_call(600, 0, False, True)
    assert not director.should_call(599, 0, True, True)
    assert not director.should_call(5000, 0, False, False)


def test_ideas_go_to_their_lane(tmp_path, monkeypatch):
    alpha, beta = lanes(tmp_path, monkeypatch)
    director.add_ideas([{"idea": "a", "lane": "beta"}, {"idea": "b"}, {"idea": "c", "lane": "nope"}], "D1")
    q = director.ledger.read(beta / "ledger.jsonl")
    r = director.ledger.read(alpha / "ledger.jsonl")
    assert [e["id"] for e in q] == ["D1-1"] and [e["id"] for e in r] == ["D1-2", "D1-3"]
    assert all(e["status"] == "proposed" and e["source"] == "director" for e in q + r)


def test_a_note_reaches_both_inboxes(tmp_path, monkeypatch):
    alpha, beta = lanes(tmp_path, monkeypatch)
    director.write_notes(1, "look at the slow query")
    for folder in (alpha, beta):
        assert (folder / "inbox" / "NOTE-1.md").read_text() == "look at the slow query"


def test_merging_two_lanes_loses_nothing():
    master = [{"id": "L1", "status": "proposed"}, {"id": "R1-D1-1", "status": "proposed"}]
    runs = {"alpha": [{"id": "L1", "status": "supported"}, {"id": "R1-D1-1", "status": "proposed"},
                       {"id": "LAB-1", "status": "refuted"}],
            "beta": [{"id": "L1", "status": "proposed"}, {"id": "R1-D1-1", "status": "refuted"},
                          {"id": "LAB-1", "status": "supported"}]}
    merged = {e["id"]: e["status"] for e in director.merge_ledgers(master, runs)}
    assert merged == {"L1": "supported", "R1-D1-1": "refuted",
                      "R2-alpha-LAB-1": "refuted", "R2-beta-LAB-1": "supported"}
