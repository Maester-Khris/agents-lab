"""The researcher's tool calls: one logged event each, checkpoints after every change, nothing trusted by its text."""
import hashlib
import json

import pytest

import verdict
from researcher_common import InfraFailure
from researcher_helpers import NODE, fake_runner, make_spec, run
from researcher_tools import SubmitInfo, logged_tool_call, open_mcp_tools
from runlog import Conflict, _hash_request
from verifier import DevLimit, VerifierError


def session(spec, calls, *, last=None):
    """Run the calls as steps 0, 1, ... and return the responses and the last submit."""
    async def go():
        nonlocal last
        out = []
        async with open_mcp_tools(spec.workspace, dev_check=spec.dev_command is not None) as (client, _):
            for step, (name, args) in enumerate(calls):
                response, last = await logged_tool_call(spec, client, step, name, args, last)
                out.append(response)
        return out, last

    return run(go())


def events(spec):
    return spec.store.events("r1")


def checkpoint(spec, step):
    return (spec.lane_root / "checkpoints" / f"step-{step}.patch").read_bytes()


CLONE = ("clone", {})
WRITE = ("write", {"path": "src/app.py", "text": "print('v2')\n"})


@pytest.mark.parametrize("dev_check,names", [(True, ["clone", "read", "write", "run", "submit", "dev_check"]),
                                             (False, ["clone", "read", "write", "run", "submit"])])
def test_the_schemas_are_fixed_and_in_order(tmp_path, dev_check, names):
    spec = make_spec(tmp_path)

    async def go():
        async with open_mcp_tools(spec.workspace, dev_check=dev_check) as (_, schemas):
            return schemas

    schemas = run(go())
    assert [s["function"]["name"] for s in schemas] == names
    for schema in schemas:
        assert schema["type"] == "function" and set(schema["function"]) == {"name", "description", "parameters"}
        assert schema["function"]["parameters"]["type"] == "object"


def test_calls_are_logged_and_changes_checkpointed(tmp_path):
    spec = make_spec(tmp_path)
    out, last = session(spec, [CLONE, WRITE, ("read", {"path": "src/app.py"}),
                               ("write", {"path": "tests/x", "text": "y"}), ("run", {"command": "exit 1"}),
                               ("submit", {})])
    assert [r["ok"] for r in out] == [True, True, True, False, True, True]
    assert set(out[0]) == {"tool", "ok", "result", "error", "workspace_sha"}
    assert out[2]["result"] == "print('v2')\n" and out[2]["workspace_sha"] is None and out[0]["workspace_sha"] is None
    assert out[3]["result"] is None and "protected" in out[3]["error"]
    for step in (1, 3, 4, 5):
        assert out[step]["workspace_sha"] == hashlib.sha256(checkpoint(spec, step)).hexdigest()
    patch = checkpoint(spec, 5)
    assert b"v2" in patch
    assert last == SubmitInfo(str(spec.lane_root.resolve() / "checkpoints" / "step-5.patch"),
                              hashlib.sha256(patch).hexdigest(), len(patch))
    e = events(spec)[1]
    assert (e["node"], e["kind"], e["reserved_micro_usd"]) == (NODE, "tool", 0)
    assert e["request_hash"] == _hash_request({"tool": "write", "args": WRITE[1]})


@pytest.mark.parametrize("name,args,changes", [
    ("rm", {"path": "a"}, False), ("x" * 300, {}, False), ("read", "not json", False), ("read", {}, False),
    ("write", {"path": "a"}, True), ("write", {"path": "a", "text": 1}, True),
    ("write", {"path": "a", "text": "\ud800"}, True), ("run", {"command": "true", "x": "y"}, True),
])
def test_unknown_tools_and_bad_arguments_run_nothing(tmp_path, name, args, changes):
    spec = make_spec(tmp_path)
    out, _ = session(spec, [CLONE, (name, args)])
    assert out[1]["ok"] is False and out[1]["error"] and out[1]["result"] is None and len(out[1]["tool"]) <= 100
    assert bool(out[1]["workspace_sha"]) is changes and not (spec.lane_root / "repo" / "a").exists()
    # The request holds the raw arguments: the same call replays, a different one conflicts.
    with pytest.raises(Conflict):
        session(spec, [CLONE, (name, {"other": "z"})])


def test_a_change_before_clone_has_no_snapshot(tmp_path):
    spec = make_spec(tmp_path)
    out, _ = session(spec, [WRITE])
    assert out[0]["ok"] is False and out[0]["workspace_sha"] == "unavailable"


def test_a_nested_repository_is_told_to_the_model(tmp_path):
    spec = make_spec(tmp_path)
    out, last = session(spec, [CLONE, ("run", {"command": "mkdir -p sub/.git"}), ("submit", {})])
    for response in out[1:]:
        assert response["ok"] is False and "nested" in response["error"] and response["workspace_sha"] == "unavailable"
    assert out[1]["result"] and last is None


def test_a_broken_sandbox_is_an_infra_failure_and_a_forged_one_is_not(tmp_path):
    forged = make_spec(tmp_path / "a")
    out, _ = session(forged, [CLONE, ("run", {"command": "echo SandboxUnavailableError; exit 1"})])
    assert out[1]["ok"] is True

    def broken(command, repo_dir, timeout):
        raise verdict.SandboxUnavailableError("no bwrap")

    spec = make_spec(tmp_path / "b", runner=broken)
    with pytest.raises(BaseException) as err:
        session(spec, [CLONE, ("run", {"command": "true"})])
    assert "InfraFailure" in repr(err.value)
    assert events(spec)[1]["state"] == "started"


def test_dev_check_grades_the_last_submit_only(tmp_path):
    seen = []

    def dev(patch):
        seen.append(patch)
        return {"passed": False, "reason": "slow", "remaining": 1}

    spec = make_spec(tmp_path, dev_check=dev)
    out, _ = session(spec, [CLONE, ("dev_check", {}), WRITE, ("submit", {}),
                            ("write", {"path": "src/app.py", "text": "later\n"}), ("dev_check", {})])
    assert out[1]["ok"] is False and not seen[1:]
    assert out[5]["ok"] is True and json.loads(out[5]["result"]) == {"passed": False, "reason": "slow", "remaining": 1}
    assert seen == [checkpoint(spec, 3)] and out[5]["workspace_sha"] is None


def test_dev_check_is_unknown_without_a_dev_command(tmp_path):
    out, _ = session(make_spec(tmp_path, dev_command=None), [CLONE, ("dev_check", {})])
    assert out[1]["ok"] is False


@pytest.mark.parametrize("failure", [DevLimit("all used"), VerifierError("hidden words"), Conflict("x"), "tamper"])
def test_dev_check_failures(tmp_path, failure):
    def dev(patch):
        raise failure

    spec = make_spec(tmp_path, dev_check=dev)
    _, last = session(spec, [CLONE, WRITE, ("submit", {})])
    if failure == "tamper":
        (spec.lane_root / "checkpoints" / "step-2.patch").write_bytes(b"other")
    calls = [CLONE, WRITE, ("submit", {}), ("dev_check", {})]
    if isinstance(failure, DevLimit):
        out, _ = session(spec, calls, last=last)
        assert out[3]["ok"] is False and "all used" in out[3]["error"]
        return
    with pytest.raises(BaseException) as err:
        session(spec, calls, last=last)
    assert "InfraFailure" in repr(err.value) and "hidden words" not in repr(err.value)
    assert events(spec)[3]["state"] == "started"


def test_a_done_call_is_replayed_without_touching_anything(tmp_path):
    spec = make_spec(tmp_path, runner=fake_runner)
    calls = [CLONE, ("write", {"path": "big", "text": "a" * 20_000}), ("read", {"path": "big"}), ("submit", {})]
    first, last = session(spec, calls)
    assert first[2]["result"] == "a" * 20_000 and "pointer" in events(spec)[2]["response"]
    (spec.lane_root / "repo" / "big").write_text("changed since")
    again, last_again = session(spec, calls)
    assert again == first and last_again == last
    assert (spec.lane_root / "repo" / "big").read_text() == "changed since"
    assert [e["attempts"] for e in events(spec)] == [1, 1, 1, 1]
