import sys

from conftest import LAB

sys.path.insert(0, str(LAB / "job" / "wrapper"))
from run import MAX_FAILURES, after_segment  # noqa: E402

FAIL = {"exit": 1, "timed_out": False, "progress_updated": False}


def test_failed_launches_wait_longer_each_time_then_stop():
    stalls, failures, waits = 0, 0, []
    for _ in range(MAX_FAILURES):
        stalls, failures, stop, wait = after_segment(FAIL, stalls, failures)
        waits.append(wait)
    assert waits == [60, 120, 240, 480, 0] and stop and stalls == 0


def test_two_quiet_successful_segments_still_stop():
    quiet = {"exit": 0, "timed_out": False, "progress_updated": False}
    stalls, failures, stop, _ = after_segment(quiet, 0, 0)
    assert stop is None
    assert "progress.md" in after_segment(quiet, stalls, failures)[2]
