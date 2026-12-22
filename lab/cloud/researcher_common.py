"""What the researcher's modules share: its infrastructure failure, and spilling a large response out of the log."""
import hashlib
import json
from pathlib import Path

SPILL_LIMIT = 8192


class InfraFailure(Exception):
    """Something around the agent broke; it says nothing about the agent's work."""


def spill_response(lane_root: Path, node: str, step: int, response: dict) -> dict:
    data = json.dumps(response, sort_keys=True, separators=(",", ":")).encode()
    if len(data) <= SPILL_LIMIT:
        return response
    pointer = f"artifacts/{node}-{step}"
    target = Path(lane_root) / pointer
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".partial")
        partial.write_bytes(data)
        partial.replace(target)
    except OSError as err:
        raise InfraFailure("cannot spill a response") from err
    held = {"pointer": pointer, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    if "tool" in response:  # resume and the log check read these without the file
        held.update({k: response[k] for k in ("tool", "ok", "workspace_sha")})
    return held


def unspill_response(lane_root: Path, node: str, step: int, response: dict) -> dict:
    if "pointer" not in response:
        return response
    if response["pointer"] != f"artifacts/{node}-{step}":
        raise InfraFailure("unexpected spill pointer")
    try:
        data = (Path(lane_root) / response["pointer"]).read_bytes()
    except OSError as err:
        raise InfraFailure("cannot read a spilled response") from err
    if hashlib.sha256(data).hexdigest() != response["sha256"]:
        raise InfraFailure("a spilled response changed")
    return json.loads(data)
