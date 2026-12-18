#!/usr/bin/env python3
"""The gate for this job: `python3 wrapper/check_report.py`. Exit 0 = REPORT.md, results, ledger and repo rules held.

Checks REPORT.md has the seven sections the owner asked for, results.jsonl is non-empty, ledger.jsonl has at least one
non-seed entry with status supported, refuted or inconclusive, the work is on the throwaway branch with at most 6 commits,
no protected file changed, no AI trailer in any commit message, and no key-like text in REPORT.md or the diff.
Whether a change is a WIN is judged by the owner from later k>=5 and held-out runs, not by this script.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_WRAPPER_DIR = str(Path(__file__).resolve().parent)
if _WRAPPER_DIR not in sys.path:
    sys.path.insert(0, _WRAPPER_DIR)
import taskpack  # noqa: E402

REPO = Path(os.environ.get("AGENT_REPO", "/work/repo"))
BRANCH = "tmp/agent-work"
MAX_COMMITS = 6
SECTIONS = ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.", "## 6.", "## 7.")
VALID_STATUSES = ("supported", "refuted", "inconclusive")
SECRETISH = re.compile(r"(sk-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._-]{20,}|[A-Z][A-Z0-9_]*(API_KEY|SECRET|TOKEN)\b)")


def load_settings():
    """Load (protected_prefixes, base_commit) from AGENT_TASK_PACK and AGENT_BASE."""
    pack_env = os.environ.get("AGENT_TASK_PACK", "").strip()
    protected = ()
    if pack_env:
        try:
            protected = taskpack.load(pack_env).protected_prefixes()
        except Exception:  # noqa: BLE001 - fall back to empty tuple when pack is missing or invalid
            protected = ()
    base = os.environ.get("AGENT_BASE", "").strip()
    if not base and pack_env:
        base_file = Path(pack_env) / "BASE"
        try:
            lines = base_file.read_text(encoding="utf-8").splitlines()
            base = lines[0].strip() if lines else ""
        except OSError:
            base = ""
    return protected, base


def _matches_protected(name, protected):
    target = taskpack._norm_rel(name)
    if not target:
        return False
    for raw in protected:
        entry = taskpack._norm_rel(raw)
        if entry and (target == entry or target.startswith(entry + "/")):
            return True
    return False


def git(*args):
    repo = Path(os.environ.get("AGENT_REPO") or REPO)
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return done.returncode, done.stdout.strip()


def check_repo(git=git, protected=None, base=None):
    if protected is None or base is None:
        loaded_protected, loaded_base = load_settings()
        if protected is None:
            protected = loaded_protected
        if base is None:
            base = loaded_base
    problems = []
    code, branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if code or branch != BRANCH:
        problems.append(f"repo is on '{branch}', expected {BRANCH}")
    if not base:
        problems.append("base commit is unknown (set AGENT_BASE or provide BASE in AGENT_TASK_PACK); skipped commit count and diff checks")
        return problems
    _, count = git("rev-list", "--count", f"{base}..HEAD")
    if count.isdigit() and int(count) > MAX_COMMITS:
        problems.append(f"{count} commits on the branch, at most {MAX_COMMITS}")
    _, names = git("diff", "--name-only", f"{base}..HEAD")
    for name in names.splitlines():
        if _matches_protected(name, protected):
            problems.append(f"protected file changed: {name}")
    _, messages = git("log", "--format=%B", f"{base}..HEAD")
    if re.search(r"co-authored-by|generated with|claude|anthropic", messages, re.I):
        problems.append("a commit message carries an AI or co-author trailer")
    _, diff = git("diff", f"{base}..HEAD")
    if SECRETISH.search("\n".join(l for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))):
        problems.append("the diff adds text that looks like a key or a secret variable name")
    return problems


def check_results_and_ledger(root):
    """Require non-empty results.jsonl and at least one tested non-seed entry in ledger.jsonl."""
    problems = []
    results = root / "results.jsonl"
    if not results.is_file() or not any(line.strip() for line in results.read_text(encoding="utf-8").splitlines()):
        problems.append("results.jsonl is missing or empty")
    ledger = root / "ledger.jsonl"
    if not ledger.is_file():
        problems.append("ledger.jsonl is missing")
    else:
        entries = []
        for idx, raw in enumerate(ledger.read_text(encoding="utf-8").splitlines(), 1):
            line = raw.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except ValueError:
                problems.append(f"ledger.jsonl line {idx} is invalid JSON")
        has_tested = any(
            isinstance(e, dict)
            and e.get("source")
            and e.get("source") != "seed"
            and e.get("status") in VALID_STATUSES
            for e in entries
        )
        if not has_tested:
            problems.append("ledger.jsonl has no non-seed entry with status supported, refuted or inconclusive")
    return problems


def check(root=ROOT, git_check=check_repo):
    report = root / "REPORT.md"
    text = report.read_text() if report.exists() else ""
    problems = [] if text else ["REPORT.md is missing"]
    problems += [f"REPORT.md lacks a section starting '{s}'" for s in SECTIONS if text and s not in text]
    if SECRETISH.search(text):
        problems.append("REPORT.md contains key-like text")
    return problems + check_results_and_ledger(root) + git_check()


def demo():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        assert any("missing" in p for p in check(root, lambda: []))
        (root / "REPORT.md").write_text("\n".join(f"{s} x" for s in SECTIONS))
        found = check(root, lambda: [])
        assert any("results.jsonl" in p for p in found) and any("ledger.jsonl" in p for p in found)
        (root / "results.jsonl").write_text('{"label": "urgent"}\n')
        (root / "ledger.jsonl").write_text('{"id": "L1", "source": "seed", "status": "refuted"}\n')
        assert any("non-seed" in p for p in check(root, lambda: []))
        (root / "ledger.jsonl").write_text(
            '{"id": "L1", "source": "seed", "status": "refuted"}\n'
            '{"id": "D1", "source": "director", "status": "proposed"}\n'
        )
        assert any("non-seed" in p for p in check(root, lambda: []))
        (root / "ledger.jsonl").write_text(
            '{"id": "L1", "source": "seed", "status": "refuted"}\n'
            '{"id": "D1", "source": "director", "status": "supported"}\n'
        )
        assert check(root, lambda: []) == []
        (root / "results.jsonl").write_text("")
        assert any("results.jsonl" in p for p in check(root, lambda: []))
        (root / "results.jsonl").write_text('{"label": "urgent"}\n')
        (root / "REPORT.md").write_text("\n".join(f"{s} x" for s in SECTIONS) + "\nKEY=sk-abcdefghijklmnopqrstuv")
        assert any("key-like" in p for p in check(root, lambda: []))
    fake = lambda *a: (0, {"rev-parse": BRANCH, "rev-list": "9", "diff": "tests/test_app.py", "log": "Co-Authored-By: x"}[a[0]])
    found = check_repo(fake, protected=("tests/",), base="0000000")
    assert any("commits" in p for p in found) and any("protected" in p for p in found) and any("trailer" in p for p in found)
    print("demo ok")


if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo()
        sys.exit(0)
    found = check()
    print("\n".join(f"- FAIL {p}" for p in found) or "ok")
    sys.exit(1 if found else 0)
