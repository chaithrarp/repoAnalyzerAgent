"""
src/analysis_node.py

Analysis Node — Phase 2 rewrite: no longer imports graph_loader.py at
all. Now an MCP client, same pattern as discovery_node.py: spawns
graph_memory_server.py via graph_memory_session() and calls
pick_most_called_function_tool / find_impacted_functions_tool instead of
running Cypher directly against a local `driver`.

This closes the gap flagged earlier: _pick_most_called_function()'s raw
query had no MCP home when we first rewired discovery_node - that's what
pick_most_called_function_tool on the server is for. With this change,
analysis_node has zero direct Neo4j dependency, same as discovery_node.

Same Phase 1.7 bugfix discipline as before: EVERY exit path that results
in 0 impacted functions must increment retry_count and clear
target_function_name via _zero_impact_update - that logic is pure
Python/state manipulation, no Neo4j involved, so it's completely
unchanged by this rewrite.

IMPORTANT: this node is now `async def`, same reason as discovery_node -
MCP client calls are async. main.py already calls the graph via
ainvoke(), so no further changes needed there.
"""

from mcp_servers.graph_memory_client import graph_memory_session, unwrap_tool_result
from impact_analysis import rank_impacted_functions, print_impact_report
from state import CodegraphState


async def _pick_most_called_function(session, exclude: list[str] | None = None) -> str | None:
    """MCP-client version of the old _pick_most_called_function(driver, exclude).
    Same fallback behavior: if no target was given, ask the server for
    whichever function has the most direct callers, excluding anything
    already tried this run."""
    exclude = exclude or []
    result = await session.call_tool("pick_most_called_function_tool", {"exclude": exclude})
    data = unwrap_tool_result(result)
    return data.get("qualified_name")


def _zero_impact_update(state: CodegraphState, errors: list[str]) -> dict:
    """Unchanged from Phase 1 - pure state bookkeeping, no Neo4j
    involvement, so the MCP rewrite doesn't touch this at all. Still the
    single shared builder for every '0 impacted functions' exit."""
    update: dict = {
        "impacted_functions": [],
        "target_function_name": None,
        "retry_count": state.get("retry_count", 0) + 1,
    }
    if errors:
        update["error_log"] = errors
    return update


async def analysis_node(state: CodegraphState) -> dict:
    """
    Same LangGraph node contract as before (state in, partial update
    dict out) - just async now, and every Neo4j interaction goes through
    the Graph/Memory MCP server instead of a direct `driver`.
    """
    errors: list[str] = []
    target_function_name = state.get("target_function_name")
    tried = state.get("tried_target_names", [])

    try:
        async with graph_memory_session() as session:

            if target_function_name is None:
                target_function_name = await _pick_most_called_function(session, exclude=tried)
                if target_function_name is None:
                    msg = ("[analysis_node] graph is empty (or every candidate already tried) - "
                           "no untried function with callers found")
                    print(msg)
                    errors.append(msg)
                    return _zero_impact_update(state, errors)
                print(f"[..] No function specified, using most-called function: {target_function_name}")

            result = await session.call_tool(
                "find_impacted_functions_tool",
                {"target_qualified_name": target_function_name, "max_depth": 5},
            )
            data = unwrap_tool_result(result)
            raw_results = data.get("impacted", [])
            impacted = rank_impacted_functions(raw_results)
            print_impact_report(target_function_name, impacted)

    except Exception as e:
        msg = f"[analysis_node] analysis failed: {e}"
        print(msg)
        errors.append(msg)
        return _zero_impact_update(state, errors)

    update: dict = {
        "impacted_functions": impacted,
        "target_function_name": target_function_name,
        "tried_target_names": [target_function_name],
    }
    if not impacted:
        zero_update = _zero_impact_update(state, errors)
        update.update(zero_update)
    if errors:
        update["error_log"] = errors
    return update