#!/usr/bin/env python3
"""Pre-flight, run by the wrapper before the first segment (no agent calls). Source eval-env.sh first.

FAIL (the run does not start): Redis, router, forced triage call, harness dry run. WARN: graph matches, repo state.
Prints a markdown report; exit 1 on any FAIL. `--offline` skips Redis and the model calls.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

POD = Path(__file__).resolve().parent
REPO = Path(os.environ.get("TRIAGE_REPO", "/work/repo"))
BASE = "9a45eb9"
CASES = ("18", "3", "9", "22")
failed = False


def check(name, fn):
    global failed
    try:
        print(f"- OK {name}: {fn()}")
    except Exception as error:  # noqa: BLE001 - every check reports and the next one runs
        failed = True
        print(f"- FAIL {name}: {type(error).__name__}: {str(error)[:300]}")


def redis_ping():
    import redis

    redis.from_url(os.environ["UPSTASH_REDIS_URL"], socket_timeout=5).ping()
    return "ping"


def forced_triage():
    from llm.base import LLMMessage
    from llm.openai_client import OpenAIClient
    from llm.sync import run_sync
    from llm.tools import TRIAGE_RESPONSE

    reply = run_sync(OpenAIClient().chat(
        [LLMMessage(role="user", content="I fell and cut my finger a little. It stopped bleeding.")],
        tools=[TRIAGE_RESPONSE], force_tool=TRIAGE_RESPONSE.name))
    names = [c["name"] for c in reply.tool_calls or []]
    if names != [TRIAGE_RESPONSE.name]:
        raise RuntimeError(f"expected one triage_response call, got {names}")
    return reply.model


def patient():
    from llm.base import LLMMessage
    from llm.openai_client import OpenAIClient
    from llm.sync import run_sync

    client = OpenAIClient()
    client._model = os.environ["EVAL_SIMULATOR_MODEL"]
    reply = run_sync(client.chat([LLMMessage(role="user", content="Say hello in three words.")]))
    if not (reply.content or "").strip():
        raise RuntimeError("empty reply")
    return reply.model


def dry_run():
    with tempfile.TemporaryDirectory() as out:
        done = subprocess.run(
            [sys.executable, str(POD / "eval_runner.py"), "arm", "--arm", "enforce", "--cases", "18", "--dry-run", "--out", out],
            capture_output=True, text=True, timeout=300)
    if done.returncode:
        raise RuntimeError((done.stderr or done.stdout)[-300:])
    return done.stdout.strip().splitlines()[-1].split(" out=")[0]


def lab_replay():
    dev_set = Path("/job/ref/sets/dev.jsonl")
    first_id = None
    for line in dev_set.read_text(encoding="utf-8").splitlines():
        if line.strip():
            first_id = json.loads(line)["id"]
            break
    if not first_id:
        raise RuntimeError(f"no transcripts in {dev_set}")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "results.jsonl"
        done = subprocess.run(
            [sys.executable, str(POD / "lab.py"), "test", "--idea", "preflight",
             "--model", os.environ["SYSTEM_MODEL"], "--set", str(dev_set),
             "--out", str(out), "--ids", first_id],
            capture_output=True, text=True, timeout=300)
        if done.returncode:
            raise RuntimeError((done.stderr or done.stdout)[-300:])
        rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != 1 or not rows[0].get("label") or rows[0]["label"] == "none":
        raise RuntimeError(f"expected valid label, got {rows!r}")
    return f"{first_id} -> {rows[0]['label']}"


def graph_matches():
    from graph.factory import get_graph_provider
    from graph.static_provider import StaticLookupProvider
    from scripts.symptom_eval.vignette_loader import load_all_vignettes
    from services.triage_state import required_items

    name = os.environ.get("EVAL_GRAPH_PROVIDER", "static")
    os.environ["GRAPH_RAG_PROVIDER"] = name
    provider = get_graph_provider()
    print(f"- Effective graph provider: {name} ({type(provider).__name__})")
    codes = {e["name"]: e["nacrs_code"] for e in __import__("json").loads(
        (Path("triage/resources/symptom_triage_data.json")).read_text())}
    count = lambda key: sum(i.source == "complaint" for i in required_items(key)) - 1  # minus the probe
    static = StaticLookupProvider()
    for v in load_all_vignettes(variant="lay"):
        if v.case_id not in CASES:
            continue
        said = [v.opening_message, *(d.first_person_phrasing for d in v.disclosure_items)]
        first = provider.get_symptom_graph_context(v.opening_message, [])
        entry = static.match_complaint(said)
        if entry is None:
            print(f"- WARN case {v.case_id}: no complaint matches, even with every patient fact")
            continue
        opening = first.complaint_name if first.matched else "no match"
        print(f"- case {v.case_id}: opening -> {opening}; all facts -> {entry['name']!r} code {codes[entry['name']]!r}; "
              f"complaint items {count(codes[entry['name']])}")


def repo_state():
    git = lambda *a: subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True, check=True).stdout.strip()
    changed = git("diff", "--stat", BASE) or ""
    if changed:
        raise RuntimeError(f"repo differs from {BASE}:\n{changed}")
    return f"clean at {BASE}"


if __name__ == "__main__":
    os.chdir(REPO / "backend")
    sys.path.insert(0, os.getcwd())
    print("# Pre-flight")
    if "--offline" not in sys.argv:
        check("Redis", redis_ping)
        check("forced triage_response (system model)", forced_triage)
        check("patient model", patient)
        check("lab.py replay", lab_replay)
    check("harness dry run", dry_run)
    check("repo", repo_state)
    try:
        graph_matches()
    except Exception as error:  # noqa: BLE001
        failed = True
        print(f"- FAIL graph check: {type(error).__name__}: {error}")
    sys.exit(1 if failed else 0)
