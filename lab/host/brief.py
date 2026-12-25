#!/usr/bin/env python3
"""Check a submitted task pack and split it into public brief and host holdout."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

LAB = Path(__file__).resolve().parent.parent

_WRAPPER_DIR = str(LAB / "job" / "wrapper")
if _WRAPPER_DIR not in sys.path:
    sys.path.insert(0, _WRAPPER_DIR)

import taskpack  # noqa: E402


def _one_line(err: object) -> str:
    return " ".join(str(err).splitlines()).strip()


def _git(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[bytes]:
    """Run git with global and system config disabled."""
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    cmd = ["git"]
    if cwd is not None:
        cmd.extend(["-C", str(cwd)])
    cmd.extend(args)
    return subprocess.run(cmd, env=env, capture_output=True)


def _read_json_tolerant(path: Path) -> dict | None:
    """Return parsed JSON object from path if readable and a dict, else None."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _lexical_repo_rel(raw_repo: object) -> tuple[Path | None, bool]:
    """Extract a safe relative repo path from raw task.json repo field.

    Returns (repo_rel, is_url_ref).
    """
    if not isinstance(raw_repo, dict):
        return None, False
    keys = set(raw_repo)
    if keys == {"url", "ref"}:
        return None, True
    if keys != {"path"}:
        return None, False
    rel = raw_repo["path"]
    if not isinstance(rel, str) or not rel.strip():
        return None, False
    if Path(rel).is_absolute() or rel.replace("\\", "/").startswith("/"):
        return None, False
    norm = os.path.normpath(rel)
    if norm in ("", ".") or norm.startswith("..") or os.path.isabs(norm):
        return None, False
    rel_path = Path(norm)
    if rel_path.parts[0] == "hidden":
        return None, False
    return rel_path, False


def _find_symlinks_outside_repo(root: Path, repo_rel: Path | None) -> list[str]:
    """Find every symlink (file, folder, or broken) under root outside repo_rel."""
    found: list[str] = []

    def walk(dirpath: Path) -> None:
        try:
            entries = sorted(os.scandir(dirpath), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            path = Path(entry.path)
            rel = path.relative_to(root)
            if repo_rel is not None and rel == repo_rel:
                continue
            if entry.is_symlink():
                found.append(f"symlinked path outside repo is not allowed: {rel.as_posix()}")
                continue
            if entry.is_dir(follow_symlinks=False):
                walk(path)

    if root.is_dir():
        walk(root)
    return found


def _check_repo(root: Path, repo_rel: Path) -> list[str]:
    """Verify repo folder exists, is not a symlink, has real .git dir, and HEAD resolves to a commit."""
    issues: list[str] = []
    cur = root
    for part in repo_rel.parts:
        cur = cur / part
        if cur.is_symlink():
            issues.append(f"repo folder must not be or traverse a symlink: {repo_rel.as_posix()}")
            return issues

    repo_dir = root / repo_rel
    if not repo_dir.is_dir():
        issues.append(f"repo folder does not exist: {repo_rel.as_posix()}")
        return issues

    git_dir = repo_dir / ".git"
    if git_dir.is_symlink() or not git_dir.is_dir():
        issues.append("repo .git must be a real (non-symlink) directory")
        return issues

    proc = _git(["--git-dir", str(git_dir), "rev-parse", "--verify", "HEAD^{commit}"])
    if proc.returncode != 0 or not proc.stdout.strip():
        issues.append("repo HEAD does not resolve to a commit")
    return issues


def _has_regular_file(folder: Path) -> bool:
    """Return True if folder contains at least one non-symlink regular file."""
    def walk(dirpath: Path) -> bool:
        try:
            entries = sorted(os.scandir(dirpath), key=lambda e: e.name)
        except OSError:
            return False
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_file(follow_symlinks=False):
                return True
            if entry.is_dir(follow_symlinks=False) and walk(Path(entry.path)):
                return True
        return False

    return walk(folder)


def _check_hidden(root: Path) -> list[str]:
    hidden = root / "hidden"
    if hidden.is_symlink() or not hidden.is_dir():
        return ["hidden/ directory is missing"]
    if not _has_regular_file(hidden):
        return ["hidden/ directory must contain at least one file"]
    return []


def problems(pack_dir: str | Path) -> list[str]:
    """Return every checkable problem with a submitted task pack as readable lines."""
    root = Path(pack_dir)
    found: list[str] = []

    pack: taskpack.TaskPack | None = None
    try:
        pack = taskpack.load(root)
    except taskpack.TaskPackError as err:
        found.append(_one_line(err))

    repo_rel: Path | None = None
    is_url_ref = False
    is_withheld = False

    if pack is not None:
        if pack.repo_path is not None:
            repo_rel = Path(os.path.relpath(os.path.normpath(pack.repo_path), os.path.normpath(root)))
        else:
            is_url_ref = True
        is_withheld = pack.check_final.command == taskpack.WITHHELD
    else:
        raw = _read_json_tolerant(root / "task.json")
        if raw is not None:
            repo_rel, is_url_ref = _lexical_repo_rel(raw.get("repo"))
            check_obj = raw.get("check")
            if isinstance(check_obj, dict):
                final_obj = check_obj.get("final")
                if isinstance(final_obj, dict):
                    cmd = final_obj.get("command")
                    if isinstance(cmd, str) and cmd.strip() == taskpack.WITHHELD:
                        is_withheld = True

    if is_url_ref:
        found.append("repo must use 'path' (url/ref is not supported yet)")
    if is_withheld:
        found.append("check.final.command must not be 'withheld'")
    if repo_rel is not None:
        found.extend(_check_repo(root, repo_rel))
    found.extend(_check_hidden(root))
    found.extend(_find_symlinks_outside_repo(root, repo_rel))
    return found


def _copy_goal_file(root: Path, spec: dict, dest_dir: Path) -> None:
    goal_rel = spec.get("goal_file")
    if isinstance(goal_rel, str):
        dst = dest_dir / goal_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / goal_rel, dst)


def public_files(pack: taskpack.TaskPack, out: str | Path) -> None:
    """Write researchers' task.json (final command withheld, min_gain and serve removed) and goal_file to out."""
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)

    spec = json.loads((pack.root / "task.json").read_text(encoding="utf-8"))
    _copy_goal_file(pack.root, spec, out_dir)

    spec["check"]["final"]["command"] = taskpack.WITHHELD
    spec["check"]["final"].pop("min_gain", None)
    spec["check"]["final"].pop("serve", None)
    (out_dir / "task.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve(strict=False).relative_to(parent.resolve(strict=False))
    except ValueError:
        return False
    return True


def split(pack_dir: str | Path, out: str | Path) -> None:
    """Validate a submitted pack and split it into out/brief and out/holdout."""
    root = Path(pack_dir)
    out_dir = Path(out)

    found = problems(root)
    if found:
        raise taskpack.TaskPackError("\n".join(found))

    if _is_inside(out_dir, root):
        raise taskpack.TaskPackError(f"output folder must be outside the task pack: {out_dir}")

    if out_dir.is_symlink():
        raise taskpack.TaskPackError(f"output folder must not be a symlink: {out_dir}")

    if out_dir.exists():
        if not out_dir.is_dir():
            raise taskpack.TaskPackError(f"output path is not a directory: {out_dir}")
        if any(out_dir.iterdir()):
            raise taskpack.TaskPackError(f"output folder must be empty: {out_dir}")

    pack = taskpack.load(root)
    assert pack.repo_path is not None

    head_proc = _git(["--git-dir", str(pack.repo_path / ".git"), "rev-parse", "HEAD"])
    if head_proc.returncode != 0 or not head_proc.stdout.strip():
        raise taskpack.TaskPackError("cannot resolve repo HEAD commit")
    base_line = head_proc.stdout.decode("utf-8").strip() + "\n"

    existed = out_dir.exists()
    brief_dir = out_dir / "brief"
    holdout_dir = out_dir / "holdout"
    try:
        brief_dir.mkdir(parents=True, exist_ok=True)
        holdout_dir.mkdir(parents=True, exist_ok=True)

        public_files(pack, brief_dir)
        (brief_dir / "BASE").write_text(base_line, encoding="utf-8")

        bundle_proc = _git(
            ["bundle", "create", str(brief_dir.resolve() / "repo.bundle"), "HEAD", "--all"],
            cwd=pack.repo_path,
        )
        if bundle_proc.returncode != 0:
            err = bundle_proc.stderr.decode("utf-8", errors="replace").strip()
            raise taskpack.TaskPackError(f"git bundle create failed: {err}")

        raw_task = (root / "task.json").read_bytes()
        spec = json.loads(raw_task.decode("utf-8"))
        _copy_goal_file(root, spec, holdout_dir)
        shutil.copytree(root / "hidden", holdout_dir / "hidden")
        (holdout_dir / "BASE").write_text(base_line, encoding="utf-8")
        (holdout_dir / "task.json").write_bytes(raw_task)
    except Exception:
        if not existed:
            shutil.rmtree(out_dir, ignore_errors=True)
        else:
            shutil.rmtree(brief_dir, ignore_errors=True)
            shutil.rmtree(holdout_dir, ignore_errors=True)
        raise


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Check a submitted task pack and split it.")
    parser.add_argument("pack_dir", metavar="PACK_DIR", type=Path, help="Path to submitted task pack")
    parser.add_argument("out_dir", metavar="OUT_DIR", type=Path, help="Output directory for brief/ and holdout/")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        split(args.pack_dir, args.out_dir)
    except taskpack.TaskPackError as err:
        for line in str(err).splitlines():
            if line.strip():
                print(line, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
