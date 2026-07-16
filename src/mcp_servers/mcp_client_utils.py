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
    JSON. This unwraps that back into a plain Python dict."""
    if getattr(call_tool_result, "isError", False):
        # Server-side tool raised - surface whatever text came back,
        # even if empty, instead of trying to json.loads() it and
        # masking the real failure behind a JSONDecodeError.
        error_text = ""
        for block in call_tool_result.content:
            if getattr(block, "type", None) == "text":
                error_text = block.text
                break
        raise RuntimeError(f"MCP tool call returned an error: {error_text!r}")

    for block in call_tool_result.content:
        if getattr(block, "type", None) == "text":
            return json.loads(block.text)
    raise RuntimeError(f"No text content block found in tool result: {call_tool_result}")