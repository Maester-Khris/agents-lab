"""Restore a lane's workspace from its run log on resume."""
from __future__ import annotations

import hashlib
from pathlib import Path

from contract import LaneSpec, lane_node
from researcher_common import InfraFailure
from workspace import WorkspaceError

class ResumeFailed(Exception):
    """The lane cannot be resumed because its last snapshot is unavailable."""

def restore_workspace(spec: LaneSpec) -> None:
    events = spec.store.events(spec.run_id)
    lane = lane_node(spec.lane_id)
    tool_events = [
        e for e in events
        if e["node"] == lane and e["kind"] == "tool" and e["state"] == "done"
    ]
    tool_events.sort(key=lambda e: e["step"])

    # Step 1: find first successful clone
    clone_step = None
    for ev in tool_events:
        resp = ev["response"]
        if resp.get("tool") == "clone" and resp.get("ok") is True:
            clone_step = ev["step"]
            break
    if clone_step is None:
        return

    # Step 2: find latest event after clone with workspace_sha not None
    candidate = None
    for ev in tool_events:
        if ev["step"] <= clone_step:
            continue
        resp = ev["response"]
        sha = resp.get("workspace_sha")
        # A submit changes no file, and its patch may leave some out: the last write or run holds the whole checkout.
        if sha is not None and resp.get("tool") != "submit":
            candidate = ev

    if candidate is None:
        try:
            spec.workspace.restore(b"")
        except (WorkspaceError, OSError) as err:
            raise InfraFailure("cannot restore clean base") from None
        return

    # Step 3: check for unavailable
    resp = candidate["response"]
    workspace_sha = resp.get("workspace_sha")
    if workspace_sha == "unavailable":
        raise ResumeFailed("last snapshot is unavailable")

    # Step 4: verify checkpoint patch
    step = candidate["step"]
    patch_path = spec.lane_root / "checkpoints" / f"step-{step}.patch"
    try:
        patch_bytes = patch_path.read_bytes()
    except OSError as err:
        raise InfraFailure(f"checkpoint step-{step}.patch missing") from None

    actual_sha = hashlib.sha256(patch_bytes).hexdigest()
    if actual_sha != workspace_sha:
        raise InfraFailure(f"checkpoint step-{step}.patch sha mismatch")

    # Step 5: compare current snapshot
    try:
        current = spec.workspace.snapshot()
        current_sha = hashlib.sha256(current).hexdigest()
        if current_sha == workspace_sha:
            return
    except (WorkspaceError, OSError):
        pass  # fall through to restore

    # Restore from checkpoint
    try:
        spec.workspace.restore(patch_bytes)
    except (WorkspaceError, OSError) as err:
        raise InfraFailure("cannot restore checkpoint") from None
