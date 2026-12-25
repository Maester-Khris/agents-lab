"""Task pack loader and validator for autonomous research runs.

A task pack is a directory containing ``task.json`` (goal, target repo, protected
repo paths, checks, lanes, and budget caps) and optionally a ``hidden/`` folder
with host-only final checks that are never mounted into the agent sandbox.
"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,40}")
DNS_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
WITHHELD = "withheld"
ALLOWED_TOP_KEYS = frozenset({
    "name", "goal", "goal_file", "repo", "protected", "check", "lanes", "caps", "namespace",
})


class TaskPackError(ValueError):
    """Raised when a task pack directory or its task.json is invalid."""


@dataclass(frozen=True)
class FinalCheck:
    command: str
    metric: str
    direction: str
    # None means open research work: any improvement passes.
    min_gain: float | None = None
    # Started next to the grader, which then measures it from outside.
    serve: str | None = None


@dataclass(frozen=True)
class DevCheck:
    command: str


@dataclass(frozen=True)
class Lane:
    name: str
    brief: str


@dataclass(frozen=True)
class Caps:
    minutes: int = 60
    runner_requests: int = 300
    model_calls: int = 10


def _norm_rel(path: str | Path) -> str:
    """Normalize a repo-relative path for prefix matching (slashes and leading ./)."""
    text = re.sub(r"/+", "/", str(path).replace("\\", "/"))
    while text.startswith("./"):
        text = text[2:]
    return text.rstrip("/")


@dataclass(frozen=True)
class TaskPack:
    root: Path
    name: str
    goal: str
    repo_path: Path | None
    repo_url: str | None
    repo_ref: str | None
    protected: tuple[str, ...]
    check_final: FinalCheck
    check_dev: DevCheck | None
    lanes: tuple[Lane, ...]
    caps: Caps
    namespace: str

    def protected_prefixes(self) -> tuple[str, ...]:
        """Return the protected repo entries exactly as declared, in order."""
        return self.protected

    def is_repo_protected(self, rel_path: str | Path) -> bool:
        """True if rel_path equals a protected entry or sits inside a protected directory."""
        target = _norm_rel(rel_path)
        if not target:
            return False
        for raw in self.protected:
            entry = _norm_rel(raw)
            if target == entry or target.startswith(entry + "/"):
                return True
        return False

    def mountable_files(self) -> list[Path]:
        """Return every regular file under the pack dir except hidden/, the target repo, and .git/.

        hidden/ holds the host-only final check and grading assets, so it must never be
        mounted into the agent sandbox. When repo.path points inside the pack, the target
        repo travels as a git bundle with no remote rather than as loose files, and any
        .git directory is excluded anywhere. Symlinks are never followed so a link inside
        the pack cannot smuggle hidden/ or host files into the sandbox.
        """
        root_norm = Path(os.path.normpath(self.root))
        repo_norm: Path | None = None
        if self.repo_path is not None:
            candidate_repo = Path(os.path.normpath(self.repo_path))
            try:
                candidate_repo.relative_to(root_norm)
            except ValueError:
                repo_norm = None
            else:
                if candidate_repo != root_norm:
                    repo_norm = candidate_repo

        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(self.root, topdown=True, followlinks=False):
            here = Path(dirpath)
            here_norm = Path(os.path.normpath(dirpath))
            kept_dirs: list[str] = []
            for d in sorted(dirnames):
                if d == ".git":
                    continue
                if here_norm == root_norm and d == "hidden":
                    continue
                if repo_norm is not None and (here_norm / d) == repo_norm:
                    continue
                if (here / d).is_symlink():
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs
            for fname in sorted(filenames):
                if here_norm == root_norm and fname == "hidden":
                    continue
                if repo_norm is not None and (here_norm / fname) == repo_norm:
                    continue
                candidate = here / fname
                if not candidate.is_symlink() and candidate.is_file():
                    files.append(candidate)
        return files


def _strict_int(value: object, field: str) -> int:
    # Reject bool explicitly because bool is a subclass of int in Python.
    if isinstance(value, bool) or not isinstance(value, int):
        raise TaskPackError(f"caps.{field} must be an integer")
    return value


def _parse_goal(data: dict, root: Path) -> str:
    has_goal = "goal" in data
    has_file = "goal_file" in data
    if has_goal == has_file:
        raise TaskPackError("specify exactly one of goal or goal_file")
    if has_goal:
        raw = data["goal"]
        if not isinstance(raw, str) or not raw.strip():
            raise TaskPackError("goal must be a non-empty string")
        return raw.strip()
    rel = data["goal_file"]
    if not isinstance(rel, str) or not rel.strip():
        raise TaskPackError("goal_file must be a non-empty relative path")
    norm = rel.replace("\\", "/")
    if norm.startswith("/") or Path(rel).is_absolute() or ".." in norm.split("/"):
        raise TaskPackError("goal_file must stay inside the task pack directory")
    parts = Path(rel).parts
    if not parts:
        raise TaskPackError("goal_file must stay inside the task pack directory")
    cur = root
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise TaskPackError("goal_file must not be or traverse a symlink")
    resolved_root = root.resolve(strict=False)
    target = root / rel
    resolved_target = target.resolve(strict=False)
    try:
        rel_resolved = resolved_target.relative_to(resolved_root)
    except ValueError as err:
        raise TaskPackError("goal_file must stay inside the task pack directory") from err
    if not rel_resolved.parts:
        raise TaskPackError("goal_file must stay inside the task pack directory")
    if rel_resolved.parts[0] == "hidden":
        raise TaskPackError("goal_file must not be inside hidden/")
    if rel_resolved.as_posix() in {"task.json", "BASE"}:
        raise TaskPackError("goal_file must not name task.json or BASE")
    try:
        text = target.read_text(encoding="utf-8").strip()
    except OSError as err:
        raise TaskPackError(f"cannot read goal_file {rel!r}: {err}") from err
    if not text:
        raise TaskPackError("goal_file must not be empty")
    return text


def _parse_repo(raw: object, root: Path) -> tuple[Path | None, str | None, str | None]:
    if not isinstance(raw, dict):
        raise TaskPackError("repo must be an object")
    keys = set(raw)
    if keys == {"path"}:
        rel = raw["path"]
        if (
            not isinstance(rel, str)
            or not rel.strip()
            or Path(rel).is_absolute()
            or rel.replace("\\", "/").startswith("/")
        ):
            raise TaskPackError("repo.path must be a non-empty relative path")
        resolved_root = root.resolve(strict=False)
        resolved_repo = (root / rel).resolve(strict=False)
        try:
            rel_to_root = resolved_repo.relative_to(resolved_root)
        except ValueError as err:
            raise TaskPackError("repo.path must be strictly inside the task pack directory") from err
        if not rel_to_root.parts:
            raise TaskPackError("repo.path must be strictly inside the task pack directory")
        if rel_to_root.parts[0] == "hidden":
            raise TaskPackError("repo.path must not be hidden or inside hidden/")
        return root / rel, None, None
    if keys == {"url", "ref"}:
        url, ref = raw["url"], raw["ref"]
        if not isinstance(url, str) or not url.strip():
            raise TaskPackError("repo.url must be a non-empty string")
        if not isinstance(ref, str) or not ref.strip():
            raise TaskPackError("repo.ref must be a non-empty string")
        return None, url, ref
    raise TaskPackError("repo must specify either {'path'} or {'url', 'ref'}")


def _parse_protected(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise TaskPackError("protected must be a list of repo-relative paths")
    entries: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item:
            raise TaskPackError("protected entries must be non-empty strings")
        norm = item.replace("\\", "/")
        if norm.startswith("/") or Path(item).is_absolute() or ".." in norm.split("/"):
            raise TaskPackError(f"protected path must stay inside the repo: {item!r}")
        if not _norm_rel(item):
            raise TaskPackError(f"protected path must not be empty: {item!r}")
        entries.append(item)
    return tuple(entries)


def _parse_check(raw: object) -> tuple[FinalCheck, DevCheck | None]:
    if not isinstance(raw, dict):
        raise TaskPackError("check must be an object containing check.final")
    extra = set(raw) - {"final", "dev"}
    if extra:
        raise TaskPackError(f"unknown check field(s): {', '.join(sorted(extra))}")
    raw_final = raw.get("final")
    if not isinstance(raw_final, dict):
        raise TaskPackError("check.final is required and must be an object")
    extra_final = set(raw_final) - {"command", "metric", "direction", "min_gain", "serve"}
    if extra_final:
        raise TaskPackError(f"check.final has unknown field(s): {', '.join(sorted(extra_final))}")
    cmd = raw_final.get("command")
    metric = raw_final.get("metric")
    direction = raw_final.get("direction")
    if not isinstance(cmd, str) or not cmd.strip():
        raise TaskPackError("check.final.command must be a non-empty string")
    if not isinstance(metric, str) or not metric.strip():
        raise TaskPackError("check.final.metric must be a non-empty string")
    if direction not in ("up", "down"):
        raise TaskPackError("check.final.direction must be 'up' or 'down'")
    min_gain: float | None = None
    if "min_gain" in raw_final:
        raw_min_gain = raw_final["min_gain"]
        # Reject bool explicitly because bool is a subclass of int in Python.
        if (
            isinstance(raw_min_gain, bool)
            or not isinstance(raw_min_gain, (int, float))
            or not math.isfinite(raw_min_gain)
            or raw_min_gain < 0
        ):
            raise TaskPackError("check.final.min_gain must be a finite number >= 0")
        min_gain = float(raw_min_gain)
    serve = raw_final.get("serve")
    if "serve" in raw_final and (not isinstance(serve, str) or not serve.strip()):
        raise TaskPackError("check.final.serve must be a non-empty string")
    final_check = FinalCheck(command=cmd, metric=metric, direction=direction, min_gain=min_gain, serve=serve)

    dev_check: DevCheck | None = None
    if "dev" in raw:
        raw_dev = raw["dev"]
        if not isinstance(raw_dev, dict) or set(raw_dev) != {"command"}:
            raise TaskPackError("check.dev must be an object with only 'command'")
        dev_cmd = raw_dev["command"]
        if not isinstance(dev_cmd, str) or not dev_cmd.strip():
            raise TaskPackError("check.dev.command must be a non-empty string")
        dev_check = DevCheck(command=dev_cmd)
    return final_check, dev_check


def _parse_lanes(data: dict, goal: str) -> tuple[Lane, ...]:
    if "lanes" not in data:
        return (Lane(name="main", brief=goal),)
    raw = data["lanes"]
    if not isinstance(raw, list) or not (1 <= len(raw) <= 4):
        raise TaskPackError("lanes must be a list of 1 to 4 objects")
    lanes: list[Lane] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or set(item) != {"name", "brief"}:
            raise TaskPackError("each entry in lanes must have only 'name' and 'brief'")
        lname, brief = item["name"], item["brief"]
        if not isinstance(lname, str) or not NAME_RE.fullmatch(lname):
            raise TaskPackError(f"invalid lane name in lanes: {lname!r}")
        if lname in seen:
            raise TaskPackError(f"duplicate lane name in lanes: {lname!r}")
        if not isinstance(brief, str) or not brief.strip():
            raise TaskPackError(f"lane brief in lanes must be a non-empty string: {lname!r}")
        seen.add(lname)
        lanes.append(Lane(name=lname, brief=brief))
    return tuple(lanes)


def _parse_caps(raw: object) -> Caps:
    if not isinstance(raw, dict):
        raise TaskPackError("caps must be an object")
    extra = set(raw) - {"minutes", "runner_requests", "model_calls"}
    if extra:
        raise TaskPackError(f"unknown caps field(s): {', '.join(sorted(extra))}")
    minutes = _strict_int(raw.get("minutes", 60), "minutes")
    runner_requests = _strict_int(raw.get("runner_requests", 300), "runner_requests")
    model_calls = _strict_int(raw.get("model_calls", 10), "model_calls")
    if not (1 <= minutes <= 360):
        raise TaskPackError("caps.minutes must be between 1 and 360")
    if runner_requests < 1:
        raise TaskPackError("caps.runner_requests must be >= 1")
    if not (1 <= model_calls <= 100):
        raise TaskPackError("caps.model_calls must be between 1 and 100")
    return Caps(minutes=minutes, runner_requests=runner_requests, model_calls=model_calls)


def load(pack_dir: str | Path) -> TaskPack:
    """Load and validate ``<pack_dir>/task.json`` into an immutable TaskPack."""
    root = Path(pack_dir)
    spec_path = root / "task.json"
    try:
        raw_text = spec_path.read_text(encoding="utf-8")
    except OSError as err:
        raise TaskPackError(f"cannot read task.json in {root}: {err}") from err
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as err:
        raise TaskPackError(f"malformed task.json: {err}") from err
    if not isinstance(data, dict):
        raise TaskPackError("task.json must contain a JSON object")

    extra = set(data) - ALLOWED_TOP_KEYS
    if extra:
        raise TaskPackError(f"unknown top-level key(s) in task.json: {', '.join(sorted(extra))}")

    name = data.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise TaskPackError("name must match ^[a-z][a-z0-9-]{0,40}$")

    goal = _parse_goal(data, root)
    repo_path, repo_url, repo_ref = _parse_repo(data.get("repo"), root)
    protected = _parse_protected(data.get("protected", []))
    check_final, check_dev = _parse_check(data.get("check"))
    lanes = _parse_lanes(data, goal)
    caps = _parse_caps(data.get("caps", {}))

    if "namespace" in data:
        namespace = data["namespace"]
        if not isinstance(namespace, str) or not DNS_LABEL_RE.fullmatch(namespace):
            raise TaskPackError("namespace must be a DNS label up to 63 chars")
    else:
        namespace = f"lab-{name}"

    return TaskPack(
        root=root,
        name=name,
        goal=goal,
        repo_path=repo_path,
        repo_url=repo_url,
        repo_ref=repo_ref,
        protected=protected,
        check_final=check_final,
        check_dev=check_dev,
        lanes=lanes,
        caps=caps,
        namespace=namespace,
    )
