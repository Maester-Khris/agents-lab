"""The local entry point, from a submitted pack to a verdict. Only the model is fake."""
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

import run_local
from contract import FakeModel
from helpers import make_repo
from runlog import FirestoreStore
from test_cloud_end_to_end import SCORE, lane_script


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
    assert done.returncode > 0, done.stderr.decode()
    assert json.loads((work / "run.json").read_text())["events"]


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
