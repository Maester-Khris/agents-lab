"""The verifier: the only place a patch meets the hidden check.

`dev` is a capped oracle over the visible check, so agents cannot tune against the grading side by submitting often.
`final` answers once per run with pass or fail and nothing else; the numbers stay in the run log for the host.
Known limit: in a pack without `serve`, the candidate's code shares the sandbox with the hidden check.
"""
import base64
import hashlib
import json
import subprocess
import sys
import threading
from pathlib import Path

_LAB = Path(__file__).resolve().parent.parent
sys.path[:0] = [p for p in (str(_LAB / "host"), str(_LAB / "job" / "wrapper")) if p not in sys.path]

import taskpack  # noqa: E402
import verdict  # noqa: E402
from runlog import Conflict  # noqa: E402

PATCH_LIMIT = 2_000_000
KEEP_LIMIT = 900_000  # the patch as stored: a Firestore document holds 1 MiB
DEV, FINAL = "verifier-dev", "verifier-final"


class DevLimit(Exception):
    """No dev checks left in this run."""


class VerifierError(Exception):
    """The check could not run; this says nothing about the patch."""


def _kept(patch: bytes) -> dict:
    """The patch as the run record stores it: whole, or only its size."""
    if len(patch) > KEEP_LIMIT:  # never shorter once stored, so a huge patch is not copied to learn that
        return {"not_kept": len(patch)}
    try:
        field, value = "text", patch.decode("utf-8")
    except UnicodeDecodeError:
        field, value = "base64", base64.b64encode(patch).decode("ascii")
    if len(json.dumps(value)) > KEEP_LIMIT:  # measured as stored: escaping can double it, or worse
        return {"not_kept": len(patch)}
    return {field: value}


class Verifier:
    def __init__(self, holdout_dir, bundle, store, run_id, *, max_dev=5, repeats=3, timeout=600, fence=0,
                 sandbox=None):
        holdout = Path(holdout_dir)
        self.pack = taskpack.load(holdout)
        self.base = (holdout / "BASE").read_text().strip()
        self.bundle, self.store, self.run_id = Path(bundle), store, run_id
        self.max_dev, self.repeats, self.timeout, self.fence = max_dev, repeats, timeout, fence
        self.sandbox = sandbox  # where grading runs the patch's code; None is bwrap (verdict.grade)
        self._lock = threading.Lock()  # one grading at a time: the count and the write stay together

    def _events(self, node):
        return [e for e in self.store.events(self.run_id) if e["node"] == node]

    def _grade(self, patch: bytes, final: bool) -> dict:
        if len(patch) > PATCH_LIMIT:
            return {"verdict": "fail", "reason": "patch too large", "sandbox": None}
        if not patch.strip():
            return {"verdict": "fail", "reason": "patch is empty", "sandbox": None}
        # The reason can quote the hidden check, so it stays on the cause, for the host; the message says nothing.
        try:
            result = verdict.grade(self.pack, patch, self.bundle, self.base, repeats=self.repeats,
                                   timeout=self.timeout, final=final, sandbox=self.sandbox)
        except (OSError, subprocess.SubprocessError) as err:
            raise VerifierError("the check could not run") from err
        if result["verdict"] == "error":
            raise VerifierError("the check could not run") from RuntimeError(result["reason"])
        return result

    def dev(self, patch: bytes) -> dict:
        digest = hashlib.sha256(patch).hexdigest()
        with self._lock:
            seen = self._events(DEV)
            step = next((e["step"] for e in seen if e["step"] == digest), None)
            taken = len(seen) + (step is None)
            if step is None and len(seen) >= self.max_dev:
                raise DevLimit(f"all {self.max_dev} dev checks are used")
            event = self.store.begin(self.run_id, DEV, digest, "tool", {"patch": digest}, fence=self.fence)
            if event["state"] != "done":
                result = self._grade(patch, final=False)
                event = self.store.finish(self.run_id, DEV, digest,
                                          {"passed": result["verdict"] == "pass", "reason": result["reason"]},
                                          fence=self.fence)
            return {**event["response"], "remaining": max(0, self.max_dev - taken)}

    def _keep(self, patch: bytes, digest: str) -> None:
        """Put the patch in the run log before grading it: its file does not outlive a cloud job.

        A record of its own, so it never shares a Firestore document with the verdict. It sits under the final node
        with no verdict in it, which is what readers of that node look for.
        """
        event = self.store.begin(self.run_id, FINAL, "patch", "tool", {"patch": digest}, fence=self.fence)
        if event["state"] != "done":
            self.store.finish(self.run_id, FINAL, "patch", {"patch": digest, **_kept(patch)}, fence=self.fence)

    def final(self, patch: bytes) -> str:
        digest = hashlib.sha256(patch).hexdigest()
        with self._lock:
            # One fixed step with the patch in the request: the log itself refuses a second patch (Conflict).
            event = self.store.begin(self.run_id, FINAL, "final", "tool", {"patch": digest}, fence=self.fence)
            if event["state"] != "done":
                self._keep(patch, digest)
                event = self.store.finish(self.run_id, FINAL, "final", self._grade(patch, final=True),
                                          fence=self.fence)
            return "pass" if event["response"]["verdict"] == "pass" else "fail"
