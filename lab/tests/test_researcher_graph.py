"""The researcher's graph: phases, lane limits and the messages a real provider would accept."""
import dataclasses
import json

import pytest

from contract import FakeModel, check_lane_log
from researcher import run_lane
from researcher_helpers import make_spec, run

CLONE = {"name": "clone", "args": {}}
DEV = {"name": "dev_check", "args": {}}


def write(text="print('v2')\n"):
    return {"name": "write", "args": {"path": "src/app.py", "text": text}}


def lane(tmp_path, script, *, passed=True, brief=None, **over):
    model = FakeModel(script)
    spec = make_spec(tmp_path, complete=model, brief=brief,
                     dev_check=lambda patch: {"passed": passed, "reason": "", "remaining": 1})
    spec = dataclasses.replace(spec, **over) if over else spec
    result = run(run_lane(spec))
    check_lane_log(spec.store.events("r1"), result)
    return spec, model, result


def tool_steps(spec):
    """(step, tool) of every tool event."""
    return [(e["step"], e["response"]["tool"]) for e in spec.store.events("r1") if e["kind"] == "tool"]


HAPPY = ["the plan", CLONE, write(), "done", "looks good", "report text"]


def test_the_happy_path(tmp_path):
    spec, model, result = lane(tmp_path, HAPPY)
    assert (result.outcome, result.cap, result.error) == ("completed", None, None)
    assert (result.lane_id, result.lane_name) == ("alpha#1", "alpha")
    assert tool_steps(spec) == [(2, "clone"), (4, "write"), (6, "submit")] and len(model.calls) == 6
    assert result.patch_path == str(spec.lane_root.resolve() / "checkpoints" / "step-6.patch")
    assert result.patch_bytes == (spec.lane_root / "checkpoints" / "step-6.patch").stat().st_size > 0
    assert result.summary == "dev_check: not run on this patch\nreport text"


@pytest.mark.parametrize("passed,word", [(True, "passed"), (False, "failed")])
def test_self_check_can_grade_and_the_summary_says_what_happened(tmp_path, passed, word):
    rest = ["all good"] if passed else ["done", "ok", "all good"]
    spec, _, result = lane(tmp_path, ["p", CLONE, write(), "done", DEV, *rest], passed=passed)
    assert [t for _, t in tool_steps(spec)] == ["clone", "write", "submit", "dev_check"] + ([] if passed else ["submit"])
    assert result.summary == f"dev_check: {word}\nall good" and result.outcome == "completed"


def test_a_pass_on_an_earlier_patch_is_not_claimed_for_the_final_one(tmp_path):
    _, _, result = lane(tmp_path, ["p", CLONE, write(), "done", [DEV, write("print('v3')\n")], "done", "ok",
                                   "all passed"])
    assert result.summary.startswith("dev_check: not run on this patch\n")


def test_the_messages_are_ones_a_provider_accepts(tmp_path):
    script = [[CLONE, {"name": "read", "args": {"path": "src/app.py"}}], {"name": "rm", "args": "junk"},
              "done", "fine", "report"]
    spec, model, _ = lane(tmp_path / "a", list(script))
    assert [t for _, t in tool_steps(spec)] == ["clone", "read", "rm", "submit"]
    first = json.dumps(model.calls[0]["messages"])
    assert spec.goal in first and spec.lane_brief in first
    last = model.calls[-1]["messages"]
    calls = [c for m in last if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    assert [c["id"] for c in calls] == ["call_0_0", "call_0_1", "call_3_0"]
    assert [c["type"] for c in calls] == ["function"] * 3
    assert [c["function"]["name"] for c in calls] == ["clone", "read", "rm"]
    assert [json.loads(c["function"]["arguments"]) for c in calls] == [{}, {"path": "src/app.py"}, {"raw": "junk"}]
    replies = [m for m in last if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in replies] == ["call_0_0", "call_0_1", "call_3_0"]
    assert json.loads(replies[1]["content"]) == {"ok": True, "result": "print('v1')\n", "error": None}
    assert all(m["content"] for m in last if m["role"] == "assistant")
    for i, message in enumerate(last):  # replies follow their calls with nothing in between
        for offset, call in enumerate(message.get("tool_calls", []), start=1):
            assert last[i + offset]["tool_call_id"] == call["id"]
    assert any(m["role"] == "user" and "submit" in m["content"] for m in last[1:])
    offered = [c["tools"] for c in model.calls]
    assert offered[-1] == []  # the report's tool calls are thrown away, so it is offered none
    assert offered[:-1] == [offered[0]] * (len(offered) - 1)
    assert [s["function"]["name"] for s in offered[0]][-1] == "dev_check"


def test_the_same_script_sends_the_same_requests_anywhere(tmp_path):
    a, first, _ = lane(tmp_path / "one", list(HAPPY))
    b, second, _ = lane(tmp_path / "two", list(HAPPY), brief=a.workspace.brief)
    assert first.calls == second.calls
    assert str(tmp_path) not in json.dumps(first.calls)
    assert [e["request_hash"] for e in a.store.events("r1")] == [e["request_hash"] for e in b.store.events("r1")]


def test_with_one_call_left_it_submits_and_reports(tmp_path):
    spec, model, result = lane(tmp_path, ["p", [CLONE, write()], "report"], max_model_calls=3)
    assert (result.outcome, result.cap) == ("completed", "max_model_calls") and len(model.calls) == 3
    assert [t for _, t in tool_steps(spec)] == ["clone", "write", "submit"] and result.patch_bytes > 0
    assert result.summary.endswith("report")


def test_two_calls_are_a_plan_and_a_report(tmp_path):
    _, model, result = lane(tmp_path, ["p", "report"], max_model_calls=2)
    assert (result.outcome, result.cap, result.patch_path) == ("completed", "max_model_calls", None)
    assert len(model.calls) == 2


def test_fewer_than_two_calls_is_refused_before_anything(tmp_path):
    spec, model, result = lane(tmp_path, [], max_model_calls=1)
    assert (result.outcome, result.error) == ("failed", "max_model_calls must be at least 2")
    assert not spec.store.events("r1") and not model.calls


def test_the_token_ceiling_submits_without_another_call_and_replays(tmp_path):
    big = {"tool_calls": [CLONE, write()], "usage": {"prompt_tokens": 900, "completion_tokens": 100}}
    spec, model, result = lane(tmp_path, ["p", big], token_ceiling=500)
    assert (result.outcome, result.cap) == ("completed", "token_ceiling") and len(model.calls) == 2
    assert [t for _, t in tool_steps(spec)] == ["clone", "write", "submit"] and result.patch_bytes > 0
    assert result.summary.endswith("token ceiling reached")
    before = spec.store.events("r1")
    again = run(run_lane(dataclasses.replace(spec, complete=FakeModel([]))))
    assert again == result and spec.store.events("r1") == before


def test_tool_calls_in_the_report_are_ignored(tmp_path):
    spec, _, result = lane(tmp_path, ["p", CLONE, write(), "done", "ok", write("late\n")])
    assert [t for _, t in tool_steps(spec)] == ["clone", "write", "submit"] and result.outcome == "completed"


@pytest.mark.parametrize("name", [None, "", 7])
def test_a_call_without_a_name_is_refused_not_a_crash(tmp_path, name):
    script = ["p", [{"name": name, "args": {}}], "done", "ok", "report"]
    script[1] = {"content": "", "tool_calls": script[1], "finish_reason": "tool_calls"}
    spec, _, result = lane(tmp_path, script)
    assert result.outcome == "completed" and [t for _, t in tool_steps(spec)] == ["unknown", "submit"]


def test_only_a_true_pass_is_claimed(tmp_path):
    _, _, result = lane(tmp_path, ["p", CLONE, write(), "done", DEV, "done", "ok", "r"], passed="no")
    assert result.summary.startswith("dev_check: failed\n")


def test_each_call_that_can_use_tools_says_how_many_calls_are_left(tmp_path):
    _, model, _ = lane(tmp_path, list(HAPPY), max_model_calls=8)

    def note(call):
        return [m["content"] for m in call["messages"] if "Model calls left" in str(m["content"])]

    assert "8 model calls in total" in json.dumps(model.calls[0]["messages"])
    assert "Model calls left, counting this one: 8." in note(model.calls[0])[-1]
    assert "Model calls left, counting this one: 7." in note(model.calls[1])[-1]
    assert "Model calls left, counting this one: 5." in note(model.calls[3])[-1]
    assert model.calls[-1]["messages"][-1]["content"].startswith("Write a concise final report")
    for call in model.calls:  # tool replies still follow their calls directly
        for i, message in enumerate(call["messages"]):
            for offset, made in enumerate(message.get("tool_calls", []), start=1):
                assert call["messages"][i + offset]["tool_call_id"] == made["id"]


def reminded(call):
    return [m for m in call["messages"] if "called no tool" in str(m["content"])]


def test_a_reply_without_tools_is_reminded_once_while_nothing_has_changed(tmp_path):
    _, model, result = lane(tmp_path, ['{"tool": "read"}', "still text", "ok", "report"])
    assert len(model.calls) == 4 and result.outcome == "completed"
    assert not reminded(model.calls[0]) and len(reminded(model.calls[1])) == 1
    assert len(reminded(model.calls[-1])) == 1  # once, not again after the second text reply


def test_no_reminder_once_something_has_changed(tmp_path):
    _, model, _ = lane(tmp_path, [CLONE, write(), "done", "ok", "report"])
    assert len(model.calls) == 5 and not reminded(model.calls[-1])


def test_near_the_token_ceiling_the_lane_still_reports(tmp_path):
    """Each call resends the history, so another one as big as the last would leave nothing for the report."""
    _, model, result = lane(tmp_path, ["p", [CLONE, write()], "what I did"], token_ceiling=400)
    assert (result.outcome, result.cap) == ("completed", "token_ceiling") and len(model.calls) == 3
    assert result.summary.endswith("what I did") and result.patch_bytes > 0
    assert "Token budget left: 299." in model.calls[1]["messages"][-1]["content"]


def test_the_model_is_told_where_its_commands_run(tmp_path):
    _, model, _ = lane(tmp_path, list(HAPPY))
    assert "do not cd" in model.calls[0]["messages"][1]["content"]


SUBMIT = {"name": "submit", "args": {}}


@pytest.mark.parametrize("checked", [[SUBMIT, DEV], [[SUBMIT, DEV]]], ids=["two-replies", "one-reply"])
def test_a_passing_dev_check_on_the_submitted_work_ends_the_lane(tmp_path, checked):
    spec, _, result = lane(tmp_path, [CLONE, write(), *checked, "report"])
    assert [t for _, t in tool_steps(spec)] == ["clone", "write", "submit", "dev_check"]
    assert result.summary == "dev_check: passed\nreport" and result.cap is None and result.patch_bytes > 0


@pytest.mark.parametrize("turns", [
    [SUBMIT, write("v3\n"), DEV],  # an edit that was not submitted when the check passed
    [SUBMIT, [DEV, write("v3\n")]],  # an edit right after it
    [SUBMIT, [DEV, write("v3\n"), SUBMIT]],  # submitted again, but that patch was never checked
], ids=["before", "after", "resubmitted"])
def test_a_passing_check_does_not_end_a_lane_with_unsubmitted_work(tmp_path, turns):
    spec, _, result = lane(tmp_path, [CLONE, write(), *turns, "done", "ok", "report"])
    assert [t for _, t in tool_steps(spec)][-1] == "submit" and result.outcome == "completed"
    assert result.summary.endswith("report")  # the script ran to its end: the lane did not stop early
    assert b"+v3" in open(result.patch_path, "rb").read()


def test_the_lane_patch_leaves_out_what_the_checkpoints_keep(tmp_path):
    touch = {"name": "run", "args": {"command": "mkdir -p tests && echo x > tests/t.py"}}
    spec, _, result = lane(tmp_path, [CLONE, write(), touch, "done", "ok", "report"])
    patch = open(result.patch_path, "rb").read()
    assert b"src/app.py" in patch and b"tests/t.py" not in patch
    assert b"tests/t.py" in (spec.lane_root / "checkpoints" / "step-5.patch").read_bytes()


def test_the_lane_is_told_that_scratch_files_stay_out_of_the_patch(tmp_path):
    _, model, _ = lane(tmp_path, list(HAPPY))
    assert "new files whose path starts with `scratch` are left out of your patch" in json.dumps(
        model.calls[0]["messages"])
