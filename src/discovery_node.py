"""
src/discovery_node.py

Discovery Node — this node no longer imports graph_loader.py OR
GitPython directly. It is now an MCP client for BOTH servers built so
far:
  - Graph/Memory (graph_memory_client.graph_memory_session) for the
    wipe/push/sample Neo4j operations.
  - Filesystem/Git (filesystem_git_client.filesystem_git_session) for
    repo cloning, which used to be ensure_repo_cloned() calling
    GitPython directly in this file.

Parsing with parser.py and building the graph shape with
graph_builder.py stay as direct, local calls - those are pure/local
logic, not I/O capabilities that need to live behind a server, same
reasoning as why code_context.py's print_snippet() stayed client-side.

Step 3.2: parse_repo() and build_graph()/summarize() are now wrapped in
their own try/except blocks. Previously these were the two calls in this
file NOT protected by error handling - a malformed file hitting a
tree-sitter edge case, or a bug in build_graph's edge-confidence logic,
would raise straight out of this node and crash the whole graph run
instead of being caught and logged. Both now return early with
error_log populated, same pattern as the existing clone-failure and
Neo4j-failure handling below. Returning early here is intentional. If
parsing or graph-building genuinelyfails, there is nothing to push to
context/synthesis anyway, and impacted_functions will end up empty,
which triggers the existing Phase 1.7 retry-to-Discovery edge - the
failure surfaces through the same path a "0 impacted functions" run
already does, rather than needing new routing logic.
"""

from pathlib import Path

from parser import parse_repo
from graph_builder import build_graph, summarize
from mcp_servers.graph_memory_client import graph_memory_session, unwrap_tool_result
from mcp_servers.filesystem_git_client import filesystem_git_session
from state import CodegraphState


async def ensure_repo_cloned(repo_url: str, repo_dir: Path) -> None:
    """Phase 2 rewrite: no longer calls GitPython directly. Calls
    clone_repo_tool on the Filesystem/Git MCP server instead, which
    contains the exact same no-op-if-present / shallow-clone-if-not
    logic this function used to run in-process."""
    async with filesystem_git_session() as session:
        result = await session.call_tool(
            "clone_repo_tool", {"repo_url": repo_url, "repo_dir": str(repo_dir)}
        )
        data = unwrap_tool_result(result)
    if data["already_present"]:
        print(f"[ok] Repo already present at {data['repo_dir']}")
    else:
        print(f"[ok] Cloned {repo_url} -> {data['repo_dir']}")


async def discovery_node(state: CodegraphState) -> dict:
    """
    Same LangGraph node contract as before (state in, partial update
    dict out) - just async now, and the Neo4j section talks to
    graph_memory_server.py over MCP instead of calling graph_loader.py
    functions directly.
    """
    errors: list[str] = []
    repo_url = state["repo_url"]
    repo_dir = Path(state["repo_dir"])

    # ---- day1_parse: clone (unchanged - already wrapped) ----
    try:
        await ensure_repo_cloned(repo_url, repo_dir)
    except Exception as e:
        return {"error_log": [f"[discovery_node] clone failed: {e}"]}

    target_dir = repo_dir / "src"
    if not target_dir.exists():
        target_dir = repo_dir

    # ---- day1_parse: tree-sitter parsing (Step 3.2: now wrapped) ----
    try:
        print(f"[..] Parsing {target_dir}")
        parsed_files = parse_repo(str(target_dir))
    except Exception as e:
        msg = f"[discovery_node] parse_repo failed: {e}"
        print(msg)
        return {"target_dir": str(target_dir), "error_log": [msg]}

    total_files = len(parsed_files)
    parse_errors = [f for f in parsed_files if f.parse_error]
    all_functions = [fn for f in parsed_files for fn in f.functions]

    print("\n===== DISCOVERY: PARSE SUMMARY =====")
    print(f"Files parsed:                 {total_files}")
    print(f"Files that failed to parse:   {len(parse_errors)}")
    print(f"Functions found:              {len(all_functions)}")

    if parse_errors:
        errors.extend(f"[discovery_node] parse error in {f.file_path}: {f.parse_error}" for f in parse_errors[:5])

    # ---- day2_load_graph, shape-building (Step 3.2: now wrapped) ----
    try:
        print("\n[..] Building graph shape")
        graph_nodes, graph_edges, unresolved_call_count = build_graph(parsed_files)
        summarize(graph_nodes, graph_edges, unresolved_call_count)
    except Exception as e:
        msg = f"[discovery_node] build_graph failed: {e}"
        print(msg)
        errors.append(msg)
        return {
            "target_dir": str(target_dir),
            "parsed_files": parsed_files,
            "error_log": errors,
        }

    # ---- day2_load_graph, Neo4j section - already an MCP client with
    #      its own try/except, unchanged by Step 3.2 ----
    print("\n[..] Connecting to Graph/Memory MCP server")
    try:
        async with graph_memory_session() as session:
            print("[ok] Connected")

            print("[..] Wiping old data + setting constraint")
            await session.call_tool("wipe_and_setup_tool", {})

            print(f"[..] Pushing {len(graph_nodes)} nodes")
            await session.call_tool("push_nodes_tool", {"nodes": graph_nodes})

            print(f"[..] Pushing {len(graph_edges)} edges")
            await session.call_tool("push_edges_tool", {"edges": graph_edges})
            print(f"[..] Pushing {len(graph_nodes)} nodes")
            result = await session.call_tool("push_nodes_tool", {"nodes": graph_nodes})
            push_data = unwrap_tool_result(result)
            print(f"  nodes_created={push_data['nodes_created']}")

            print(f"[..] Pushing {len(graph_edges)} edges")
            result = await session.call_tool("push_edges_tool", {"edges": graph_edges})
            push_data = unwrap_tool_result(result)
            print(f"  relationships_created={push_data['relationships_created']}")


            sample_result = await session.call_tool("sample_queries_tool", {})
            sample_data = unwrap_tool_result(sample_result)
            print("\n===== Function with the most callers (who depends on it most) =====")
            for row in sample_data.get("top_called_functions", []):
                print(f"  {row['fn']}  <-  called by {row['num_callers']} functions")
            most_called = sample_data.get("most_called_function_callers")
            if most_called:
                print(f"\n===== {most_called['fn']} is called by: =====")
                for c in most_called["callers"][:10]:
                    print(f"    - {c}")

    except Exception as e:
        import traceback
        traceback.print_exc()
        errors.append(f"[discovery_node] Graph/Memory MCP call failed: {e}")

    update: dict = {
        "repo_dir": str(repo_dir),
        "target_dir": str(target_dir),
        "parsed_files": parsed_files,
        "graph_nodes": graph_nodes,
        "graph_edges": graph_edges,
        "unresolved_call_count": unresolved_call_count,
    }
    if errors:
        update["error_log"] = errors
    return update