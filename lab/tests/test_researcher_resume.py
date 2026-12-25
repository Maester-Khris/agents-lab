"""Every way a lane can end, and a resume from every point it can die at."""
import asyncio
import dataclasses
import shutil

import pytest

import verdict
from contract import FakeModel, check_lane_log
from researcher import run_lane
from researcher_helpers import NODE, fake_runner, make_spec, run
from runlog import Conflict, StoreUnavailable
from verifier import VerifierError

CLONE = {"name": "clone", "args": {}}
DEV = {"name": "dev_check", "args": {}}
SUBMIT = {"name": "submit", "args": {}}


def write(path="src/app.py", text="print('v2')\n"):
    return {"name": "write", "args": {"path": path, "text": text}}


class Status(Exception):
    def __init__(self, code):
        super().__init__("sk-secret")
        self.status_code = code


def events(spec):
    return spec.store.events("r1")


def go(spec, script, **over):
    result = run(run_lane(dataclasses.replace(spec, complete=FakeModel(script), **over)))
    check_lane_log(events(spec), result)
    return result


def test_a_tripped_cap_is_out_of_budget_with_the_patch(tmp_path):
    spec = make_spec(tmp_path, caps={"max_model_calls": 4})
    result = go(spec, ["p", CLONE, write(), "done", "never"])
    assert (result.outcome, result.cap, result.error) == ("out_of_budget", "max_model_calls", None)
    assert result.patch_bytes > 0


def test_losing_the_run_midway_is_stale(tmp_path):
    spec = make_spec(tmp_path)

    async def complete(*args):
        spec.store.take_over("r1")
        return await FakeModel(["p"])(*args)

    result = run(run_lane(dataclasses.replace(spec, complete=complete)))
    assert result.outcome == "stale" and events(spec)[0]["state"] == "started"


def test_a_stale_caller_touches_nothing(tmp_path):
    spec = make_spec(tmp_path)
    go(spec, ["p", CLONE, write(), "done", "ok", "r"])
    (spec.lane_root / "repo" / "src" / "app.py").write_text("the new owner's work\n")
    spec.store.take_over("r1")
    before = events(spec)
    assert run(run_lane(dataclasses.replace(spec, complete=FakeModel([])))).outcome == "stale"
    assert events(spec) == before
    assert (spec.lane_root / "repo" / "src" / "app.py").read_text() == "the new owner's work\n"


def test_a_final_run_is_left_alone(tmp_path):
    spec = make_spec(tmp_path)
    spec.store.set_status("r1", "failed")
    result = run(run_lane(dataclasses.replace(spec, complete=FakeModel([]))))
    assert (result.outcome, result.error) == ("infra_error", "run is already final") and not events(spec)


def test_a_model_that_keeps_failing_fails_the_lane_and_keeps_the_patch(tmp_path):
    spec = make_spec(tmp_path)
    result = go(spec, ["p", CLONE, write(), SUBMIT, Status(503), Status(503)])
    assert (result.outcome, result.error) == ("failed", "Status:503") and result.patch_bytes > 0
    assert "sk-secret" not in repr(result)


def test_a_broken_sandbox_is_an_infra_error(tmp_path):
    def broken(command, repo_dir, timeout):
        raise verdict.SandboxUnavailableError("no bwrap")

    spec = make_spec(tmp_path, runner=broken)
    result = go(spec, ["p", CLONE, {"name": "run", "args": {"command": "true"}}])
    assert (result.outcome, result.error) == ("infra_error", "sandbox")


@pytest.mark.parametrize("failure,error", [(VerifierError("hidden words"), "VerifierError"),
                                           (Conflict("x"), "Conflict"), (ZeroDivisionError("y"), "ZeroDivisionError")])
def test_dev_check_trouble_is_an_infra_error_by_name_only(tmp_path, failure, error):
    def dev(patch):
        raise failure

    spec = make_spec(tmp_path, dev_check=dev)
    result = go(spec, ["p", CLONE, write(), SUBMIT, DEV])
    assert (result.outcome, result.error) == ("infra_error", error) and result.patch_bytes > 0


def test_a_store_outage_inside_a_dev_check_leaves_the_lane(tmp_path):
    def dev(patch):
        raise StoreUnavailable("x")

    spec = make_spec(tmp_path, dev_check=dev)
    with pytest.raises(StoreUnavailable):
        go(spec, ["p", CLONE, write(), SUBMIT, DEV])
    assert events(spec)[-1]["state"] == "started"


def test_a_different_request_on_replay_is_a_divergence(tmp_path):
    spec = make_spec(tmp_path)
    done = go(spec, ["p", CLONE, write(), "done", "ok", "r"])
    before = events(spec)
    result = go(spec, [], lane_brief="another brief")
    assert (result.outcome, result.error) == ("infra_error", "replay diverged at lane:alpha#1/0")
    assert result.patch_sha256 == done.patch_sha256 and events(spec) == before


def test_a_patch_file_that_changed_is_an_infra_error(tmp_path):
    spec = make_spec(tmp_path)
    done = go(spec, ["p", CLONE, write(), "done", "ok", "r"])
    (spec.lane_root / "checkpoints" / "step-6.patch").write_bytes(b"other")
    result = go(spec, [])
    assert result.outcome == "infra_error" and result.patch_bytes == 0
    assert (result.patch_path, result.patch_sha256) == (done.patch_path, done.patch_sha256)


def test_a_lost_snapshot_fails_the_lane(tmp_path):
    spec = make_spec(tmp_path)
    nest = {"name": "run", "args": {"command": "mkdir -p sub/.git"}}
    go(spec, ["p", CLONE, nest, "done", "ok", "r"])
    result = go(spec, [])
    assert (result.outcome, result.error) == ("failed", "ResumeFailed")


def test_a_cancellation_is_not_turned_into_a_result(tmp_path):
    spec = make_spec(tmp_path)
    with pytest.raises(BaseException) as err:
        go(spec, [asyncio.CancelledError()])
    assert "CancelledError" in repr(err.value)


class Kill(BaseException):
    pass


def kill_at(store, step, point):
    """Die right after this lane step is begun, or just before it is recorded as finished."""
    begin, finish = store.begin, store.finish

    def dying_begin(run_id, node, at, *args, **kwargs):
        event = begin(run_id, node, at, *args, **kwargs)
        if point == "begun" and node == NODE and at == step:
            raise Kill
        return event

    def dying_finish(run_id, node, at, *args, **kwargs):
        if point == "unrecorded" and node == NODE and at == step:
            raise Kill
        return finish(run_id, node, at, *args, **kwargs)

    store.begin, store.finish = dying_begin, dying_finish
    return lambda: (setattr(store, "begin", begin), setattr(store, "finish", finish))


LONG = "y" * 9000
SCRIPT = ["plan", CLONE, write("big.txt", "a" * 9000), {"name": "read", "args": {"path": "big.txt"}},
          write(), LONG, DEV, "done", "fine", "report"]


def test_resume_from_every_step(tmp_path):
    control = make_spec(tmp_path / "control")
    want = go(control, list(SCRIPT))
    assert want.outcome == "completed" and want.summary.startswith("dev_check: passed")
    hashes = [e["request_hash"] for e in events(control)]
    kinds = [e["kind"] for e in events(control)]
    assert any("pointer" in e["response"] for e in events(control) if e["kind"] == "model")
    assert any("pointer" in e["response"] for e in events(control) if e["kind"] == "tool")

    for step in range(len(hashes)):
        for point in ("begun", "unrecorded"):
            spec = make_spec(tmp_path / f"{step}-{point}", runner=fake_runner, brief=control.workspace.brief)
            restore_store = kill_at(spec.store, step, point)
            with pytest.raises(BaseException) as err:
                run(run_lane(dataclasses.replace(spec, complete=FakeModel(list(SCRIPT)))))
            assert "Kill" in repr(err.value), (step, point, err.value)
            restore_store()
            fence = spec.store.take_over("r1")
            replies = sum(e["kind"] == "model" and e["state"] == "done" for e in events(spec))
            result = go(spec, SCRIPT[replies:], fence=fence)  # every script entry is one model reply
            where = (step, point)
            assert result.outcome == "completed", (where, result.error)
            # A clone that ran but was never recorded answers "already cloned" on the rerun. No logged step
            # depends on that reply, so only the requests after it may differ from the control run.
            clone_rerun = point == "unrecorded" and step == 2
            same = step + 1 if clone_rerun else len(hashes)
            assert [e["request_hash"] for e in events(spec)][:same] == hashes[:same], where
            assert len(events(spec)) == len(hashes), where
            assert (result.patch_sha256, result.summary, result.cap) == (want.patch_sha256, want.summary, want.cap), where
            assert [e["attempts"] for e in events(spec)] == [2 if i == step else 1 for i in range(len(hashes))], where
            if kinds[step] == "model":
                e = events(spec)[step]
                assert e["lost_micro_usd"] == e["attempt_micro_usd"], where
            shutil.rmtree(tmp_path / f"{step}-{point}")



def test_losing_the_run_after_a_submit_reports_no_patch(tmp_path):
    spec = make_spec(tmp_path)
    model = FakeModel(["p", CLONE, write(), SUBMIT, "never recorded"])

    async def complete(*args):
        if len(model.calls) == 4:
            spec.store.take_over("r1")
        return await model(*args)

    result = run(run_lane(dataclasses.replace(spec, complete=complete)))
    assert result.outcome == "stale"
    assert (result.patch_path, result.patch_sha256, result.patch_bytes) == (None, None, 0)


def test_a_run_that_goes_final_midway_is_left_alone(tmp_path):
    spec = make_spec(tmp_path)
    model = FakeModel(["p", CLONE])

    async def complete(*args):
        reply = await model(*args)
        if len(model.calls) == 2:
            spec.store.set_status("r1", "failed")
        return reply

    result = run(run_lane(dataclasses.replace(spec, complete=complete)))
    assert (result.outcome, result.error) == ("infra_error", "run is already final")


def test_a_bad_checkpoint_on_resume_is_an_infra_error(tmp_path):
    spec = make_spec(tmp_path)
    go(spec, ["p", CLONE, write(), "done", "ok", "r"])
    (spec.lane_root / "checkpoints" / "step-6.patch").unlink()
    result = go(spec, [])
    assert result.outcome == "infra_error" and "checkpoint" in result.error
