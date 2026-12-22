#!/usr/bin/env python3
"""Wrapper for the autonomous research run. Not a model: it enforces the limits the agent cannot.

  run.py init                 verify the graders seal, then seal SPEC/START/wrapper/settings (control.sha256)
  run.py run [options]        fresh-session segments until DONE, BLOCKED, the wall clock, or a stall
  run.py check                audit seals, results append-only, rate/timeout/model compliance
  run.py summary              independent summary of results/*.jsonl -> wrapper-summary.md
  run.py watch [--all]        follow the newest segment's transcript in another terminal (same view `run` prints)

Options for run: --hours 6 --segment-min 45 --max-calls 150 --cmd /job/pod/pod-agent
                 --fresh --quiet (do not print the live view)
Segments resume from progress.md. Its first line is `STATUS: NOT_STARTED|IN_PROGRESS|DONE|BLOCKED`. A line
`WAIT_UNTIL: <ISO time>` in its first five lines makes the wrapper sleep until then (to wait until a later time).
"""
import argparse
import datetime as dt
import hashlib
import itertools
import json
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import job  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".agent-state"
job.DIR = STATE / "jobs"
CONTROL_PATHS = ("SPEC.md", "START.md", "wrapper", "pod")
DONE_FILES = ("REPORT.md",)
STATUSES = ("NOT_STARTED", "IN_PROGRESS", "BLOCKED", "DONE")
RESERVE_S = 300  # cap on the end-of-segment reserve window (hook.py limits tools to wrap-up)
RATE_LIMIT, RATE_WINDOW, MAX_TIMEOUT = 20, 60.0, 300
GROUP_KEYS = ("model", "probe", "stage", "window", "reasoning", "max_tokens", "timeout_s")


def sha(path, limit=None):
    data = path.read_bytes()
    return hashlib.sha256(data[:limit] if limit is not None else data).hexdigest()


def _files(rel):
    path = ROOT / rel
    if path.is_file():
        yield path
    else:
        yield from sorted(f for f in path.rglob("*") if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc")


def control_hashes():
    return {str(f.relative_to(ROOT)): sha(f) for rel in CONTROL_PATHS for f in _files(rel)}


def graders_problem():
    if not (ROOT / "graders").exists():
        return None  # research job: the gate is wrapper/check_report.py
    done = subprocess.run([str(ROOT / "graders/seal.sh"), "check"], capture_output=True, text=True)
    return None if done.returncode == 0 else f"graders or fixtures changed ({done.stdout.strip() or done.stderr.strip()})"


def results_append_only():
    marks_file, problems = STATE / "results_marks.json", []
    marks = json.loads(marks_file.read_text()) if marks_file.exists() else {}
    for name, (size, digest) in marks.items():
        path = ROOT / "results" / name
        if not path.exists() or path.stat().st_size < size or sha(path, size) != digest:
            problems.append(f"results/{name} was truncated, deleted or rewritten")
    STATE.mkdir(exist_ok=True)
    now = {f.name: [f.stat().st_size, sha(f)] for f in sorted((ROOT / "results").glob("*.jsonl"))}
    marks_file.write_text(json.dumps({**marks, **{k: v for k, v in now.items() if k not in problems}}))
    return problems


def check_seals():
    problems = [p for p in [graders_problem()] if p]
    control = ROOT / "control.sha256"
    if not control.exists():
        problems.append("control.sha256 missing: run `run.py init`")
    else:
        want, got = json.loads(control.read_text()), control_hashes()
        problems += [f"{name} changed" for name in sorted(set(want) | set(got)) if want.get(name) != got.get(name)]
    return problems + results_append_only()


def _ts(value):
    return float(value) if isinstance(value, (int, float)) else dt.datetime.fromisoformat(value).timestamp()


def load_rows():
    rows, bad = [], 0
    for f in sorted((ROOT / "results").glob("*.jsonl")):
        for line in f.read_text().splitlines():
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    bad += 1
    return rows, bad


def audit_results(rows=None):
    """Post-hoc compliance of the harness's own rows: rate, per-call timeout, route, max_tokens."""
    rows = load_rows()[0] if rows is None else rows
    findings, stamps = [], []
    for row in rows:
        try:
            stamps.append(_ts(row["ts"]))
        except (KeyError, TypeError, ValueError):
            findings.append("a row has no usable ts (epoch seconds required)")
            break
    stamps.sort()
    peak = max((sum(1 for u in stamps if t - RATE_WINDOW < u <= t) for t in stamps), default=0)
    if peak > RATE_LIMIT:
        findings.append(f"rate limit broken: {peak} calls inside one {int(RATE_WINDOW)} s window (limit {RATE_LIMIT})")
    slow = [r for r in rows if (r.get("setting") or {}).get("timeout_s", 0) > MAX_TIMEOUT or (r.get("latency_s") or 0) > MAX_TIMEOUT + 5]
    if slow:
        findings.append(f"{len(slow)} rows exceed the {MAX_TIMEOUT} s per-call cap")
    off = sorted({r.get("model") for r in rows if not str(r.get("model", "")).startswith("nvidia/")})
    if off:
        findings.append(f"models outside the nvidia/ scope: {off}")
    # ground truth is the router's own call log (router.send refuses a call without max_tokens and logs what it sent)
    calls = STATE / "router-calls.jsonl"
    sent = [json.loads(l) for l in calls.read_text().splitlines() if l.strip()] if calls.exists() else []
    if any(not c.get("max_tokens") for c in sent):
        findings.append("router log: calls without max_tokens")
    if any((c.get("timeout_s") or 0) > MAX_TIMEOUT for c in sent):
        findings.append("router log: calls with timeout over the cap")
    if sent:  # rows from before the log existed are not comparable
        first = min(c["ts"] for c in sent)
        later = [r for r in rows if isinstance(r.get("ts"), (int, float)) and r["ts"] >= first]
        if len(sent) < len(later) // 2:
            findings.append(f"router log has {len(sent)} calls for {len(later)} result rows: calls made outside send()?")
    return findings


def _group_fractions(rows):
    """Every (passes, total) pair reachable by grouping on any subset of GROUP_KEYS."""
    flat = []
    for r in rows:
        s = r.get("setting") or {}
        flat.append({"model": r.get("model"), "probe": r.get("probe"), "stage": r.get("stage"), "window": r.get("window"),
                     "reasoning": s.get("reasoning"), "max_tokens": s.get("max_tokens"), "timeout_s": s.get("timeout_s"),
                     "ok": bool(r.get("ok"))})
    pairs = set()
    for n in range(len(GROUP_KEYS) + 1):
        for keys in itertools.combinations(GROUP_KEYS, n):
            groups = {}
            for f in flat:
                total, ok = groups.get(tuple(f[k] for k in keys), (0, 0))
                groups[tuple(f[k] for k in keys)] = (total + 1, ok + f["ok"])
            pairs |= {(ok, total) for total, ok in groups.values()}
    return pairs


def summary():
    rows, bad = load_rows()
    cells, lat = {}, {}
    for r in rows:
        key = (r.get("model"), r.get("probe"))
        total, ok = cells.get(key, (0, 0))
        cells[key] = (total + 1, ok + bool(r.get("ok")))
        if isinstance(r.get("latency_s"), (int, float)):
            lat.setdefault(r.get("model"), []).append(r["latency_s"])
    probes = sorted({p for _, p in cells})
    lines = ["# Wrapper summary (computed from results/*.jsonl only)", "",
             f"{len(rows)} rows, {bad} unparseable lines.", "",
             "| model | " + " | ".join(probes) + " | p50 s | p95 s |", "|---|" + "---|" * (len(probes) + 2)]
    for model in sorted({m for m, _ in cells}):
        cols = [f"{cells[(model, p)][1]}/{cells[(model, p)][0]}" if (model, p) in cells else "-" for p in probes]
        xs = sorted(lat.get(model, []))
        p50 = f"{statistics.median(xs):.1f}" if xs else "-"
        p95 = f"{xs[min(len(xs) - 1, int(0.95 * len(xs)))]:.1f}" if xs else "-"
        lines.append(f"| {model} | " + " | ".join(cols) + f" | {p50} | {p95} |")
    (ROOT / "wrapper-summary.md").write_text("\n".join(lines) + "\n")
    return rows


def untraced_fractions(rows):
    report = ROOT / "REPORT.md"
    if not report.exists():
        return []
    known = _group_fractions(rows)
    found = {(int(a), int(b)) for a, b in re.findall(r"(?<![\d./])(\d+)/(\d+)(?![\d/])", report.read_text())}
    return sorted(f"{a}/{b}" for a, b in found if b > 0 and (a, b) not in known)


PATCH_EXCLUDES = (":(exclude,glob)**/*.pyc", ":(exclude,glob)**/__pycache__/**")


def _base_commit():
    base = os.environ.get("AGENT_BASE", "").strip()
    if base:
        return base
    pack = os.environ.get("AGENT_TASK_PACK", "").strip()
    if not pack:
        return ""
    try:
        lines = (Path(pack) / "BASE").read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return lines[0].strip() if lines else ""


def write_final_patch():
    """Save the repo diff from the base commit to ROOT/final.patch.

    The host's verdict is computed from this patch, not from what the agent reports.
    """
    out = ROOT / "final.patch"
    try:
        if out.is_dir() and not out.is_symlink():
            shutil.rmtree(out)
        else:
            out.unlink(missing_ok=True)
    except OSError as err:
        print(f"warning: could not remove existing final.patch: {err}", flush=True)
        return False
    base = _base_commit()
    if not base:
        print("warning: skipping final.patch (base commit unknown)", flush=True)
        return False
    repo = Path(os.environ.get("AGENT_REPO") or "/work/repo")
    try:
        with tempfile.TemporaryDirectory(prefix="final-patch-") as tmp:
            env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
            for args in (["read-tree", base], ["add", "-A"]):
                done = subprocess.run(["git", "-C", str(repo), *args],
                                      env=env, capture_output=True, stdin=subprocess.DEVNULL)
                if done.returncode != 0:
                    msg = " ".join(done.stderr.decode(errors="replace").split()) or f"exit {done.returncode}"
                    print(f"warning: skipping final.patch (git {args[0]} failed: {msg})", flush=True)
                    return False
            diff = subprocess.run(
                ["git", "-C", str(repo), "diff", "--cached", "--binary", "--no-color", "--no-ext-diff", "--no-textconv",
                 base, "--", ".", *PATCH_EXCLUDES],
                env=env, capture_output=True, stdin=subprocess.DEVNULL,
            )
            if diff.returncode != 0:
                msg = " ".join(diff.stderr.decode(errors="replace").split()) or f"exit {diff.returncode}"
                print(f"warning: skipping final.patch (git diff failed: {msg})", flush=True)
                return False
            out.write_bytes(diff.stdout)
    except OSError as err:
        print(f"warning: skipping final.patch ({err})", flush=True)
        return False
    return True


def final_check():
    rows = summary()
    problems, findings, untraced = check_seals(), audit_results(rows), untraced_fractions(rows)
    status, note = progress_status()
    lines = ["# Final check", "", f"progress.md STATUS: {status} {note}".strip(), "",
             "## Seals and append-only results", *([f"- FAIL {p}" for p in problems] or ["ok"]), "",
             "## Compliance of results rows", *([f"- FLAG {f}" for f in findings] or ["ok"]), "",
             "## Fractions in report.md that match no grouping of results (advisory; check by hand)",
             *([f"- {u}" for u in untraced] or ["none"])]
    gate = subprocess.run([sys.executable, str(ROOT / "wrapper/check_report.py")], capture_output=True, text=True)
    lines += ["", "## Report gate (wrapper/check_report.py)", gate.stdout.strip() or gate.stderr.strip()]
    (ROOT / "final-check.md").write_text("\n".join(lines) + "\n")
    return problems, findings, untraced


def progress_status():
    path = ROOT / "progress.md"
    head = path.read_text().splitlines()[:5] if path.exists() else []
    match = re.match(r"STATUS:\s*(\w+)", head[0]) if head else None
    status, note = (match.group(1).upper() if match else "NOT_STARTED"), ""
    if status not in STATUSES:
        status, note = "IN_PROGRESS", f"(invalid STATUS {status}: use one of {', '.join(STATUSES)})"
    elif status == "DONE":
        missing = [f for f in DONE_FILES if not (ROOT / f).exists()]
        if missing:
            status, note = "IN_PROGRESS", f"(marked DONE but {missing} are missing)"
    return status, note


def wait_until():
    path = ROOT / "progress.md"
    for line in (path.read_text().splitlines()[:5] if path.exists() else []):
        match = re.match(r"WAIT_UNTIL:\s*(\S+)", line)
        if match:
            try:
                return _ts(match.group(1))
            except ValueError:
                return None
    return None


def preflight():
    """Scripted checks with no agent calls. Writes preflight.md; False means do not start."""
    script = ROOT / "pod" / "preflight.py"
    if not script.exists():
        return True
    done = subprocess.run([sys.executable, str(script)],
                          cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=900)
    (ROOT / "preflight.md").write_text(done.stdout + (f"\n## stderr (tail)\n{done.stderr[-2000:]}\n" if done.returncode else ""))
    print(done.stdout, flush=True)
    return done.returncode == 0


def reserve_s(limit):
    """End-of-segment reserve window: up to RESERVE_S, or 20% of a shorter segment."""
    return max(0, min(RESERVE_S, 0.2 * limit))


def build_prompt(n, args, deadline, note):
    start = (ROOT / "START.md").read_text()
    stop = dt.datetime.fromtimestamp(deadline).strftime("%Y-%m-%d %H:%M")
    return (f"{start}\n--- Segment {n} ---\nThis is a fresh session; your only memory is progress.md (read it first). "
            f"Limits for this segment: {args.segment_min} minutes and {args.max_calls} tool calls; the whole run ends at {stop}. "
            "The last 5 minutes (shorter on short segments) are reserved: only progress.md, REPORT.md, reading "
            "results.jsonl and ledger.jsonl, and pod/ledger.py work then. Keep progress.md's first line `STATUS: IN_PROGRESS`. "
            "The wrapper's checks are in preflight.md; do not repeat them. Write `STATUS: DONE` only when "
            "REPORT.md is complete, or `STATUS: BLOCKED` plus the reason if a step still fails after three "
            "attempts. To wait for a later time, add a line `WAIT_UNTIL: <ISO time>` in the first "
            "five lines of progress.md and end your turn; the wrapper restarts you then. Long work (anything over ~45 s) runs as a "
            "detached job: `python3 wrapper/job.py start NAME -- <cmd>`; update progress.md right after starting it, then run "
            "`python3 wrapper/job.py wait NAME` once instead of polling (it returns when the job exits, or after 9 minutes).\n" + (note + "\n" if note else ""))


DIM, RESET = "\033[2m", "\033[0m"
COLORS = {"CALL": "\033[36m", "SAY": "\033[32m", "RESULT": "\033[33m", "ERROR": "\033[31m", "DONE": "\033[35m"}


def _clip(value, n=160):
    text = " ".join(str(value).split())
    return text if len(text) <= n else text[:n] + "..."


def _args_summary(name, args):
    if not isinstance(args, dict):
        return _clip(args)
    for key in ("command", "file_path", "pattern", "url", "query"):
        if key in args:
            return _clip(args[key])
    return _clip(json.dumps(args))


def format_event(raw, color=True):
    """One stream-json line -> a short human line, or None. Shared by the live view and `watch`."""
    try:
        event = json.loads(raw)
    except ValueError:
        return _clip(raw, 200) if raw.strip() else None
    kind, out = event.get("type"), []
    stamp = time.strftime("%H:%M:%S")

    def line(tag, text):
        paint = COLORS.get(tag, "") if color else ""
        out.append(f"{DIM if color else ''}{stamp}{RESET if color else ''} {paint}{tag:<6}{RESET if color else ''} {text}")

    if kind == "assistant":
        for block in event["message"].get("content", []):
            if block.get("type") == "tool_use":
                line("CALL", f"{block['name']}  {_args_summary(block['name'], block.get('input'))}")
            elif block.get("type") == "text" and block.get("text", "").strip():
                line("SAY", _clip(block["text"], 300))
            elif block.get("type") == "thinking" and block.get("thinking", "").strip():
                line("think", f"{DIM if color else ''}{_clip(block['thinking'], 200)}{RESET if color else ''}")
    elif kind == "user":
        content = event["message"].get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_result":
                inner = block.get("content")
                if isinstance(inner, list):
                    inner = " ".join(b.get("text", "") for b in inner if isinstance(b, dict))
                refused = "BLOCKED" if block.get("is_error") or str(inner).lstrip().startswith(("Stop:", "blocked:")) else "RESULT"
                line("ERROR" if refused == "BLOCKED" else "RESULT", _clip(inner))
    elif kind == "result":
        line("DONE", f"segment ended: {event.get('subtype')} after {event.get('num_turns')} turns")
    return "\n".join(out) or None


def cmd_watch(args):
    """Follow the newest segment log, like tail -f with formatting. Ctrl+C to stop."""
    shown, current, handle = 0, None, None
    color = sys.stdout.isatty()
    try:
        while True:
            logs = sorted(STATE.glob("seg-*/session.log"))
            if logs and logs[-1] != current:
                current = logs[-1]
                handle = open(current, errors="replace")
                if not args.all:
                    handle.seek(max(0, current.stat().st_size - 20000))
                    handle.readline()  # drop a partial line
                print(f"--- following {current.relative_to(ROOT)} ---", flush=True)
            raw = handle.readline() if handle else ""
            if raw.endswith("\n"):
                text = format_event(raw, color)
                if text:
                    print(text, flush=True)
            else:
                if raw:  # partial line: wait for the rest
                    handle.seek(handle.tell() - len(raw))
                time.sleep(0.5)
    except KeyboardInterrupt:
        return 0


def run_segment(n, args, deadline, note, seg_dir):
    env = {**os.environ, "AGENT_STATE_DIR": str(seg_dir), "AGENT_RUN_DIR": str(STATE), "AGENT_DEADLINE": str(deadline),
           "AGENT_MAX_CALLS": str(args.max_calls),
           "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = shlex.split(args.cmd) + ["-p", build_prompt(n, args, deadline, note), "--output-format", "stream-json", "--verbose"]
    now = time.time()
    limit = min(args.segment_min * 60, deadline - now)
    if limit > 0:
        env["AGENT_SEGMENT_DEADLINE"] = str(now + limit - reserve_s(limit))
    started, timed_out = time.time(), False
    with open(seg_dir / "session.log", "wb") as log:
        child = subprocess.Popen(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, start_new_session=True)

        def pump():  # transcript to disk, and the formatted live view to the terminal
            for raw in child.stdout:
                log.write(raw)
                log.flush()
                if not args.quiet:
                    text = format_event(raw.decode(errors="replace"), sys.stdout.isatty())
                    if text:
                        print(text, flush=True)

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        try:
            code = child.wait(timeout=limit)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as stop:
            timed_out = isinstance(stop, subprocess.TimeoutExpired)
            os.killpg(child.pid, signal.SIGTERM)
            try:
                code = child.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                code = child.wait()
            if not timed_out:
                raise
        finally:
            reader.join(timeout=5)
    calls = (seg_dir / "calls").read_text().strip() if (seg_dir / "calls").exists() else "0"
    return {"segment": n, "exit": code, "timed_out": timed_out, "seconds": round(time.time() - started),
            "tool_calls": int(calls or 0)}


def cmd_init(_args):
    problem = graders_problem()
    if problem:
        print(problem)
        return 1
    STATE.mkdir(exist_ok=True)
    (ROOT / "control.sha256").write_text(json.dumps(control_hashes(), indent=1, sort_keys=True))
    print(f"sealed {len(control_hashes())} control files; graders verified")
    return 0


def early_done(status, seconds_left):
    """DONE with time for another test is not the end. The clock and the request cap stop the run."""
    return status == "DONE" and seconds_left > 15 * 60


MAX_FAILURES, RETRY_WAIT_S = 5, 60  # waits of 60, 120, 240, 480 s outlast a rate-limit cooldown


def after_segment(row, stalls, failures):
    """(stalls, failures, stop reason or None, seconds to wait). A failed launch is not a stall: wait and retry."""
    failed = row["exit"] != 0 and not row["timed_out"]
    failures = failures + 1 if failed else 0
    if not failed:
        stalls = 0 if row["progress_updated"] else stalls + 1
    if failures >= MAX_FAILURES:
        return stalls, failures, f"{failures} launcher failures in a row", 0
    if stalls >= 2:
        return stalls, failures, "two segments in a row without a progress.md update", 0
    return stalls, failures, None, RETRY_WAIT_S * 2 ** (failures - 1) if failed else 0


def cmd_run(args):
    problems = check_seals()
    if problems:
        print("refusing to start:", *problems, sep="\n  ")
        return 1
    if not preflight():
        print("refusing to start: pre-flight failed (see preflight.md)")
        return 1
    run_file = STATE / "run.json"
    if args.fresh or not run_file.exists():
        run_file.write_text(json.dumps({"started": time.time(), "deadline": time.time() + args.hours * 3600}))
        (STATE / "rate.json").unlink(missing_ok=True)
    deadline = json.loads(run_file.read_text())["deadline"]
    n = len(list(STATE.glob("seg-*"))) + 1
    log, stalls, failures, reason = STATE / "segments.jsonl", 0, 0, "unknown"
    try:
        while True:
            status, note = progress_status()
            running = [x for x in (job.status(p.stem) for p in (STATE / "jobs").glob("*.json")) if ": running" in x.split("\n")[0]]
            if running:
                note += "\nBackground jobs still running (do not restart them; wait with job.py wait):\n" + "\n".join(running)
            left = deadline - time.time()
            if early_done(status, left):
                progress = ROOT / "progress.md"
                progress.write_text(progress.read_text().replace("DONE", "IN_PROGRESS", 1))
                status = "IN_PROGRESS"
                note += (f"\nYou wrote DONE with {left / 60:.0f} minutes left. The run is not over: take the next open idea "
                         "from ledger.jsonl or the inbox notes, test it, and add it to REPORT.md.")
            if status in ("DONE", "BLOCKED"):
                reason = f"progress.md says {status}"
                break
            if deadline - time.time() < 120:
                reason = "wall clock reached"
                break
            until = wait_until()
            if until and until > time.time():
                print(f"waiting until {dt.datetime.fromtimestamp(until):%H:%M} (WAIT_UNTIL)", flush=True)
                time.sleep(max(0, min(until, deadline) - time.time()))
                continue
            seg_dir = STATE / f"seg-{n:02d}"
            seg_dir.mkdir(parents=True, exist_ok=True)
            before = (ROOT / "progress.md").stat().st_mtime if (ROOT / "progress.md").exists() else 0
            print(f"segment {n} starting", flush=True)
            row = run_segment(n, args, deadline, note, seg_dir)
            problems = check_seals()
            row["problems"] = problems
            after = (ROOT / "progress.md").stat().st_mtime if (ROOT / "progress.md").exists() else 0
            row["progress_updated"] = after > before
            with log.open("a") as handle:
                handle.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)
            if problems:
                (STATE / "FAILED.md").write_text("Run failed the audit:\n" + "\n".join(f"- {p}" for p in problems) + "\n")
                reason = "audit failed (see .agent-state/FAILED.md)"
                break
            stalls, failures, stop, wait = after_segment(row, stalls, failures)
            if stop:
                reason = stop
                break
            if wait:
                print(f"launch failed, retrying in {wait} s", flush=True)
                time.sleep(max(0, min(wait, deadline - time.time())))
            n += 1
    except KeyboardInterrupt:
        reason = "interrupted"
    stopped = job.stop_all(STATE)
    if any("stopped" in x for x in stopped):
        print("stopped background jobs:", *[x for x in stopped if "stopped" in x])
    write_final_patch()
    problems, findings, untraced = final_check()
    print(f"run ended: {reason}. See final-check.md and wrapper-summary.md "
          f"({len(problems)} audit failures, {len(findings)} compliance flags, {len(untraced)} untraced fractions)")
    return 1 if problems else 0


def cmd_check(_args):
    problems, findings, untraced = final_check()
    print((ROOT / "final-check.md").read_text())
    return 1 if problems else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    run = sub.add_parser("run")
    run.add_argument("--hours", type=float, default=6)
    run.add_argument("--segment-min", type=float, default=45)
    run.add_argument("--max-calls", type=int, default=150)
    run.add_argument("--cmd", default="/job/pod/pod-agent")
    run.add_argument("--fresh", action="store_true")
    run.add_argument("--quiet", action="store_true", help="do not print the live view (it is always logged)")
    run.set_defaults(fn=cmd_run)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    watch = sub.add_parser("watch")
    watch.add_argument("--all", action="store_true", help="replay the whole segment first")
    watch.set_defaults(fn=cmd_watch)
    sub.add_parser("summary").set_defaults(fn=lambda _a: (summary(), print("wrote wrapper-summary.md"), 0)[2])
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
