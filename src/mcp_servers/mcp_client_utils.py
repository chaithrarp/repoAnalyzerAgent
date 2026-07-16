"""
src/mcp_servers/mcp_client_utils.py

Small shared utilities used by every MCP client in this project (the
Graph/Memory client, the Filesystem/Git client, and any future ones).
Pulled out on purpose so this logic exists in exactly one place instead
of being copy-pasted into each new *_client.py file as we add servers.
"""

import json


def unwrap_tool_result(call_tool_result) -> dict:
    """MCP tool results come back as a list of content blocks; FastMCP
    serializes a dict return value as a single text block containing
    JSON. This unwraps that back into a plain Python dict. Every client
    module in this project (graph_memory_client, filesystem_git_client,
    verify_graph_memory_client.py) uses this exact same function."""
    for block in call_tool_result.content:
        if getattr(block, "type", None) == "text":
            return json.loads(block.text)
    raise RuntimeError(f"No text content block found in tool result: {call_tool_result}")