"""Import paths for the lab's own code."""
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LAB / "job" / "pod"), str(LAB / "host"), str(LAB / "job" / "wrapper")]
