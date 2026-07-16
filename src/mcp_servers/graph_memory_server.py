"""
src/mcp_servers/graph_memory_server.py

Graph/Memory MCP Server — Phase 2, step 1.

Wraps graph_loader.py's functions (the ONLY file in the codebase that
touches a Neo4j connection) as MCP tools, so discovery_node.py and
analysis_node.py can eventually call them over the MCP protocol
(stdio transport) instead of importing graph_loader.py directly and
running in-process.

This file does NOT contain new graph logic. Every tool below is a thin
wrapper around an existing function in graph_loader.py. The one
exception is sample_queries_tool, which returns structured data instead
of printing to stdout — an MCP client needs data back, not console
output, so the underlying Cypher is unchanged but the return shape is.

IMPORTANT — import path fix:
This file lives one level below src/ (in src/mcp_servers/), but
graph_loader.py lives directly in src/. An MCP client spawns this file
as a subprocess, and we can't rely on PYTHONPATH being set correctly at
launch time — so we explicitly add src/ to sys.path BEFORE importing
graph_loader, computed from this file's own location rather than cwd.
This must happen before the graph_loader import, not after.
"""

import sys
from pathlib import Path

# --- path fix: make src/ importable regardless of cwd or subprocess spawn ---
SRC_DIR = Path(__file__).resolve().parent.parent  # mcp_servers/ -> src/
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from dotenv import load_dotenv
load_dotenv(SRC_DIR.parent / ".env")  # -> codegraph/.env — correct for your layout

env_path = SRC_DIR.parent / ".env"
result = load_dotenv(env_path)
print(f"DEBUG: loading .env from {env_path}", file=sys.stderr)
print(f"DEBUG: load_dotenv returned {result}", file=sys.stderr)
print(f"DEBUG: file exists = {env_path.exists()}", file=sys.stderr)
from mcp.server.fastmcp import FastMCP

from graph_loader import (
    get_driver,
    wipe_and_setup,
    push_nodes,
    push_edges,
    find_impacted_functions,
)

mcp = FastMCP("graph-memory")

# --- driver lifecycle -------------------------------------------------
# This server is a long-lived process handling many tool calls over its
# lifetime, unlike discovery_node/analysis_node which each open a fresh
# short-lived connection per run. So the driver is created once, lazily,
# on first use, and reused for every subsequent tool call rather than
# reopened each time.
_driver = None


def _get_shared_driver():
    global _driver
    if _driver is None:
        _driver = get_driver()
        _driver.verify_connectivity()
    return _driver


@mcp.tool()
def wipe_and_setup_tool() -> dict:
    """Wipe all existing graph data and (re)create the uniqueness
    constraint on Function.qualified_name. Direct wrap of
    graph_loader.wipe_and_setup — destructive, intended to be called
    once per fresh load, same as it was called in discovery_node."""
    driver = _get_shared_driver()
    wipe_and_setup(driver)
    return {"status": "ok", "message": "graph wiped and constraint (re)created"}


@mcp.tool()
def push_nodes_tool(nodes: list[dict]) -> dict:
    driver = _get_shared_driver()
    result = push_nodes(driver, nodes)
    return {"status": "ok", "nodes_pushed": len(nodes), "nodes_created": result["nodes_created"]}


@mcp.tool()
def push_edges_tool(edges: list[dict]) -> dict:
    driver = _get_shared_driver()
    result = push_edges(driver, edges)
    return {"status": "ok", "edges_pushed": len(edges), "relationships_created": result["relationships_created"]}
    


@mcp.tool()
def find_impacted_functions_tool(target_qualified_name: str, max_depth: int = 5) -> dict:
    """Walk the graph backwards from target_qualified_name to find every
    function that calls it, directly or indirectly, up to max_depth hops
    away. Direct wrap of graph_loader.find_impacted_functions."""
    driver = _get_shared_driver()
    results = find_impacted_functions(driver, target_qualified_name, max_depth=max_depth)
    return {"target": target_qualified_name, "max_depth": max_depth, "impacted": results}


@mcp.tool()
def pick_most_called_function_tool(exclude: list[str] | None = None) -> dict:
    """Fallback picker: returns whichever function has the most direct
    callers, excluding any qualified_name already in `exclude`. This is
    the exact query analysis_node.py's _pick_most_called_function() ran
    directly against its own driver - moved here so analysis_node no
    longer needs any direct Neo4j import at all, for any code path."""
    exclude = exclude or []
    driver = _get_shared_driver()
    with driver.session() as session:
        result = session.run("""
            MATCH (caller:Function)-[:CALLS]->(f:Function)
            WHERE NOT f.qualified_name IN $exclude
            RETURN f.qualified_name AS fn, count(caller) AS num_callers
            ORDER BY num_callers DESC
            LIMIT 1
        """, exclude=exclude)
        record = result.single()
    return {"qualified_name": record["fn"] if record else None}


@mcp.tool()
def sample_queries_tool() -> dict:
    """Run the same two 'prove the load worked' queries as
    graph_loader.sample_queries, but return the results as structured
    data instead of printing them — sample_queries() prints because it
    was written for a script's stdout, but an MCP client needs the data
    itself. Same Cypher, different return shape."""
    driver = _get_shared_driver()
    with driver.session() as session:
        top_called = session.run("""
            MATCH (caller:Function)-[:CALLS]->(f:Function)
            RETURN f.qualified_name AS fn, count(caller) AS num_callers
            ORDER BY num_callers DESC
            LIMIT 5
        """)
        top_called_list = [dict(record) for record in top_called]

        most_called = session.run("""
            MATCH (caller:Function)-[:CALLS]->(f:Function)
            RETURN f.qualified_name AS fn, collect(caller.qualified_name) AS callers
            ORDER BY size(callers) DESC
            LIMIT 1
        """)
        most_called_record = most_called.single()
        most_called_detail = dict(most_called_record) if most_called_record else None

    return {
        "top_called_functions": top_called_list,
        "most_called_function_callers": most_called_detail,
    }


if __name__ == "__main__":
    # stdio transport - no banner/output on start is expected and correct.
    # An MCP client connects and calls tools; nothing prints until then.
    mcp.run()