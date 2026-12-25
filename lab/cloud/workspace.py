"""The researcher's tools: one checkout of the brief's repo, with read, write, run and submit held inside it."""
import os
import shutil
import sys
import threading
import uuid
from pathlib import Path

_LAB = Path(__file__).resolve().parent.parent
sys.path[:0] = [p for p in (str(_LAB / "host"), str(_LAB / "job" / "wrapper")) if p not in sys.path]

import taskpack  # noqa: E402
import verdict  # noqa: E402

RUN_TIMEOUT = 300
READ_LIMIT = 100_000
OUTPUT_LIMIT = 20_000
NAME_LIMIT = 100
COMMAND_LIMIT = 100_000  # the kernel refuses a single argument of 128 KiB
SCRATCH = "scratch"  # a new path that starts with this is the lane's own: kept in checkpoints, never in its patch
# Running Python writes these; they are never part of a change. A pathspec, so the repo's .gitignore cannot undo it.
_COMPILED = (":(exclude,glob)**/*.pyc", ":(exclude,glob)**/*.pyo", ":(exclude,glob)**/__pycache__/**")


class WorkspaceError(Exception):
    """A tool call that is refused; the message is meant for the model."""


class Workspace:
    """Trust boundary: candidate code can write anywhere in the checkout, so host git keeps its directory outside
    it (no config or hook is ever read from the checkout) and runs with global and system config off.
    One lock covers the tools that touch files, so a running command cannot swap a path under a check."""

    def __init__(self, brief_dir, root, *, runner=None):
        self.brief = Path(brief_dir).resolve()
        self.pack = taskpack.load(self.brief)
        self.base = (self.brief / "BASE").read_text().strip()
        root = Path(root).resolve()
        self.repo, self.git_dir, self.patch = root / "repo", root / "git", root / "submission.patch"
        self._runner = runner
        self.sandbox_error = None  # set when the sandbox itself failed: callers never decide that from a message
        self._lock = threading.Lock()

    def _git(self, *args, tree=None):
        tree = tree or self.repo
        done = verdict._git(["-c", "core.excludesFile=/dev/null", "-c", "core.attributesFile=/dev/null",
                             f"--git-dir={self.git_dir}", f"--work-tree={tree}", *args], cwd=tree)
        if done.returncode:
            raise WorkspaceError(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()}")
        return done.stdout

    def clone(self) -> str:
        with self._lock:
            if self.repo.is_dir():
                return "already cloned; your edits are kept"
            self._checkout(b"")
            return f"cloned at {self.base[:12]}"

    def restore(self, patch: bytes) -> None:
        """Make the checkout exactly BASE plus this snapshot, also on a fresh disk. A bad patch changes nothing."""
        with self._lock:
            self._checkout(patch)

    def _checkout(self, patch: bytes):
        # The checkout gets its name only once it is complete, so one that died is done again.
        partial = self.repo.with_name("repo.partial")
        _remove(partial)
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        if not self.repo.is_dir():
            shutil.rmtree(self.git_dir, ignore_errors=True)
            done = verdict._git(["clone", "-q", "--bare", str(self.brief / "repo.bundle"), str(self.git_dir)])
            if done.returncode:
                raise WorkspaceError(f"clone failed: {done.stderr.decode(errors='replace').strip()}")
        for stale in ("index", "index.lock", "HEAD.lock"):
            (self.git_dir / stale).unlink(missing_ok=True)
        partial.mkdir()
        self._git("checkout", "-q", "-f", "--detach", self.base, tree=partial)
        if patch:  # untrusted; git apply itself refuses paths inside .git and beyond symlinks
            saved = self.git_dir / "restore.patch"
            saved.write_bytes(patch)
            self._git("apply", "--binary", str(saved), tree=partial)
        # The old tree is moved aside first and deleted afterwards: a run can build one too deep to delete, and that
        # must not leave a half-deleted checkout behind.
        old = self.repo.with_name(f"repo.old-{uuid.uuid4().hex}")
        if self.repo.is_dir():
            self.repo.rename(old)
        partial.rename(self.repo)
        try:
            _remove(old)
        except (OSError, RecursionError):
            pass  # ponytail: left on disk; the lane folder is thrown away with the run

    def _need_clone(self):
        if not self.repo.is_dir():
            raise WorkspaceError("call clone first")

    def _own_checkout(self):
        """A command can take away the checkout's own permissions, which would lock out every tool after it."""
        self.repo.chmod(self.repo.stat().st_mode | 0o700)

    def _resolve(self, path: str) -> Path:
        self._need_clone()
        parts = Path(path).parts
        if not parts or Path(path).is_absolute() or ".." in parts or ".git" in parts:
            raise WorkspaceError(f"path must be relative, inside the checkout: {path!r}")
        try:  # a NUL byte or a symlink loop
            target = (self.repo / path).resolve()
            target.stat()
        except FileNotFoundError:
            pass
        except (ValueError, RuntimeError, OSError) as err:
            raise WorkspaceError(f"unusable path: {path!r}") from err
        if self.repo not in target.parents or ".git" in target.relative_to(self.repo).parts:
            raise WorkspaceError(f"path leads outside the checkout: {path!r}")
        return target

    def read(self, path: str) -> str:
        with self._lock:
            target = self._resolve(path)
            try:
                if not target.is_file():  # also keeps a pipe from blocking the server
                    raise WorkspaceError(f"not a file: {path!r}")
                with target.open(encoding="utf-8", errors="replace") as f:
                    return f.read(READ_LIMIT)
            except OSError as err:
                raise WorkspaceError(f"cannot read {path!r}: {err.strerror}") from err

    def write(self, path: str, text: str) -> str:
        with self._lock:
            target = self._resolve(path)
            if self.pack.is_repo_protected(target.relative_to(self.repo).as_posix()):
                raise WorkspaceError(f"protected path: {path!r}")
            try:
                if target.exists() and not target.is_file():
                    raise WorkspaceError(f"not a file: {path!r}")
                data = text.encode("utf-8")  # before the file is opened, so bad text loses nothing
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            except UnicodeEncodeError as err:
                raise WorkspaceError("text is not valid Unicode") from err
            except OSError as err:
                raise WorkspaceError(f"cannot write {path!r}: {err.strerror}") from err
            return f"wrote {path}"

    def run(self, command: str) -> dict:
        with self._lock:
            self._need_clone()
            try:
                size = len(command.encode("utf-8"))
            except UnicodeEncodeError as err:
                raise WorkspaceError("command is not valid Unicode") from err
            if "\0" in command or size > COMMAND_LIMIT:
                raise WorkspaceError(f"command must be at most {COMMAND_LIMIT} bytes, without NUL")
            self._own_checkout()
            runner = self._runner or (lambda c, d, t: verdict._run_sandboxed(c, d, timeout=t))
            try:
                code, out, err, timed_out = runner(command, self.repo, RUN_TIMEOUT)
            except verdict.SandboxUnavailableError as failure:
                self.sandbox_error = failure
                raise
            return {"exit_code": code, "stdout": out[-OUTPUT_LIMIT:], "stderr": err[-OUTPUT_LIMIT:],
                    "timed_out": timed_out}

    def submit(self) -> dict:
        with self._lock:
            patch, names, left_out = self._diff(leave_out=True)
            ignored = self._git("ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z")
            partial = self.patch.with_suffix(".partial")
            partial.write_bytes(patch)
            partial.replace(self.patch)  # an earlier patch is never left half overwritten
            return {"patch_bytes": len(patch), "files": _names(names), "ignored": _names(ignored),
                    "left_out": _names(left_out)}

    def snapshot(self) -> bytes:
        """Every change since BASE but compiled Python, for a checkpoint; `restore` takes it back."""
        with self._lock:
            return self._diff()[0]

    def _diff(self, *, leave_out: bool = False) -> tuple[bytes, bytes, bytes]:
        """The patch, the files in it, and, with `leave_out`, the changed files it must not hold: those the
        verifier would refuse and the lane's own scratch files."""
        self._need_clone()
        self._own_checkout()
        # git would run a nested repo's own config on the host (fsmonitor, filters), so none may exist.
        # A folder that cannot be listed could hide one, so it is refused too.
        for folder, dirs, files in os.walk(self.repo, onerror=self._unlistable):
            if ".git" in (dirs + files) and Path(folder) != self.repo:
                raise WorkspaceError(f"remove the nested repository in {self._shown(folder)}")
        # A fresh index each time: nothing from a refused or interrupted submit stays behind.
        for stale in ("index", "index.lock"):
            (self.git_dir / stale).unlink(missing_ok=True)
        self._git("read-tree", self.base)
        self._git("add", "-A", "--", ".", *_COMPILED)
        diff = ("diff", "--cached", "--full-index", "--no-ext-diff", "--no-textconv", "--no-renames")
        names = (*diff, "--name-only", "-z", self.base, "--")
        at_base = set(self._git("ls-tree", "-r", "--name-only", "-z", self.base).split(b"\0"))
        refused = self._git(*names).split(b"\0") if leave_out else []
        left_out = b"".join(raw + b"\0" for raw in refused if raw and self._kept_out(raw, raw in at_base))
        if left_out:  # back to BASE in the index only: a model cannot undo a protected change, so it must not block
            listed = self.git_dir / "left-out"
            listed.write_bytes(left_out)
            self._git("--literal-pathspecs", "reset", "-q", self.base, f"--pathspec-from-file={listed}",
                      "--pathspec-file-nul")
        return self._git(*diff, "--binary", self.base, "--"), self._git(*names), left_out

    def _kept_out(self, raw: bytes, existing: bool) -> bool:
        if not existing and raw.startswith(SCRATCH.encode()):
            return True
        return verdict.off_limits(self.pack, os.fsdecode(raw), existing=existing)

    def _unlistable(self, err):
        raise WorkspaceError(f"cannot list {self._shown(err.filename)}; fix its permissions")

    def _shown(self, path) -> str:
        return os.fsencode(Path(path).relative_to(self.repo)).decode(errors="replace")


def _remove(tree: Path):
    """rmtree, also for folders a command locked."""
    if not tree.is_dir() or tree.is_symlink():
        tree.unlink(missing_ok=True)
        return
    os.chmod(tree, 0o700)
    for folder, dirs, _ in os.walk(tree):
        for name in dirs:  # before walk goes into it
            if not os.path.islink(os.path.join(folder, name)):
                os.chmod(os.path.join(folder, name), 0o700)
    shutil.rmtree(tree)


def _names(raw: bytes) -> list[str]:
    names = sorted(n.decode(errors="replace") for n in raw.split(b"\0") if n)
    more = len(names) - NAME_LIMIT
    return names[:NAME_LIMIT] + ([f"... and {more} more"] if more > 0 else [])
