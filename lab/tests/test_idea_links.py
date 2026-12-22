"""Every result row names the idea it tested, so no tested idea is left "proposed"."""
import json
import sys

import pytest

from conftest import LAB

sys.path.insert(0, str(LAB / "job/wrapper"))
import check_report  # noqa: E402

DONE = {"id": "D1-1", "source": "director", "status": "refuted"}
OPEN = {"id": "D1-2", "source": "director", "status": "proposed"}


def gate(tmp_path, *rows):
    (tmp_path / "results.jsonl").write_text("".join(r if isinstance(r, str) else json.dumps(r) + "\n" for r in rows))
    (tmp_path / "ledger.jsonl").write_text(json.dumps(DONE) + "\n" + json.dumps(OPEN) + "\n")
    return " / ".join(check_report.check_results_and_ledger(tmp_path))


def test_rows_tied_to_a_decided_idea_pass(tmp_path):
    assert gate(tmp_path, {"idea": "D1-1", "p95_ms": 1}, {"idea": "D1-1", "p95_ms": 2}) == ""


@pytest.mark.parametrize("row, words", [
    ({"p95_ms": 1}, "idea"),
    ({"idea": "D9", "p95_ms": 1}, "D9"),
    ({"idea": "D1-2", "p95_ms": 1}, "D1-2"),
    ({"idea": ["D1-1"], "p95_ms": 1}, "idea"),
    ("[1, 2]\n", "line 2"),
    ("not json\n", "line 2"),
])
def test_an_untied_row_is_reported(tmp_path, row, words):
    assert words in gate(tmp_path, {"idea": "D1-1"}, row)


@pytest.mark.parametrize("rel", ["templates/START.md", "pod/rules.md"])
def test_the_agents_are_told_how_to_tie_rows_and_claims(rel):
    text = (LAB / "job" / rel).read_text()
    assert '"idea": "<ledger id>"' in text  # every results row
    assert "under its own id" in text  # a director idea is not copied into a new entry
    assert "git diff" in text  # claims in the report are read off the change itself
