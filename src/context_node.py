"""
src/context_node.py

Context Node — Phase 2 rewrite: no longer imports code_context.py
directly. Now an MCP client for the Filesystem/Git server, calling
get_code_snippet_tool instead of get_code_snippet() in-process.

print_snippet() is deliberately NOT wrapped as a tool - it's pure
console formatting with no I/O, so this node reconstructs the same
printed output itself from the dict the tool returns, same as
discovery_node.py now does for sample_queries_tool's output.

IMPORTANT: this node is now `async def`, same reason as discovery_node
and analysis_node - MCP client calls are async. main.py already calls
the graph via ainvoke(), so nothing further to change there.

Step 3.2: the filesystem_git_session() connection itself is now wrapped
in its own try/except, in addition to the existing per-snippet
try/except inside the loop. Previously, if the MCP server subprocess
failed to spawn or session.initialize() failed, that exception would
propagate straight out of context_node and crash the whole graph run -
the per-fn try/except only protected individual get_code_snippet_tool
calls made AFTER a session already existed. Now a connection failure is
caught, logged to error_log, and the node returns with whatever
code_snippets it managed to collect before the failure (empty dict if
the connection never succeeded at all) instead of crashing.
"""

from pathlib import Path

from mcp_servers.filesystem_git_client import filesystem_git_session, unwrap_tool_result
from state import CodegraphState


def _print_snippet(snippet: dict) -> None:
    """Same formatting as code_context.py's print_snippet(), just
    operating on the plain dict the MCP tool returns instead of a
    CodeSnippet dataclass."""
    print(f"\n  --- {snippet['file_path']} (lines {snippet['start_line']}-{snippet['end_line']}) ---")
    print(snippet["source"])


async def context_node(state: CodegraphState) -> dict:
    """
    Same LangGraph node contract as before (state in, partial update
    dict out) - just async now, and source reads go through the
    Filesystem/Git MCP server instead of a direct code_context import.
    """
    impacted = state["impacted_functions"]
    top_n = state["top_n"]
    base_dir = Path(state["target_dir"])

    print(f"\n===== CODE CONTEXT: top {top_n} riskiest call sites =====")

    code_snippets: dict = {}
    errors: list[str] = []

    # Step 3.2: connection itself is now inside the try/except, not just
    # the individual tool calls made once a session exists.
    try:
        async with filesystem_git_session() as session:
            for fn in impacted[:top_n]:
                full_path = base_dir / fn.file_path
                try:
                    result = await session.call_tool(
                        "get_code_snippet_tool",
                        {
                            "file_path": str(full_path),
                            "start_line": fn.start_line,
                            "end_line": fn.end_line,
                        },
                    )
                    snippet = unwrap_tool_result(result)
                    print(f"\n[{fn.qualified_name}]  risk {fn.risk_score}  depth {fn.depth}")
                    _print_snippet(snippet)
                    code_snippets[fn.qualified_name] = snippet
                except Exception as e:
                    print(f"\n[{fn.qualified_name}]  could not read snippet: {e}")
                    errors.append(f"[context_node] snippet read failed for {fn.qualified_name}: {e}")
    except Exception as e:
        msg = f"[context_node] could not connect to Filesystem/Git MCP server: {e}"
        print(msg)
        errors.append(msg)

    update: dict = {"code_snippets": code_snippets}
    if errors:
        update["error_log"] = errors
    return update