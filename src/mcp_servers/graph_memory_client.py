"""
src/mcp_servers/graph_memory_client.py

Shared MCP client connection helper for the Graph/Memory server.

Both discovery_node.py and analysis_node.py need to spawn
graph_memory_server.py and open a session against it. Rather than
duplicate that stdio-connection boilerplate in both node files, it lives
here once - same instinct as graph_loader.py itself ("this file is the
ONLY place that touches a database connection"), just one layer up: this
is now the only place that touches the MCP client connection.

Usage in a node:

    from mcp_servers.graph_memory_client import graph_memory_session

    async def discovery_node(state):
        ...
        async with graph_memory_session() as session:
            await session.call_tool("wipe_and_setup_tool", {})
            await session.call_tool("push_nodes_tool", {"nodes": graph_nodes})

Each node opens its OWN session per call and lets it close at the end of
the `async with` block - this mirrors the existing discipline where
discovery_node/analysis_node each open their own short-lived Neo4j
`driver` per run rather than sharing one across the app. The MCP session
here is the same idea, one layer higher: no shared connection lives in
CodegraphState, since state must stay plain/serializable data only
(same reasoning as why `driver` was never part of state).
"""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

try:
    # works when loaded as mcp_servers.graph_memory_client (src/ on path) -
    # this is how discovery_node.py / analysis_node.py load it
    from mcp_servers.mcp_client_utils import unwrap_tool_result
except ImportError:
    # works when loaded as a bare sibling module (src/mcp_servers/ on path) -
    # this is how verify_graph_memory_client.py loads it, run standalone
    from mcp_client_utils import unwrap_tool_result  # re-exported for existing callers

SERVER_SCRIPT = Path(__file__).resolve().parent / "graph_memory_server.py"


@asynccontextmanager
async def graph_memory_session():
    """Spawns graph_memory_server.py as a subprocess and yields an
    initialized ClientSession connected to it over stdio. The subprocess
    and session are both torn down automatically when the `async with`
    block exits, same lifecycle as a `with driver.session()` block."""
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session