"""The local entry point, from a submitted pack to a verdict. Only the model is fake."""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
import uuid
from pathlib import Path

import pytest

import process_helpers
import run_local
from contract import FakeModel
from helpers import make_repo
from runlog import FirestoreStore, LeaseHeld, MemoryStore, StoreUnavailable
from test_cloud_end_to_end import SCORE, lane_script
from test_cloud_sandbox import Stand


def pack(root):
    (root / "hidden").mkdir(parents=True)
    (root / "hidden" / "score.py").write_text(SCORE)
    make_repo(root / "repo", {"value.txt": "100\n"})
    (root / "task.json").write_text(json.dumps({
        "name": "demo", "goal": "Lower the number.", "repo": {"path": "repo"},
        "check": {"dev": {"command": "true"},
                  "final": {"command": "python3 hidden/score.py", "metric": "score", "direction": "down"}},
        "lanes": [{"name": "alpha", "brief": "Try."}],
    }))
    return root


def argv(pack_dir, work, **changed):
    options = {"model": "openai/m", "base-url": "http://127.0.0.1:1/v1", "max-output-tokens": "500",
               "in-usd-per-1m": "1", "out-usd-per-1m": "2", "max-usd": "1", "max-model-calls": "20",
               "token-ceiling": "50000", **changed}
    given = {k: v for k, v in options.items() if v is not None}  # None leaves a flag out
    return [str(pack_dir), str(work), *(part for k, v in given.items() for part in (f"--{k}", v))]


def test_a_pack_reaches_a_verdict_and_leaves_its_log(tmp_path, capsys):
    work = tmp_path / "work"
    model = FakeModel(lane_script("50\n"))
    assert run_local.main(argv(pack(tmp_path / "pack"), work), complete=model) == 0
    assert capsys.readouterr().out.startswith("passed")
    log = json.loads((work / "run.json").read_text())
    assert log["run"]["status"] == "passed" and log["totals"]["model_calls"] == len(model.calls)
    assert log["run"]["caps"]["max_micro_usd"] == 1_000_000
    assert any(e["node"] == "verifier-final" for e in log["events"])
    # A new run is held like a resumed one, and given up at the end.
    assert log["run"]["fence"] == len(log["run"]["owners"]) == 1 and log["run"]["lease"] is None
    assert {t["fence"] for e in log["events"] for t in e["tries"]} == {1}


def test_a_crash_still_leaves_the_log(tmp_path):
    class Kill(BaseException):
        pass

    work = tmp_path / "work"
    try:
        run_local.main(argv(pack(tmp_path / "pack"), work), complete=FakeModel(["plan", Kill()]))
    except BaseException:
        pass
    assert json.loads((work / "run.json").read_text())["events"]


# A process of its own: without a handler the signal ends it on the spot, and it would take pytest with it.
STOPPED = """import asyncio, os, signal, sys
import conftest, run_local

async def complete(*args):
    os.kill(os.getpid(), getattr(signal, sys.argv[1]))
    await asyncio.sleep(5)

raise SystemExit(run_local.main(sys.argv[2:], complete=complete))
"""


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_stopped_run_still_leaves_the_log(tmp_path, name):
    work = tmp_path / "work"
    done = subprocess.run([sys.executable, "-c", STOPPED, name, *argv(pack(tmp_path / "pack"), work)],
                          cwd=Path(__file__).parent, capture_output=True, timeout=60)
    assert done.returncode == 128 + getattr(signal, name), done.stderr.decode()
    log = json.loads((work / "run.json").read_text())
    assert log["events"] and log["run"]["owners"] and log["run"]["lease"] is None


def test_bad_input_is_refused_before_anything_runs(tmp_path, capsys):
    source, used = pack(tmp_path / "pack"), tmp_path / "used"
    used.mkdir()
    (used / "run.json").write_text("an earlier run")
    model = FakeModel([])
    assert run_local.main(argv(source, used), complete=model) == 2
    assert run_local.main(argv(source, tmp_path / "w", **{"max-usd": "0"}), complete=model) == 2
    assert run_local.main(argv(tmp_path / "no-pack", tmp_path / "w2"), complete=model) == 2
    assert (used / "run.json").read_text() == "an earlier run" and not model.calls
    assert capsys.readouterr().err


def test_a_run_can_be_kept_in_firestore_and_its_id_is_used_once(tmp_path, capsys, firestore_client, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test")
    source, run_id = pack(tmp_path / "pack"), f"run-{uuid.uuid4().hex}"
    kept = {"store": "firestore", "run-id": run_id}
    model = FakeModel(lane_script("50\n"))
    assert run_local.main(argv(source, tmp_path / "work", **kept), complete=model) == 0
    run = FirestoreStore(firestore_client).get(run_id)
    assert run["status"] == "passed"
    assert json.loads((tmp_path / "work" / "run.json").read_text())["run"] == run

    again = FakeModel([])
    assert run_local.main(argv(source, tmp_path / "again", **kept), complete=again) == 2
    assert not again.calls and run_id in capsys.readouterr().err
    assert not (tmp_path / "again" / "run.json").exists()


def test_a_kept_run_must_be_named(tmp_path, capsys):
    model = FakeModel([])
    assert run_local.main(argv(pack(tmp_path / "pack"), tmp_path / "work", store="firestore"), complete=model) == 2
    assert "--run-id" in capsys.readouterr().err and not (tmp_path / "work").exists() and not model.calls


NO_MODEL = {"model": None, "base-url": None, "in-usd-per-1m": None, "out-usd-per-1m": None}


def run_record(work):
    return json.loads((work / "run.json").read_text())["run"]


@pytest.mark.parametrize("given, out", [({}, 400_000), ({"out-usd-per-1m": "0.8"}, 800_000)])
def test_no_model_uses_the_researcher_default(tmp_path, given, out):
    work = tmp_path / "work"
    options = {**NO_MODEL, **given}
    assert run_local.main(argv(pack(tmp_path / "pack"), work, **options), complete=FakeModel(lane_script("50\n"))) == 0
    assert run_record(work)["task"]["model"] == {
        "model": "openrouter/deepseek/deepseek-v4.1-flash-1214", "base_url": "https://openrouter.ai/api/v1",
        "max_output_tokens": 500, "in_micro_usd_per_1m": 100_000, "out_micro_usd_per_1m": out, "key_env": ""}


@pytest.mark.parametrize("missing", ["base-url", "in-usd-per-1m", "out-usd-per-1m"])
def test_your_own_model_needs_its_address_and_prices(tmp_path, capsys, missing):
    model, work = FakeModel([]), tmp_path / "work"
    assert run_local.main(argv(pack(tmp_path / "pack"), work, **{missing: None}), complete=model) == 2
    assert f"--{missing}" in capsys.readouterr().err and not work.exists() and not model.calls


@pytest.mark.parametrize("value", [None, ""])
def test_an_empty_key_variable_stops_before_any_call(tmp_path, capsys, monkeypatch, value):
    monkeypatch.delenv("MY_GATEWAY_KEY", raising=False)
    if value is not None:
        monkeypatch.setenv("MY_GATEWAY_KEY", value)
    model, work = FakeModel([]), tmp_path / "work"
    assert run_local.main(argv(pack(tmp_path / "pack"), work, **{"key-env": "MY_GATEWAY_KEY"}), complete=model) == 2
    assert "--key-env" in capsys.readouterr().err and not work.exists() and not model.calls


def test_the_key_value_is_not_written_to_run_json(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_GATEWAY_KEY", "value-that-must-stay-out")
    work = tmp_path / "work"
    argument = argv(pack(tmp_path / "pack"), work, **{"key-env": "MY_GATEWAY_KEY"})
    assert run_local.main(argument, complete=FakeModel(lane_script("50\n"))) == 0
    assert run_record(work)["task"]["model"]["key_env"] == "MY_GATEWAY_KEY"
    assert "value-that-must-stay-out" not in (work / "run.json").read_text()


def test_the_default_model_is_never_sent_to_another_address(tmp_path, capsys):
    """It would carry the default's key to that address, and count the default's prices for it."""
    model, work = FakeModel([]), tmp_path / "work"
    options = {**NO_MODEL, "base-url": "http://my-gateway.invalid/v1"}
    assert run_local.main(argv(pack(tmp_path / "pack"), work, **options), complete=model) == 2
    assert "--base-url needs --model" in capsys.readouterr().err and not work.exists() and not model.calls


def test_a_key_typed_where_its_name_belongs_is_not_printed(tmp_path, capsys):
    argument = argv(pack(tmp_path / "pack"), tmp_path / "work", **{"key-env": "value-typed-by-mistake"})
    assert run_local.main(argument, complete=FakeModel([])) == 2
    printed = capsys.readouterr()
    assert "value-typed-by-mistake" not in printed.out + printed.err


# --- the director's model ---

OPENROUTER = "https://openrouter.ai/api/v1"
OWN_DIRECTOR = {"director-model": "openai/d", "director-base-url": "http://other.invalid/v1",
                "director-in-usd-per-1m": "3", "director-out-usd-per-1m": "4"}


def director_model(tmp_path, **options):
    work = tmp_path / "work"
    argument = argv(pack(tmp_path / "pack"), work, **options)
    assert run_local.main(argument, complete=FakeModel(lane_script("50\n"))) == 0
    task = run_record(work)["task"]
    return task["director_model"], task["model"]


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("MY_GATEWAY_KEY", "value-that-must-stay-out")
    return {"key-env": "MY_GATEWAY_KEY"}


def test_the_director_shares_your_own_link(tmp_path, key):
    director, researcher = director_model(tmp_path, **key)
    assert director == researcher and director["base_url"] == "http://127.0.0.1:1/v1"


@pytest.mark.parametrize("keyed", [False, True])
def test_with_no_model_given_the_director_uses_its_default(tmp_path, key, keyed):
    director, _ = director_model(tmp_path, **NO_MODEL, **(key if keyed else {}))
    assert director == {"model": "openrouter/google/gemini-helium", "base_url": OPENROUTER, "max_output_tokens": 500,
                        "in_micro_usd_per_1m": 1_500_000, "out_micro_usd_per_1m": 7_500_000,
                        "key_env": "MY_GATEWAY_KEY" if keyed else ""}


def test_a_director_price_alone_keeps_your_own_link(tmp_path, key):
    director, researcher = director_model(tmp_path, **key, **{"director-out-usd-per-1m": "9"})
    assert director == {**researcher, "out_micro_usd_per_1m": 9_000_000}


@pytest.mark.parametrize("options", [OWN_DIRECTOR, {**OWN_DIRECTOR, "director-base-url": OPENROUTER},
                                     {**OWN_DIRECTOR, **NO_MODEL}])
def test_the_named_key_stays_with_the_researchers_address(tmp_path, key, options):
    director, researcher = director_model(tmp_path, **key, **options)
    assert director["model"] == "openai/d" and director["key_env"] == ""
    assert (director["in_micro_usd_per_1m"], director["out_micro_usd_per_1m"]) == (3_000_000, 4_000_000)
    assert researcher["key_env"] == "MY_GATEWAY_KEY"


def test_another_director_model_on_the_same_address_gets_the_key(tmp_path, key):
    director, _ = director_model(tmp_path, **key, **{**OWN_DIRECTOR, "director-base-url": "http://127.0.0.1:1/v1"})
    assert director["model"] == "openai/d" and director["key_env"] == "MY_GATEWAY_KEY"


def test_naming_the_variable_litellm_reads_anyway_does_not_share_the_key(tmp_path, capsys, monkeypatch):
    name = "openai_api_key".upper()
    monkeypatch.setenv(name, "value-that-must-stay-out")
    work, options = tmp_path / "work", {**OWN_DIRECTOR, "director-base-url": OPENROUTER, "key-env": name}
    assert run_local.main(argv(pack(tmp_path / "pack"), work, **options), complete=FakeModel([])) == 2
    assert "--key-env" in capsys.readouterr().err and not work.exists()


@pytest.mark.parametrize("options, said", [
    ({"director-base-url": OPENROUTER}, "--director-base-url needs --director-model"),
    ({**OWN_DIRECTOR, "director-base-url": None}, "--director-model also needs --director-base-url"),
    ({**OWN_DIRECTOR, "director-in-usd-per-1m": None}, "--director-model also needs --director-in-usd-per-1m"),
    ({**OWN_DIRECTOR, "director-out-usd-per-1m": None}, "--director-model also needs --director-out-usd-per-1m"),
    # With no key named, LiteLLM would read the same variable for both addresses.
    (OWN_DIRECTOR, "--key-env"), ({**OWN_DIRECTOR, "director-base-url": OPENROUTER}, "--key-env"),
])
def test_unsafe_or_partial_director_options_are_refused(tmp_path, capsys, options, said):
    model, work = FakeModel([]), tmp_path / "work"
    assert run_local.main(argv(pack(tmp_path / "pack"), work, **options), complete=model) == 2
    assert said in capsys.readouterr().err and not work.exists() and not model.calls


# --- resume ---

class Kill(BaseException):
    pass


@pytest.fixture
def kept(tmp_path, firestore_client, monkeypatch, key):
    """A Firestore run in this process, stopped at a model reply of the test's choice, and what goes on with it."""
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test")
    locks, lock_folder = [], run_local.lock_folder
    # The lock goes with the process, and here one process plays both.
    monkeypatch.setattr(run_local, "lock_folder", lambda *a, **kw: locks.append(lock_folder(*a, **kw)))

    class Kept:
        work, run_id, store = tmp_path / "work", f"run-{uuid.uuid4().hex}", FirestoreStore(firestore_client)

        def main(self, args, script):
            self.model = FakeModel(script)
            try:
                return run_local.main(args, complete=self.model)
            finally:
                while locks:
                    os.close(locks.pop())

        def start(self, script):
            options = {**key, "store": "firestore", "run-id": self.run_id}
            return self.main(argv(pack(tmp_path / "pack"), self.work, **options), script)

        def stop_after(self, replies):
            with pytest.raises(BaseException) as err:
                self.start([*lane_script("50\n")[:replies], Kill()])
            assert "Kill" in repr(err.value)

        def resume(self, script=()):
            return self.main(["resume", str(self.work)], script)

        def log(self):
            return self.store.get(self.run_id), self.store.totals(self.run_id), self.store.events(self.run_id)

    return Kept()


@pytest.mark.parametrize("value, code", [("50\n", 0), ("200\n", 1)])
def test_resume_of_a_final_run_calls_nothing(kept, capsys, value, code):
    assert kept.start(lane_script(value)) == code
    before, said = kept.log(), capsys.readouterr().out
    written = (kept.work / "run.json").read_text()
    (kept.work / "run.json").unlink()
    shutil.rmtree(kept.work / "lanes")  # the verdict is in the log: no file is needed for it
    assert kept.resume() == code and not kept.model.calls
    assert capsys.readouterr().out == said and kept.log() == before
    assert (kept.work / "run.json").read_text() == written


def test_a_stopped_run_is_resumed_at_once(kept, capsys):
    """Its lease was released, so nobody waits; what was in flight is named."""
    kept.stop_after(3)
    assert kept.store.get(kept.run_id)["lease"] is None
    assert kept.resume(lane_script("50\n")[3:]) == 0
    printed = capsys.readouterr().out
    assert "lane:alpha#1 5" in printed and "waiting" not in printed
    assert kept.store.get(kept.run_id)["fence"] == 2 and kept.store.totals(kept.run_id)["model_calls"] == 8


def test_resume_waits_for_a_dead_owners_lease(kept, capsys):
    kept.stop_after(3)
    kept.store.acquire(kept.run_id, "dead", 3)
    expires_at = kept.store.get(kept.run_id)["lease"]["expires_at"]
    assert kept.resume(lane_script("50\n")[3:]) == 0
    assert "waiting" in capsys.readouterr().out
    assert kept.store.get(kept.run_id)["owners"][-1]["at"] >= expires_at


def test_resume_refuses_a_live_owner(tmp_path, firestore_client):
    """Three real processes: the owner, one in the same folder, one in a copy of it that the lock cannot stop."""
    store, run_id = FirestoreStore(firestore_client), f"run-{uuid.uuid4().hex}"
    work, copy = tmp_path / "work", tmp_path / "copy"

    def begin(*args):
        return process_helpers.start(*args, code=process_helpers.SHORT_LEASE)

    with process_helpers.Provider(tmp_path / "requests.jsonl", hold="alpha-0") as provider:
        source = process_helpers.make_pack(tmp_path / "pack")
        owner = begin(*process_helpers.new_run(source, work, provider, run_id))
        try:
            process_helpers.wait_for(owner, provider.held.is_set)
            events, lease = store.events(run_id), store.get(run_id)["lease"]
            code, printed = process_helpers.ended(begin("resume", work))
            assert code == 2 and "in use" in printed
            shutil.copytree(work, copy)
            code, printed = process_helpers.ended(begin("resume", copy))
            assert code == 2 and "waiting" in printed and "another process" in printed
            run = store.get(run_id)
            assert run["lease"]["expires_at"] > time.time() > lease["expires_at"]  # it outlived its first lease
            assert run["fence"] == len(run["owners"]) == 1 and store.events(run_id) == events
            assert len(provider.requests()) == 1 and not (copy / "run.json").exists()
            provider.release.set()
            code, printed = process_helpers.ended(owner)
            assert code == 0, printed
        finally:
            owner.kill()
            owner.communicate()


def test_a_refused_resume_changes_nothing(kept, capsys, monkeypatch):
    kept.stop_after(3)
    before = kept.log()

    def refused(said):
        assert kept.resume() == 2 and not kept.model.calls
        assert said in capsys.readouterr().err and kept.log() == before

    capsys.readouterr()
    with monkeypatch.context() as patch:
        patch.delenv("MY_GATEWAY_KEY")
        refused("MY_GATEWAY_KEY")
    checkpoint = kept.work / "lanes" / kept.run_id / "alpha" / "checkpoints" / "step-4.patch"
    for file in (checkpoint, *(kept.work / "pack" / name for name in (
            "brief/task.json", "brief/BASE", "brief/repo.bundle", "holdout/task.json", "holdout/BASE"))):
        away = file.rename(file.with_name("away"))
        refused(file.name)
        away.rename(file)
    noted = kept.work / "run-id.json"
    text = noted.read_text()
    noted.write_text(json.dumps({**json.loads(text), "harness": "0" * 64}))
    refused("code")
    noted.write_text(json.dumps({**json.loads(text), "run_id": "never-made"}))
    refused("never-made")
    noted.write_text(text)
    assert kept.resume(lane_script("50\n")[3:]) == 0  # and it could go on all the time


def test_a_folder_refused_for_its_run_id_does_not_lead_to_that_run(tmp_path, kept):
    assert kept.start(lane_script("50\n")) == 0
    kept.work = tmp_path / "other"
    shutil.rmtree(tmp_path / "pack")
    assert kept.start([]) == 2
    assert kept.resume() == 2 and not kept.model.calls


def test_the_lease_is_renewed_while_grading_blocks(kept, firestore_client, monkeypatch):
    monkeypatch.setattr(run_local, "LEASE_SECONDS", 1.5)
    monkeypatch.setattr(run_local, "RENEW_SECONDS", 0.3)
    other, ends = FirestoreStore(firestore_client), []

    class Slow(run_local.Verifier):
        def _grade(self, patch, final):
            until = time.time() + 5
            while final and time.time() < until:  # on the main thread: the event loop stands still
                with pytest.raises(LeaseHeld) as held:
                    other.acquire(kept.run_id, "other", 60)
                ends.append(held.value.expires_at)
                time.sleep(0.05)
            return super()._grade(patch, final)

    monkeypatch.setattr(run_local, "Verifier", Slow)
    assert kept.start(lane_script("50\n")) == 0
    assert len(set(ends)) > 5 and ends[-1] - ends[0] > 1.5
    assert not [t for t in threading.enumerate() if t.name == "lease"]


# --- stopped without a verdict ---

class Down(MemoryStore):
    """A run log that cannot be reached once `down` is set."""
    down = False


for _name in ("get", "events", "totals", "begin", "finish", "set_status", "renew", "release"):
    def _call(self, *args, _name=_name, **kwargs):
        if self.down:
            raise StoreUnavailable("no route")
        return getattr(MemoryStore, _name)(self, *args, **kwargs)
    setattr(Down, _name, _call)


@pytest.fixture
def store(monkeypatch):
    made = Down()
    monkeypatch.setattr(run_local, "MemoryStore", lambda: made)
    return made


def test_an_outage_exits_3_though_the_log_cannot_be_written(tmp_path, capsys, store):
    async def complete(*args):
        store.down = True
        return {"content": "plan", "tool_calls": [], "usage": None, "finish_reason": "stop"}

    work = tmp_path / "work"
    assert run_local.main(argv(pack(tmp_path / "pack"), work), complete=complete) == 3
    assert f"resume {work}" in capsys.readouterr().err and not (work / "run.json").exists()
    store.down = False
    assert store.get("local")["status"] == "running"


def test_a_lost_lease_exits_3_and_leaves_the_new_owner_alone(tmp_path, capsys, store):
    async def complete(*args):
        store.take_over("local")
        store.acquire("local", "other", 60)
        return {"content": "plan", "tool_calls": [], "usage": None, "finish_reason": "stop"}

    assert run_local.main(argv(pack(tmp_path / "pack"), tmp_path / "work"), complete=complete) == 3
    assert "another process" in capsys.readouterr().err
    run = store.get("local")
    assert run["status"] == "running" and run["lease"]["owner"] == "other"


def test_an_outage_does_not_hide_why_the_run_stopped(tmp_path, store):
    async def complete(*args):
        store.down = True
        raise SystemExit(143)

    with pytest.raises(BaseException) as err:
        run_local.main(argv(pack(tmp_path / "pack"), tmp_path / "work"), complete=complete)
    assert "143" in repr(err.value) and "StoreUnavailable" not in repr(err.value)


def test_a_changed_pack_stops_a_resume_before_it_takes_the_run(kept, capsys):
    kept.stop_after(3)
    before = kept.log()
    holdout = kept.work / "pack" / "holdout"
    script = next(p for p in holdout.rglob("*") if p.is_file() and p.name not in ("task.json", "BASE"))
    text = script.read_bytes()
    script.write_bytes(text + b"\n")
    capsys.readouterr()
    assert kept.resume() == 2 and not kept.model.calls
    assert "pack" in capsys.readouterr().err and kept.log() == before
    script.write_bytes(text)
    assert kept.resume(lane_script("50\n")[3:]) == 0


def test_a_wait_that_ends_a_moment_early_still_takes_over(kept, monkeypatch):
    """Sleeping and the lease's end are timed by different clocks."""
    kept.stop_after(3)
    kept.store.acquire(kept.run_id, "dead", 3)
    early = types.SimpleNamespace(time=time.time, sleep=lambda seconds: time.sleep(max(seconds - 0.2, 0)))
    monkeypatch.setattr(run_local, "time", early)
    assert kept.resume(lane_script("50\n")[3:]) == 0


def test_an_unexpected_error_does_not_end_the_renewing(monkeypatch, capsys):
    monkeypatch.setattr(run_local, "RENEW_SECONDS", 0.01)
    stop, calls = threading.Event(), []

    class Store:
        def renew(self, *args):
            calls.append(args)
            if len(calls) == 1:
                raise PermissionError("secret words")
            stop.set()

    run_local._renew(run_local.Held(Store(), "r", None, None, "owner", 1), stop)
    said = capsys.readouterr().err
    assert len(calls) == 2 and "PermissionError" in said and "secret words" not in said


# --- the second sandbox ---


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    """The Cloud Run sandbox, as test_cloud_sandbox.py stands it in."""
    stand = Stand(tmp_path / "platform")
    monkeypatch.setattr(run_local, "CloudSandbox", lambda: stand.sandbox)
    return stand


def test_bwrap_is_the_default_sandbox(tmp_path):
    assert run_local._parser().parse_args(argv(tmp_path, tmp_path)).sandbox == "bwrap"


def test_the_cloud_sandbox_gets_the_commands_and_the_final_check(tmp_path, cloud, capsys):
    work = tmp_path / "work"
    model = FakeModel(lane_script("50\n"))
    given = argv(pack(tmp_path / "pack"), work, sandbox="cloud-run")
    assert run_local.main(given, complete=model) == 0
    assert capsys.readouterr().out.startswith("passed")
    calls = [call["argv"] for call in cloud.calls()]
    assert any(c[-1] == "cat value.txt" for c in calls)  # the lane's own command, through its workspace
    assert any(c[-1] == "python3 hidden/score.py" and "--workdir=/pack" in c for c in calls)
    log = json.loads((work / "run.json").read_text())
    assert [e["response"]["sandbox"] for e in log["events"]
            if e["node"] == "verifier-final" and e["step"] == "final"] == ["cloud-run"]
    # The lanes are on the shared volume; the pack and the hidden check are not.
    assert len(list(cloud.share.glob("lanes/*/local/alpha/repo"))) == 1
    assert not (work / "lanes").exists() and (work / "pack" / "holdout").is_dir()
    assert not list(cloud.share.rglob("score.py"))


@pytest.mark.parametrize("missing", ["program", "volume"])
def test_a_missing_cloud_sandbox_stops_before_the_run_exists(tmp_path, cloud, capsys, missing):
    if missing == "program":
        (cloud.root / "sandbox").unlink()
    else:
        shutil.rmtree(cloud.share)
    model, work = FakeModel([]), tmp_path / "work"
    given = argv(pack(tmp_path / "pack"), work, sandbox="cloud-run")
    assert run_local.main(given, complete=model) == 2
    assert "cloud-run" in capsys.readouterr().err and not model.calls and not (work / "run.json").exists()


def test_a_run_in_the_cloud_sandbox_cannot_be_resumed(tmp_path, cloud, capsys, firestore_client, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test")
    work = tmp_path / "work"
    given = argv(pack(tmp_path / "pack"), work, sandbox="cloud-run", store="firestore",
                 **{"run-id": f"run-{uuid.uuid4().hex}"})
    assert run_local.main(given, complete=FakeModel(lane_script("50\n"))) == 0
    assert not (work / "run-id.json").exists()
    assert run_local.main(["resume", str(work)], complete=FakeModel([])) == 2


def test_a_second_run_does_not_start_from_the_first_runs_files(tmp_path, cloud):
    source = pack(tmp_path / "pack")
    first = argv(source, tmp_path / "one", sandbox="cloud-run")
    assert run_local.main(first, complete=FakeModel(lane_script("50\n"))) == 0
    changes_nothing = ["plan", {"name": "clone", "args": {}}, "done", {"name": "dev_check", "args": {}}, "nothing"]
    second = argv(source, tmp_path / "two", sandbox="cloud-run")
    assert run_local.main(second, complete=FakeModel(changes_nothing)) == 1


def test_a_cloud_sandbox_that_runs_nothing_stops_before_the_run_exists(tmp_path, cloud, capsys):
    cloud.mode(command="nothing")
    model, work = FakeModel([]), tmp_path / "work"
    given = argv(pack(tmp_path / "pack"), work, sandbox="cloud-run")
    assert run_local.main(given, complete=model) == 2
    assert "cloud-run" in capsys.readouterr().err and not model.calls and not (work / "run.json").exists()
    assert not list(cloud.share.iterdir()) or [p.name for p in cloud.share.iterdir()] == ["lanes"]
