#!/usr/bin/env python3
"""One run configuration for the research lab.

Usage:
  run_config.py render            # write job/pod/RUN.md from job/run.json
  run_config.py check [--pack DIR] # exit 1 and print every problem if files disagree
  run_config.py stage PACK_DIR    # copy mountable pack files into job/ref/pack
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_JSON = ROOT / "job" / "run.json"
RUN_MD = ROOT / "job" / "pod" / "RUN.md"
STAGED_PACK = ROOT / "job" / "ref" / "pack"
WRAPPER_DIR = Path(__file__).resolve().parent.parent / "job" / "wrapper"

REQUIRED_STRINGS = ("agent_model",)
REQUIRED_INTS = ("segment_min", "max_calls", "max_rows_per_hour")
REQUIRED = REQUIRED_STRINGS + REQUIRED_INTS


def _rel(path):
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _report(problems):
    for problem in problems:
        print(problem, file=sys.stderr)


def _is_valid_int(value):
    # bool is a subclass of int in Python, so reject it explicitly.
    return not isinstance(value, bool) and isinstance(value, int) and value >= 1


def _load_config(problems):
    try:
        text = RUN_JSON.read_text()
    except FileNotFoundError:
        problems.append(f"{_rel(RUN_JSON)}: missing")
        return None
    except OSError as exc:
        problems.append(f"{_rel(RUN_JSON)}: cannot read ({exc})")
        return None
    try:
        data = json.loads(text)
    except ValueError as exc:
        problems.append(f"{_rel(RUN_JSON)}: invalid JSON ({exc})")
        return None
    if not isinstance(data, dict):
        problems.append(f"{_rel(RUN_JSON)}: expected a JSON object")
        return None

    valid = True
    for key in REQUIRED_STRINGS:
        if key not in data:
            problems.append(f"{_rel(RUN_JSON)}: missing key '{key}'")
            valid = False
        elif not isinstance(data[key], str) or not data[key].strip():
            problems.append(f"{_rel(RUN_JSON)}: '{key}' must be a non-empty string")
            valid = False

    for key in REQUIRED_INTS:
        if key not in data:
            problems.append(f"{_rel(RUN_JSON)}: missing key '{key}'")
            valid = False
        elif not _is_valid_int(data[key]):
            problems.append(f"{_rel(RUN_JSON)}: '{key}' must be an integer >= 1")
            valid = False

    if "agent_models" in data:
        models = data["agent_models"]
        if not isinstance(models, dict):
            problems.append(f"{_rel(RUN_JSON)}: 'agent_models' must be an object")
            valid = False
        else:
            for lane, model in models.items():
                if not isinstance(lane, str) or not lane.strip():
                    problems.append(f"{_rel(RUN_JSON)}: 'agent_models' lane name must be a non-empty string")
                    valid = False
                elif not isinstance(model, str) or not model.strip():
                    problems.append(f"{_rel(RUN_JSON)}: 'agent_models[{lane}]' must be a non-empty string")
                    valid = False

    return data if valid else None


def _render_text(config):
    lines = [
        "# Run configuration",
        "",
        "This file (`/job/pod/RUN.md`) overrides any other text about models and limits.",
        "",
    ]
    for key in REQUIRED:
        lines.append(f"- {key}: {config[key]}")
    for lane, model in sorted(config.get("agent_models", {}).items()):
        lines.append(f"- agent_model[{lane}]: {model}")
    lines.append("")
    return "\n".join(lines)


def _load_pack(pack_dir):
    if str(WRAPPER_DIR) not in sys.path:
        sys.path.insert(0, str(WRAPPER_DIR))
    import taskpack
    return taskpack.load(pack_dir)


def do_render():
    problems = []
    config = _load_config(problems)
    if problems or config is None:
        _report(problems)
        return 1
    RUN_MD.parent.mkdir(parents=True, exist_ok=True)
    RUN_MD.write_text(_render_text(config))
    return 0


def do_check(pack_dir=None):
    problems = []
    config = _load_config(problems)

    if not RUN_MD.is_file():
        problems.append(f"{_rel(RUN_MD)}: missing (run render)")
    elif config is not None and RUN_MD.read_text() != _render_text(config):
        problems.append(f"{_rel(RUN_MD)}: differs from run.json (stale RUN.md; run render)")

    if pack_dir is not None:
        try:
            pack = _load_pack(pack_dir)
        except Exception as exc:
            problems.append(f"pack '{pack_dir}': {exc}")
        else:
            if config is not None:
                valid_lanes = {lane.name for lane in pack.lanes}
                for lane in sorted(config.get("agent_models", {})):
                    if lane not in valid_lanes:
                        problems.append(
                            f"{_rel(RUN_JSON)}: agent_models lane '{lane}' is not in pack lanes"
                        )

    if problems:
        _report(problems)
        return 1
    return 0


def do_stage(pack_dir):
    try:
        pack = _load_pack(pack_dir)
    except Exception as exc:
        print(f"stage: cannot load pack '{pack_dir}': {exc}", file=sys.stderr)
        return 1

    # Refuse symlinked stage directory so host files cannot be overwritten or leaked.
    if STAGED_PACK.is_symlink():
        print(f"stage: refusing symlink at {_rel(STAGED_PACK)}", file=sys.stderr)
        return 1
    if STAGED_PACK.exists():
        shutil.rmtree(STAGED_PACK)
    STAGED_PACK.mkdir(parents=True, exist_ok=True)

    # pack.mountable_files() excludes hidden/ (final host-only checks) and symlinks.
    for src in pack.mountable_files():
        rel = src.relative_to(pack.root)
        dst = STAGED_PACK / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return 0


def main(argv):
    if len(argv) < 2:
        print("usage: run_config.py render | check [--pack DIR] | stage PACK_DIR", file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "render" and len(argv) == 2:
        return do_render()
    if cmd == "check":
        if len(argv) == 2:
            return do_check()
        if len(argv) == 4 and argv[2] == "--pack":
            return do_check(argv[3])
    if cmd == "stage" and len(argv) == 3:
        return do_stage(argv[2])
    print("usage: run_config.py render | check [--pack DIR] | stage PACK_DIR", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
