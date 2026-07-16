"""
src/mcp_servers/filesystem_git_client.py

Shared MCP client connection helper for the Filesystem/Git server, same
pattern as graph_memory_client.py: one place that spawns
filesystem_git_server.py and opens a session against it, so
discovery_node.py and context_node.py don't each duplicate that
stdio-connection boilerplate.

Usage in a node:

    from mcp_servers.filesystem_git_client import filesystem_git_session

    async def discovery_node(state):
        ...
        async with filesystem_git_session() as session:
            await session.call_tool("clone_repo_tool", {...})
"""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

try:
    # works when loaded as mcp_servers.filesystem_git_client (src/ on path) -
    # this is how discovery_node.py / context_node.py load it
    from mcp_servers.mcp_client_utils import unwrap_tool_result
except ImportError:
    # works when loaded as a bare sibling module (src/mcp_servers/ on path) -
    # this is how a standalone verify script would load it
    from mcp_client_utils import unwrap_tool_result  # re-exported for existing callers

SERVER_SCRIPT = Path(__file__).resolve().parent / "filesystem_git_server.py"


@asynccontextmanager
async def filesystem_git_session():
    """Spawns filesystem_git_server.py as a subprocess and yields an
    initialized ClientSession connected to it over stdio. Same
    open-per-call, close-at-block-exit lifecycle as graph_memory_session()."""
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session