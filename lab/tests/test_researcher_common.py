"""The spill helper: a large response lives in a file, the log keeps a pointer and what resume needs."""
import pytest

from researcher_common import SPILL_LIMIT, InfraFailure, spill_response, unspill_response


def test_a_small_response_stays_in_the_log(tmp_path):
    response = {"content": "x"}
    assert spill_response(tmp_path, "lane:a#1", 0, response) == response
    assert unspill_response(tmp_path, "lane:a#1", 0, response) == response
    assert not (tmp_path / "artifacts").exists()


def test_a_large_tool_response_is_spilled_and_read_back(tmp_path):
    response = {"tool": "read", "ok": True, "result": "é" * SPILL_LIMIT, "error": None, "workspace_sha": None}
    held = spill_response(tmp_path, "lane:a#1", 3, response)
    assert set(held) == {"pointer", "bytes", "sha256", "tool", "ok", "workspace_sha"}
    assert held["pointer"] == "artifacts/lane:a#1-3" and held["bytes"] > SPILL_LIMIT
    assert unspill_response(tmp_path, "lane:a#1", 3, held) == response


@pytest.mark.parametrize("damage", ["missing", "changed", "elsewhere"])
def test_a_missing_or_wrong_file_is_an_infra_failure(tmp_path, damage):
    held = spill_response(tmp_path, "lane:a#1", 0, {"content": "x" * 9000})
    target = tmp_path / held["pointer"]
    if damage == "missing":
        target.unlink()
    elif damage == "changed":
        target.write_text('{"content": "y"}')
    else:
        held = {**held, "pointer": "../outside"}
    with pytest.raises(InfraFailure):
        unspill_response(tmp_path, "lane:a#1", 0, held)
