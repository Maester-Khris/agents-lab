"""Resume: the checkout is put back to what the log says, or the lane says it cannot be."""
import hashlib
import shutil

import pytest

from researcher_common import InfraFailure
from researcher_helpers import NODE, make_spec
from researcher_restore import ResumeFailed, restore_workspace


def logged(spec, *calls):
    """Log done tool events (tool, ok, workspace_sha)."""
    for step, (tool, ok, sha) in enumerate(calls):
        spec.store.begin("r1", NODE, step, "tool", {"tool": tool, "args": {}})
        spec.store.finish("r1", NODE, step,
                          {"tool": tool, "ok": ok, "result": "", "error": None, "workspace_sha": sha})


def saved(spec, step, text="v2\n"):
    """Make a real checkpoint of an edited tree as step N; leaves the tree edited."""
    spec.workspace.clone()
    spec.workspace.write("src/app.py", text)
    patch = spec.workspace.snapshot()
    folder = spec.lane_root / "checkpoints"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"step-{step}.patch").write_bytes(patch)
    return hashlib.sha256(patch).hexdigest()


def read(spec):
    return (spec.lane_root / "repo" / "src" / "app.py").read_text()


CLONE = ("clone", True, None)


@pytest.mark.parametrize("calls", [(), (("clone", False, None),), (("write", False, "unavailable"),)])
def test_without_a_successful_clone_nothing_is_touched(tmp_path, calls):
    spec = make_spec(tmp_path)
    logged(spec, *calls)
    restore_workspace(spec)
    assert not (spec.lane_root / "repo").exists()


def test_clone_alone_gives_a_clean_base(tmp_path):
    spec = make_spec(tmp_path)
    spec.workspace.clone()
    spec.workspace.write("src/app.py", "dirty\n")
    logged(spec, CLONE, ("read", True, None))
    restore_workspace(spec)
    assert read(spec) == "print('v1')\n"


def test_a_refused_write_before_clone_does_not_count(tmp_path):
    spec = make_spec(tmp_path)
    logged(spec, ("write", False, "unavailable"), CLONE)
    restore_workspace(spec)
    assert read(spec) == "print('v1')\n"


def test_a_matching_checkout_is_left_alone(tmp_path):
    spec = make_spec(tmp_path)
    sha = saved(spec, 1)
    logged(spec, CLONE, ("write", True, sha))
    (spec.lane_root / "repo" / "kept.pyc").write_text("ignored")
    (spec.lane_root / "git" / "info" / "exclude").write_text("*.pyc\n")
    restore_workspace(spec)
    assert (spec.lane_root / "repo" / "kept.pyc").exists() and read(spec) == "v2\n"


@pytest.mark.parametrize("damage", ["edited", "nested", "gone"])
def test_a_different_checkout_goes_back_to_the_checkpoint(tmp_path, damage):
    spec = make_spec(tmp_path)
    sha = saved(spec, 1)
    logged(spec, CLONE, ("run", True, sha), ("read", True, None))
    if damage == "edited":
        spec.workspace.write("src/app.py", "v3\n")
    elif damage == "nested":
        (spec.lane_root / "repo" / "sub" / ".git").mkdir(parents=True)
    else:
        shutil.rmtree(spec.lane_root / "repo")
    restore_workspace(spec)
    assert read(spec) == "v2\n" and not (spec.lane_root / "repo" / "sub").exists()


def test_the_latest_checkpoint_wins(tmp_path):
    spec = make_spec(tmp_path)
    old = saved(spec, 1, "old\n")
    new = saved(spec, 2, "new\n")
    logged(spec, CLONE, ("write", True, old), ("write", True, new))
    spec.workspace.write("src/app.py", "after\n")
    restore_workspace(spec)
    assert read(spec) == "new\n"


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_a_missing_or_wrong_checkpoint_is_an_infra_failure(tmp_path, damage):
    spec = make_spec(tmp_path)
    sha = saved(spec, 1)
    logged(spec, CLONE, ("write", True, sha))
    target = spec.lane_root / "checkpoints" / "step-1.patch"
    target.unlink() if damage == "missing" else target.write_bytes(b"other")
    with pytest.raises(InfraFailure):
        restore_workspace(spec)
    assert read(spec) == "v2\n"


def test_a_lost_snapshot_cannot_be_resumed(tmp_path):
    spec = make_spec(tmp_path)
    logged(spec, CLONE, ("run", False, "unavailable"))
    with pytest.raises(ResumeFailed):
        restore_workspace(spec)


def test_a_checkpoint_that_does_not_apply_is_an_infra_failure(tmp_path):
    spec = make_spec(tmp_path)
    spec.workspace.clone()
    folder = spec.lane_root / "checkpoints"
    folder.mkdir(parents=True)
    (folder / "step-1.patch").write_bytes(b"not a patch")
    logged(spec, CLONE, ("write", True, hashlib.sha256(b"not a patch").hexdigest()))
    with pytest.raises(InfraFailure):
        restore_workspace(spec)


def test_the_checkpoint_is_checked_before_the_checkout(tmp_path):
    spec = make_spec(tmp_path)
    sha = saved(spec, 1)
    logged(spec, CLONE, ("write", True, sha))
    spec.workspace.write("src/app.py", "v3\n")
    (spec.lane_root / "checkpoints" / "step-1.patch").write_bytes(b"other")
    with pytest.raises(InfraFailure):
        restore_workspace(spec)
    assert read(spec) == "v3\n"


def test_only_this_lanes_finished_events_count_spilled_or_not(tmp_path):
    spec = make_spec(tmp_path)
    sha = saved(spec, 1)
    logged(spec, CLONE, ("write", False, "unavailable"))
    spec.store.begin("r1", NODE, 2, "tool", {"tool": "read", "args": {}})
    spec.store.finish("r1", NODE, 2, {"pointer": "artifacts/x", "bytes": 9000, "sha256": "s", "tool": "read",
                                      "ok": True, "workspace_sha": sha})
    (spec.lane_root / "checkpoints" / "step-1.patch").rename(spec.lane_root / "checkpoints" / "step-2.patch")
    spec.store.begin("r1", NODE, 3, "tool", {"tool": "run", "args": {}})
    spec.store.begin("r1", "lane:other#1", 0, "tool", {"tool": "run", "args": {}})
    spec.store.finish("r1", "lane:other#1", 0,
                      {"tool": "run", "ok": False, "result": "", "error": "", "workspace_sha": "unavailable"})
    spec.workspace.write("src/app.py", "v3\n")
    restore_workspace(spec)
    assert read(spec) == "v2\n"


def test_a_submitted_patch_is_not_what_a_resume_restores(tmp_path):
    """The patch can leave files out; the last write or run holds the whole checkout."""
    spec = make_spec(tmp_path)
    sha = saved(spec, 1, "whole\n")
    logged(spec, CLONE, ("write", True, sha), ("submit", True, hashlib.sha256(b"less").hexdigest()))
    spec.workspace.write("src/app.py", "later\n")
    restore_workspace(spec)
    assert read(spec) == "whole\n"
