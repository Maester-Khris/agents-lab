"""The workspace's tools over MCP. Run: python3 mcp_server.py BRIEF_DIR ROOT (stdio)."""
import sys
from contextlib import contextmanager

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from workspace import Workspace, WorkspaceError, verdict


@contextmanager
def _told_to_the_model():
    """The SDK hides ordinary exception text from the client; a ToolError's message gets through."""
    try:
        yield
    except (WorkspaceError, verdict.SandboxUnavailableError, OSError) as err:
        raise ToolError(str(err)) from err


def build(workspace: Workspace) -> MCPServer:
    server = MCPServer("workspace")

    @server.tool()
    def clone() -> str:
        """Check out the repository you are working on. Call this first."""
        with _told_to_the_model():
            return workspace.clone()

    @server.tool()
    def read(path: str) -> str:
        """Read a text file, by path relative to the repository root."""
        with _told_to_the_model():
            return workspace.read(path)

    @server.tool()
    def write(path: str, text: str) -> str:
        """Replace a file's whole content, creating folders as needed. Protected paths are refused."""
        with _told_to_the_model():
            return workspace.write(path, text)

    @server.tool()
    def run(command: str) -> dict:
        """Run a shell command at the repository root, without network. Only the end of long output is returned."""
        with _told_to_the_model():
            return workspace.run(command)

    @server.tool()
    def submit() -> dict:
        """Save every change since the start as the patch to be graded. Files git ignores, protected files and compiled files are not included."""
        with _told_to_the_model():
            return workspace.submit()

    return server


if __name__ == "__main__":
    build(Workspace(sys.argv[1], sys.argv[2])).run()
