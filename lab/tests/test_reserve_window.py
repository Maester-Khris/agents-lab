"""The end of a segment is for writing up: the agent can read its results and save its report and ledger, nothing else."""
import sys

import pytest

from conftest import LAB

sys.path.insert(0, str(LAB / "job/wrapper"))
import hook  # noqa: E402
import run  # noqa: E402

ROOT = hook.ROOT
LEDGER = f"python3 {ROOT}/pod/ledger.py set --file {ROOT}/ledger.jsonl --id D1-1 --status refuted"


def decide(tool, env=None, **args):
    env = env or {"AGENT_SEGMENT_DEADLINE": "1"}
    return hook.decide({"tool_name": tool, "tool_input": args, "cwd": str(ROOT)}, env=env, now=lambda: 2.0)


@pytest.mark.parametrize("tool, name", [
    ("Read", "progress.md"), ("Write", "progress.md"), ("Read", "REPORT.md"), ("Write", "REPORT.md"),
    ("Edit", "REPORT.md"), ("Read", "results.jsonl"), ("Read", "ledger.jsonl"),
])
def test_writing_up_is_allowed(tool, name):
    assert decide(tool, file_path=str(ROOT / name)) is None


@pytest.mark.parametrize("tool, name", [
    ("Write", "results.jsonl"), ("Write", "ledger.jsonl"), ("Write", "bench.py"), ("Read", "bench.py"),
    ("Write", "wrapper/run.py"), ("Read", "/work/repo/app.py"),
])
def test_other_files_stay_blocked(tool, name):
    assert decide(tool, file_path=name if name.startswith("/") else str(ROOT / name))


@pytest.mark.parametrize("command", [
    LEDGER,
    LEDGER + ' --result "p95 fell; see results (5 trials) & notes" --sample-n 40 --draws 3',
    f"python3 pod/ledger.py add --file ledger.jsonl --json '{{\"id\": \"a|b\"}}'",
])
def test_the_ledger_tool_is_allowed(command):
    assert decide("Bash", command=command) is None


@pytest.mark.parametrize("command", [
    "ls", "cat results.jsonl", "python3 bench.py",
    LEDGER + " && python3 bench.py", LEDGER + "; ls", LEDGER + " | tee x", LEDGER + " > x", LEDGER + " & ls",
    LEDGER + "\nls", LEDGER + ' --result "$(ls)"', LEDGER + ' --result "`ls`"', LEDGER + " <(ls)",
    LEDGER + " --result $'\\'' ; ls #'",  # bash ends this string where a plain quote tracker does not
    f"python3 {ROOT}/pod/ledger.py set --file {ROOT}/progress.md --id x",
    f"python3 {ROOT}/pod/ledger.py set --file {ROOT}/ledger.jsonl --file /tmp/x --id x",
    f"python3 {ROOT}/pod/ledger.py set --file {ROOT}/ledger.jsonl --fil=/tmp/x --id x",
    "python3 /tmp/ledger.py set --file ledger.jsonl --id x",
])
def test_nothing_else_runs_through_the_window(command):
    assert decide("Bash", command=command)


@pytest.mark.parametrize("env", [{"AGENT_DEADLINE": "1"}])
def test_after_the_run_deadline_only_progress_is_left(env):
    assert decide("Read", env=env, file_path=str(ROOT / "results.jsonl"))
    assert decide("Bash", env=env, command=LEDGER)
    assert decide("Write", env=env, file_path=str(ROOT / "progress.md")) is None


@pytest.mark.parametrize("limit, reserve", [(2700, 300), (1500, 300), (900, 180), (300, 60)])
def test_the_reserve_is_five_minutes_or_a_fifth_of_a_short_segment(limit, reserve):
    assert run.reserve_s(limit) == reserve


def test_the_agents_are_told_what_the_window_allows():
    for rel in ("pod/rules.md", "wrapper/run.py"):
        text = (LAB / "job" / rel).read_text()
        assert "5 minutes allow only progress.md" not in text and "only progress.md works then" not in text, rel
        assert "REPORT.md" in text
