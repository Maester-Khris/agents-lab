"""Small helpers for the tests: git, and the local word list."""
import json
import os
import subprocess
from pathlib import Path

import pytest

WORDS_FILE = Path(os.environ.get("LAB_BANNED_WORDS") or Path(__file__).with_name("banned-words.local.json"))


def banned(group):
    """Words that must not appear in the code. They are kept in an untracked file; without it the check is skipped."""
    if not WORDS_FILE.is_file():
        pytest.skip(f"no local word list ({WORDS_FILE.name})")
    return json.loads(WORDS_FILE.read_text())[group]


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(repo), *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def make_repo(path, files=None):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    for name, body in (files or {"src/app.py": "print('v1')\n", "tests/test_app.py": "ok\n"}).items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(body)
    git(path, "add", "-A")
    git(path, "commit", "-qm", "base")
    return git(path, "rev-parse", "HEAD")
