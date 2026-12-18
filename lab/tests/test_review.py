import json

import director


def test_reviews_are_due_once_at_each_quarter():
    done = set()
    assert director.review_due(0.1, done) is None
    assert director.review_due(0.3, done) == 0.25
    done.add(0.25)
    assert director.review_due(0.3, done) is None
    assert director.review_due(0.8, done) == 0.5
    done.update({0.5, 0.75})
    assert director.review_due(0.99, done) is None


def test_parse_review_is_strict_about_actions():
    reply = 'x\n```json\n{"lanes": {"rating": "redirect", "questions": "pause", "other": "pause"}, "notes": "too few chats"}\n```'
    review = director.parse_review(reply)
    assert review == {"lanes": {"rating": "redirect", "questions": "pause"}, "notes": "too few chats"}
    assert director.parse_review("nonsense") == {"lanes": {}, "notes": ""}
    assert director.parse_review('```json\n{"lanes": {"rating": "delete"}}\n```')["lanes"] == {}


def test_apply_review_writes_each_lane_its_own_order(tmp_path, monkeypatch):
    monkeypatch.setattr(director, "JOB", tmp_path)
    director.apply_review(4, {"lanes": {"rating": "redirect", "questions": "pause"}, "notes": "too few chats"})
    rating = (director.results_dir("rating") / "inbox" / "NOTE-4.md").read_text()
    questions = (director.results_dir("questions") / "inbox" / "NOTE-4.md").read_text()
    assert "DIRECTOR REVIEW: REDIRECT" in rating and "too few chats" in rating
    assert "DIRECTOR REVIEW: PAUSE" in questions


def test_pack_shows_the_setup_and_progress(tmp_path, monkeypatch):
    res = {lane: tmp_path / f"results-{lane}" for lane in director.LANES}
    for lane, d in res.items():
        d.mkdir()
        (d / "progress.md").write_text(f"progress of {lane}")
    dest = tmp_path / "pack"
    dest.mkdir()
    director.build_pack(res, dest, [director.LAB / "job" / "run.json"])
    text = "".join(p.read_text(errors="replace") for p in dest.rglob("*") if p.is_file())
    assert "progress of rating" in text and "progress of questions" in text and "system_model" in text
    assert director.LAB / "job" / "run.json" in director.EXTRA


def test_review_prompt_asks_the_right_questions():
    for word in ("setup", "sample", "pause", "redirect"):
        assert word in director.REVIEW_PROMPT.lower()


def test_replication_goes_to_the_other_lane_without_the_result():
    entry = {"id": "A", "idea": "broaden the definition", "status": "supported", "result": "SECRET 30/60"}
    done = set()
    notes = director.replication_notes({"rating": [entry], "questions": []}, done)
    assert len(notes) == 1
    lane, text = notes[0]
    assert lane == "questions" and "broaden the definition" in text and "SECRET" not in text
    assert director.replication_notes({"rating": [entry], "questions": []}, done) == []
    assert director.replication_notes({"rating": [{**entry, "id": "B", "status": "refuted"}], "questions": []}, done) == []


def test_review_and_replication_notes_leave_the_idea_calls_alone():
    src = (director.LAB / "host" / "director.py").read_text()
    assert "_calls_used() - extra_notes < MAX_CALLS_PER_RUN - 1" in src
    assert director.MAX_CALLS_PER_RUN == 10 and director.MAX_REVIEWS == 3


def test_watch_does_not_replicate_results_from_earlier_runs():
    src = (director.LAB / "host" / "director.py").read_text()
    assert 'if entry.get("status") == "supported"' in src and "replicated_done: set = {" in src
