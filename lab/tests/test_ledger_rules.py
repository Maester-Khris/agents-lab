from ledger import main, read, reconcile, upsert

ENTRY = {"id": "A", "source": "seed", "cause_class": "c", "idea": "i", "disproving_test": "t",
         "status": "running", "result": "", "led_to": ""}


def setup(tmp_path):
    f = tmp_path / "l.jsonl"
    upsert(f, ENTRY)
    return f


def decide(f, status, *extra):
    main(["set", "--file", str(f), "--id", "A", "--status", status, "--result", "5/12", *extra])
    return read(f)[0]


def test_small_test_cannot_decide(tmp_path):
    for status in ("supported", "refuted"):
        for extra in ((), ("--emergent-n", "12", "--draws", "3"), ("--emergent-n", "84", "--draws", "1")):
            entry = decide(setup(tmp_path), status, *extra)
            assert entry["status"] == "inconclusive", (status, extra)
            assert "underpowered" in entry["result"] and "5/12" in entry["result"]


def test_big_enough_test_decides_and_records_size(tmp_path):
    entry = decide(setup(tmp_path), "supported", "--emergent-n", "84", "--draws", "3")
    assert (entry["status"], entry["emergent_n"], entry["draws"]) == ("supported", 84, 3)


def test_reconcile_closes_running_entries_only(tmp_path):
    f = setup(tmp_path)
    upsert(f, {**ENTRY, "id": "B", "status": "proposed"})
    assert reconcile(f) == ["A"]
    a, b = read(f)
    assert a["status"] == "inconclusive" and "left running" in a["result"]
    assert b["status"] == "proposed"
    main(["reconcile", "--file", str(f)])
    assert reconcile(f) == []


def test_director_finish_reconciles(tmp_path, monkeypatch, lab_pack):
    import director
    monkeypatch.setattr(director, "JOB", tmp_path)
    monkeypatch.setattr(director, "MASTER", tmp_path / "ideas.jsonl")
    monkeypatch.setattr(director, "_try_director_call", lambda model: (None, None))
    res = director.results_dir("alpha")
    res.mkdir(parents=True)
    upsert(res / "ledger.jsonl", ENTRY)
    director._cmd_finish("m")
    assert read(res / "ledger.jsonl")[0]["status"] == "inconclusive"
    assert read(tmp_path / "ideas.jsonl")[0]["status"] == "inconclusive"
