"""The MCP layer exposes exactly the five tools, over the real protocol."""
import asyncio

import pytest

mcp = pytest.importorskip("mcp")

import mcp_server  # noqa: E402
from test_workspace import brief_dir, fake_runner  # noqa: E402,F401
from workspace import Workspace  # noqa: E402


def test_five_tools_and_a_round_trip(brief_dir, tmp_path):
    server = mcp_server.build(Workspace(brief_dir, tmp_path / "ws", runner=fake_runner))

    async def go():
        async with mcp.Client(server) as client:
            tools = (await client.list_tools()).tools
            assert sorted(t.name for t in tools) == ["clone", "read", "run", "submit", "write"]
            assert all(t.description for t in tools)
            early = await client.call_tool("read", {"path": "src/app.py"})
            assert early.is_error and "clone" in early.content[0].text  # the reason reaches the model
            await client.call_tool("clone", {})
            got = await client.call_tool("read", {"path": "src/app.py"})
            assert not got.is_error and "print('v1')" in got.content[0].text

    asyncio.run(go())
