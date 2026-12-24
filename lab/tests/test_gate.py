"""Caps and the admission gate: nothing is paid for once a cap would be passed."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from gate import CapTripped, gate

CAPS = {"max_micro_usd": 1000, "max_model_calls": 10, "max_calls": 20, "max_launches": 2, "deadline": 5000}


def setup(make_store, **caps):
    now = [1000]
    store = make_store(clock=lambda: now[0])
    store.create("r", "demo", {**CAPS, **caps})
    return store, gate(clock=lambda: now[0]), now


def spend(store, admit, step, kind="model", reserve=300, node="n"):
    store.begin("r", node, step, kind, {}, reserve_micro_usd=reserve, admit=admit)


def test_the_money_cap_trips_before_it_is_passed(make_store):
    store, admit, _ = setup(make_store)
    with pytest.raises(CapTripped) as trip:
        for step in range(100):
            spend(store, admit, step)
    assert trip.value.cap == "max_micro_usd"
    assert len(store.events("r")) == 3 and store.totals("r")["spent_micro_usd"] == 900
    spend(store, admit, 3, reserve=100)  # exactly up to the cap is allowed


def test_actual_cost_replaces_the_reserve(make_store):
    store, admit, _ = setup(make_store)
    spend(store, admit, 0, reserve=900)
    store.finish("r", "n", 0, "x", cost_micro_usd=10)
    spend(store, admit, 1, reserve=900)


@pytest.mark.parametrize("cap,kind", [("max_model_calls", "model"), ("max_launches", "launch"), ("max_calls", "tool")])
def test_count_caps_trip(make_store, cap, kind):
    store, admit, _ = setup(make_store, **{cap: 2})
    for step in range(2):
        spend(store, admit, step, kind, reserve=int(kind == "model"))
    with pytest.raises(CapTripped) as trip:
        spend(store, admit, 2, kind, reserve=int(kind == "model"))
    assert trip.value.cap == cap and len(store.events("r")) == 2


def test_a_retry_after_a_kill_counts_against_the_caps(make_store):
    store, admit, _ = setup(make_store)
    spend(store, admit, 0, reserve=600)
    with pytest.raises(CapTripped):
        spend(store, admit, 0, reserve=600)
    assert store.events("r")[0]["attempts"] == 1


def test_the_deadline_trips_but_a_replay_is_still_served(make_store):
    store, admit, now = setup(make_store)
    spend(store, admit, 0)
    store.finish("r", "n", 0, "x", cost_micro_usd=1)
    now[0] = 5000
    with pytest.raises(CapTripped) as trip:
        spend(store, admit, 1, "tool", reserve=0)
    assert trip.value.cap == "deadline"
    spend(store, admit, 0)


@pytest.mark.parametrize("missing", sorted(CAPS))
def test_a_missing_cap_refuses(make_store, missing):
    store = make_store()
    store.create("r", "demo", {k: v for k, v in CAPS.items() if k != missing})
    with pytest.raises(CapTripped) as trip:
        spend(store, gate(clock=lambda: 0), 0, reserve=1)
    assert trip.value.cap == missing and store.events("r") == []


@pytest.mark.parametrize("reserve", [-1, 1.5, True])
def test_a_bad_reserve_refuses(make_store, reserve):
    store, admit, _ = setup(make_store)
    with pytest.raises(ValueError):
        spend(store, admit, 0, reserve=reserve)
    assert store.events("r") == []


def test_parallel_callers_cannot_pass_the_cap_together(make_store):
    store, admit, _ = setup(make_store)

    def one(step):
        try:
            spend(store, admit, step, reserve=200)
            return True
        except CapTripped:
            return False

    with ThreadPoolExecutor(16) as pool:
        assert sum(pool.map(one, range(64))) == 5


def test_a_model_call_must_reserve_money(make_store):
    store, admit, _ = setup(make_store)
    with pytest.raises(ValueError):
        spend(store, admit, 0, reserve=0)
    assert store.events("r") == []


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "1000", None, True])
def test_a_cap_that_is_not_a_number_refuses(make_store, bad):
    for cap in ("max_micro_usd", "deadline"):
        store, admit, _ = setup(make_store, **{cap: bad})
        with pytest.raises(CapTripped) as trip:
            spend(store, admit, 0)
        assert trip.value.cap == cap
