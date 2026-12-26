#!/usr/bin/env python3
"""Turn recorded run folders into the small JSON files the site reads.

Usage: export_run.py <m1-dir> <task.json>

Writes src/data/{run,runs,task}.json and public/request-path.patch.
Allow-list only: every output field is built by name; no input object is copied whole.
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DETAILED = "smoke-run-5"
PATCH_PATH = "lanes/local/request-path/submission.patch"

# folder -> (label, note)
RUNS = [
    ("smoke-run-7", "Smoke run 7", "Gain below the 10% required"),
    ("smoke-run-6", "Smoke run 6", "Model provider errors (404, 429); no patch"),
    ("smoke-run-5", "Smoke run 5", "Two lanes, published settings"),
    ("smoke-run-4", "Smoke run 4", "Passed with the flush kept"),
    ("smoke-run-3", "Smoke run 3", "Passed, but dropped the disk flush; tests tightened"),
    ("smoke-run-2", "Smoke run 2", "No patch produced (harness bug, fixed)"),
    ("smoke-run", "Smoke run", "Patch held only cache files (harness bug, fixed)"),
]

RESULT_MAX = 160
DETAIL_MAX = 220


def one_line(text, limit):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def lane_of(node):
    """'lane:request-path#1' -> 'request-path'; other nodes -> None."""
    if node.startswith("lane:"):
        return node[5:].split("#")[0]
    return None


def run_result(raw):
    """Short one-line result of a `run` tool call: stdout, else stderr."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    text = data.get("stdout") or data.get("stderr") or ""
    return one_line(text, RESULT_MAX)


def ask_detail(calls):
    """Model event: requested tool names, plus the first command or path."""
    names = [c.get("name", "?") for c in calls]
    if not names:
        return "asks: no tool"
    parts = ["asks: " + ", ".join(names)]
    for c in calls:
        args = c.get("args") or {}
        target = args.get("command") or args.get("path")
        if target:
            parts.append(one_line(target, 120))
            break
    return " · ".join(parts)


def tool_detail(name, call, resp):
    args = (call or {}).get("args") or {}
    target = args.get("command") or args.get("path") or ""
    if name == "run":
        out = run_result(resp.get("result"))
        head = one_line(target, 120) or "run"
        return f"{head} → {out}" if out else head
    if name in ("read", "write"):
        return f"{name} {one_line(target, 120)}".strip()
    if name == "clone":
        return "clone the task repo into the sandbox"
    if name == "submit":
        return "submit the patch"
    if name == "dev_check":
        return "run the dev check"
    return name


def launch_detail(resp):
    lane = resp.get("lane_name") or "lane"
    outcome = resp.get("outcome") or "unknown"
    bits = [f"Lane {lane} {outcome}"]
    if resp.get("cap"):
        bits.append(f"stopped by the {resp['cap'].replace('_', ' ')} cap")
    n = resp.get("patch_bytes") or 0
    bits.append(f"patch {n} bytes" if n else "no patch")
    return "; ".join(bits)


def seconds(ev):
    a, b = ev.get("started_at"), ev.get("finished_at")
    return round(b - a, 1) if a is not None and b is not None else 0.0


def build_events(raw_events):
    out, pending = [], {}
    for ev in raw_events:
        node, kind = ev.get("node", ""), ev.get("kind")
        resp = ev.get("response") or {}
        lane = lane_of(node)
        base = {
            "seq": ev["seq"],
            "lane": lane,
            "seconds": seconds(ev),
            "cost_micro_usd": ev.get("cost_micro_usd") or 0,
            "tool": None,
            "ok": None,
        }
        if node == "verifier-final":
            if not resp.get("verdict"):
                continue
            base.update(actor="verifier", kind="verdict", ok=resp["verdict"] == "pass")
            base["detail"] = f"Verdict: {resp['verdict']}. {one_line(resp.get('reason'), 100)}"
        elif node == "director":
            base.update(actor="director", kind="launch", lane=resp.get("lane_name"))
            base["detail"] = launch_detail(resp)
        elif kind == "model":
            calls = resp.get("tool_calls") or []
            pending[lane] = list(calls)
            base.update(actor="researcher", kind="model", detail=ask_detail(calls))
        elif kind == "tool":
            queue = pending.get(lane) or []
            call = queue.pop(0) if queue else None
            name = resp.get("tool", "?")
            base.update(actor="researcher", kind="tool", tool=name, ok=resp.get("ok"))
            base["detail"] = tool_detail(name, call, resp)
        else:
            continue
        base["detail"] = one_line(base["detail"], DETAIL_MAX)
        out.append(base)
    return out


def final_verdict(raw_events):
    for ev in raw_events:
        resp = ev.get("response") or {}
        if ev.get("node") == "verifier-final" and resp.get("verdict"):
            return resp
    return None


def launches(raw_events):
    return [e["response"] for e in raw_events
            if e.get("node") == "director" and e.get("kind") == "launch" and e.get("response")]


def graded_index(events, responses):
    """Which launch's patch was graded, or None.

    The verifier records the hash of that patch; for runs from before it did, the first patch is taken, which is
    wrong where a later lane was the one that passed the dev check. Two lanes can leave the same patch: the
    director's pick says which one was meant.
    """
    digest = next((e["response"]["patch"] for e in events
                   if e.get("node") == "verifier-final" and "patch" in (e.get("response") or {})), None)
    found = [i for i, r in enumerate(responses)
             if (r.get("patch_sha256") == digest if digest else (r.get("patch_bytes") or 0) > 0)]
    picked = next((e["response"]["lane_id"] for e in events
                   if e.get("node") == "director-pick" and e.get("response")), None)
    return next((i for i in found if responses[i].get("lane_id") == picked), found[0] if found else None)


def date_of(created):
    return datetime.fromtimestamp(created, timezone.utc).strftime("%Y-%m-%d")


def build_run(folder, label, doc):
    run, totals, events = doc["run"], doc["totals"], doc["events"]
    caps = run["caps"]
    ver = final_verdict(events)
    lanes = []
    responses = launches(events)
    for r in responses:
        lanes.append({
            "name": r.get("lane_name"),
            "outcome": r.get("outcome"),
            "cap": r.get("cap"),
            "patch_bytes": r.get("patch_bytes") or 0,
            "graded": False,
        })
    index = graded_index(events, responses) if ver else None
    graded = None if index is None else lanes[index]
    if graded:
        graded["graded"] = True
    times = [e["finished_at"] for e in events if e.get("finished_at")]
    duration = round(max(times) - run["created_at"]) if times else None
    return {
        "label": label,
        "date": date_of(run["created_at"]),
        "status": run["status"],
        "duration_s": duration,
        "token_ceiling": run["task"].get("token_ceiling"),
        "caps": {
            "max_micro_usd": caps["max_micro_usd"],
            "max_model_calls": caps["max_model_calls"],
            "max_launches": caps["max_launches"],
            "max_calls": caps["max_calls"],
        },
        "totals": {
            "model_calls": totals["model_calls"],
            "tool_calls": totals["tool_calls"],
            "launches": totals["launches"],
            "steps": totals["steps"],
            "spent_micro_usd": totals["spent_micro_usd"],
        },
        "verdict": None if not ver else {
            "verdict": ver["verdict"],
            "baseline_ms": ver["baseline"],
            "candidate_ms": ver["candidate"],
            "gain": ver["gain"],
            "min_gain": ver["min_gain"],
            "changed": list(ver.get("changed") or []),
        },
        "graded_lane": graded["name"] if graded else None,
        "lanes": lanes,
        "events": build_events(events),
    }


def build_row(label, note, doc):
    run, totals = doc["run"], doc["totals"]
    ver = final_verdict(doc["events"])
    return {
        "label": label,
        "date": date_of(run["created_at"]),
        "status": run["status"],
        "gain": ver["gain"] if ver else None,
        "model_calls": totals["model_calls"],
        "max_model_calls": run["caps"]["max_model_calls"],
        "spent_micro_usd": totals["spent_micro_usd"],
        "max_micro_usd": run["caps"]["max_micro_usd"],
        "lanes": totals["launches"],
        "note": note,
    }


def build_task(task):
    final = task["check"]["final"]
    return {
        "name": task["name"],
        "goal": task["goal"],
        "repo": {"path": task["repo"]["path"]},
        "protected": list(task["protected"]),
        "dev_command": task["check"]["dev"]["command"],
        "check": {
            "metric": final["metric"],
            "direction": final["direction"],
            "min_gain": final["min_gain"],
        },
        "lanes": [{"name": l["name"], "brief": l["brief"]} for l in task["lanes"]],
        "caps": {
            "minutes": task["caps"]["minutes"],
            "runner_requests": task["caps"]["runner_requests"],
            "model_calls": task["caps"]["model_calls"],
        },
    }


def dump(path, data):
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n" if not isinstance(data, str) else data
    for bad in ("/home/", "/tmp/"):
        if bad in text:
            raise SystemExit(f"error: {path.name} contains {bad!r}; nothing more written")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print("wrote", path.relative_to(ROOT))


def main(argv):
    if len(argv) != 3:
        raise SystemExit("usage: export_run.py <m1-dir> <task.json>")
    m1, task_file = Path(argv[1]), Path(argv[2])
    task = json.loads(task_file.read_text(encoding="utf-8"))
    docs = {f: json.loads((m1 / f / "run.json").read_text(encoding="utf-8")) for f, _, _ in RUNS}
    detailed_label = next(l for f, l, _ in RUNS if f == DETAILED)
    patch = (m1 / DETAILED / PATCH_PATH).read_text(encoding="utf-8")

    outputs = [
        (ROOT / "src/data/run.json", build_run(DETAILED, detailed_label, docs[DETAILED])),
        (ROOT / "src/data/runs.json", [build_row(l, n, docs[f]) for f, l, n in RUNS]),
        (ROOT / "src/data/task.json", build_task(task)),
        (ROOT / "public/request-path.patch", patch),
    ]
    run_json = outputs[0][1]
    run_json["diff"] = patch
    for path, data in outputs:
        dump(path, data)


if __name__ == "__main__":
    main(sys.argv)
