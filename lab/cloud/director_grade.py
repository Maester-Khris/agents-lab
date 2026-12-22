"""Pick one patch from the log and grade it."""
from __future__ import annotations

import hashlib
from pathlib import Path

from runlog import FINAL, Conflict, MemoryStore
from verifier import VerifierError

def select_patch(events: list[dict]) -> dict | None:
    """Return the response dict of the winning launch, or None if no eligible patch."""
    # Collect dev-passed patch hashes
    dev_passed = set()
    for e in events:
        if (e.get("node") == "verifier-dev" and e.get("kind") == "tool"
                and e.get("state") == "done" and e.get("response", {}).get("passed") is True):
            dev_passed.add(e["step"])

    # Find eligible launches
    eligible = []
    for e in events:
        if (e.get("node") == "director" and e.get("kind") == "launch"
                and e.get("state") == "done"):
            resp = e.get("response", {})
            patch_bytes = resp.get("patch_bytes", 0)
            if patch_bytes > 0:
                eligible.append((e["step"], resp))

    if not eligible:
        return None

    # Sort: dev-passed first, then by step (lane order)
    def sort_key(item):
        step, resp = item
        sha = resp.get("patch_sha256")
        return (0 if sha in dev_passed else 1, step)

    eligible.sort(key=sort_key)
    return eligible[0][1]

def grade_run(store: MemoryStore, run_id: str, verifier, *, fence: int, capped: bool = False) -> str:
    """Grade the selected patch and set the run status."""
    run = store.get(run_id)
    if run["status"] in FINAL:
        return run["status"]

    events = store.events(run_id)
    patch_resp = select_patch(events)

    if patch_resp is None:
        status = "out_of_budget" if capped else "failed"
        store.set_status(run_id, status, fence=fence)
        return status

    patch_path = patch_resp.get("patch_path")
    expected_sha = patch_resp.get("patch_sha256")

    if not patch_path or not expected_sha:
        status = "error"
        store.set_status(run_id, status, fence=fence)
        return status

    try:
        patch_bytes = Path(patch_path).read_bytes()
    except OSError:
        status = "error"
        store.set_status(run_id, status, fence=fence)
        return status

    actual_sha = hashlib.sha256(patch_bytes).hexdigest()
    if actual_sha != expected_sha:
        status = "error"
        store.set_status(run_id, status, fence=fence)
        return status

    try:
        result = verifier.final(patch_bytes)
    except (VerifierError, Conflict):
        status = "error"
        store.set_status(run_id, status, fence=fence)
        return status

    status = "passed" if result == "pass" else "failed"
    store.set_status(run_id, status, fence=fence)
    return status
