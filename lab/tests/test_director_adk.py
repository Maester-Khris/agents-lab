"""The director inside ADK: an agent with no model, and an entry point that owns the fence."""
import ast
import asyncio
from types import SimpleNamespace

import pytest
from google.adk.agents import BaseAgent

import taskpack
from conftest import LAB, make_pack
from director_adk import Director, DirectorAgent
from runlog import MemoryStore, StaleWriter
from test_director_grade import StubVerifier
from test_director_run import MODEL, OK, Lanes, no_answer
from director_start import DirectorConfig


def director(tmp_path, lanes):
    store, made = MemoryStore(), []

    def factory(run_id, *, fence, max_dev):
        made.append((run_id, fence, max_dev))
        return StubVerifier(store, fence=fence)

    config = DirectorConfig(5000, 20, MODEL, MODEL, 999, tmp_path / "brief", tmp_path / "work",
                            no_answer)
    d = Director(store, config, verifier_factory=factory, run_lane=lanes,
                 workspace_factory=lambda brief, root: SimpleNamespace(root=root))
    d.start("r", taskpack.load(make_pack(tmp_path / "pack")))
    return d, store, made


def test_the_agent_has_no_model():
    assert issubclass(DirectorAgent, BaseAgent) and "model" not in DirectorAgent.model_fields


def test_the_director_imports_neither_of_the_researchers_frameworks():
    files = sorted((LAB / "cloud").glob("director_*.py"))
    assert len(files) == 5
    names = set()
    for path in files:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
    assert not names & {"langgraph", "litellm", "mcp"} and not [n for n in names if n.startswith(("researcher", "langchain"))]


def test_start_and_ticks_finish_the_run(tmp_path):
    d, store, made = director(tmp_path, Lanes(alpha=[OK], beta=[OK]))
    assert store.get("r")["status"] == "created"
    assert asyncio.run(d.tick("r", 0)) == "running"
    assert asyncio.run(d.tick("r", 0)) == "passed" == store.get("r")["status"]
    assert made == [("r", 0, 4), ("r", 0, 4)]


def test_taking_over_shuts_the_old_owner_out(tmp_path):
    d, store, made = director(tmp_path, Lanes(alpha=[{**OK, "raise": RuntimeError("boom")}, OK], beta=[OK]))
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(d.tick("r", 0))
    fence = store.take_over("r")
    before = store.get("r"), store.events("r")
    with pytest.raises(StaleWriter):
        asyncio.run(d.tick("r", 0))
    assert (store.get("r"), store.events("r")) == before
    assert asyncio.run(d.tick("r", fence)) == "running" and asyncio.run(d.tick("r", fence)) == "passed"
    assert made[-1] == ("r", fence, 4)


def test_tick_never_creates_a_run(tmp_path):
    d, store, _ = director(tmp_path, Lanes())
    with pytest.raises(KeyError):
        asyncio.run(d.tick("missing", 0))
    with pytest.raises(KeyError):
        store.get("missing")


def test_each_tick_goes_through_the_adk_runner(tmp_path, monkeypatch):
    seen = []
    real = DirectorAgent._run_async_impl

    async def spy(self, ctx):
        seen.append((ctx.session.state["run_id"], ctx.session.state["fence"], self.name))
        async for event in real(self, ctx):
            yield event

    monkeypatch.setattr(DirectorAgent, "_run_async_impl", spy)
    d, _, _ = director(tmp_path, Lanes(alpha=[OK], beta=[OK]))
    asyncio.run(d.tick("r", 0))
    assert seen == [("r", 0, "director")]
