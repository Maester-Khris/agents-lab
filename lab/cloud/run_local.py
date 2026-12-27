#!/usr/bin/env python3
"""Run one task pack on this machine: director and researchers in one process, to a verdict.

The run log is in memory, or in Firestore with `--store firestore`; either way it is written to WORK/run.json at the
end, also after a crash.

    run_local.py resume WORK

goes on with a Firestore run that was killed or could not reach its log, on the same machine and in the same folder: a lane's
files are local. Limits and models come from the run. A run in memory ends with its process.

Exit codes: 0 passed, 1 any other verdict, 2 refused with the run untouched, 3 stopped without a verdict.
The model key comes from the environment, never from an argument: the variable LiteLLM reads for that provider,
or the one `--key-env` names.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import NamedTuple

from contract import Model  # first: it puts the host and wrapper folders on the path
import brief
import taskpack
import verdict
from cloud_sandbox import CloudSandbox
from director_adk import Director
from director_start import DirectorConfig
from models import DEFAULTS, Preset
from researcher import run_lane
from resume import Refused, check_pack, check_replay, lock_folder, read_run_id, write_run_id
from runlog import FINAL, FirestoreStore, LeaseHeld, MemoryStore, StaleWriter, StoreUnavailable
from verifier import Verifier
from workspace import Workspace

LEASE_SECONDS, RENEW_SECONDS = 60, 15


class Held(NamedTuple):
    """A run this process holds, or, with no director, one that has its verdict."""
    store: MemoryStore | FirestoreStore
    run_id: str
    work: Path
    director: Director | None = None
    owner: str = ""
    fence: int = 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a task pack locally, to a verdict.",
                                     epilog="To go on with a killed run: run_local.py resume WORK_DIR")
    parser.add_argument("pack_dir", type=Path)
    parser.add_argument("work_dir", type=Path, help="new or empty, outside the pack")
    parser.add_argument("--model", help="LiteLLM model name; openai/<name> for your own OpenAI-compatible link "
                                        "(default: the researcher model in models.py)")
    parser.add_argument("--base-url")
    parser.add_argument("--in-usd-per-1m", type=float, help="the most a call may cost, per 1M input tokens")
    parser.add_argument("--out-usd-per-1m", type=float, help="the same for output tokens")
    parser.add_argument("--key-env", default="", help="name of the variable that holds the model key; the director "
                                                      "gets it only at the researchers' address")
    parser.add_argument("--director-model", help="the model that picks the patch, and writes the lane briefs if "
                                                 "asked to (default: your --model, or the director model in models.py)")
    parser.add_argument("--director-base-url")
    parser.add_argument("--director-in-usd-per-1m", type=float)
    parser.add_argument("--director-out-usd-per-1m", type=float)
    parser.add_argument("--director-briefs", action="store_true",
                        help="the director's model writes each lane's brief from the goal before the first lane starts; "
                             "if it cannot, the pack's briefs stay")
    for name, kind in (("max-output-tokens", int), ("max-usd", float), ("max-model-calls", int),
                       ("token-ceiling", int)):
        parser.add_argument(f"--{name}", type=kind, required=True)  # no defaults: each one bounds what a run can cost
    parser.add_argument("--store", choices=("memory", "firestore"), default="memory",
                        help="only a run in firestore can be resumed after a kill")
    parser.add_argument("--run-id", help="required with --store firestore, and new each time")
    parser.add_argument("--sandbox", choices=("bwrap", "cloud-run"), default="bwrap",
                        help="where commands and checks run; the final check of a served pack stays in bwrap")
    return parser


def _preset(args, prefix: str, default: Preset) -> Preset:
    """The default, or your own model, which needs its address and prices."""
    flags = [f"--{prefix}{name}" for name in ("model", "base-url", "in-usd-per-1m", "out-usd-per-1m")]
    name, *given = (getattr(args, flag[2:].replace("-", "_")) for flag in flags)
    if name is None:
        if given[0] is not None:  # the default's key and prices belong to the default's own address
            raise ValueError(f"{flags[1]} needs {flags[0]}")
        name, *defaults = default
        given = [default if value is None else value for value, default in zip(given, defaults)]
    missing = [flag for flag, value in zip(flags[1:], given) if value is None]
    if missing:
        raise ValueError(f"{flags[0]} also needs {', '.join(missing)}")
    return Preset(name, *given)


def _key_variable(model: str) -> str:
    """The variable LiteLLM reads for this model when no key is named."""
    provider = model.split("/")[0] if "/" in model else "openai"
    return f"{provider}_api_key".upper()


def _models(args) -> tuple[Model, Model]:
    """The researchers' model and the director's. A key only goes to the address it was given for."""
    researcher = _preset(args, "", DEFAULTS["researcher"])
    director = _preset(args, "director-", DEFAULTS["director"] if args.model is None else researcher)
    if args.key_env and not os.environ.get(args.key_env):
        # Never repeated back: a mistyped "$" would put the key itself here.
        raise ValueError("--key-env: the variable it names is empty or not set")
    same_address = director.base_url == researcher.base_url
    if not same_address and _key_variable(director.model) == (args.key_env or _key_variable(researcher.model)):
        raise ValueError("--director-base-url: the researchers' key would be sent there too; "
                         "keep that key in a variable of its own and name it with --key-env")

    def model(preset: Preset, key_env: str) -> Model:
        return Model(preset.model, preset.base_url, args.max_output_tokens, round(preset.in_usd_per_1m * 1e6),
                     round(preset.out_usd_per_1m * 1e6), key_env)

    return model(researcher, args.key_env), model(director, args.key_env if same_address else "")


def _director(store, config: DirectorConfig, out: Path, sandbox=None) -> Director:
    def runner(command, repo, timeout):
        return sandbox.run(command, repo, timeout=timeout)

    workspace_factory = Workspace if sandbox is None else (
        lambda brief_dir, lane_root: Workspace(brief_dir, lane_root, runner=runner)
    )
    return Director(store, config, run_lane=run_lane, workspace_factory=workspace_factory,
                    verifier_factory=lambda run_id, **kw: Verifier(out / "holdout", out / "brief" / "repo.bundle",
                                                                   store, run_id, sandbox=sandbox, **kw))


def _cloud_sandbox() -> CloudSandbox:
    """The Cloud Run sandbox, once it has shown that it runs a command on the shared volume: before any money is spent."""
    sandbox = CloudSandbox()
    missing = f"--sandbox cloud-run needs {sandbox.cli} and {sandbox.scratch}"
    if not Path(sandbox.cli).is_file() or not Path(sandbox.scratch).is_dir():
        raise ValueError(missing)
    probe = None
    try:
        probe = Path(tempfile.mkdtemp(prefix="probe-", dir=sandbox.scratch))
        word = uuid.uuid4().hex
        (probe / "word").write_text(word)
        code, out, err, _ = sandbox.run("cat word", probe, timeout=60)
        if (code, out) != (0, word):
            raise ValueError(f"{missing}: its probe failed: {err.strip() or f'exit {code}'}")
    except (OSError, verdict.SandboxUnavailableError) as err:
        raise ValueError(f"{missing}: {err}") from err
    finally:
        if probe is not None:
            verdict._remove_tree(probe)
    return sandbox


def _start(argv: list[str], complete) -> Held:
    args = _parser().parse_args(argv)
    work = args.work_dir.resolve()
    out = work / "pack"
    kept = args.store == "firestore"
    if kept and not args.run_id:
        raise ValueError("--store firestore needs --run-id: its runs outlive the process")
    sandbox = _cloud_sandbox() if args.sandbox == "cloud-run" else None
    run_id, owner = args.run_id or "local", uuid.uuid4().hex
    store = FirestoreStore() if kept else MemoryStore()
    model, director_model = _models(args)
    # The volume outlives a run's work folder, and a memory run is always "local": each process gets lanes of its own.
    work_root = work / "lanes" if sandbox is None else Path(sandbox.scratch) / "lanes" / owner
    config = DirectorConfig(round(args.max_usd * 1e6), args.max_model_calls, model, director_model,
                            args.token_ceiling, out / "brief", work_root, complete=complete,
                            director_briefs=args.director_briefs)
    lock_folder(work, new=True)
    brief.split(args.pack_dir, out)
    if kept and sandbox is None:
        write_run_id(work, run_id)
    director = _director(store, config, out, sandbox)
    _, created = director.start(run_id, taskpack.load(out / "brief"))
    if not created:
        (work / "run-id.json").unlink(missing_ok=True)  # that run is not this folder's
        raise ValueError(f"run id already used: {run_id}")
    return Held(store, run_id, work, director, owner, store.acquire(run_id, owner, LEASE_SECONDS))


def _check_setup(out: Path, models: list[Model]) -> None:
    """Refuse a resume without the pack or a key: the run would end in an error, for good."""
    for model in models:
        name = model.key_env or _key_variable(model.model)
        if not os.environ.get(name):
            raise Refused(f"the variable for the model key is empty or not set: {name}")
    try:
        for part in ("brief", "holdout"):
            taskpack.load(out / part)
        for name in ("brief/BASE", "brief/repo.bundle", "holdout/BASE"):
            (out / name).open("rb").close()
    except OSError as err:
        raise Refused(f"cannot read {err.filename}: {err.strerror}") from err


def _resume(argv: list[str], complete) -> Held:
    """Take over the run of a folder. Until `acquire`, nothing is written to the run."""
    parser = argparse.ArgumentParser(prog="run_local.py resume", description="Go on with a run that was killed.")
    parser.add_argument("work_dir", type=Path, help="the folder the run was started in")
    work = parser.parse_args(argv).work_dir.resolve()
    lock_folder(work)
    run_id, harness = read_run_id(work)
    store, owner = FirestoreStore(), uuid.uuid4().hex
    try:
        run = store.get(run_id)
    except KeyError as err:
        raise Refused(f"no such run: {run_id}") from err
    if run["status"] in FINAL:
        return Held(store, run_id, work)

    task, caps, out = run["task"], run["caps"], work / "pack"
    config = DirectorConfig(caps["max_micro_usd"], caps["max_model_calls"], Model(**task["model"]),
                            Model(**task["director_model"]), task["token_ceiling"], out / "brief", work / "lanes",
                            complete=complete)
    _check_setup(out, [config.model, config.director_model])
    check_pack(work)
    check_replay(store, run_id, harness, config.work_root)
    try:
        fence = store.acquire(run_id, owner, LEASE_SECONDS)
    except LeaseHeld as held:
        wait = min(max(held.expires_at - time.time(), 0), LEASE_SECONDS)
        print(f"waiting {wait:.0f} s for the last owner's lease to end", flush=True)
        time.sleep(wait + 0.5)  # sleeping and the lease's end are timed by different clocks
        check_replay(store, run_id, harness, config.work_root)  # that owner may have gone further
        try:
            fence = store.acquire(run_id, owner, LEASE_SECONDS)
        except LeaseHeld as again:
            raise Refused("another process is running it") from again
    for event in store.events(run_id):
        if event["state"] == "started":
            print(f"in flight when it stopped, now repeated: {event['node']} {event['step']} ({event['kind']})",
                  flush=True)
    return Held(store, run_id, work, _director(store, config, out), owner, fence)


def _renew(held: Held, stop: threading.Event) -> None:
    while not stop.wait(RENEW_SECONDS):
        try:
            held.store.renew(held.run_id, held.owner, held.fence, LEASE_SECONDS)
        except StaleWriter:
            return  # the run finds out at its next write
        except StoreUnavailable:
            pass  # tried again next time; if the lease ends meanwhile, the fence still guards every write
        except Exception as err:  # the thread must not die quietly; only the kind is shown, never its text
            print(f"could not renew the lease ({type(err).__name__}); trying again", file=sys.stderr, flush=True)


async def _drive(held: Held) -> str:
    status = "running"
    while status not in FINAL:
        status = await held.director.tick(held.run_id, held.fence)
    return status


def _stop(number, _frame):
    raise SystemExit(128 + number)


def _write_log(held: Held) -> dict:
    store, run_id = held.store, held.run_id
    log = {"run": store.get(run_id), "totals": store.totals(run_id), "events": store.events(run_id)}
    (held.work / "run.json").write_text(json.dumps(log, indent=1) + "\n", encoding="utf-8")
    return log


def _stopped(why: str, work: Path | str) -> int:
    print(f"stopped without a verdict: {why}. To go on with a Firestore run (not one in --sandbox cloud-run): run_local.py resume {work}",
          file=sys.stderr)
    return 3


def _run(held: Held) -> int:
    # By default these end the process without running `finally`, and the log would be lost with the money spent.
    for number in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) == signal.SIG_DFL:  # nohup's ignored SIGHUP stays ignored
            signal.signal(number, _stop)
    stop = threading.Event()
    # A thread, because grading blocks the event loop.
    renewing = threading.Thread(target=_renew, args=(held, stop), name="lease", daemon=True)
    renewing.start()
    reachable, log = True, None
    try:
        asyncio.run(_drive(held))
    except StoreUnavailable as err:
        reachable = False  # asking again would only take minutes more to fail
        return _stopped(f"the run log cannot be reached ({err})", held.work)
    except StaleWriter:
        return _stopped("another process took the run over", held.work)
    finally:
        stop.set()
        if reachable:
            renewing.join()
            try:
                held.store.release(held.run_id, held.owner, held.fence)
                log = _write_log(held)
            except StoreUnavailable as err:  # not raised: it would hide why the run stopped
                print(f"run.json not written: the run log cannot be reached ({err})", file=sys.stderr)
    if log is None:
        return _stopped("its verdict is in the run log, which cannot be reached", held.work)
    return _tell(log, held.work)


def _tell(log: dict, work: Path) -> int:
    status, totals = log["run"]["status"], log["totals"]
    print(f"{status}: {totals['model_calls']} model calls, {totals['spent_micro_usd'] / 1e6:.4f} USD counted, "
          f"log in {work / 'run.json'}")
    return 0 if status == "passed" else 1


def main(argv: list[str] | None = None, *, complete=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        held = _resume(argv[1:], complete) if argv[:1] == ["resume"] else _start(argv, complete)
        if held.director is None:
            return _tell(_write_log(held), held.work)
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2
    except StoreUnavailable as err:
        return _stopped(f"the run log cannot be reached ({err})", "WORK_DIR")
    return _run(held)


if __name__ == "__main__":
    raise SystemExit(main())
