"""The public page marks the lane whose patch was graded, as the run log records it."""
import sys

import pytest

from conftest import LAB
from test_director_grade import StubVerifier, dev, grade_run, lane, store  # noqa: F401 (store is a fixture)
from verifier import VerifierError

sys.path.insert(0, str(LAB.parent / "frontend" / "scripts"))

import export_run  # noqa: E402

SCORES = {"baseline": 100.0, "candidate": 50.0, "gain": 0.5, "min_gain": 0.1}


class Scored(StubVerifier):
    """A verdict with the numbers the export reads."""

    def _grade(self, patch, final):
        return {**super()._grade(patch, final), **SCORES}


def choose(name):
    async def complete(*_):
        return {"content": f'{{"lane": "{name}", "reason": ""}}', "tool_calls": [], "usage": {}}

    return complete


def marked(store):
    """(graded_lane, the lanes flagged as graded) in the exported run."""
    log = {"run": store.get("r"), "totals": store.totals("r"), "events": store.events("r")}
    out = export_run.build_run("folder", "label", log)
    return out["graded_lane"], [one["name"] for one in out["lanes"] if one["graded"]]


@pytest.mark.parametrize("second", [b"b", b"a"], ids=["its own patch", "the same patch as the first"])
def test_the_lane_the_director_picked_is_marked(store, tmp_path, second):
    lane(store, tmp_path, 0, b"a")
    lane(store, tmp_path, 1, second)
    grade_run(store, "r", Scored(store), fence=0, complete=choose("l1"), work_root=tmp_path)
    assert marked(store) == ("l1", ["l1"])


def test_the_lane_the_fallback_picked_is_marked(store, tmp_path):
    lane(store, tmp_path, 0, b"a")
    lane(store, tmp_path, 1, b"b")
    dev(store, b"b")
    grade_run(store, "r", Scored(store), fence=0, work_root=tmp_path)  # the model does not answer
    assert marked(store) == ("l1", ["l1"])


def test_the_recorded_patch_decides_when_there_is_no_pick(store, tmp_path):
    """A cap can refuse the pick call, and the patch graded then can be a later lane's."""
    lane(store, tmp_path, 0, b"a")
    lane(store, tmp_path, 1, b"b")
    Scored(store).final(b"b")
    assert marked(store) == ("l1", ["l1"])


def test_without_a_record_of_the_graded_patch_the_first_patch_is_marked(store, tmp_path):
    """Runs recorded before the verifier kept the patch."""
    lane(store, tmp_path, 0, None)
    lane(store, tmp_path, 1, b"a")
    lane(store, tmp_path, 2, b"b")
    store.begin("r", "verifier-final", "final", "tool", {"patch": "not kept"})
    store.finish("r", "verifier-final", "final", {"verdict": "pass", "reason": "", **SCORES})
    assert marked(store) == ("l1", ["l1"])


def test_no_lane_is_marked_without_a_verdict(store, tmp_path):
    lane(store, tmp_path, 0, b"a")
    grade_run(store, "r", Scored(store, verdict=VerifierError("x")), fence=0, work_root=tmp_path)
    assert marked(store) == (None, [])
