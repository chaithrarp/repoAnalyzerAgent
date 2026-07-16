"""
src/mcp_servers/verify_graph_memory_client.py

Standalone MCP client — verification only, not part of the real pipeline.

Purpose: prove graph_memory_server.py actually round-trips against your
REAL Neo4j (not the stub from the boot test) before we rewire
discovery_node.py / analysis_node.py to depend on it. This is the same
"test against the real thing before swapping it in" discipline that
caught the push_edges stale-file bug earlier - no reason to skip it now
that the stakes are higher (breaking currently-working nodes).

This script does NOT import graph_memory_server.py directly. It spawns
it as a separate subprocess and talks to it over stdio via the MCP
client SDK - exactly how discovery_node/analysis_node will eventually
talk to it once rewired, and exactly how Claude Desktop or any other
MCP client would. If this script works, the protocol boundary works.

Usage (from your project root, same place you'd run the server from):
    python src\\mcp_servers\\verify_graph_memory_client.py "some.qualified.name"

If you omit the argument, it still runs sample_queries_tool and picks
the top result from that as the target for find_impacted_functions_tool,
so you can run it with zero setup on the first try.
"""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from graph_memory_client import unwrap_tool_result

SERVER_SCRIPT = Path(__file__).resolve().parent / "graph_memory_server.py"


async def main(target_qualified_name: str | None) -> None:
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
    )

    print(f"[..] Spawning server: {SERVER_SCRIPT}")
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("[ok] MCP session initialized\n")

            # --- 1. sample_queries_tool: proves basic read access works ---
            print("===== sample_queries_tool =====")
            result = await session.call_tool("sample_queries_tool", {})
            sample_data = unwrap_tool_result(result)
            print(json.dumps(sample_data, indent=2)[:1500])

            if target_qualified_name is None:
                top = sample_data.get("top_called_functions") or []
                if not top:
                    print("\n[!] No functions found in graph - is it loaded? "
                          "Run discovery_node first, then re-run this script.")
                    return
                target_qualified_name = top[0]["fn"]
                print(f"\n[..] No target given, using top result from sample_queries: "
                      f"{target_qualified_name}")

            # --- 2. find_impacted_functions_tool: the real logic we depend on ---
            print(f"\n===== find_impacted_functions_tool(target={target_qualified_name!r}) =====")
            result = await session.call_tool(
                "find_impacted_functions_tool",
                {"target_qualified_name": target_qualified_name, "max_depth": 5},
            )
            impact_data = unwrap_tool_result(result)
            impacted = impact_data.get("impacted", [])
            print(f"Found {len(impacted)} impacted function(s):")
            for fn in impacted[:10]:
                print(f"  - {fn.get('qualified_name')}  (depth={fn.get('depth')})")

    print("\n[ok] Round-trip complete - server responded correctly over MCP for both tools.")


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else None
    asyncio.run(main(arg))