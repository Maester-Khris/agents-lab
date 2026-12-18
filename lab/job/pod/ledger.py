"""JSONL hypothesis ledger shared across research runs."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

FIELDS = (
    "id",
    "source",
    "cause_class",
    "idea",
    "disproving_test",
    "status",
    "result",
    "led_to",
)

STATUSES = (
    "proposed",
    "running",
    "supported",
    "refuted",
    "inconclusive",
    "dropped",
)

MIN_EMERGENT_N = 40
MIN_DRAWS = 3


def _validate(entry: dict[str, Any]) -> None:
    if not isinstance(entry, dict):
        raise ValueError("ledger entry must be a dict")
    missing = [field for field in FIELDS if field not in entry]
    if missing:
        raise ValueError(f"missing required fields: {', '.join(missing)}")
    if entry["status"] not in STATUSES:
        raise ValueError(f"unknown status: {entry['status']!r}")


def _write(path: str | os.PathLike[str], entries: list[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _apply_upsert(entries: list[dict[str, Any]], entry: dict[str, Any]) -> None:
    _validate(entry)
    item = dict(entry)
    for idx, existing in enumerate(entries):
        if existing.get("id") == item["id"]:
            entries[idx] = item
            return
    entries.append(item)


def read(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Read all ledger entries from a JSONL file, returning [] if missing."""
    target = Path(path)
    if not target.exists():
        return []
    entries: list[dict[str, Any]] = []
    with target.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped:
                continue
            entries.append(json.loads(stripped))
    return entries


def upsert(path: str | os.PathLike[str], entry: dict[str, Any]) -> None:
    """Replace an entry with the same id in place, or append it atomically."""
    _validate(entry)
    entries = read(path)
    _apply_upsert(entries, entry)
    _write(path, entries)


def merge(
    master_path: str | os.PathLike[str],
    run_path: str | os.PathLike[str],
) -> None:
    """Upsert every entry from run_path into master_path."""
    run_entries = read(run_path)
    if not run_entries:
        return
    entries = read(master_path)
    for entry in run_entries:
        _apply_upsert(entries, entry)
    _write(master_path, entries)


def reconcile(path: str | os.PathLike[str]) -> list[str]:
    """Close every running entry as inconclusive; return their ids."""
    entries = read(path)
    changed: list[str] = []
    dirty = False
    for entry in entries:
        if entry.get("status") != "running":
            continue
        entry["status"] = "inconclusive"
        result = entry.get("result") or ""
        note = "left running when the run ended"
        entry["result"] = f"{result} {note}" if result else note
        changed.append(entry.get("id"))
        dirty = True
    if dirty:
        _write(path, entries)
    return changed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ledger.py")
    subparsers = parser.add_subparsers(dest="command", required=True)

    add_parser = subparsers.add_parser("add")
    add_parser.add_argument("--file", required=True)
    add_parser.add_argument("--json", required=True)

    set_parser = subparsers.add_parser("set")
    set_parser.add_argument("--file", required=True)
    set_parser.add_argument("--id", required=True)
    set_parser.add_argument("--status", choices=STATUSES, default=None)
    set_parser.add_argument("--result", default=None)
    set_parser.add_argument("--disproving-test", dest="disproving_test", default=None)
    set_parser.add_argument("--led-to", dest="led_to", default=None)
    set_parser.add_argument("--emergent-n", dest="emergent_n", type=int, default=None)
    set_parser.add_argument("--draws", type=int, default=None)

    reconcile_parser = subparsers.add_parser("reconcile")
    reconcile_parser.add_argument("--file", required=True)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "add":
        entry = json.loads(args.json)
        upsert(args.file, entry)
        return

    if args.command == "reconcile":
        reconcile(args.file)
        return

    if args.command == "set":
        entries = read(args.file)
        target = next((e for e in entries if e.get("id") == args.id), None)
        if target is None:
            print(f"unknown ledger id: {args.id}", file=sys.stderr)
            raise SystemExit(1)
        updated = dict(target)
        if args.status is not None:
            updated["status"] = args.status
        if args.result is not None:
            updated["result"] = args.result
        if args.disproving_test is not None:
            updated["disproving_test"] = args.disproving_test
        if args.led_to is not None:
            updated["led_to"] = args.led_to
        if args.emergent_n is not None:
            updated["emergent_n"] = args.emergent_n
        if args.draws is not None:
            updated["draws"] = args.draws
        if args.status in ("supported", "refuted"):
            emergent_n = updated.get("emergent_n")
            draws = updated.get("draws")
            if (
                not isinstance(emergent_n, int)
                or not isinstance(draws, int)
                or emergent_n < MIN_EMERGENT_N
                or draws < MIN_DRAWS
            ):
                updated["status"] = "inconclusive"
                result = updated.get("result") or ""
                note = "underpowered (needs >=40 emergency chats and >=3 draws)"
                updated["result"] = f"{result} {note}" if result else note
        upsert(args.file, updated)

if __name__ == "__main__":
    main()
