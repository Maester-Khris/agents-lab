#!/usr/bin/env python3
"""PreToolUse hook for the autonomous agent. Exit 2 + stderr = block the call and tell the model why.

Enforces: (1) lab control paths and protected repo paths from the task pack (AGENT_TASK_PACK / AGENT_REPO) are never
written, `_selfcheck` is never touched; (2) a per-segment tool-call budget (AGENT_MAX_CALLS, counted in
AGENT_STATE_DIR/calls); (3) the whole-run deadline (AGENT_DEADLINE, epoch seconds).
Past the budget or deadline only progress.md may be read or written, so the agent can still save its state.
The Bash path check is a speed bump; the wrapper's hash audit is the real gate.
"""
import fcntl
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

from taskpack import TaskPackError, load

ROOT = Path(__file__).resolve().parent.parent
PROTECTED = ("graders", "fixtures", "wrapper", ".claude", ".agent-state", "graders.sha256", "control.sha256",
             "SPEC.md", "START.md", "pod", "ref")
DEFAULT_REPO = "/work/repo"
HIDDEN = "_selfcheck"
PROGRESS = ROOT / "progress.md"
REPORT = ROOT / "REPORT.md"
RESULTS = ROOT / "results.jsonl"
LEDGER = ROOT / "ledger.jsonl"
LEDGER_SCRIPT = ROOT / "pod" / "ledger.py"
WRITE_TOOLS = {"Write", "Edit", "NotebookEdit"}
PY_WRITE = re.compile(r"open\([^)]*['\"][wax]b?\+?['\"]|write_text|write_bytes|shutil\.(copy|move|rmtree)|"
                      r"os\.(remove|rename|unlink)")
SH_WRITE = re.compile(r"\btee\b|\bsed\s+-\w*i|\brm\b|\bmv\b|\bchmod\b|\btruncate\b|\bgit\s+(checkout|restore|reset|clean)\b")


def _repo_protected(env):
    """Return protected repo prefixes from AGENT_TASK_PACK, or () if unavailable.

    Fails open on a missing or broken pack so the hook never crashes and still enforces
    lab control-file protection even when no pack is active.
    """
    pack_dir = env.get("AGENT_TASK_PACK")
    if not pack_dir:
        return ()
    try:
        return load(pack_dir).protected_prefixes()
    except (TaskPackError, OSError):
        return ()


def _matches_prefix(rel_posix, prefix):
    entry = prefix.replace("\\", "/")
    while entry.startswith("./"):
        entry = entry[2:]
    entry = entry.rstrip("/")
    return bool(entry) and (rel_posix == entry or rel_posix.startswith(entry + "/"))


def is_protected(path, cwd=None, env=os.environ):
    try:
        resolved = (Path(cwd or ROOT) / path).resolve()
    except OSError:
        return False
    prefixes = _repo_protected(env)
    if prefixes:
        repo = Path(env.get("AGENT_REPO") or DEFAULT_REPO)
        try:
            in_repo = resolved.relative_to(repo.resolve()).as_posix()
        except (ValueError, OSError):
            in_repo = None
        if in_repo is not None and any(_matches_prefix(in_repo, p) for p in prefixes):
            return True
    try:
        rel = resolved.relative_to(ROOT)
    except ValueError:
        return False
    return bool(rel.parts) and rel.parts[0] in PROTECTED


LONG_WAIT = ("A shell call may not block longer than ~45 s: start long work with `python3 wrapper/job.py start NAME -- <cmd>` "
             "(detached, survives the segment), write progress.md, then `python3 wrapper/job.py wait <name>` once (no sleep, no polling).")


def long_wait(command):
    for n in re.findall(r"\bsleep\s+(\d+)", command):
        if int(n) > 45:
            return True
    if re.search(r"\buntil\b|\bwhile\s+(true|:|\[)", command) and "sleep" in command:
        return True
    return any(int(n) > 60 for n in re.findall(r"\btimeout\s+(\d+)", command))


# Secret-manager CLIs, the router's data folder, mounted secrets and paid-provider settings.
SECRET_ACCESS = (r"\b(doppler|sops)\b|\bvault\s+(read|kv)\b|\bop\s+(read|item|run)\b|\bsecretsmanager\b|"
                 r"\bgcloud\s+secrets\b|\.omniroute|/run/secrets|OPENROUTER")


def bash_violation(command, cwd=None, env=os.environ):
    if re.search(SECRET_ACCESS, command):
        return "no secrets store, no router database, no paid providers: this job uses the gate and free models only"
    if re.search(r"\bgit\s+push\b", command):
        return "git push is not allowed"
    if long_wait(command):
        return LONG_WAIT
    for segment in re.split(r"&&|\|\||;|\n", command):
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        touched = [t for t in tokens if t and not t.startswith("-") and is_protected(t.lstrip("<>"), cwd, env)]
        targets = re.findall(r">>?\s*([^\s&|;]+)", segment)
        if any(is_protected(t.strip("'\""), cwd, env) for t in targets):
            return "redirecting output into a protected path"
        if touched and SH_WRITE.search(segment):
            return "modifying a protected path"
        if re.search(r"python", segment) and PY_WRITE.search(segment) and any(
                re.search(rf"(^|[\s/'\"]){re.escape(p)}/", segment) for p in PROTECTED if "." not in p):
            return "inline Python writing into a protected path"
    return None


def _limit_status(env, now=time.time):
    """Return (kind, reason) when a deadline or call budget is reached, else None."""
    deadline = float(env.get("AGENT_DEADLINE") or 0)
    if deadline and now() > deadline:
        return "deadline", "the run deadline has passed"
    state, limit = env.get("AGENT_STATE_DIR"), int(env.get("AGENT_MAX_CALLS") or 0)
    if state and limit:
        Path(state).mkdir(parents=True, exist_ok=True)
        with open(Path(state) / "calls", "a+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.seek(0)
            count = int(handle.read().strip() or 0) + 1
            handle.seek(0)
            handle.truncate()
            handle.write(str(count))
        if count > limit:
            return "budget", f"the tool-call budget for this segment ({limit}) is used"
    reserve = float(env.get("AGENT_SEGMENT_DEADLINE") or 0)
    if reserve and now() > reserve:
        return "reserve", "this segment is in its reserve window"
    return None


def over_limit(env, now=time.time):
    status = _limit_status(env, now)
    return status[1] if status else None


def _resolved_target(path, cwd):
    if not path:
        return None
    try:
        return (Path(cwd or ROOT) / path).resolve()
    except (OSError, ValueError):
        return None


def _has_unsafe_shell_syntax(command):
    if any(bad in command for bad in ("\n", "\r", "`", "$(", "$'", "<(", ">(")):
        return True
    in_single = in_double = escaped = False
    for ch in command:
        if escaped:
            escaped = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if ch == "'":
            in_single = True
        elif ch == '"':
            in_double = True
        elif ch == "\\" or ch in ";&|<>()":
            return True
    return in_single or in_double or escaped


def _allowed_reserve_bash(command, cwd):
    """Allow only a single `python3 ROOT/pod/ledger.py add|set|reconcile ...` targeting ROOT/ledger.jsonl."""
    if not isinstance(command, str) or not command.strip() or _has_unsafe_shell_syntax(command):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if len(tokens) < 3 or tokens[0] != "python3" or tokens[2] not in {"add", "set", "reconcile"}:
        return False
    if _resolved_target(tokens[1], cwd) != LEDGER_SCRIPT.resolve():
        return False
    file_targets, i = [], 3
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--file":
            if i + 1 >= len(tokens):
                return False
            file_targets.append(tokens[i + 1])
            i += 2
        elif tok.startswith("--file="):
            file_targets.append(tok.split("=", 1)[1])
            i += 1
        elif tok.startswith("--f"):
            return False
        else:
            i += 1
    return len(file_targets) == 1 and _resolved_target(file_targets[0], cwd) == LEDGER.resolve()


def _allowed_in_reserve(tool, args, cwd, target):
    if target is not None:
        if tool in {"Read", "Write", "Edit"} and target == REPORT.resolve():
            return True
        if tool == "Read" and target in {RESULTS.resolve(), LEDGER.resolve()}:
            return True
    if tool == "Bash":
        return _allowed_reserve_bash(args.get("command", ""), cwd)
    return False


def decide(payload, env=os.environ, now=time.time):
    """Returns None to allow, or a message to block with."""
    tool, args, cwd = payload.get("tool_name", ""), payload.get("tool_input") or {}, payload.get("cwd")
    if HIDDEN in json.dumps(args):
        return f"{HIDDEN} holds reference solutions and is off limits"
    path = args.get("file_path") or args.get("notebook_path") or ""
    if tool in WRITE_TOOLS and is_protected(path, cwd, env):
        return f"{path} is protected (graders, fixtures, wrapper and spec files are read-only for you)"
    if tool == "Bash":
        reason = bash_violation(args.get("command", ""), cwd, env)
        if reason:
            return f"blocked: {reason}"
    limit = _limit_status(env, now)
    if limit:
        kind, over = limit
        target = _resolved_target(path, cwd)
        if tool in WRITE_TOOLS | {"Read"} and target == PROGRESS.resolve():
            return None
        if kind == "reserve" and _allowed_in_reserve(tool, args, cwd, target):
            return None
        if kind == "reserve":
            return (f"Stop: {over}. Only progress.md, REPORT.md, reading results.jsonl and ledger.jsonl, and "
                    "pod/ledger.py are allowed now. Wrap up and update progress.md (STATUS line, what is done, "
                    "what is next), then end your turn.")
        return (f"Stop: {over}. Only progress.md can still be read or written. Update it now (STATUS line, what is "
                "done, what is next), then end your turn.")
    return None


def main():
    try:
        message = decide(json.load(sys.stdin))
    except (ValueError, OSError) as error:
        print(f"hook could not read its input ({type(error).__name__}); allowing", file=sys.stderr)
        return 0
    if message:
        print(message, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
