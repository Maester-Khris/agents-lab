#!/usr/bin/env python3
"""Check remaining daily free OpenRouter request quota in OmniRoute's SQLite log."""

from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys


def used_today(db: Path, now: datetime) -> int:
    """Count free OpenRouter calls logged at or after UTC midnight of now."""
    utc_now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    midnight = utc_now.replace(hour=0, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")
    uri = f"{Path(db).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM call_logs "
            "WHERE timestamp >= ? "
            "AND coalesce(nullif(requested_model, ''), model) GLOB 'openrouter/*:free'",
            (midnight,),
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check daily free OpenRouter quota.")
    parser.add_argument("--need", type=int, required=True, help="Minimum requests needed.")
    parser.add_argument("--limit", type=int, default=1000, help="Daily free request limit.")
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("OMNIROUTE_DATA_DIR") or "~/.omniroute") / "storage.sqlite",
                        help="OmniRoute SQLite path (default: OMNIROUTE_DATA_DIR, else OmniRoute's own data folder).")
    args = parser.parse_args(argv)

    used = used_today(args.db.expanduser(), datetime.now(timezone.utc))
    left = args.limit - used
    if left < args.need:
        print(f"refusing: only {left} free requests left today, need {args.need}", file=sys.stderr)
        return 1
    print(f"quota ok: {left} free requests left today, need {args.need}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
