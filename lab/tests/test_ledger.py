import pytest

from ledger import FIELDS, STATUSES, main, merge, read, upsert

ENTRY = {"id": "A", "source": "seed", "cause_class": "matching", "idea": "i", "disproving_test": "t",
         "status": "proposed", "result": "", "led_to": ""}


def test_constants():
    assert set(FIELDS) == set(ENTRY)
    assert STATUSES == ("proposed", "running", "supported", "refuted", "inconclusive", "dropped")


def test_upsert_replaces_same_id(tmp_path):
    f = tmp_path / "l.jsonl"
    upsert(f, ENTRY)
    upsert(f, {**ENTRY, "status": "refuted"})
    assert [e["status"] for e in read(f)] == ["refuted"]


def test_bad_entry_rejected(tmp_path):
    for bad in ({**ENTRY, "status": "won"}, {"id": "x"}):
        with pytest.raises(ValueError):
            upsert(tmp_path / "l.jsonl", bad)


def test_read_missing_file_is_empty(tmp_path):
    assert read(tmp_path / "none.jsonl") == []


def test_merge_keeps_old_and_adds_new(tmp_path):
    master, run = tmp_path / "m.jsonl", tmp_path / "r.jsonl"
    upsert(master, ENTRY)
    upsert(master, {**ENTRY, "id": "B"})
    upsert(run, {**ENTRY, "status": "supported"})
    upsert(run, {**ENTRY, "id": "C"})
    merge(master, run)
    assert [e["id"] for e in read(master)] == ["A", "B", "C"]
    assert read(master)[0]["status"] == "supported"


def test_cli_add_and_set(tmp_path):
    import json
    f = str(tmp_path / "l.jsonl")
    main(["add", "--file", f, "--json", json.dumps(ENTRY)])
    main(["set", "--file", f, "--id", "A", "--status", "refuted", "--result", "0/5", "--led-to", "L2",
          "--emergent-n", "84", "--draws", "3"])
    entry = read(tmp_path / "l.jsonl")[0]
    assert (entry["status"], entry["result"], entry["led_to"]) == ("refuted", "0/5", "L2")
    main(["set", "--file", f, "--id", "A", "--disproving-test", "refuted if 0 more of 12"])
    assert read(tmp_path / "l.jsonl")[0]["disproving_test"] == "refuted if 0 more of 12"
    with pytest.raises(SystemExit):
        main(["set", "--file", f, "--id", "nope", "--status", "refuted"])
