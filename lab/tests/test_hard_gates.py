import json

from eval_runner import hard_failures, watch_once


def record(**kw):
    base = {"arm": "enforce", "case_id": "3", "repeat": 0, "visible_reasks": 0,
            "ended_routine_with_missing": False, "generic_line_shown": False}
    return json.dumps({**base, **kw})


def write(tmp_path, *lines):
    p = tmp_path / "records-enforce.jsonl"
    p.write_text("\n".join(lines) + "\n")
    return p


def test_clean_records_have_no_failures(tmp_path):
    assert hard_failures(write(tmp_path, record(), record(repeat=1, reask_count=4))) == []
    assert hard_failures(tmp_path / "missing.jsonl") == []


def test_each_hard_gate_is_named_with_its_chat(tmp_path):
    path = write(tmp_path, record(visible_reasks=1), record(case_id="8", ended_routine_with_missing=True),
                 record(case_id="9", repeat=2, generic_line_shown=True), '{"half')
    found = hard_failures(path)
    assert len(found) == 3
    assert "visible_reask" in found[0] and "3" in found[0]
    assert "ended_routine_with_missing" in found[1]
    assert "generic_line" in found[2]


def test_watch_stops_only_on_failure(tmp_path):
    stopped = []
    assert watch_once(write(tmp_path, record()), stopped.append) is False
    assert watch_once(write(tmp_path, record(visible_reasks=2)), stopped.append) is True
    assert stopped == [3]
