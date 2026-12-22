"""A lane for the researcher tests: real store, gate and workspace; stub runner and fake dev check."""
import asyncio
import subprocess

import brief
from conftest import make_pack
from contract import LaneSpec, Model
from gate import gate
from helpers import make_repo
from runlog import MemoryStore
from workspace import Workspace

NODE = "lane:alpha#1"


def fake_runner(command, repo_dir, timeout):
    p = subprocess.run(command, shell=True, cwd=repo_dir, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr, False


def make_brief(tmp_path):
    pack = make_pack(tmp_path / "pack")
    make_repo(pack / "repo")
    brief.split(pack, tmp_path / "out")
    return tmp_path / "out" / "brief"


def make_spec(tmp_path, *, runner=fake_runner, complete=None, dev_check=None, dev_command="true", caps=None,
              brief=None):
    """Pass one `brief` to runs that must send identical requests: each new one has its own base commit."""
    store = MemoryStore()
    store.create("r1", {}, {"deadline": 4e9, "max_micro_usd": 10**9, "max_model_calls": 50, "max_launches": 9,
                            "max_calls": 500, **(caps or {})})
    root = tmp_path / "lane"
    return LaneSpec(
        run_id="r1", lane_name="alpha", lane_id="alpha#1", fence=0, goal="g", lane_brief="b",
        protected=("tests/",), dev_command=dev_command, lane_root=root,
        workspace=Workspace(brief or make_brief(tmp_path), root, runner=runner),
        model=Model("openai/m", "http://127.0.0.1:1/v1", 100, 1_000_000, 2_000_000),
        max_model_calls=10, token_ceiling=100_000, store=store, admit=gate(),
        dev_check=dev_check or (lambda patch: {"passed": True, "reason": "", "remaining": 1}), complete=complete)


def run(coro):
    return asyncio.run(coro)
