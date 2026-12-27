"""Cloud Run sandbox runner using the platform's `sandbox` CLI."""
from __future__ import annotations

from pathlib import Path
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading

_HOST_DIR = str(Path(__file__).resolve().parent.parent / "host")
if _HOST_DIR not in sys.path:
    sys.path.insert(0, _HOST_DIR)

import verdict  # noqa: E402

_WRAPPER = Path(__file__).resolve().with_name("sandbox_wrapper.py")
_SAFE_REL = re.compile(r"[A-Za-z0-9._/-]+")
_CONTROL_TIMEOUT = 30.0


def _split_output(stdout: str, nonce: str, full_stdout: bool) -> tuple[bool, str, int | None]:
    """Extract (started, command_stdout, exit_code) from wrapper-framed stdout."""
    start_marker = f"{nonce} start\n"
    start_idx = stdout.find(start_marker)
    # Full tail means output pushed the start marker out, so the command did start.
    started = start_idx != -1 or full_stdout
    body = stdout[start_idx + len(start_marker):] if start_idx != -1 else stdout
    end_match = re.search(rf"\n{re.escape(nonce)} end ([0-9]+)\n\Z", body)
    if end_match is None:
        return started, body, None
    return started, body[:end_match.start()], int(end_match.group(1))


class CloudSandbox:
    """Runs commands in Cloud Run sandboxes and delegates served cells to local bwrap."""

    kind = "cloud-run"
    cell_kind = "bwrap"

    def __init__(self, share: Path = Path("/share"), cli: str = "/usr/local/gcp/bin/sandbox"):
        self.scratch = Path(share)
        self.cli = str(cli)

    def _repo_subpath(self, repo_dir: Path) -> tuple[Path, str]:
        share_root = self.scratch.resolve()
        repo_resolved = Path(repo_dir).resolve()
        if not repo_resolved.is_dir():
            raise verdict.SandboxUnavailableError(f"repo folder does not exist: {repo_dir}")
        try:
            rel = repo_resolved.relative_to(share_root)
        except ValueError as err:
            raise verdict.SandboxUnavailableError(f"repo folder {repo_dir} is outside share {self.scratch}") from err
        rel_str = rel.as_posix()
        # A missing subpath hangs the platform CLI, "." mounts the whole share, and commas inject mount options.
        if rel_str == "." or not _SAFE_REL.fullmatch(rel_str):
            raise verdict.SandboxUnavailableError(f"invalid share subpath for sandbox mount: {rel_str!r}")
        return repo_resolved, rel_str

    def _run_control(self, *args: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [self.cli, *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={},
                timeout=_CONTROL_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            raise verdict.SandboxUnavailableError(f"sandbox {args[0]} failed: {err}") from err

    def _delete_sandbox(self, name: str) -> None:
        deleted = self._run_control("delete", "--force", name)
        if deleted.returncode == 0:
            return
        # A nonzero delete may mean the sandbox already exited; verify via list.
        listed = self._run_control("list")
        if listed.returncode != 0 or name in listed.stdout:
            raise verdict.SandboxUnavailableError(
                listed.stderr.strip() or deleted.stderr.strip() or f"sandbox {name} could not be deleted"
            )

    def _invoke(
        self,
        command: str,
        rel: str,
        timeout: float,
        filter_hex: str,
        wrapper_source: str,
        *,
        hidden_rel: str | None = None,
    ) -> tuple[str, bool, str, str, bool, int | None]:
        nonce = secrets.token_hex(16)
        name = f"t-{secrets.token_hex(8)}"
        workdir = "/pack" if hidden_rel is not None else "/pack/repo"
        argv = [
            self.cli, "do",
            f"--sandbox-name={name}",
            "--template=work",
            "--stdin=false",
            "--write=false",
            f"--workdir={workdir}",
            "--mount", f"type=volume,src=share,dst=/pack/repo,volume-subpath={rel}",
        ]
        if hidden_rel is not None:
            argv.extend(["--mount", f"type=volume,src=share,dst=/pack/hidden,volume-subpath={hidden_rel},readonly"])
        # uid "0" because the sandbox's root has no right to switch user.
        argv.extend(["--", "/usr/local/bin/python3", "-I", "-c", wrapper_source, nonce, "0", filter_hex, command])

        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                env={},
            )
        except OSError as err:
            raise verdict.SandboxUnavailableError(f"cannot start sandbox ({self.cli}): {err}") from err

        tails = [bytearray(), bytearray()]
        readers = [threading.Thread(target=verdict._drain, args=pair, daemon=True)
                   for pair in zip((proc.stdout, proc.stderr), tails)]
        for reader in readers:
            reader.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        for reader in readers:
            reader.join(timeout=10)

        full_stdout = len(tails[0]) == verdict.OUTPUT_TAIL
        stdout, stderr = (bytes(tail).decode("utf-8", errors="replace") for tail in tails)
        started, body, end_code = _split_output(stdout, nonce, full_stdout)
        if timed_out:
            self._delete_sandbox(name)
        return nonce, timed_out, body, stderr, started, end_code

    def run(
        self,
        command: str,
        repo_dir: Path,
        *,
        timeout: float,
        hidden_dir: Path | None = None,
    ) -> tuple[int, str, str, bool]:
        repo_resolved, rel = self._repo_subpath(repo_dir)
        if hidden_dir is not None and not Path(hidden_dir).is_dir():
            raise verdict.SandboxUnavailableError(f"hidden folder is not a directory: {hidden_dir}")
        filter_hex = verdict._keyring_filter().hex()
        wrapper_source = _WRAPPER.read_text(encoding="utf-8")

        hidden_copy: Path | None = None
        hidden_rel: str | None = None
        try:
            if hidden_dir is not None:
                hidden_rel = f"hidden-{secrets.token_hex(8)}"
                hidden_copy = self.scratch / hidden_rel
                try:
                    shutil.copytree(hidden_dir, hidden_copy, symlinks=True)
                except (OSError, shutil.Error) as err:
                    raise verdict.SandboxUnavailableError(f"cannot stage hidden folder: {err}") from err

            # The sandbox's root cannot pass over file permissions, so open mounted trees first.
            for folder in (repo_resolved, hidden_copy):
                if folder is not None:
                    opened = subprocess.run(
                        ["chmod", "-R", "a+rwX", "--", str(folder)],
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                    )
                    # The lane may hold files of the sandbox's root. A check that cannot be read would fail the patch.
                    if folder == hidden_copy and opened.returncode != 0:
                        raise verdict.SandboxUnavailableError("cannot open up the hidden folder's copy")

            nonce, timed_out, body, stderr, started, end_code = self._invoke(
                command, rel, timeout, filter_hex, wrapper_source, hidden_rel=hidden_rel
            )
            control_timeout = max(timeout, _CONTROL_TIMEOUT)

            try:
                if timed_out and not started:  # it hung before the command: not the command's time
                    raise verdict.SandboxUnavailableError(stderr.strip() or "the sandbox did not start in time")
                if timed_out:
                    return -1, body, stderr, True
                if end_code is not None:
                    return end_code, body, stderr, False
                if re.search(rf"(?m)^{re.escape(nonce)} refused (.+)$", stderr):
                    raise verdict.SandboxUnavailableError(stderr.strip())
                if not started:
                    raise verdict.SandboxUnavailableError(stderr.strip() or "the sandbox did not run the command")
                # Confirm with a trivial sandbox whether the platform still works (exit 137) or broke.
                _, t_to, _, t_err, _, t_end = self._invoke("true", rel, control_timeout, filter_hex, wrapper_source)
                if t_to or t_end != 0:
                    raise verdict.SandboxUnavailableError(t_err.strip() or "the sandbox ended and a probe failed")
                note = "the sandbox ended before the command did"
                err = note if not stderr else (stderr + note if stderr.endswith("\n") else f"{stderr}\n{note}")
                return 137, body, err, False
            finally:
                # Re-open anything the command wrote inside /pack/repo so the harness can read and delete it.
                _, c_to, _, c_err, _, c_end = self._invoke(
                    "chmod -R a+rwX,u-s,g-s,o-t /pack/repo", rel, control_timeout, filter_hex, wrapper_source
                )
                if c_to or c_end is None:
                    raise verdict.SandboxUnavailableError(c_err.strip() or "clean-up sandbox did not run to its end")
        finally:
            if hidden_copy is not None:
                verdict._remove_tree(hidden_copy)

    def cell(self, serve: str, score: str, repo_dir: Path, hidden_dir: Path, *, timeout: float) -> verdict.CellRun:
        """Run a served check in local bwrap because the platform's sandbox cannot nest."""
        return verdict._run_cell(serve, score, repo_dir, hidden_dir, timeout=timeout)
