"""The director's model writes each lane's brief from the goal; whatever goes wrong, the lanes keep the pack's."""
import asyncio
import json

import pytest

import resume
import run_local
from contract import FakeModel, Model
from researcher_common import InfraFailure
from runlog import StaleWriter, StoreUnavailable
from test_cloud_end_to_end import lane_script
from test_director_run import Lanes, Run
from test_run_local import argv, pack, run_record

PACK = ["Brief for the alpha lane.", "Brief for the beta lane."]
NEW = {"alpha": "Cache the slow lookup.", "beta": "Measure before and after."}
DIRECTOR = Model("openai/d", "http://y/v1", 500, 1_000_000, 2_000_000)  # prices at which a call costs something


def reply(briefs=NEW):
    return json.dumps({"briefs": briefs})


def make(tmp_path, model, **over):
    """Two lanes, 10 model calls each, neither submitting, so the only director call is the one for the briefs."""
    lanes = Lanes(alpha=[{"patch": None}] * 2, beta=[{"patch": None}] * 2)
    over = {"director_briefs": True, "director_model": DIRECTOR, "max_model_calls": 30, "max_micro_usd": 10**6,
            "complete": model, **over}
    return Run(tmp_path, lanes, **over)


def both(run, fence=0):
    assert (run.step(fence), run.step(fence)) == ("running", "failed")
    return [spec.lane_brief for spec in run.lanes.specs]


def records(run):
    return [e for e in run.store.events("r") if e["node"] == "director-briefs"]


def record(run):
    """The one record of the briefs: finished, and before the first launch."""
    (event,) = records(run)
    assert event["state"] == "done"
    # The step of a call is 0; of a refusal, which made none, it is the reason.
    assert event["step"] == (0 if event["kind"] == "model" else event["response"]["reason"])
    assert all(e["seq"] > event["seq"] for e in run.launches())
    return event


def test_the_lanes_get_the_briefs_of_one_call_made_before_the_first_launch(tmp_path):
    model = FakeModel([reply()])
    run = make(tmp_path, model)
    assert both(run) == list(NEW.values()) and len(model.calls) == 1
    made = record(run)
    assert made["response"] == {"briefs": NEW, "fallback": False, "reason": ""}
    assert made["reserved_micro_usd"] > made["cost_micro_usd"] > 0 and run.store.totals("r")["model_calls"] == 1


def test_the_model_sees_the_goal_and_the_packs_lanes_and_nothing_else(tmp_path):
    model = FakeModel([reply()])
    make(tmp_path, model).step()
    (call,) = model.calls
    assert json.loads(call["messages"][-1]["content"]) == {
        "goal": "Make the demo service faster.",
        "lanes": [{"name": "alpha", "brief": PACK[0]}, {"name": "beta", "brief": PACK[1]}]}
    sent = json.dumps(call)
    assert not any(word in sent for word in ("p95_ms", "bench.py", "hidden", "HIDDEN")) and call["tools"] == []


def test_without_the_flag_there_is_no_call_and_no_record(tmp_path):
    model = FakeModel([])
    run = Run(tmp_path, Lanes(alpha=[{"patch": None}], beta=[{"patch": None}]), complete=model)
    assert both(run) == PACK and not model.calls and not records(run)
    assert "director_briefs" not in run.store.get("r")["task"]


def test_a_reply_in_a_code_fence_is_read(tmp_path):
    assert both(make(tmp_path, FakeModel([f"```json\n{reply()}\n```"]))) == list(NEW.values())


@pytest.mark.parametrize("answer", [
    "", "no idea", "{}", '{"briefs": ', "[" * 100_000, reply(["alpha", "beta"]),
    reply({"alpha": "new"}),  # incomplete
    reply({**NEW, "gamma": "new"}),  # a lane the pack does not have
    reply({**NEW, "beta": "  "}), reply({**NEW, "beta": 5}),
    reply({**NEW, "beta": "x" * 2001}),
    reply({**NEW, "beta": "\ud800"}),  # no provider can be sent this
    RuntimeError("provider text"),
])
def test_a_useless_reply_or_a_failed_call_keeps_every_packs_brief(tmp_path, answer):
    run = make(tmp_path, FakeModel([answer]))
    assert both(run) == PACK
    made = record(run)["response"]
    assert made["fallback"] and made["reason"] and made["briefs"] == {}
    assert run.store.totals("r")["spent_micro_usd"] > 0
    assert "provider text" not in json.dumps(run.store.events("r"))


def test_a_brief_at_the_limit_is_kept(tmp_path):
    longest = {**NEW, "beta": "x" * 2000}
    assert both(make(tmp_path, FakeModel([reply(longest)]))) == list(longest.values())


@pytest.mark.parametrize("over,cap", [
    ({"max_model_calls": 21}, "max_model_calls"),  # two lanes of 10, the pick, and this call would make 22
    ({"max_micro_usd": 10_000}, "max_micro_usd"),  # enough for the call, but it may take only a tenth
])
def test_the_call_is_not_made_out_of_what_the_lanes_and_the_pick_need(tmp_path, over, cap):
    model = FakeModel([])
    run = make(tmp_path, model, **over)
    assert both(run) == PACK and not model.calls
    made = record(run)["response"]
    assert made["fallback"] and cap in made["reason"]
    totals = run.store.totals("r")
    assert (totals["model_calls"], totals["spent_micro_usd"]) == (0, 0)


def test_with_room_for_the_lanes_and_the_pick_the_call_is_made(tmp_path):
    assert both(make(tmp_path, FakeModel([reply()]), max_model_calls=22)) == list(NEW.values())


def test_a_slow_call_is_given_up(tmp_path, monkeypatch):
    import director_briefs
    monkeypatch.setattr(director_briefs, "BRIEF_SECONDS", 0.05)

    async def slow(*_):
        await asyncio.sleep(2)

    run = make(tmp_path, slow)
    assert both(run) == PACK and "Timeout" in record(run)["response"]["reason"]
    assert run.store.totals("r")["spent_micro_usd"] > 0  # the abandoned call stays counted


@pytest.mark.parametrize("answer,briefs", [(reply(), list(NEW.values())), ("no idea", PACK)])
def test_a_replay_keeps_the_record_and_pays_once(tmp_path, monkeypatch, answer, briefs):
    model = FakeModel([answer])
    run = make(tmp_path, model)
    real = run.store.finish

    def finish(run_id, node, *args, **kwargs):
        done = real(run_id, node, *args, **kwargs)
        if node == "director-briefs":
            raise KeyboardInterrupt
        return done

    monkeypatch.setattr(run.store, "finish", finish)
    with pytest.raises(KeyboardInterrupt):
        run.step()
    monkeypatch.setattr(run.store, "finish", real)
    assert not run.launches()
    assert both(run, run.store.take_over("r")) == briefs and len(model.calls) == 1
    assert run.store.totals("r")["model_calls"] == 1


def test_a_call_cut_off_is_made_again_and_both_are_counted(tmp_path):
    model = FakeModel([KeyboardInterrupt(), reply()])
    run = make(tmp_path, model)
    with pytest.raises(KeyboardInterrupt):
        run.step()
    assert both(run, run.store.take_over("r")) == list(NEW.values())
    assert record(run)["attempts"] == 2 and run.store.totals("r")["model_calls"] == 2


def test_a_stale_owner_writes_no_record_and_launches_nothing(tmp_path):
    async def lose_the_run(*_):
        run.store.take_over("r")
        return {"content": reply(), "tool_calls": [], "usage": None, "finish_reason": "stop"}

    run = make(tmp_path, lose_the_run)
    with pytest.raises(StaleWriter):
        run.step()
    assert records(run)[0]["state"] == "started" and not run.launches() and not run.lanes.specs


def test_a_large_record_is_spilled_read_back_and_checked_before_a_resume(tmp_path):
    large = {"alpha": "é" * 1900, "beta": "ü" * 1900}
    run = make(tmp_path, FakeModel([reply(large)]))
    assert run.step() == "running" and "pointer" in record(run)["response"]
    spilled = run.config.work_root / "r" / record(run)["response"]["pointer"]

    def check():
        resume.check_replay(run.store, "r", resume.harness_hash(), run.config.work_root)

    check()
    whole = spilled.read_bytes()
    spilled.write_bytes(whole + b" ")
    with pytest.raises(resume.Refused, match="director-briefs-0 changed"):
        check()
    spilled.write_bytes(whole)
    assert run.step() == "failed" and [spec.lane_brief for spec in run.lanes.specs] == list(large.values())
    spilled.unlink()
    check()  # every lane is done, so no replay reads it


def test_a_spilled_record_that_is_gone_stops_the_step_and_keeps_no_other_brief(tmp_path):
    run = make(tmp_path, FakeModel([reply({"alpha": "é" * 1900, "beta": "ü" * 1900})]))
    run.step()
    (run.config.work_root / "r" / record(run)["response"]["pointer"]).unlink()
    with pytest.raises(InfraFailure):
        run.step()
    assert len(run.lanes.specs) == 1


def test_a_lost_answer_after_the_record_was_written_keeps_it(tmp_path, monkeypatch):
    run = make(tmp_path, FakeModel([reply()]))
    real = run.store.finish

    def finish(run_id, node, *args, **kwargs):
        written = real(run_id, node, *args, **kwargs)
        if node == "director-briefs":
            monkeypatch.setattr(run.store, "finish", real)
            raise ConnectionError("the answer was lost")
        return written

    monkeypatch.setattr(run.store, "finish", finish)
    assert both(run) == list(NEW.values()) and record(run)["response"]["fallback"] is False


def test_the_flag_reaches_the_researcher(tmp_path):
    work = tmp_path / "work"
    model = FakeModel([reply({"alpha": "Lower it to 50."}), *lane_script("50\n")])
    assert run_local.main([*argv(pack(tmp_path / "pack"), work), "--director-briefs"], complete=model) == 0
    first_of_lane = json.dumps(model.calls[1]["messages"])
    assert "Lower it to 50." in first_of_lane and "Try." not in first_of_lane
    assert run_record(work)["task"]["director_briefs"] is True


def test_without_the_flag_the_run_record_is_as_before(tmp_path):
    work = tmp_path / "work"
    assert run_local.main(argv(pack(tmp_path / "pack"), work), complete=FakeModel(lane_script("50\n"))) == 0
    log = json.loads((work / "run.json").read_text())
    assert "director_briefs" not in log["run"]["task"]
    assert not [e for e in log["events"] if e["node"] == "director-briefs"]


def make_picking(tmp_path, *script, **over):
    """Two lanes that each submit a patch, so the director's pick is asked."""
    model = FakeModel(list(script))
    lanes = Lanes(alpha=[{"patch": b"a"}], beta=[{"patch": b"b"}])
    over = {"director_briefs": True, "director_model": DIRECTOR, "max_model_calls": 30, "max_micro_usd": 10**6,
            "complete": model, **over}
    return Run(tmp_path, lanes, **over), model


PICK_BETA = '{"lane": "beta", "reason": "smaller"}'
LARGE = {"alpha": "é" * 1900, "beta": "ü" * 1900}  # too large to stay in the log


def shown(call):
    return [lane["brief"] for lane in json.loads(call["messages"][-1]["content"])["lanes"]]


def pick_record(run):
    (event,) = [e for e in run.store.events("r") if e["node"] == "director-pick"]
    return event


@pytest.mark.parametrize("briefs", [NEW, LARGE])
def test_the_pick_judges_against_the_briefs_the_lanes_got(tmp_path, briefs):
    run, model = make_picking(tmp_path, reply(briefs), PICK_BETA)
    assert (run.step(), run.step()) == ("running", "passed") and run.finals() == [b"b"]
    assert shown(model.calls[1]) == list(briefs.values()) and len(model.calls) == 2


@pytest.mark.parametrize("script,over", [
    ([PICK_BETA], {"director_briefs": False}),
    (["no idea", PICK_BETA], {}),  # the briefs call fell back
    ([PICK_BETA], {"max_model_calls": 21}),  # the briefs call was refused
])
def test_the_pick_without_written_briefs_is_asked_byte_for_byte_as_before(tmp_path, script, over):
    """Byte for byte, because the log holds a hash of the request and a resumed pick must send the same one."""
    run, model = make_picking(tmp_path, *script, **over)
    assert (run.step(), run.step()) == ("running", "passed")
    lanes = [{"name": name, "brief": brief, "summary": "", "dev_check": "not run", "patch": patch}
             for name, brief, patch in zip(("alpha", "beta"), PACK, ("a", "b"))]
    assert model.calls[-1]["messages"][-1]["content"] == json.dumps(
        {"goal": "Make the demo service faster.", "lanes": lanes})


@pytest.mark.parametrize("briefs", [NEW, LARGE])
def test_a_pick_cut_off_is_repeated_with_the_same_request(tmp_path, briefs):
    run, model = make_picking(tmp_path, reply(briefs), KeyboardInterrupt(), PICK_BETA)
    run.step()
    with pytest.raises(KeyboardInterrupt):
        run.step()
    assert run.step(run.store.take_over("r")) == "passed" and run.finals() == [b"b"]
    assert model.calls[1] == model.calls[2] and shown(model.calls[2]) == list(briefs.values())
    assert (pick_record(run)["attempts"], pick_record(run)["response"]["fallback"]) == (2, False)


def test_a_recorded_pick_is_kept_without_reading_the_briefs_again(tmp_path, monkeypatch):
    run, model = make_picking(tmp_path, reply(LARGE), PICK_BETA)
    run.step()
    real = run.store.finish

    def finish(run_id, node, *args, **kwargs):
        done = real(run_id, node, *args, **kwargs)
        if node == "director-pick":
            raise KeyboardInterrupt
        return done

    monkeypatch.setattr(run.store, "finish", finish)
    with pytest.raises(KeyboardInterrupt):
        run.step()
    monkeypatch.setattr(run.store, "finish", real)
    (run.config.work_root / "r" / record(run)["response"]["pointer"]).unlink()
    fence = run.store.take_over("r")
    resume.check_replay(run.store, "r", resume.harness_hash(), run.config.work_root)  # so the file is not asked for
    assert run.step(fence) == "passed" and run.finals() == [b"b"] and len(model.calls) == 2


def test_a_resume_that_has_still_to_pick_checks_the_spilled_briefs(tmp_path):
    run, _ = make_picking(tmp_path, reply(LARGE), KeyboardInterrupt())
    run.step()
    with pytest.raises(KeyboardInterrupt):
        run.step()
    (run.config.work_root / "r" / record(run)["response"]["pointer"]).unlink()
    with pytest.raises(resume.Refused, match="director-briefs-0"):
        resume.check_replay(run.store, "r", resume.harness_hash(), run.config.work_root)


def set_in_run(monkeypatch, run, part, key, value):
    """Change what the stored run record says, for a limit or a text no pack here gives."""
    monkeypatch.setitem(run.store._runs["r"]["run"][part], key, value)


@pytest.mark.parametrize("cap", ["deadline", "max_calls"])
def test_the_runs_own_gate_applies_to_the_briefs_call(tmp_path, monkeypatch, cap):
    model = FakeModel([])
    run = make(tmp_path, model)
    set_in_run(monkeypatch, run, "caps", cap, 0)
    assert run.step() == "out_of_budget"  # the launch after it is refused too
    assert not model.calls and cap in record(run)["response"]["reason"] and run.store.totals("r")["model_calls"] == 0


def test_the_money_check_counts_what_a_cut_off_call_already_spent(tmp_path, monkeypatch):
    model = FakeModel([KeyboardInterrupt()])
    run = make(tmp_path, model)
    with pytest.raises(KeyboardInterrupt):
        run.step()
    once = run.store.totals("r")["spent_micro_usd"]
    set_in_run(monkeypatch, run, "caps", "max_micro_usd", once * 15)  # a tenth holds one attempt, not two
    assert both(run, run.store.take_over("r")) == PACK and len(model.calls) == 1
    made = record(run)["response"]
    assert made["fallback"] and "max_micro_usd" in made["reason"]
    assert run.store.totals("r")["spent_micro_usd"] == once


@pytest.mark.parametrize("write", ["begin", "finish"])
def test_a_store_outage_is_raised_and_not_taken_for_a_failed_call(tmp_path, monkeypatch, write):
    run = make(tmp_path, FakeModel([reply()]))
    real = getattr(run.store, write)

    def down(run_id, node, *args, **kwargs):
        if node == "director-briefs":
            monkeypatch.setattr(run.store, write, real)  # only once, so that a swallowed outage would go on
            raise StoreUnavailable("down")
        return real(run_id, node, *args, **kwargs)

    monkeypatch.setattr(run.store, write, down)
    with pytest.raises(StoreUnavailable):
        run.step()
    assert not run.launches() and not run.lanes.specs
    assert [e["state"] for e in records(run)] == ([] if write == "begin" else ["started"])


def test_a_long_goal_is_cut_before_it_is_sent(tmp_path, monkeypatch):
    model = FakeModel([reply()])
    run = make(tmp_path, model)
    set_in_run(monkeypatch, run, "task", "goal", "g" * 5000)
    run.step()
    sent = json.loads(model.calls[0]["messages"][-1]["content"])["goal"]
    assert sent == "g" * 4000 + "\n[cut: 1000 more characters]"
    assert run.lanes.specs[0].goal == "g" * 5000  # the lanes still get all of it


def test_a_recorded_call_is_read_back_after_the_deadline(tmp_path):
    now = [1000.0]
    run = make(tmp_path, FakeModel([reply(LARGE)]), clock=lambda: now[0])
    run.step()
    now[0] = 10**9
    assert run.step() == "out_of_budget" and len(run.lanes.specs) == 1  # no more lanes, and the run is still graded


def test_a_pack_brief_too_long_to_show_whole_is_not_rewritten(tmp_path, monkeypatch):
    """The reply replaces the whole brief, so what the director never saw would be lost, a limit at its end included."""
    long = "Look around. " * 400 + "NEVER change the public API."
    model = FakeModel([reply()])
    run = make(tmp_path, model)
    monkeypatch.setitem(run.store._runs["r"]["run"]["task"]["lanes"][1], "brief", long)
    assert both(run) == [PACK[0], long] and not model.calls
    made = record(run)["response"]
    assert made["fallback"] and "beta" in made["reason"] and "4000" in made["reason"]
    assert run.store.totals("r")["model_calls"] == 0


def test_a_pack_brief_at_the_limit_is_shown_whole_and_rewritten(tmp_path, monkeypatch):
    model = FakeModel([reply()])
    run = make(tmp_path, model)
    monkeypatch.setitem(run.store._runs["r"]["run"]["task"]["lanes"][1], "brief", "x" * 4000)
    assert both(run) == list(NEW.values())
    assert json.loads(model.calls[0]["messages"][-1]["content"])["lanes"][1]["brief"] == "x" * 4000


def test_a_slow_director_does_not_use_up_the_time_the_lanes_have(tmp_path):
    """A second is left of the run: the call may take a part of it, and the lanes still start."""
    now = [4599.0]  # the run's deadline is 4600

    async def slow(*_):
        await asyncio.sleep(0.5)
        now[0] = 4601.0  # had the call been waited out, the deadline would be past
        return {"content": reply(), "tool_calls": [], "usage": None, "finish_reason": "stop"}

    run = make(tmp_path, slow, clock=lambda: now[0])
    assert both(run) == PACK and "Timeout" in record(run)["response"]["reason"]


@pytest.mark.parametrize("part,key,value,why", [
    ("caps", "max_model_calls", 21, "cap reached: max_model_calls"),
    ("task", "lanes", [{"name": "alpha", "brief": "Try."}, {"name": "beta", "brief": "x" * 4001}],
     "the pack's brief of beta is over 4000 characters"),
])
def test_a_kill_before_a_refusal_is_written_down_keeps_why(tmp_path, monkeypatch, part, key, value, why):
    model = FakeModel([])
    run = make(tmp_path, model)
    set_in_run(monkeypatch, run, part, key, value)
    real = run.store.finish

    def finish(run_id, node, *args, **kwargs):
        if node == "director-briefs":
            raise KeyboardInterrupt
        return real(run_id, node, *args, **kwargs)

    monkeypatch.setattr(run.store, "finish", finish)
    with pytest.raises(KeyboardInterrupt):
        run.step()
    monkeypatch.setattr(run.store, "finish", real)
    assert [e["state"] for e in records(run)] == ["started"] and not run.launches()
    assert run.step(run.store.take_over("r")) == "running" and not model.calls
    made = record(run)["response"]
    assert made["fallback"] and why in made["reason"] and run.store.totals("r")["model_calls"] == 0
