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
from models import DEFAULTS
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
    parser.add_argument("--key-env", default="", help="name of the variable that holds the model key")
    for name, kind in (("max-output-tokens", int), ("max-usd", float), ("max-model-calls", int),
                       ("token-ceiling", int)):
        parser.add_argument(f"--{name}", type=kind, required=True)  # no defaults: each one bounds what a run can cost
    parser.add_argument("--store", choices=("memory", "firestore"), default="memory")
    parser.add_argument("--run-id", help="required with --store firestore, and new each time")
    return parser


def _model(args) -> Model:
    """The researcher default, or your own model, which needs its address and prices."""
    name, given = args.model, (args.base_url, args.in_usd_per_1m, args.out_usd_per_1m)
    if name is None:
        if args.base_url is not None:  # the default's key and prices belong to the default's own address
            raise ValueError("--base-url needs --model")
        name, *defaults = DEFAULTS["researcher"]
        given = tuple(default if value is None else value for value, default in zip(given, defaults))
    missing = [flag for flag, value in zip(("--base-url", "--in-usd-per-1m", "--out-usd-per-1m"), given)
               if value is None]
    if missing:
        raise ValueError(f"--model also needs {', '.join(missing)}")
    if args.key_env and not os.environ.get(args.key_env):
        # Never repeated back: a mistyped "$" would put the key itself here.
        raise ValueError("--key-env: the variable it names is empty or not set")
    base_url, in_usd, out_usd = given
    return Model(name, base_url, args.max_output_tokens, round(in_usd * 1e6), round(out_usd * 1e6), args.key_env)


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
        model = _model(args)
        config = DirectorConfig(round(args.max_usd * 1e6), args.max_model_calls, model, args.token_ceiling,
                                out / "brief", work / "lanes", complete=complete)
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
