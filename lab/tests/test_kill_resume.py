"""The claim itself: a run killed with SIGKILL goes on from its log in a new process, on the same machine.

Nothing here is simulated but the model: run_local.py runs as a user starts it, with its real lease, on the Firestore
emulator. The provider's own file, not only our log, says which calls were made.
"""
import json
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from process_helpers import Provider, ended, make_pack, new_run, runs_below, start, wait_for
from runlog import FirestoreStore

RUN_STEP = ("lane:beta#1", 6)  # 0 plan, 1-2 clone, 3-4 write, 5 asks for the command, 6 runs it
# Where the kill lands: the provider's request it holds or the process it waits for, and what is then in flight.
POINTS = {
    "a model call": ("alpha-2", None, {("lane:alpha#1", 3), ("director", 0)}),
    "a command": (None, ("sleep", "5"), {RUN_STEP, ("director", 1)}),
    "the pick": ("pick-0", None, {("director-pick", 0)}),
    "the final check": (None, ("python3", "hidden/score.py"), {("verifier-final", "final")}),
}


def by_key(events):
    return {(e["node"], e["step"]): e for e in events}


def finished(store, run_id, work, provider):
    log = {"run": store.get(run_id), "totals": store.totals(run_id), "events": store.events(run_id)}
    assert json.loads((work / "run.json").read_text()) == log
    assert log["run"]["status"] == "passed" and log["run"]["lease"] is None
    assert len(provider.requests()) == log["totals"]["model_calls"]  # each call that was made is counted, and no other
    return log


def patch(log):
    return by_key(log["events"])["verifier-final", "patch"]["response"]


def never_killed(store, pack, root):
    run_id, work = f"run-{uuid.uuid4().hex}", root / "work"
    with Provider(root / "requests.jsonl") as provider:
        code, printed = ended(start(*new_run(pack, work, provider, run_id)))
        assert code == 0, printed
        log = finished(store, run_id, work, provider)
        assert {e["attempts"] for e in log["events"]} == {1} and max(Counter(provider.requests()).values()) == 1
        return log, provider.requests()


def killed_and_resumed(store, pack, root, hold, command, in_flight):
    run_id, work = f"run-{uuid.uuid4().hex}", root / "work"
    with Provider(root / "requests.jsonl", hold) as provider:
        process = start(*new_run(pack, work, provider, run_id))
        try:
            wait_for(process, provider.held.is_set if hold else lambda: runs_below(process.pid, *command))
        finally:
            process.kill()
            process.communicate()

        # The kill landed while that thing, and nothing else, was in flight.
        before, called, held = by_key(store.events(run_id)), provider.requests(), store.get(run_id)
        assert {key for key, e in before.items() if e["state"] == "started"} == in_flight
        assert held["status"] == "running" and held["lease"]["owner"] == held["owners"][0]["owner"]
        assert not (work / "run.json").exists()
        if RUN_STEP in in_flight:  # half done: it had changed the file, and had not come back
            lane = work / "lanes" / run_id / "beta"
            assert [f.read_text() for f in lane.rglob("value.txt")] == ["50"]
            assert not (lane / "checkpoints" / "step-6.patch").exists()

        code, printed = ended(start("resume", work))
        assert code == 0, printed
        log, calls = finished(store, run_id, work, provider), provider.requests()

    after = by_key(log["events"])
    for key, event in before.items():
        if event["state"] == "done":
            assert json.dumps(after[key]) == json.dumps(event)
    assert calls[:len(called)] == called
    assert {call: n for call, n in Counter(calls).items() if n > 1} == ({called[-1]: 2} if hold else {})
    for key, event in after.items():
        assert [t["fence"] for t in event["tries"]] == ([1, 2] if key in in_flight else [1] if key in before else [2])
        assert event["attempts"] == len(event["tries"])
        assert event["lost_micro_usd"] == sum(t["reserved_micro_usd"] for t in event["tries"][:-1])
        assert event["kind"] != "model" or event["tries"][0]["reserved_micro_usd"] > 0
        assert key not in in_flight or f"{key[0]} {key[1]}" in printed
    first, second = log["run"]["owners"]
    assert second["at"] >= held["lease"]["expires_at"] and first["owner"] != second["owner"]
    return log, calls


def test_a_killed_run_resumes_without_repeating_a_recorded_call(tmp_path, firestore_client):
    store, pack = FirestoreStore(firestore_client), make_pack(tmp_path / "pack")
    roots = [tmp_path / str(n) for n in range(len(POINTS) + 1)]
    for root in roots:
        root.mkdir()
    with ThreadPoolExecutor() as pool:  # together: each waits up to a minute for the dead owner's lease
        whole = pool.submit(never_killed, store, pack, roots[0])
        resumed = {name: pool.submit(killed_and_resumed, store, pack, root, *point)
                   for root, (name, point) in zip(roots[1:], POINTS.items())}
    log, calls = whole.result()
    assert len(calls) == 15 and by_key(log["events"])["director-pick", 0]["response"]["lane_id"] == "beta#1"
    for name, run in resumed.items():
        again, made = run.result()
        assert patch(again) == patch(log) and set(made) == set(calls), name
        assert len(made) == 15 + (POINTS[name][0] is not None), name
