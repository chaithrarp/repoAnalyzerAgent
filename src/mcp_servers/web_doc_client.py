"""
src/mcp_servers/web_doc_client.py

Shared MCP client connection helper for the Web/Doc server, same pattern
as graph_memory_client.py and filesystem_git_client.py: one place that
spawns web_doc_server.py and opens a session against it.
"""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

try:
    from mcp_servers.mcp_client_utils import unwrap_tool_result
except ImportError:
    from mcp_client_utils import unwrap_tool_result  # re-exported for existing callers

SERVER_SCRIPT = Path(__file__).resolve().parent / "web_doc_server.py"


@asynccontextmanager
async def web_doc_session():
    """Spawns web_doc_server.py as a subprocess and yields an initialized
    ClientSession connected to it over stdio. Same lifecycle as
    graph_memory_session() / filesystem_git_session()."""
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session