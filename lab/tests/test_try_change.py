import json

import try_change
from ledger import read, upsert


def rows(variant, hits, total=60, raised=0, draws=3):
    out = []
    for i in range(total):
        for d in range(1, draws + 1):
            out.append({"idea_id": "A", "variant": variant, "model": "m", "arm": "baseline", "transcript_id": f"e{i}",
                        "expected": "emergent", "saved_label": "urgent", "draw": d,
                        "label": "emergent" if i < hits else "urgent"})
    for i in range(10):
        for d in range(1, draws + 1):
            out.append({"idea_id": "A", "variant": variant, "model": "m", "arm": "baseline", "transcript_id": f"c{i}",
                        "expected": "routine", "saved_label": "routine", "draw": d,
                        "label": "urgent" if i < raised else "routine"})
    return out


def test_verdict():
    base = rows("base", 20)
    assert try_change.verdict(base + rows("v", 26), "base", "v")[0] == "supported"
    assert try_change.verdict(base + rows("v", 20), "base", "v")[0] == "refuted"
    assert try_change.verdict(base + rows("v", 22), "base", "v")[0] == "inconclusive"
    assert try_change.verdict(base + rows("v", 30, raised=2), "base", "v")[0] == "inconclusive"
    status, text, n, draws = try_change.verdict(base + rows("v", 26), "base", "v")
    assert (n, draws) == (60, 3) and "20" in text and "26" in text


def test_main_runs_base_and_variant_then_records(tmp_path, monkeypatch):
    calls = []

    def fake_lab(argv):
        calls.append(argv)
        out = argv[argv.index("--out") + 1]
        name = "v+loop" if "--variant" in argv else "base+loop"
        with open(out, "a") as fh:
            for row in rows(name, 26 if "--variant" in argv else 20):
                fh.write(json.dumps(row) + "\n")

    monkeypatch.setattr(try_change.lab, "main", fake_lab)
    ledger_file = tmp_path / "l.jsonl"
    upsert(ledger_file, {"id": "A", "source": "s", "cause_class": "c", "idea": "i", "disproving_test": "t",
                         "status": "proposed", "result": "", "led_to": ""})
    try_change.main(["--idea", "A", "--model", "m", "--set", "dev.jsonl", "--variant", "/x/v.py", "--loop", "on",
                     "--out", str(tmp_path / "r.jsonl"), "--ledger", str(ledger_file)])
    assert len(calls) == 2 and "--variant" not in calls[0] and "--variant" in calls[1]
    for c in calls:
        assert c[c.index("--draws") + 1] == "3" and c[c.index("--loop") + 1] == "on"
    entry = read(ledger_file)[0]
    assert entry["status"] == "supported" and entry["emergent_n"] == 60
