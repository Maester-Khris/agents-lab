#!/usr/bin/env python3
"""Append structured cross-lane findings to a JSONL file."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
from pathlib import Path


def add_finding(path: str | os.PathLike[str], finding: str, evidence: str, for_other: str) -> int:
    """Append one finding JSON line; refuse empty or whitespace-only findings with exit code 2."""
    if not finding or not finding.strip():
        print("finding must not be empty", file=sys.stderr)
        return 2

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": time.time(),
        "finding": finding,
        "evidence": evidence,
        "for_other": for_other,
    }
    payload = (json.dumps(entry) + "\n").encode("utf-8")

    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            view = memoryview(payload)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="finding.py")
    subparsers = parser.add_subparsers(dest="command", required=True)

    add_parser = subparsers.add_parser("add")
    add_parser.add_argument("--file", required=True)
    add_parser.add_argument("--finding", required=True)
    add_parser.add_argument("--evidence", default="")
    add_parser.add_argument("--try", dest="for_other", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "add":
        return add_finding(args.file, args.finding, args.evidence, args.for_other)
    return 2


if __name__ == "__main__":
    sys.exit(main())
