"""The researcher's tool calls: MCP schemas, logged execution, checkpoints and dev_check."""
from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import mcp

import mcp_server
from contract import CHANGES_FILES, lane_node
from researcher_common import InfraFailure, spill_response, unspill_response
from runlog import Conflict
from verifier import DevLimit, VerifierError
from workspace import WorkspaceError

_MCP_TOOLS = ("clone", "read", "write", "run", "submit")
_TOOL_KEYS = {
    "clone": frozenset(),
    "read": frozenset({"path"}),
    "write": frozenset({"path", "text"}),
    "run": frozenset({"command"}),
    "submit": frozenset(),
}


@dataclass(frozen=True)
class SubmitInfo:
    path: str
    sha256: str
    bytes: int


@asynccontextmanager
async def open_mcp_tools(workspace, *, dev_check: bool = True):
    err: Exception | None = None
    async with mcp.Client(mcp_server.build(workspace), read_timeout_seconds=400) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        schemas = [
            {
                "type": "function",
                "function": {
                    "name": tools[name].name,
                    "description": tools[name].description or "",
                    "parameters": tools[name].input_schema,
                },
            }
            for name in _MCP_TOOLS
        ]
        if dev_check:
            schemas.append({
                "type": "function",
                "function": {
                    "name": "dev_check",
                    "description": "Grade the last submitted patch with the dev check. A pass ends your work, so submit and "
                    "check only when the change is complete.",
                    "parameters": {"type": "object", "properties": {}},
                },
            })
        try:
            yield client, schemas
        except Exception as exc:
            # Keep anyio's task group from wrapping caller errors in an ExceptionGroup on exit.
            err = exc
    if err is not None:
        raise err


def _is_utf8_str(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _checkpoint_path(spec, step: int) -> Path:
    return Path(spec.lane_root).resolve() / "checkpoints" / f"step-{step}.patch"


def _submit_from_checkpoint(path: Path, sha256: str, size: int | None = None) -> SubmitInfo:
    if size is None:
        try:
            size = path.stat().st_size
        except OSError as err:
            raise InfraFailure("cannot stat checkpoint") from err
    return SubmitInfo(str(path), sha256, size)


def _run_dev_check(spec, last_submit: SubmitInfo | None) -> tuple[bool, str | None, str | None]:
    if last_submit is None:
        return False, None, "submit first"
    try:
        patch = Path(last_submit.path).read_bytes()
    except OSError as err:
        raise InfraFailure("missing submit checkpoint") from err
    if hashlib.sha256(patch).hexdigest() != last_submit.sha256:
        raise InfraFailure("submit checkpoint changed")
    try:
        verdict_dict = spec.dev_check(patch)
    except DevLimit as err:
        return False, None, str(err)
    except VerifierError:
        # VerifierError's cause quotes the hidden check, so drop it.
        raise InfraFailure("VerifierError") from None
    except Conflict:
        raise InfraFailure("Conflict") from None
    return True, json.dumps(verdict_dict, sort_keys=True), None


async def logged_tool_call(
    spec, client, step: int, name: str, raw_args, last_submit: SubmitInfo | None
) -> tuple[dict, SubmitInfo | None]:
    node = lane_node(spec.lane_id)
    expected = frozenset() if name == "dev_check" and spec.dev_command is not None else _TOOL_KEYS.get(name)
    # Validate before begin so the logged request fixes whether arguments were usable.
    usable = (
        expected is not None
        and isinstance(raw_args, dict)
        and frozenset(raw_args) == expected
        and all(_is_utf8_str(v) for v in raw_args.values())
    )
    request = {"tool": name, "args": raw_args if usable else {"raw": raw_args}}

    event = spec.store.begin(spec.run_id, node, step, "tool", request, fence=spec.fence, admit=spec.admit)
    if event["state"] == "done":
        response = unspill_response(spec.lane_root, node, step, event["response"])
        if response["tool"] == "submit" and response["ok"]:
            return response, _submit_from_checkpoint(_checkpoint_path(spec, step), response["workspace_sha"])
        return response, last_submit

    if expected is None:
        ok, result, error = False, None, f"unknown tool: {name[:100]}"
    elif not usable:
        ok, result, error = False, None, f"unusable arguments for {name}"
    elif name == "dev_check":
        ok, result, error = _run_dev_check(spec, last_submit)
    else:
        res = await client.call_tool(name, raw_args)
        # Never infer sandbox failure from output text, which candidate code controls.
        if spec.workspace.sandbox_error is not None:
            raise InfraFailure("sandbox")
        text = "".join(b.text for b in res.content if getattr(b, "text", None) is not None)
        ok = not res.is_error
        result, error = (text, None) if ok else (None, text)

    workspace_sha: str | None = None
    checkpoint_size: int | None = None
    checkpoint = _checkpoint_path(spec, step)
    if name in CHANGES_FILES:
        # Checkpoint every mutating tool, even on unusable arguments or a failed call.
        try:
            # A submit's checkpoint is the lane's patch, which leaves out what the verifier would refuse.
            patch = spec.workspace.patch.read_bytes() if name == "submit" and ok else spec.workspace.snapshot()
        except (WorkspaceError, OSError) as err:
            ok, error, workspace_sha = False, str(err), "unavailable"
        else:
            try:
                checkpoint.parent.mkdir(parents=True, exist_ok=True)
                partial = checkpoint.with_name(checkpoint.name + ".partial")
                partial.write_bytes(patch)
                partial.replace(checkpoint)
            except OSError as err:
                raise InfraFailure("cannot write checkpoint") from err
            workspace_sha = hashlib.sha256(patch).hexdigest()
            checkpoint_size = len(patch)

    response = {"tool": name[:100], "ok": ok, "result": result, "error": error, "workspace_sha": workspace_sha}
    stored = spill_response(spec.lane_root, node, step, response)
    spec.store.finish(spec.run_id, node, step, stored, fence=spec.fence)

    if name == "submit" and ok:
        assert workspace_sha is not None
        return response, _submit_from_checkpoint(checkpoint, workspace_sha, checkpoint_size)
    return response, last_submit
