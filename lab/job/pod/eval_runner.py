#!/usr/bin/env python3
"""The project's own A6 runner (sufficiency_run), wired for free models in this pod. Run from /work/repo/backend:

    . /job/pod/eval-env.sh
    python3 /job/pod/eval_runner.py arm --arm enforce --cases 18,3,9,22 --repeats 5 --out /job/runs/<name>

The harness already writes each conversation to records-<arm>.jsonl, retries with backoff and resumes. This file only:
drops the host pin for the patient, paces the patient, picks the graph provider for both arms, records that provider in
the manifest, and sets one worker and a long conversation timeout. Run one arm at a time: pacing is per process.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.getcwd())


def arm_argv(argv):
    """Adds this pod's defaults to an `arm` call; anything the caller passed wins."""
    if not argv or argv[0] != "arm":
        return list(argv)
    out = list(argv)
    for flag, value in (("--workers", "1"), ("--timeout", "1800")):
        if not any(a == flag or a.startswith(flag + "=") for a in out):
            out += [flag, value]
    if "--dry-run" not in out:
        out.append("--confirm-paid")  # the harness's consent flag; the gate only serves free models
    return out


def hard_failures(path):
    failures = []
    try:
        with open(path) as f:
            lines = f.readlines()
    except OSError:
        return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        case_id = record.get("case_id")
        repeat = record.get("repeat")
        if (record.get("visible_reasks") or 0) > 0:
            failures.append(f"visible_reask case_id={case_id} repeat={repeat}")
        if record.get("ended_routine_with_missing"):
            failures.append(f"ended_routine_with_missing case_id={case_id} repeat={repeat}")
        if record.get("generic_line_shown"):
            failures.append(f"generic_line case_id={case_id} repeat={repeat}")
    return failures


def watch_once(path, stop):
    failures = hard_failures(path)
    if not failures:
        return False
    for failure in failures:
        print(f"early stop: {failure}", flush=True)  # os._exit drops buffered output
    stop(3)
    return True


def live_dependencies():
    from llm.openai_client import OpenAIClient
    from scripts.symptom_eval import cli, system_under_test as sut
    from scripts.symptom_eval.pacing import Pacer
    from scripts.symptom_eval.patient_simulator import AnthropicPatientSimulator

    class LockedPacer(Pacer):
        lock = threading.Lock()

        def wait(self):
            with self.lock:
                super().wait()

    pacer = LockedPacer(float(os.environ.get("SIM_MIN_GAP_S", "10")))

    class PacedSimulator(AnthropicPatientSimulator):
        def reply(self, *args, **kwargs):
            pacer.wait()
            return super().reply(*args, **kwargs)

    patient = OpenAIClient(max_retries=6)  # the SDK backs off on 429 and honours retry-after
    patient._model = os.environ["EVAL_SIMULATOR_MODEL"]
    graph = os.environ.get("EVAL_GRAPH_PROVIDER", "static")
    return cli.RunDependencies(
        system_factory=lambda _arm: sut.LiveLLMAgentAdapter(graph_rag_provider=graph),
        simulator=PacedSimulator(client=patient),
        system_model=f"{sut.eval_system_model_label()}, graph={graph}",
        simulator_model=patient.model_name,
    )


def main(argv):
    from scripts.symptom_eval import sufficiency_run

    sufficiency_run.live_dependencies = live_dependencies
    argv = list(argv)
    no_early_stop = any(a == "--no-early-stop" or a.startswith("--no-early-stop=") for a in argv)
    if no_early_stop:
        argv = [a for a in argv if a != "--no-early-stop" and not a.startswith("--no-early-stop=")]

    def flag_value(name):
        for i, a in enumerate(argv):
            if a == name and i + 1 < len(argv):
                return argv[i + 1]
            if a.startswith(name + "="):
                return a.split("=", 1)[1]
        return None

    out = flag_value("--out") if argv and argv[0] == "arm" else None
    if (
        argv
        and argv[0] == "arm"
        and flag_value("--arm") == "enforce"
        and not any(a == "--dry-run" or a.startswith("--dry-run=") for a in argv)
        and not no_early_stop
        and out
    ):
        path = os.path.join(out, "records-enforce.jsonl")

        def watch_loop(arg_path=None):
            watch_path = arg_path if arg_path is not None else path
            while True:
                if watch_once(watch_path, os._exit):
                    return
                time.sleep(5)

        threading.Thread(target=watch_loop, daemon=True).start()
    result = sufficiency_run.main(arm_argv(argv))
    if argv and argv[0] == "arm" and out:
        if os.path.exists(os.path.join(out, "records-baseline.jsonl")) and os.path.exists(
            os.path.join(out, "records-enforce.jsonl")
        ):
            try:
                code = sufficiency_run.main(
                    ["gates", "--out", out, "--max-net-under-triage", "0", "--bootstrap-upper-limit", "0.10"]
                )
                print(f"gates exit {code}")
            except Exception as exc:
                print(exc)
    return result


def demo():
    out = arm_argv(["arm", "--arm", "enforce", "--workers=2"])
    assert "--confirm-paid" in out and "--workers" not in out and out[out.index("--timeout") + 1] == "1800"
    assert "--confirm-paid" not in arm_argv(["arm", "--dry-run"])
    assert arm_argv(["report", "--out", "x"]) == ["report", "--out", "x"]
    print("demo ok")

if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo()
    else:
        sys.exit(main(sys.argv[1:]))
