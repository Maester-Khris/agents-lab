"""What the director and the researcher share: the types, the money arithmetic, the fake model and the log check."""
import asyncio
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
    store.finish("r", node, 1, {"ok": True, "result": {}, "error": None, "workspace_sha": "abc"})
    return store


def test_a_good_lane_log_passes():
    events = logged().events("r")
    check_lane_log(events, result())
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


def test_the_result_must_match_the_log():
    events = logged().events("r")
    with pytest.raises(AssertionError, match="outcome"):
        check_lane_log(events, result(outcome="done"))
    with pytest.raises(AssertionError, match="patch"):
        check_lane_log(events, result(patch_path="p", patch_sha256="zzz", patch_bytes=3))
