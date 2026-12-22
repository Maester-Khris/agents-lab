#!/usr/bin/env python3
"""One run configuration for the research lab.

Usage:
  run_config.py render            # write job/pod/RUN.md from job/run.json
  run_config.py check [--pack DIR] # exit 1 and print every problem if files disagree
  run_config.py stage PACK_DIR    # stage public pack files and repo bundle into job/ref
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_JSON = ROOT / "job" / "run.json"
RUN_MD = ROOT / "job" / "pod" / "RUN.md"
STAGED_PACK = ROOT / "job" / "ref" / "pack"
REPO_BUNDLE = ROOT / "job" / "ref" / "repo.bundle"
JOB_DIR = ROOT / "job"
TEMPLATES_DIR = JOB_DIR / "templates"
HOST_DIR = Path(__file__).resolve().parent
WRAPPER_DIR = Path(__file__).resolve().parent.parent / "job" / "wrapper"

REQUIRED_STRINGS = ("agent_model",)
REQUIRED_INTS = ("segment_min", "max_calls", "max_rows_per_hour")
REQUIRED = REQUIRED_STRINGS + REQUIRED_INTS


def _rel(path):
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _report(problems):
    for problem in problems:
        print(problem, file=sys.stderr)


def _is_valid_int(value):
    # bool is a subclass of int in Python, so reject it explicitly.
    return not isinstance(value, bool) and isinstance(value, int) and value >= 1


def _load_config(problems):
    try:
        text = RUN_JSON.read_text()
    except FileNotFoundError:
        problems.append(f"{_rel(RUN_JSON)}: missing")
        return None
    except OSError as exc:
        problems.append(f"{_rel(RUN_JSON)}: cannot read ({exc})")
        return None
    try:
        data = json.loads(text)
    except ValueError as exc:
        problems.append(f"{_rel(RUN_JSON)}: invalid JSON ({exc})")
        return None
    if not isinstance(data, dict):
        problems.append(f"{_rel(RUN_JSON)}: expected a JSON object")
        return None

    valid = True
    for key in REQUIRED_STRINGS:
        if key not in data:
            problems.append(f"{_rel(RUN_JSON)}: missing key '{key}'")
            valid = False
        elif not isinstance(data[key], str) or not data[key].strip():
            problems.append(f"{_rel(RUN_JSON)}: '{key}' must be a non-empty string")
            valid = False

    for key in REQUIRED_INTS:
        if key not in data:
            problems.append(f"{_rel(RUN_JSON)}: missing key '{key}'")
            valid = False
        elif not _is_valid_int(data[key]):
            problems.append(f"{_rel(RUN_JSON)}: '{key}' must be an integer >= 1")
            valid = False

    if "agent_models" in data:
        models = data["agent_models"]
        if not isinstance(models, dict):
            problems.append(f"{_rel(RUN_JSON)}: 'agent_models' must be an object")
            valid = False
        else:
            for lane, model in models.items():
                if not isinstance(lane, str) or not lane.strip():
                    problems.append(f"{_rel(RUN_JSON)}: 'agent_models' lane name must be a non-empty string")
                    valid = False
                elif not isinstance(model, str) or not model.strip():
                    problems.append(f"{_rel(RUN_JSON)}: 'agent_models[{lane}]' must be a non-empty string")
                    valid = False

    return data if valid else None


def _render_text(config):
    lines = [
        "# Run configuration",
        "",
        "This file (`/job/pod/RUN.md`) overrides any other text about models and limits.",
        "",
    ]
    for key in REQUIRED:
        lines.append(f"- {key}: {config[key]}")
    for lane, model in sorted(config.get("agent_models", {}).items()):
        lines.append(f"- agent_model[{lane}]: {model}")
    lines.append("")
    return "\n".join(lines)


def _load_pack(pack_dir):
    if str(WRAPPER_DIR) not in sys.path:
        sys.path.insert(0, str(WRAPPER_DIR))
    import taskpack
    return taskpack.load(pack_dir)


def do_render():
    problems = []
    config = _load_config(problems)
    if problems or config is None:
        _report(problems)
        return 1
    RUN_MD.parent.mkdir(parents=True, exist_ok=True)
    RUN_MD.write_text(_render_text(config))
    return 0


def do_check(pack_dir=None):
    problems = []
    config = _load_config(problems)

    if not RUN_MD.is_file():
        problems.append(f"{_rel(RUN_MD)}: missing (run render)")
    elif config is not None and RUN_MD.read_text() != _render_text(config):
        problems.append(f"{_rel(RUN_MD)}: differs from run.json (stale RUN.md; run render)")

    if pack_dir is not None:
        try:
            pack = _load_pack(pack_dir)
        except Exception as exc:
            problems.append(f"pack '{pack_dir}': {exc}")
        else:
            if config is not None:
                valid_lanes = {lane.name for lane in pack.lanes}
                for lane in sorted(config.get("agent_models", {})):
                    if lane not in valid_lanes:
                        problems.append(
                            f"{_rel(RUN_JSON)}: agent_models lane '{lane}' is not in pack lanes"
                        )

    if problems:
        _report(problems)
        return 1
    return 0


def _prepare_repo_bundle(pack, tmpdir):
    """Validate/clone the pack's target repo and create a bundle plus base commit sha.

    The target repo travels into the pod as a git bundle (with no remote configured once
    cloned) so the agent cannot push commits out to any upstream repository.
    """
    if pack.repo_path is not None:
        check = subprocess.run(
            ["git", "-C", str(pack.repo_path), "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
        )
        if check.returncode != 0:
            detail = (check.stderr or check.stdout).strip()
            msg = f"stage: repo '{pack.repo_path}' is not a git checkout"
            if detail:
                msg = f"{msg} ({detail})"
            print(msg, file=sys.stderr)
            return None, None
        source_repo = pack.repo_path
    else:
        source_repo = tmpdir / "repo"
        clone = subprocess.run(
            ["git", "clone", "--quiet", pack.repo_url, str(source_repo)],
            capture_output=True,
            text=True,
        )
        if clone.returncode != 0:
            detail = (clone.stderr or clone.stdout).strip()
            print(f"stage: failed to clone repo '{pack.repo_url}': {detail}", file=sys.stderr)
            return None, None
        checkout = subprocess.run(
            ["git", "-C", str(source_repo), "checkout", "--quiet", pack.repo_ref],
            capture_output=True,
            text=True,
        )
        if checkout.returncode != 0:
            detail = (checkout.stderr or checkout.stdout).strip()
            print(f"stage: failed to check out repo ref '{pack.repo_ref}': {detail}", file=sys.stderr)
            return None, None

    head = subprocess.run(
        ["git", "-C", str(source_repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    base_sha = head.stdout.strip()
    if head.returncode != 0 or not base_sha:
        detail = (head.stderr or head.stdout).strip()
        print(f"stage: cannot resolve HEAD for repo '{source_repo}': {detail}", file=sys.stderr)
        return None, None

    tmp_bundle = tmpdir / "repo.bundle"
    bundled = subprocess.run(
        ["git", "-C", str(source_repo), "bundle", "create", str(tmp_bundle), "--all"],
        capture_output=True,
        text=True,
    )
    if bundled.returncode != 0:
        detail = (bundled.stderr or bundled.stdout).strip()
        print(f"stage: failed to create bundle for repo '{source_repo}': {detail}", file=sys.stderr)
        return None, None
    return base_sha, tmp_bundle


def _load_brief():
    if not (HOST_DIR / "brief.py").is_file():
        return None
    if str(HOST_DIR) not in sys.path:
        sys.path.insert(0, str(HOST_DIR))
    import brief
    return brief


def _write_public_files_fallback(pack):
    """Fallback allowlist writer when run_config.py is run without sibling brief.py."""
    if str(WRAPPER_DIR) not in sys.path:
        sys.path.insert(0, str(WRAPPER_DIR))
    import taskpack

    spec = json.loads((pack.root / "task.json").read_text(encoding="utf-8"))
    goal_rel = spec.get("goal_file")
    if isinstance(goal_rel, str):
        dst = STAGED_PACK / goal_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pack.root / goal_rel, dst)
    spec["check"]["final"]["command"] = taskpack.WITHHELD
    spec["check"]["final"].pop("min_gain", None)
    (STAGED_PACK / "task.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")


def _load_specgen():
    if str(WRAPPER_DIR) not in sys.path:
        sys.path.insert(0, str(WRAPPER_DIR))
    import specgen
    return specgen


def do_stage(pack_dir):
    try:
        pack = _load_pack(pack_dir)
    except Exception as exc:
        print(f"stage: cannot load pack '{pack_dir}': {exc}", file=sys.stderr)
        return 1

    # Refuse symlinked stage targets so host files cannot be overwritten or leaked.
    if STAGED_PACK.is_symlink():
        print(f"stage: refusing symlink at {_rel(STAGED_PACK)}", file=sys.stderr)
        return 1
    if REPO_BUNDLE.is_symlink():
        print(f"stage: refusing symlink at {_rel(REPO_BUNDLE)}", file=sys.stderr)
        return 1

    # Validate the target repo and build the bundle in a temp directory before changing anything in job/ref.
    with tempfile.TemporaryDirectory() as tmp:
        base_sha, tmp_bundle = _prepare_repo_bundle(pack, Path(tmp))
        if base_sha is None or tmp_bundle is None:
            return 1

        if STAGED_PACK.exists():
            shutil.rmtree(STAGED_PACK)
        STAGED_PACK.mkdir(parents=True, exist_ok=True)

        # Stage only the researchers' allowlist (sanitized task.json and goal_file) plus BASE.
        try:
            brief = _load_brief()
            if brief is not None:
                brief.public_files(pack, STAGED_PACK)
            else:
                _write_public_files_fallback(pack)
        except Exception as exc:
            print(f"stage: cannot stage public pack files: {exc}", file=sys.stderr)
            return 1
        (STAGED_PACK / "BASE").write_text(f"{base_sha}\n")

        REPO_BUNDLE.parent.mkdir(parents=True, exist_ok=True)
        if REPO_BUNDLE.exists():
            REPO_BUNDLE.unlink()
        shutil.copy2(tmp_bundle, REPO_BUNDLE)

    specgen = _load_specgen()
    try:
        specgen.render_files(pack, TEMPLATES_DIR, JOB_DIR)
    except specgen.SpecError as exc:
        print(f"stage: {exc}", file=sys.stderr)
        return 1

    run_py = WRAPPER_DIR / "run.py"
    if run_py.is_file():
        sealed = subprocess.run(
            [sys.executable, str(run_py), "init"],
            cwd=str(JOB_DIR),
            capture_output=True,
            text=True,
        )
        if sealed.returncode != 0:
            detail = (sealed.stderr or sealed.stdout).strip()
            print(f"stage: failed to reseal control files ({detail})", file=sys.stderr)
            return 1
    return 0


def main(argv):
    if len(argv) < 2:
        print("usage: run_config.py render | check [--pack DIR] | stage PACK_DIR", file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "render" and len(argv) == 2:
        return do_render()
    if cmd == "check":
        if len(argv) == 2:
            return do_check()
        if len(argv) == 4 and argv[2] == "--pack":
            return do_check(argv[3])
    if cmd == "stage" and len(argv) == 3:
        return do_stage(argv[2])
    print("usage: run_config.py render | check [--pack DIR] | stage PACK_DIR", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
