#!/bin/sh
# Sign agy in once, inside the director's sandbox, so its login is stored in the director's own home and nowhere else.
cd "$(dirname "$0")" && P=$(mktemp -d) && exec ../../agy-triage-run3/venv/bin/python -c '
import os, sys
from pathlib import Path
import director
cmd = [*director.sandbox_prefix(Path(sys.argv[1]), director.DIRECTOR_HOME), "/opt/agy", "login"]
os.execvp(cmd[0], cmd)' "$P"
