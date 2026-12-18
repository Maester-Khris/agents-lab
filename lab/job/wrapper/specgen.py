#!/usr/bin/env python3
"""Generate SPEC.md and START.md from a task pack and markdown templates."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from string import Template

_WRAPPER_DIR = str(Path(__file__).resolve().parent)
if _WRAPPER_DIR not in sys.path:
    sys.path.insert(0, _WRAPPER_DIR)
import taskpack  # noqa: E402


class SpecError(ValueError):
    """Raised when a template references an unknown or invalid field."""


def _fields(pack: taskpack.TaskPack) -> dict[str, str]:
    direction = pack.check_final.direction
    if direction == "down":
        direction_word = "lower"
    elif direction == "up":
        direction_word = "higher"
    else:
        raise SpecError(f"unsupported check.final.direction: {direction!r}")

    lanes = "\n".join(f"- **{lane.name}**: {lane.brief}" for lane in pack.lanes)
    protected = "\n".join(f"- `{p}`" for p in pack.protected) if pack.protected else "- none"
    if pack.check_dev is not None:
        dev_check = f"`{pack.check_dev.command}`"
        dev_command = pack.check_dev.command
    else:
        dev_check = "No dev check is provided: write and run your own tests."
        dev_command = "<write your own test command>"

    return {
        "name": pack.name,
        "goal": pack.goal,
        "lanes": lanes,
        "protected": protected,
        "dev_check": dev_check,
        "dev_command": dev_command,
        "metric": pack.check_final.metric,
        "direction_word": direction_word,
        "caps_minutes": str(pack.caps.minutes),
    }


def render(pack: taskpack.TaskPack, template_text: str) -> str:
    """Render a template string against the task pack using string.Template."""
    values = _fields(pack)
    try:
        return Template(template_text).substitute(values)
    except KeyError as exc:
        raise SpecError(f"unknown template field: {exc.args[0]}") from exc
    except ValueError as exc:
        raise SpecError(f"invalid template placeholder: {exc}") from exc


def render_files(pack: taskpack.TaskPack, templates_dir: str | Path, out_dir: str | Path) -> list[Path]:
    """Render SPEC.md and START.md from templates_dir into out_dir."""
    tdir = Path(templates_dir)
    odir = Path(out_dir)
    odir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in ("SPEC.md", "START.md"):
        template_text = (tdir / name).read_text(encoding="utf-8")
        dest = odir / name
        dest.write_text(render(pack, template_text), encoding="utf-8")
        written.append(dest)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="specgen.py")
    parser.add_argument("pack_dir")
    parser.add_argument("templates_dir")
    parser.add_argument("out_dir")
    args = parser.parse_args(argv)
    try:
        pack = taskpack.load(args.pack_dir)
        render_files(pack, args.templates_dir, args.out_dir)
    except (taskpack.TaskPackError, SpecError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
