"""Import paths for the lab's own code."""
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LAB / "job" / "pod"), str(LAB / "host"), str(LAB / "job" / "wrapper"), str(LAB / "cloud")]


import pytest

_PACK_GLOBALS = ("PACK", "LANES", "NAMESPACE", "MAX_RUNNER_REQUESTS", "MAX_CALLS_PER_RUN", "RUN_MINUTES",
                 "STATE_DIR", "COUNTER_FILE", "MASTER", "EXTRA", "PROMPT", "REVIEW_PROMPT")


def make_pack(root, lanes=("alpha", "beta")):
    import json
    root.mkdir(parents=True, exist_ok=True)
    (root / "task.json").write_text(json.dumps({
        "name": "demo", "goal": "Make the demo service faster.", "repo": {"path": "repo"},
        "protected": ["tests/"],
        "check": {"final": {"command": "python hidden/bench.py", "metric": "p95_ms", "direction": "down"}},
        "lanes": [{"name": n, "brief": f"Brief for the {n} lane."} for n in lanes],
    }))
    (root / "repo").mkdir(exist_ok=True)
    (root / "context.md").write_text("visible context")
    (root / "hidden").mkdir(exist_ok=True)
    (root / "hidden" / "bench.py").write_text("HIDDEN FINAL CHECK")
    return root


@pytest.fixture
def lab_pack(tmp_path, monkeypatch):
    """Load a two-lane task pack into the director; every global it sets is restored after the test."""
    import director
    for name in _PACK_GLOBALS:
        monkeypatch.setattr(director, name, getattr(director, name), raising=False)
    root = make_pack(tmp_path / "taskpack")
    director.use_pack(root, state_dir=tmp_path / "state")
    return root
