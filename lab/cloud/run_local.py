#!/usr/bin/env python3
"""Run one task pack on this machine: director and researchers in one process, to a verdict.

The run log is in memory, or in Firestore with `--store firestore`; either way it is written to WORK/run.json at the
end, also after a crash. This entry point only starts new runs: a lane's files are local, so none can be resumed.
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
from pathlib import Path

from contract import Model  # first: it puts the host and wrapper folders on the path
import brief
import taskpack
from director_adk import Director
from director_start import DirectorConfig
from models import DEFAULTS, Preset
from researcher import run_lane
from runlog import FINAL, FirestoreStore, MemoryStore
from verifier import Verifier



def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a task pack locally, to a verdict.")
    parser.add_argument("pack_dir", type=Path)
    parser.add_argument("work_dir", type=Path, help="new or empty, outside the pack")
    parser.add_argument("--model", help="LiteLLM model name; openai/<name> for your own OpenAI-compatible link "
                                        "(default: the researcher model in models.py)")
    parser.add_argument("--base-url")
    parser.add_argument("--in-usd-per-1m", type=float, help="the most a call may cost, per 1M input tokens")
    parser.add_argument("--out-usd-per-1m", type=float, help="the same for output tokens")
    parser.add_argument("--key-env", default="", help="name of the variable that holds the model key; the director "
                                                      "gets it only at the researchers' address")
    parser.add_argument("--director-model", help="the model that picks the patch (default: your --model, or the "
                                                 "director model in models.py)")
    parser.add_argument("--director-base-url")
    parser.add_argument("--director-in-usd-per-1m", type=float)
    parser.add_argument("--director-out-usd-per-1m", type=float)
    for name, kind in (("max-output-tokens", int), ("max-usd", float), ("max-model-calls", int),
                       ("token-ceiling", int)):
        parser.add_argument(f"--{name}", type=kind, required=True)  # no defaults: each one bounds what a run can cost
    parser.add_argument("--store", choices=("memory", "firestore"), default="memory")
    parser.add_argument("--run-id", help="required with --store firestore, and new each time")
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


async def _drive(director: Director, run_id: str) -> str:
    status = "running"
    while status not in FINAL:
        status = await director.tick(run_id, 0)
    return status


def _stop(number, _frame):
    raise SystemExit(128 + number)


def main(argv: list[str] | None = None, *, complete=None) -> int:
    args = _parser().parse_args(argv)
    work = args.work_dir.resolve()
    out = work / "pack"
    try:
        kept = args.store == "firestore"
        if kept and not args.run_id:
            raise ValueError("--store firestore needs --run-id: its runs outlive the process")
        run_id = args.run_id or "local"
        store = FirestoreStore() if kept else MemoryStore()
        model, director_model = _models(args)
        config = DirectorConfig(round(args.max_usd * 1e6), args.max_model_calls, model, director_model,
                                args.token_ceiling, out / "brief", work / "lanes", complete=complete)
        if work.exists() and any(work.iterdir()):
            raise ValueError(f"work folder must be empty: {work}")
        brief.split(args.pack_dir, out)
        director = Director(store, config, run_lane=run_lane,
                            verifier_factory=lambda run_id, **kw: Verifier(out / "holdout", out / "brief" / "repo.bundle",
                                                                           store, run_id, **kw))
        _, created = director.start(run_id, taskpack.load(out / "brief"))
        if not created:
            raise ValueError(f"run id already used: {run_id}")
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2
    # By default these end the process without running `finally`, and the log would be lost with the money spent.
    for number in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) == signal.SIG_DFL:  # nohup's ignored SIGHUP stays ignored
            signal.signal(number, _stop)
    try:
        status = asyncio.run(_drive(director, run_id))
    finally:
        log = {"run": store.get(run_id), "totals": store.totals(run_id), "events": store.events(run_id)}
        (work / "run.json").write_text(json.dumps(log, indent=1) + "\n", encoding="utf-8")
    totals = log["totals"]
    print(f"{status}: {totals['model_calls']} model calls, {totals['spent_micro_usd'] / 1e6:.4f} USD counted, "
          f"log in {work / 'run.json'}")
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
