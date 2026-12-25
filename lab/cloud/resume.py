"""The checks before a run is resumed: its folder is ours, its code is the same, and the files a replay reads are there.

Every check refuses by raising `Refused`. None of them writes to the run log, and only a new run writes to the folder.
A new run: `lock_folder(work, new=True)`, then `write_run_id` before the run record is created.
A resume: `lock_folder(work)`, `read_run_id`, and, unless the run is final, `check_replay` before taking the run over.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from importlib.metadata import version
from pathlib import Path

from contract import DIRECTOR, lane_node
from director_briefs import BRIEFS
from director_grade import PICK

_LAB = Path(__file__).resolve().parent.parent
_HARNESS = ("cloud", "host", "job/wrapper")
_LOCK, _RUN_ID = ".lock", "run-id.json"


class Refused(ValueError):
    """The run cannot start or go on in this folder. Nothing was changed; the message is for the user."""


def lock_folder(work, *, new: bool = False) -> int:
    """Take the run folder for this process and return the lock's file descriptor.

    The kernel frees the lock when the process ends, however it ends. Nothing needs to keep the descriptor; close it
    only to give the folder up earlier. A new run creates the folder, which may hold nothing else. A resume creates
    nothing.
    """
    work = Path(work)
    if new:
        _only_lock(work)  # before the lock file too, so a wrong folder is left as it was
    try:
        if new:
            work.mkdir(parents=True, exist_ok=True)
        lock = os.open(work / _LOCK, os.O_RDWR | (os.O_CREAT if new else 0), 0o600)
    except OSError as err:
        raise Refused(f"{'cannot use' if new else 'no run to resume in'} {work}: {err.strerror}") from err
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if new:
            _only_lock(work)  # another run may have come and gone since the first look
    except BlockingIOError as err:
        os.close(lock)
        raise Refused(f"in use by another process: {work}") from err
    except BaseException:
        os.close(lock)
        raise
    return lock


def _only_lock(work: Path) -> None:
    if work.exists() and (not work.is_dir() or any(p.name != _LOCK for p in work.iterdir())):
        raise Refused(f"work folder must be empty: {work}")


def harness_hash() -> str:
    """The code and the tool schemas that shape a lane's requests: a replay must send the same ones."""
    files = {p.relative_to(_LAB).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for folder in _HARNESS for p in (_LAB / folder).glob("*.py")}
    return hashlib.sha256(json.dumps([version("mcp"), files], sort_keys=True).encode()).hexdigest()


def _pack_hash(pack: Path) -> str:
    """The brief and the hidden check, by path and content; compiled files are not part of them."""
    files = {p.relative_to(pack).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in pack.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def write_run_id(work, run_id: str) -> None:
    """Note which run this folder holds, and the code and pack it starts with. Call it after the pack is split and
    before the run record is created."""
    noted = {"run_id": run_id, "harness": harness_hash(), "pack": _pack_hash(Path(work) / "pack")}
    (Path(work) / _RUN_ID).write_text(json.dumps(noted) + "\n", encoding="utf-8")


def read_run_id(work) -> tuple[str, str]:
    """The run id and the harness hash the folder's run started with."""
    path = Path(work) / _RUN_ID
    try:
        noted = json.loads(path.read_text(encoding="utf-8"))
        run_id, harness = noted["run_id"], noted["harness"]
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise Refused(f"cannot read the run id in {path}") from err
    if not isinstance(run_id, str) or not isinstance(harness, str):
        raise Refused(f"cannot read the run id in {path}")
    return run_id, harness


def check_pack(work) -> None:
    """Refuse a pack that is not the one the run started with. A run that ends in `error` for it cannot go on."""
    try:
        same = json.loads((Path(work) / _RUN_ID).read_text(encoding="utf-8"))["pack"] == _pack_hash(Path(work) / "pack")
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise Refused(f"cannot check the pack of {work}: {type(err).__name__}") from err
    if not same:
        raise Refused(f"the pack changed since the run started: {Path(work) / 'pack'}")


def check_replay(store, run_id: str, harness: str, work_root) -> None:
    """Refuse a run that would not replay: other code than `harness`, or a file missing or changed.

    `work_root` is the director's: the folder that holds RUN_ID/LANE. Only reads the store, so it needs no fence.
    """
    if harness != harness_hash():
        raise Refused("the code or the mcp package changed since the run started")
    for path, sha256 in _replayed_files(store.get(run_id), store.events(run_id), Path(work_root).resolve() / run_id):
        try:
            data = path.read_bytes()
        except OSError as err:
            raise Refused(f"cannot read {path}: {err.strerror}") from err
        if hashlib.sha256(data).hexdigest() != sha256:
            raise Refused(f"{path} changed since it was recorded")


def _replayed_files(run: dict, events: list[dict], run_root: Path) -> list[tuple[Path, str]]:
    """Every lane file a resumed run reads, with its recorded hash."""
    done = [e for e in events if e["state"] == "done"]
    launches = {e["step"]: e["response"] for e in done if e["node"] == DIRECTOR and e["kind"] == "launch"}
    # A lane that is done is not replayed. Its patch is read for the director's pick and for the final check.
    files = [(Path(r["patch_path"]), r["patch_sha256"]) for r in launches.values() if r["patch_bytes"] > 0]
    # A lane still to run reads its brief from the director's record, and so does a pick still to be made.
    to_pick = len(files) > 1 and not any(e["node"] == PICK for e in done)
    if to_pick or len(launches) < len(run["task"]["lanes"]):
        files += [(run_root / "artifacts" / f"{BRIEFS}-{e['step']}", e["response"]["sha256"])
                  for e in done if e["node"] == BRIEFS and "pointer" in e["response"]]
    for number, lane in enumerate(run["task"]["lanes"]):
        if number not in launches:
            node = lane_node(f"{lane['name']}#1")
            files += _lane_files(node, [e for e in done if e["node"] == node], run_root / lane["name"])
    return files


def _lane_files(node: str, events: list[dict], lane_root: Path) -> list[tuple[Path, str]]:
    """Spilled replies, submitted patches, and the last checkpoint, which the checkout is restored from."""
    files, last = [], []
    for event in events:
        step, response = event["step"], event["response"]
        if "pointer" in response:
            files.append((lane_root / "artifacts" / f"{node}-{step}", response["sha256"]))
        checkpoint = (lane_root / "checkpoints" / f"step-{step}.patch", response.get("workspace_sha"))
        if response.get("tool") == "submit":
            files += [checkpoint] if response["ok"] else []
        elif checkpoint[1] is not None:
            # "unavailable": no snapshot could be taken, so there is no file, and the lane ends as failed by itself.
            last = [] if checkpoint[1] == "unavailable" else [checkpoint]
    return files + last
