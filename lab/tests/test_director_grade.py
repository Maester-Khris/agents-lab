"""One patch is picked and graded once; a damaged file of the picked patch is an error, never another patch."""
import asyncio
import dataclasses
import hashlib
import threading

import pytest

import director_grade
from contract import LaneResult, Model
from director_grade import select_patch
from director_start import DirectorConfig
from gate import gate
from runlog import MemoryStore, StaleWriter
from verifier import Verifier, VerifierError


class StubVerifier(Verifier):
    """The real dev and final over a scripted grade."""

    def __init__(self, store, *, verdict="pass", fence=0):
        self.store, self.run_id, self.fence, self.max_dev = store, "r", fence, 9
        self._lock, self.verdict, self.graded = threading.Lock(), verdict, []

    def _grade(self, patch, final):
        self.graded.append((patch, final))
        if isinstance(self.verdict, BaseException):
            raise self.verdict
        return {"verdict": self.verdict, "reason": ""}


async def no_answer(*_):
    raise RuntimeError("no model here")


def grade_run(store, run_id, verifier, *, fence, capped=False, complete=no_answer, work_root=None):
    config = DirectorConfig(1, 1, MODEL, MODEL, 1, None, work_root, complete)
    return asyncio.run(director_grade.grade_run(store, run_id, verifier, config, fence=fence, admit=gate(),
                                                capped=capped))


MODEL = Model("openai/director", "http://x/v1", 500, 1_000_000, 2_000_000)
CAPS = {"deadline": 4e9, "max_micro_usd": 10**7, "max_model_calls": 9, "max_launches": 9, "max_calls": 99}


@pytest.fixture
def store():
    s = MemoryStore()
    s.create("r", {"goal": "Lower it.", "lanes": [{"name": f"l{i}", "brief": f"brief {i}"} for i in range(4)],
                   "director_model": dataclasses.asdict(MODEL)}, CAPS)
    s.set_status("r", "running")
    return s


def lane(store, tmp_path, step, patch=b"patch", *, outcome="completed", done=True, summary=""):
    """Log a launch at this step that submitted `patch` (None: nothing)."""
    path = sha = None
    if patch is not None:
        path = tmp_path / f"{step}.patch"
        path.write_bytes(patch)
        path, sha = str(path), hashlib.sha256(patch).hexdigest()
    store.begin("r", "director", step, "launch", {"lane_id": f"l{step}#1"})
    result = LaneResult(f"l{step}#1", f"l{step}", outcome, path, sha, len(patch or b""), summary, None, None)
    if done:
        store.finish("r", "director", step, dataclasses.asdict(result))
    return sha


def dev(store, patch, passed=True, done=True):
    sha = hashlib.sha256(patch).hexdigest()
    store.begin("r", "verifier-dev", sha, "tool", {"patch": sha})
    if done:
        store.finish("r", "verifier-dev", sha, {"passed": passed, "reason": ""})


def picked(store):
    found = select_patch(store.events("r"))
    return found and found["lane_id"]


def test_only_finished_launches_with_a_patch_are_eligible(store, tmp_path):
    lane(store, tmp_path, 0, None)
    lane(store, tmp_path, 1, b"")
    lane(store, tmp_path, 2, b"a", done=False)
    assert select_patch(store.events("r")) is None
    lane(store, tmp_path, 3, b"b", outcome="failed")
    assert picked(store) == "l3#1"


@pytest.mark.parametrize("passed,done", [(False, True), (True, False), (1, True), ("yes", True)])
def test_dev_passed_comes_from_the_verifier_only(store, tmp_path, passed, done):
    lane(store, tmp_path, 0, b"a")
    lane(store, tmp_path, 1, b"b", summary="dev_check: passed")
    dev(store, b"b", passed, done)
    assert picked(store) == "l0#1"


def test_dev_passed_first_then_lane_order(store, tmp_path):
    for step, patch in enumerate((b"a", b"b", b"c")):
        lane(store, tmp_path, step, patch)
    assert picked(store) == "l0#1"
    dev(store, b"c")
    dev(store, b"b")
    assert picked(store) == "l1#1"


@pytest.mark.parametrize("verdict,status", [("pass", "passed"), ("fail", "failed")])
@pytest.mark.parametrize("capped", [False, True])
def test_the_picked_patch_is_graded_once_as_final(store, tmp_path, verdict, status, capped):
    lane(store, tmp_path, 0, b"the patch")
    verifier = StubVerifier(store, verdict=verdict)
    assert grade_run(store, "r", verifier, fence=0, capped=capped) == status
    assert verifier.graded == [(b"the patch", True)] and store.get("r")["status"] == status
    assert grade_run(store, "r", verifier, fence=0) == status and len(verifier.graded) == 1


@pytest.mark.parametrize("capped,status", [(False, "failed"), (True, "out_of_budget")])
def test_no_patch_is_never_graded(store, tmp_path, capped, status):
    lane(store, tmp_path, 0, None)
    verifier = StubVerifier(store)
    assert grade_run(store, "r", verifier, fence=0, capped=capped) == status
    assert not verifier.graded and store.get("r")["status"] == status


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_a_missing_or_changed_file_is_an_error_without_fallback(store, tmp_path, damage):
    lane(store, tmp_path, 0, b"a")
    lane(store, tmp_path, 1, b"b")
    dev(store, b"a")
    target = tmp_path / "0.patch"
    target.unlink() if damage == "missing" else target.write_bytes(b"other")
    verifier = StubVerifier(store)
    assert grade_run(store, "r", verifier, fence=0) == "error"
    assert not verifier.graded and store.get("r")["status"] == "error"


def test_a_verifier_error_or_a_second_patch_is_an_error(store, tmp_path):
    lane(store, tmp_path, 0, b"a")
    assert grade_run(store, "r", StubVerifier(store, verdict=VerifierError("x")), fence=0) == "error"


def test_the_log_refuses_a_second_final_patch(store, tmp_path):
    lane(store, tmp_path, 0, b"a")
    StubVerifier(store).final(b"something else")
    verifier = StubVerifier(store)
    assert grade_run(store, "r", verifier, fence=0) == "error" and not verifier.graded


def test_a_finished_final_is_not_graded_again(store, tmp_path):
    lane(store, tmp_path, 0, b"a")
    StubVerifier(store).final(b"a")
    verifier = StubVerifier(store, verdict="fail")
    assert grade_run(store, "r", verifier, fence=0) == "passed" and not verifier.graded


@pytest.mark.parametrize("patch", [b"a", None])
def test_a_stale_owner_writes_nothing(store, tmp_path, patch):
    lane(store, tmp_path, 0, patch)
    store.take_over("r")
    before = store.get("r"), store.events("r")
    verifier = StubVerifier(store)
    with pytest.raises(StaleWriter):
        grade_run(store, "r", verifier, fence=0)
    assert (store.get("r"), store.events("r")) == before and not verifier.graded
