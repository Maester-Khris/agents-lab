"""Paths for the lab's own code and the read-only repo checkout it replays against."""
import os
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent.parent
ROOT = LAB.parent
REPO = LAB / "start-repo"
os.environ["TRIAGE_REPO"] = str(REPO)
os.environ["TRIAGE_SUFFICIENCY"] = "off"
sys.path[:0] = [str(LAB / "job" / "pod"), str(LAB / "host"), str(REPO / "backend")]
