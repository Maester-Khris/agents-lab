"""Run record and event log: every call is recorded before and after it runs."""
import pytest

import runlog
from runlog import Conflict, StaleWriter


@pytest.fixture
def store(make_store):
    ticks = iter(range(1000, 2000))
    s = make_store(clock=lambda: next(ticks))
    s.create("r1", "demo", {"max_model_calls": 3})
    return s


def test_create_is_idempotent_on_the_run_id(store):
    run, created = store.create("r1", "demo", {"max_model_calls": 3})
    assert not created and run == store.get("r1")
    assert (run["run_id"], run["task"], run["status"], run["fence"]) == ("r1", "demo", "created", 0)
    assert run["caps"] == {"max_model_calls": 3} and run["created_at"] == 1000
    assert store.create("r2", "demo", {})[1]
    with pytest.raises(Conflict):
        store.create("r1", "other", {"max_model_calls": 3})
    with pytest.raises(Conflict):
        store.create("r1", "demo", {"max_model_calls": 9})
    with pytest.raises(KeyError):
        store.get("nope")


def test_status(store):
    store.set_status("r1", "running")
    store.set_status("r1", "passed")
    assert store.get("r1")["status"] == "passed"
    with pytest.raises(Conflict):
        store.set_status("r1", "running")
    with pytest.raises(ValueError):
        store.set_status("r1", "done")


def test_begin_then_finish(store):
    event = store.begin("r1", "plan", 0, "model", {"prompt": "hi"}, reserve_micro_usd=500)
    assert (event["seq"], event["node"], event["step"], event["kind"]) == (0, "plan", 0, "model")
    assert (event["state"], event["attempts"], event["reserved_micro_usd"]) == ("started", 1, 500)
    assert event["response"] is None and event["finished_at"] is None and event["request_hash"]
    done = store.finish("r1", "plan", 0, {"text": "ok"}, cost_micro_usd=120)
    assert (done["state"], done["response"], done["cost_micro_usd"]) == ("done", {"text": "ok"}, 120)
    assert done["finished_at"] > done["started_at"]
    store.begin("r1", "act", 0, "tool", {"name": "run"})
    assert [(e["seq"], e["node"]) for e in store.events("r1")] == [(0, "plan"), (1, "act")]
    with pytest.raises(Conflict):
        store.finish("r1", "plan", 0, {"text": "again"})
    with pytest.raises(KeyError):
        store.finish("r1", "plan", 9, {})
    with pytest.raises(ValueError):
        store.begin("r1", "plan", 1, "email", {})


def test_a_request_is_kept_only_when_asked(store):
    store.begin("r1", "plan", 0, "model", {"prompt": "hi"})
    store.begin("r1", "act", 0, "tool", {"patch": "abc"}, keep_request=True)
    done = store.finish("r1", "act", 0, "ok")
    plain, kept = store.events("r1")
    assert "request" not in plain
    assert kept["request"] == done["request"] == {"patch": "abc"}


def test_a_done_call_is_replayed_without_admission_or_change(store):
    store.begin("r1", "plan", 0, "model", {"a": 1, "b": 2})
    done = store.finish("r1", "plan", 0, "answer", cost_micro_usd=10)

    def refuse(*_):
        raise AssertionError("replay must not be admitted")

    assert store.begin("r1", "plan", 0, "model", {"b": 2, "a": 1}, admit=refuse) == done
    assert len(store.events("r1")) == 1
    store.set_status("r1", "failed")
    assert store.begin("r1", "plan", 0, "model", {"a": 1, "b": 2}) == done
    with pytest.raises(Conflict):
        store.begin("r1", "plan", 1, "model", {})


def test_the_same_key_with_another_call_is_refused(store):
    store.begin("r1", "plan", 0, "model", {"a": 1})
    with pytest.raises(Conflict):
        store.begin("r1", "plan", 0, "model", {"a": 2})
    with pytest.raises(Conflict):
        store.begin("r1", "plan", 0, "tool", {"a": 1})


def test_a_call_in_flight_at_a_kill_is_counted_again(store):
    store.begin("r1", "plan", 0, "model", {}, reserve_micro_usd=500)
    again = store.begin("r1", "plan", 0, "model", {}, reserve_micro_usd=500)
    assert (again["attempts"], again["reserved_micro_usd"], again["seq"]) == (2, 1000, 0)
    assert store.totals("r1") == {"model_calls": 2, "tool_calls": 0, "launches": 0, "steps": 1, "spent_micro_usd": 1000}
    store.finish("r1", "plan", 0, "x", cost_micro_usd=200)
    assert store.totals("r1")["spent_micro_usd"] == 700  # actual cost plus the lost attempt's reserve
    store.begin("r1", "act", 0, "tool", {})
    store.finish("r1", "act", 0, "y")
    assert store.totals("r1") == {"model_calls": 2, "tool_calls": 1, "launches": 0, "steps": 2, "spent_micro_usd": 700}


def test_admit_sees_the_totals_and_can_refuse(store):
    store.begin("r1", "plan", 0, "model", {}, reserve_micro_usd=100)
    seen = []

    class Tripped(Exception):
        pass

    def admit(run, totals, kind, reserve):
        seen.append((run["run_id"], totals["spent_micro_usd"], kind, reserve))
        raise Tripped

    for node, step in (("act", 0), ("plan", 0)):  # a new call, then a retry of one in flight
        with pytest.raises(Tripped):
            store.begin("r1", node, step, "model", {}, reserve_micro_usd=100, admit=admit)
    assert seen == [("r1", 100, "model", 100)] * 2
    assert [(e["node"], e["attempts"]) for e in store.events("r1")] == [("plan", 1)]


def test_a_stale_writer_is_rejected(store):
    store.begin("r1", "plan", 0, "model", {})
    assert store.take_over("r1") == 1
    with pytest.raises(StaleWriter):
        store.finish("r1", "plan", 0, "late")
    with pytest.raises(StaleWriter):
        store.begin("r1", "plan", 1, "model", {})
    with pytest.raises(StaleWriter):
        store.set_status("r1", "running")
    store.finish("r1", "plan", 0, "new owner", fence=1)
    assert store.events("r1")[0]["response"] == "new owner"


def test_values_are_json_copies(store):
    request, response = {"l": [1]}, {"l": (2,)}
    store.begin("r1", "plan", 0, "model", request)
    request["l"].append(9)
    out = store.finish("r1", "plan", 0, response)
    assert out["response"] == {"l": [2]}
    out["response"]["l"].append(9)
    store.get("r1")["caps"]["max_model_calls"] = 99
    store.events("r1")[0]["attempts"] = 7
    assert store.events("r1")[0]["response"] == {"l": [2]} and store.events("r1")[0]["attempts"] == 1
    assert store.get("r1")["caps"] == {"max_model_calls": 3}
    with pytest.raises(TypeError):
        store.begin("r1", "plan", 1, "model", {"x": object()})
    assert len(store.events("r1")) == 1
    assert runlog.FINAL == {"passed", "failed", "out_of_budget", "error"}


@pytest.mark.parametrize("amount", [-1, 1.5, True, "1"])
def test_money_is_a_whole_number_and_never_negative(store, amount):
    with pytest.raises(ValueError):
        store.begin("r1", "plan", 0, "model", {}, reserve_micro_usd=amount)
    assert store.events("r1") == []
    store.begin("r1", "plan", 0, "model", {})
    with pytest.raises(ValueError):
        store.finish("r1", "plan", 0, "x", cost_micro_usd=amount)
    assert store.events("r1")[0]["state"] == "started"


def test_setting_the_same_final_status_again_is_accepted(store):
    store.set_status("r1", "out_of_budget")
    store.set_status("r1", "out_of_budget")
    with pytest.raises(Conflict):
        store.set_status("r1", "failed")


def test_an_event_carries_everything_the_accounting_needs(store):
    for reserve in (300, 100, 50):
        event = store.begin("r1", "plan", 0, "model", {}, reserve_micro_usd=reserve)
    assert (event["reserved_micro_usd"], event["lost_micro_usd"]) == (450, 400)
    done = store.finish("r1", "plan", 0, "x", cost_micro_usd=7)
    assert done["lost_micro_usd"] == 400 and store.totals("r1")["spent_micro_usd"] == 407


@pytest.mark.parametrize("run_id", ["", "a/b", "../x", ".", "..", "__name__", "x" * 2000, "caf\u00e9 \u2713"])
def test_any_run_id_names_its_own_run(store, run_id):
    with pytest.raises(KeyError):
        store.get(run_id)
    assert store.create(run_id, "t", {})[1]
    store.begin(run_id, "plan", 0, "model", {})
    assert len(store.events(run_id)) == 1 and store.events("r1") == []
    run = store.get(run_id)
    assert run["run_id"] == run_id
    assert set(run) == {"run_id", "task", "caps", "status", "fence", "created_at"}


def test_awkward_keys_and_deep_values_survive(store):
    store.begin("r1", "lane:alpha#1", 0, "tool", {})
    store.begin("r1", "lane:alpha#1", "0", "tool", {})
    store.begin("r1", "a/b", "../x", "tool", {})
    deep = [[1, [2]]]
    for _ in range(30):
        deep = {"a": deep}
    store.finish("r1", "lane:alpha#1", 0, deep)
    assert store.events("r1")[0]["response"] == deep
    assert [e["step"] for e in store.events("r1")] == [0, "0", "../x"]


def test_events_keep_the_order_they_began_in(store):
    for step in range(12):
        store.begin("r1", "act", step, "tool", {})
    assert [(e["seq"], e["step"]) for e in store.events("r1")] == [(n, n) for n in range(12)]


@pytest.mark.parametrize("call", [
    lambda s: s.get("nope"), lambda s: s.events("nope"), lambda s: s.totals("nope"), lambda s: s.take_over("nope"),
    lambda s: s.set_status("nope", "running"), lambda s: s.begin("nope", "plan", 0, "model", {}),
    lambda s: s.finish("nope", "plan", 0, "x"),
])
def test_an_unknown_run_is_refused(store, call):
    with pytest.raises(KeyError):
        call(store)
