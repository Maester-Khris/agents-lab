"""The researcher's tools: one checkout of the brief's repo, with read, write, run and submit held inside it."""
import os
import shutil
import sys
import threading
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
            # The checkout gets its name only once it is complete, so a clone that died is done again.
            partial = self.repo.with_name("repo.partial")
            for leftover in (self.git_dir, partial):
                shutil.rmtree(leftover, ignore_errors=True)
            self.repo.parent.mkdir(parents=True, exist_ok=True)
            done = verdict._git(["clone", "-q", "--bare", str(self.brief / "repo.bundle"), str(self.git_dir)])
            if done.returncode:
                raise WorkspaceError(f"clone failed: {done.stderr.decode(errors='replace').strip()}")
            partial.mkdir()
            self._git("checkout", "-q", "--detach", self.base, tree=partial)
            partial.rename(self.repo)
            return f"cloned at {self.base[:12]}"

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
            code, out, err, timed_out = runner(command, self.repo, RUN_TIMEOUT)
            return {"exit_code": code, "stdout": out[-OUTPUT_LIMIT:], "stderr": err[-OUTPUT_LIMIT:],
                    "timed_out": timed_out}

    def submit(self) -> dict:
        with self._lock:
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
            self._git("add", "-A")
            diff = ("diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames")
            patch = self._git(*diff, "--binary", self.base, "--")
            names = self._git(*diff, "--name-only", "-z", self.base, "--")
            ignored = self._git("ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z")
            partial = self.patch.with_suffix(".partial")
            partial.write_bytes(patch)
            partial.replace(self.patch)  # an earlier patch is never left half overwritten
            return {"patch_bytes": len(patch), "files": _names(names), "ignored": _names(ignored)}

    def _unlistable(self, err):
        raise WorkspaceError(f"cannot list {self._shown(err.filename)}; fix its permissions")

    def _shown(self, path) -> str:
        return os.fsencode(Path(path).relative_to(self.repo)).decode(errors="replace")


def _names(raw: bytes) -> list[str]:
    names = sorted(n.decode(errors="replace") for n in raw.split(b"\0") if n)
    more = len(names) - NAME_LIMIT
    return names[:NAME_LIMIT] + ([f"... and {more} more"] if more > 0 else [])
