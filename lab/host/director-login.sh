#!/bin/sh
# Sign agy in once, inside the director's sandbox, so its login is stored in the director's own home and nowhere else.
set -eu
HOST_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
P="$(mktemp -d)"
exec python3 -c '
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import director
cmd = [*director.sandbox_prefix(Path(sys.argv[2]), director.DIRECTOR_HOME), "/opt/agy", "login"]
os.execvp(cmd[0], cmd)' "$HOST_DIR" "$P"
