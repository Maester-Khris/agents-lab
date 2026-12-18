#!/usr/bin/env python3
"""One run configuration for the research lab.

Usage:
  run_config.py render  # write job/pod/RUN.md from job/run.json
  run_config.py check   # exit 1 and print every problem if files disagree
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_JSON = ROOT / "job" / "run.json"
RUN_MD = ROOT / "job" / "pod" / "RUN.md"
EVAL_ENV = ROOT / "job" / "pod" / "eval-env.sh"
REQUIRED = [
    "system_model",
    "simulator_model",
    "agent_model",
    "agent_model_questions",
    "host_pin",
    "floor",
    "loop",
    "segment_min",
    "max_calls",
    "max_rows_per_hour",
]
ENV_MAP = [
    ("SYSTEM_MODEL", "system_model"),
    ("SIMULATOR_MODEL", "simulator_model"),
    ("EVAL_SYSTEM_HOST_PIN", "host_pin"),
]


def _rel(path):
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _report(problems):
    for problem in problems:
        print(problem, file=sys.stderr)


def _load_config(problems):
    try:
        text = RUN_JSON.read_text()
    except FileNotFoundError:
        problems.append(f"{_rel(RUN_JSON)}: missing")
        return {}
    except OSError as exc:
        problems.append(f"{_rel(RUN_JSON)}: cannot read ({exc})")
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        problems.append(f"{_rel(RUN_JSON)}: invalid JSON ({exc})")
        return {}
    if not isinstance(data, dict):
        problems.append(f"{_rel(RUN_JSON)}: expected a JSON object")
        return {}
    for key in REQUIRED:
        if key not in data:
            problems.append(f"{_rel(RUN_JSON)}: missing key '{key}'")
    return data


def _render_text(config):
    lines = [
        "# Run configuration",
        "",
        "This file (`/job/pod/RUN.md`) overrides any other text. If any other file",
        "names a different model, floor, host pin, loop setting or limit, this file",
        "wins.",
        "",
    ]
    for key in REQUIRED:
        lines.append(f"- {key}: {config[key]}")
    lines.append("")
    loop = config.get("loop", "")
    lines.append(f"Replay must use `--loop {loop}`, matching the `loop` value above (`{loop}`).")
    lines.append(
        "The floor file was made with the loop off. With `--loop on`, run the unchanged classifier with "
        "`--loop on` too (no `--variant`) and compare against that, not against the floor."
    )
    lines.append("")
    return "\n".join(lines)


def _eval_env_defaults(text):
    defaults = {}
    for var, _key in ENV_MAP:
        match = re.search(rf"^\s*(?:export\s+)?{var}=(.*)$", text, re.MULTILINE)
        if not match:
            defaults[var] = None
            continue
        raw = match.group(1).strip()
        quoted = re.search(r'"([^"]*)"', raw)
        if quoted:
            value = quoted.group(1)
        else:
            value = raw.split()[0].strip("'") if raw.split() else ""
        default_match = re.match(rf"\$\{{{var}:-(.*)\}}$", value)
        if default_match:
            value = default_match.group(1)
        defaults[var] = value
    return defaults


def _text_files():
    files = [
        ROOT / "job" / "SPEC.md",
        ROOT / "job" / "START.md",
        ROOT / "job" / "pod" / "rules.md",
    ]
    lanes = ROOT / "job" / "pod" / "lanes"
    if lanes.is_dir():
        files.extend(sorted(lanes.glob("*.md")))
    return files


def do_render():
    problems = []
    config = _load_config(problems)
    if problems:
        _report(problems)
        return 1
    RUN_MD.parent.mkdir(parents=True, exist_ok=True)
    RUN_MD.write_text(_render_text(config))
    return 0


def do_check():
    problems = []
    config = _load_config(problems)

    if EVAL_ENV.is_file():
        defaults = _eval_env_defaults(EVAL_ENV.read_text())
        for var, key in ENV_MAP:
            if key not in config:
                continue
            actual = defaults.get(var)
            expected = str(config[key])
            if actual != expected:
                problems.append(
                    f"{_rel(EVAL_ENV)}: {var} default '{actual}' differs from "
                    f"run.json {key} '{expected}'"
                )
    else:
        problems.append(f"{_rel(EVAL_ENV)}: missing")

    floor = str(config["floor"]) if "floor" in config else None
    for path in _text_files():
        if not path.is_file():
            continue
        text = path.read_text()
        rel = _rel(path)
        if "nemotron-3-ultra" in text.lower():
            problems.append(f"{rel}: mentions nemotron-3-ultra")
        if floor is not None:
            for mention in sorted(set(re.findall(r"floor-[A-Za-z0-9._-]+\.jsonl", text))):
                if mention == floor:
                    continue
                problems.append(
                    f"{rel}: mentions {mention} but run.json floor is {floor}"
                )

    if not RUN_MD.is_file():
        problems.append(f"{_rel(RUN_MD)}: missing (run render)")
    elif all(key in config for key in REQUIRED):
        if RUN_MD.read_text() != _render_text(config):
            problems.append(f"{_rel(RUN_MD)}: differs from run.json (stale RUN.md; run render)")

    if problems:
        _report(problems)
        return 1
    return 0


def main(argv):
    if len(argv) != 2 or argv[1] not in ("check", "render"):
        print("usage: run_config.py check|render", file=sys.stderr)
        return 2
    if argv[1] == "render":
        return do_render()
    return do_check()

if __name__ == "__main__":
    sys.exit(main(sys.argv))
