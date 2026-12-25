"""The director's model picks between patches; whatever goes wrong, the fixed rule picks and the run is graded."""
import json

import pytest

import director_grade
from contract import FakeModel
from runlog import StaleWriter
from test_director_grade import StubVerifier, dev, grade_run, lane, store  # noqa: F401 (store is a fixture)


def reply(name, reason="it is smaller"):
    return json.dumps({"lane": name, "reason": reason})


@pytest.fixture
def grade(store, tmp_path):  # noqa: F811
    """Two lanes with a patch, l0 and l1. Returns the patches that reached the hidden check."""
    lane(store, tmp_path, 0, b"patch zero", summary="summary zero")
    lane(store, tmp_path, 1, b"patch one", summary="summary one")

    def go(complete, *, fence=0):
        verifier = StubVerifier(store, fence=fence)
        assert grade_run(store, "r", verifier, fence=fence, complete=complete, work_root=tmp_path) == "passed"
        return [patch for patch, _ in verifier.graded]

    return go


def picks(store):  # noqa: F811
    return {e["step"]: e for e in store.events("r") if e["node"] == "director-pick"}


def choice(store):  # noqa: F811
    return picks(store)["choice"]["response"]


def test_the_model_picks_and_the_log_says_so(store, grade):  # noqa: F811
    dev(store, b"patch zero")
    assert grade(FakeModel([reply("l1")])) == [b"patch one"]
    assert choice(store) == {"lane_id": "l1#1", "by": "model", "reason": "it is smaller"}
    call = picks(store)[0]
    assert (call["kind"], call["state"]) == ("model", "done")
    assert call["reserved_micro_usd"] > call["cost_micro_usd"] > 0 and store.totals("r")["model_calls"] == 1


def test_the_model_sees_the_goal_and_each_lane_and_nothing_hidden(store, grade):  # noqa: F811
    dev(store, b"patch one", passed=False)
    store.begin("r", "verifier-final", "other", "tool", {})
    store.finish("r", "verifier-final", "other", {"reason": "hidden words"})
    model = FakeModel([reply("l1")])
    grade(model)
    (call,) = model.calls
    shown = json.loads(call["messages"][-1]["content"])
    assert shown == {"goal": "Lower it.", "lanes": [
        {"name": "l0", "brief": "brief 0", "summary": "summary zero", "dev_check": "not run", "patch": "patch zero"},
        {"name": "l1", "brief": "brief 1", "summary": "summary one", "dev_check": "failed", "patch": "patch one"}]}
    assert "hidden words" not in json.dumps(call) and call["tools"] == [] and call["max_output_tokens"] == 500


@pytest.mark.parametrize("patches", [[], [b"only"], [b"only", b""], [None, b"only"]])
def test_fewer_than_two_patches_call_no_model(store, tmp_path, patches):  # noqa: F811
    for step, patch in enumerate(patches):
        lane(store, tmp_path, step, patch)
    model = FakeModel([])
    grade_run(store, "r", StubVerifier(store), fence=0, complete=model, work_root=tmp_path)
    assert not model.calls and not picks(store)


def test_a_reply_in_a_code_fence_is_read(store, grade):  # noqa: F811
    assert grade(FakeModel([f"```json\n{reply('l1')}\n```"])) == [b"patch one"]


@pytest.mark.parametrize("answer", ["", "l1", reply("l9"), reply("l1#1"), reply(["l1"]), '{"lane": "l1"', "{}",
                                    "[" * 100_000, RuntimeError("provider text")])
def test_a_useless_reply_or_a_failed_call_falls_back(store, grade, answer):  # noqa: F811
    dev(store, b"patch one")
    assert grade(FakeModel([answer])) == [b"patch one"]  # the fixed rule: it passed the dev check
    held = choice(store)
    assert (held["lane_id"], held["by"]) == ("l1#1", "fallback") and held["reason"]
    assert "provider text" not in json.dumps(store.events("r"))


@pytest.mark.parametrize("cap", ["max_micro_usd", "max_model_calls", "max_calls", "deadline"])
def test_a_reached_cap_falls_back_without_a_call(store, grade, monkeypatch, cap):  # noqa: F811
    monkeypatch.setitem(store._runs["r"]["run"]["caps"], cap, 0)
    model = FakeModel([])
    assert grade(model) == [b"patch zero"] and not model.calls
    assert choice(store)["by"] == "fallback" and cap in choice(store)["reason"]


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_an_unreadable_patch_falls_back_without_a_call(store, grade, tmp_path, damage):  # noqa: F811
    target = tmp_path / "1.patch"
    target.unlink() if damage == "missing" else target.write_bytes(b"other")
    model = FakeModel([])
    assert grade(model) == [b"patch zero"] and not model.calls and choice(store)["by"] == "fallback"


def test_what_is_sent_is_bounded(store, tmp_path):  # noqa: F811
    for step in range(4):
        lane(store, tmp_path, step, b"\xff" + bytes([65 + step]) * 1_000_000)
    model = FakeModel([reply("l3")])
    grade_run(store, "r", StubVerifier(store), fence=0, complete=model, work_root=tmp_path)
    shown = json.loads(model.calls[0]["messages"][-1]["content"])["lanes"]
    assert sum(len(one["patch"]) for one in shown) < director_grade.PATCH_CHARS + 400
    assert all("more characters" in one["patch"] for one in shown) and choice(store)["lane_id"] == "l3#1"


def test_a_long_reason_is_cut(store, grade):  # noqa: F811
    grade(FakeModel([reply("l1", "x" * 5000)]))
    assert len(choice(store)["reason"]) == 300


def crash_after(store, monkeypatch, step):  # noqa: F811
    """Die just after this director-pick step is recorded as finished."""
    real = store.finish

    def finish(run_id, node, at, *args, **kwargs):
        done = real(run_id, node, at, *args, **kwargs)
        if (node, at) == ("director-pick", step):
            raise KeyboardInterrupt
        return done

    monkeypatch.setattr(store, "finish", finish)
    return lambda: monkeypatch.setattr(store, "finish", real)


@pytest.mark.parametrize("step", [0, "choice"])
def test_a_replay_keeps_the_pick_and_pays_once(store, grade, monkeypatch, step):  # noqa: F811
    restore = crash_after(store, monkeypatch, step)
    with pytest.raises(KeyboardInterrupt):
        grade(FakeModel([reply("l1")]))
    restore()
    again = FakeModel([])
    assert grade(again, fence=store.take_over("r")) == [b"patch one"] and not again.calls
    assert choice(store)["by"] == "model" and store.totals("r")["model_calls"] == 1


def test_a_recorded_fallback_is_kept_on_replay(store, grade, monkeypatch):  # noqa: F811
    restore = crash_after(store, monkeypatch, "choice")
    with pytest.raises(KeyboardInterrupt):
        grade(FakeModel(["no idea"]))
    restore()
    again = FakeModel([])
    assert grade(again) == [b"patch zero"] and not again.calls and choice(store)["by"] == "fallback"


def test_a_stale_owner_raises_before_and_during_the_call(store, grade):  # noqa: F811
    async def lose_the_run(*_):
        store.take_over("r")
        return {"content": reply("l1"), "tool_calls": [], "usage": None, "finish_reason": "stop"}

    with pytest.raises(StaleWriter):
        grade(lose_the_run)
    before, model = store.events("r"), FakeModel([])
    with pytest.raises(StaleWriter):
        grade(model)
    assert store.events("r") == before and not model.calls
    assert not [e for e in before if e["node"] == "verifier-final"] and store.get("r")["status"] == "running"
