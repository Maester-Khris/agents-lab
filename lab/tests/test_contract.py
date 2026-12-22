"""What the director and the researcher share: the types, the money arithmetic, the fake model and the log check."""
import asyncio
import copy
import dataclasses
import json

import pytest

import contract
from contract import FakeModel, LaneResult, check_lane_log, lane_node, micro_usd, reserve_micro_usd
from gate import gate
from runlog import MemoryStore


def test_money_is_rounded_up_in_whole_millionths():
    rates = {"in_micro_usd_per_1m": 300_000, "out_micro_usd_per_1m": 2_500_000}
    assert micro_usd(1_000_000, 1_000_000, **rates) == 2_800_000
    assert micro_usd(1, 0, **rates) == 1
    assert micro_usd(0, 0, **rates) == 0
    messages, tools = [{"role": "user", "content": "é"}], []
    size = len(json.dumps([messages, tools], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
    assert reserve_micro_usd(messages, tools, 100, **rates) == micro_usd(size + 1000, 100, **rates)


def test_the_fake_model_replays_its_script():
    model = FakeModel(["hello", {"name": "read", "args": {"path": "a"}}, TimeoutError()])

    async def go():
        first = await model([{"role": "user", "content": "hi"}], [], 64)
        second = await model([], [], 64)
        with pytest.raises(TimeoutError):
            await model([], [], 64)
        return first, second

    first, second = asyncio.run(go())
    assert (first["content"], first["tool_calls"], first["finish_reason"]) == ("hello", [], "stop")
    assert second["tool_calls"] == [{"name": "read", "args": {"path": "a"}}] and second["finish_reason"] == "tool_calls"
    assert first["usage"]["prompt_tokens"] > 0 and first["usage"]["completion_tokens"] > 0
    assert len(model.calls) == 3 and model.calls[0]["max_output_tokens"] == 64


def result(**over):
    base = dict(lane_id="a#1", lane_name="a", outcome="completed", patch_path=None, patch_sha256=None, patch_bytes=0,
                summary="", error=None, cap=None)
    return LaneResult(**{**base, **over})


def logged():
    store = MemoryStore()
    store.create("r", "demo", {"max_micro_usd": 10**9, "max_model_calls": 9, "max_calls": 9, "max_launches": 1,
                               "deadline": 10**12})
    node = lane_node("a#1")
    store.begin("r", node, 0, "model", {}, reserve_micro_usd=5, admit=gate())
    store.finish("r", node, 0, {"content": "", "tool_calls": [], "usage": {}, "finish_reason": "stop"})
    store.begin("r", node, 1, "tool", {"tool": "submit", "args": {}})
    store.finish("r", node, 1, {"tool": "submit", "ok": True, "result": {}, "error": None, "workspace_sha": "abc"})
    return store


def test_a_good_lane_log_passes():
    events = logged().events("r")
    check_lane_log(events, result(patch_path="p", patch_sha256="abc", patch_bytes=3))
    assert dataclasses.asdict(result())["outcome"] == "completed"
    assert contract.DIRECTOR == "director" and lane_node("a#1") == "lane:a#1"


@pytest.mark.parametrize("spoil,why", [
    (lambda e: e[0].update(step=True), "step"),
    (lambda e: e[1].update(step=5), "step"),
    (lambda e: e[0].update(reserved_micro_usd=0), "reserve"),
    (lambda e: e[0]["response"].pop("usage"), "response"),
    (lambda e: e[1].update(kind="launch"), "kind"),
    (lambda e: e[1].update(state="started", response=None), "started"),
])
def test_a_bad_lane_log_is_named(spoil, why):
    events = logged().events("r")
    spoil(events)
    with pytest.raises(AssertionError, match=why):
        check_lane_log(events, result())


GOOD = dict(patch_path="p", patch_sha256="abc", patch_bytes=3)


@pytest.mark.parametrize("over,why", [
    (dict(outcome="done"), "outcome"),
    (dict(GOOD, patch_sha256="zzz"), "patch"),
    ({}, "patch"),  # a submit happened but none is reported
    (dict(GOOD, patch_sha256=None), "patch"),
    (dict(GOOD, patch_path=None), "patch"),
    (dict(GOOD, lane_id="b#1"), "no events"),
])
def test_the_result_must_match_the_log(over, why):
    with pytest.raises(AssertionError, match=why):
        check_lane_log(logged().events("r"), result(**{**GOOD, **over} if over else {}))


def test_the_patch_is_the_last_good_submit():
    events = logged().events("r")
    later = copy.deepcopy(events[1])
    later.update(step=2, response={**later["response"], "tool": "write", "workspace_sha": "def"})
    check_lane_log(events + [later], result(**GOOD))
    with pytest.raises(AssertionError, match="patch"):
        check_lane_log(events + [later], result(**{**GOOD, "patch_sha256": "def"}))
    failed = copy.deepcopy(later)
    failed["response"].update(tool="submit", ok=False)
    check_lane_log(events + [failed], result(**GOOD))


def test_a_spilled_tool_response_keeps_what_resume_needs():
    events = logged().events("r")
    events[1]["response"] = {"pointer": "a", "bytes": 9000, "sha256": "s", "tool": "submit", "ok": True,
                             "workspace_sha": "abc"}
    check_lane_log(events, result(**GOOD))
    del events[1]["response"]["workspace_sha"]
    with pytest.raises(AssertionError, match="response"):
        check_lane_log(events, result(**GOOD))


@pytest.mark.parametrize("outcome", ["infra_error", "stale", "out_of_budget"])
def test_only_the_last_step_may_be_in_flight_and_it_has_a_reserve(outcome):
    events = logged().events("r")
    events[0].update(state="started", response=None)
    with pytest.raises(AssertionError, match="started"):
        check_lane_log(events, result(outcome=outcome, **GOOD))
    alone = events[:1]
    check_lane_log(alone, result(outcome=outcome))
    alone[0]["reserved_micro_usd"] = 0
    with pytest.raises(AssertionError, match="reserve"):
        check_lane_log(alone, result(outcome=outcome))


@pytest.mark.parametrize("sha", [None, "unavailable"])
def test_a_snapshot_is_required_after_a_change(sha):
    events = logged().events("r")
    events[1]["response"].update(tool="write", workspace_sha=sha)
    if sha is None:
        with pytest.raises(AssertionError, match="snapshot"):
            check_lane_log(events, result())
    else:
        check_lane_log(events, result())


def test_the_reserve_holds_for_any_text():
    rates = {"in_micro_usd_per_1m": 1_000_000, "out_micro_usd_per_1m": 1}
    text = [{"content": "\u4e16" * 1000 + "\ud800"}]
    assert reserve_micro_usd(text, [], 1, **rates) > 6000  # as long as the escaped form


def test_the_fake_model_can_script_usage_and_keeps_what_it_saw():
    model = FakeModel([{"content": "x", "usage": None}, "y"])
    messages = [{"role": "user", "content": "hi"}]

    async def go():
        first = await model(messages, [], 8)
        messages.append({"role": "assistant"})
        await model(messages, [], 8)
        return first

    assert asyncio.run(go())["usage"] is None
    assert len(model.calls[0]["messages"]) == 1 and len(model.calls[1]["messages"]) == 2


@pytest.mark.parametrize("field,value", [("max_output_tokens", 0), ("in_micro_usd_per_1m", 0),
                                         ("out_micro_usd_per_1m", -1)])
def test_a_model_without_a_price_or_a_limit_is_refused(field, value):
    good = dict(model="m", base_url="u", max_output_tokens=10, in_micro_usd_per_1m=1, out_micro_usd_per_1m=1)
    contract.Model(**good)
    with pytest.raises(ValueError):
        contract.Model(**{**good, field: value})
