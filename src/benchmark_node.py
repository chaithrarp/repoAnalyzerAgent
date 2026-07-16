"""
src/benchmark_node.py

Benchmark Node — new in Phase 2. Compares the target repo's structure
against a small set of "best-practice" comparison repos, combining two
of the three MCP servers:
  - Filesystem/Git (clone_repo_tool) to fetch each comparison repo
  - Web/Doc (fetch_github_repo_metadata_tool) to pull its GitHub stats

Structural metrics (nodes/edges/resolved-ratio/etc) are computed locally
with parser.py + graph_builder.py, the same pure/local logic
discovery_node already uses for the target repo - no new capability
needed there, and deliberately NOT pushed into Neo4j. That graph is
scoped to the target repo for impact analysis; mixing in unrelated
comparison repos would corrupt find_impacted_functions for the real
target.

Comparison repo list: state["comparison_repo_urls"] if the caller sets
it, otherwise DEFAULT_COMPARISON_REPOS below. The defaults are all
Pallets-ecosystem projects (Click, Jinja, itsdangerous) chosen because
they use the same src/ layout Flask does, so target_dir resolution
behaves the same way it does for the target repo - and they're small
enough to clone+parse quickly. This is a starting default, not a fixed
list - override it via state for a different comparison set.

Every comparison repo is handled independently: a clone failure or a
GitHub API failure for one repo is recorded as a per-repo error and does
NOT stop the rest of the comparison set from running.
"""

from pathlib import Path
import tempfile

from parser import parse_repo
from graph_builder import build_graph
from mcp_servers.filesystem_git_client import filesystem_git_session, unwrap_tool_result
from mcp_servers.web_doc_client import web_doc_session
from state import CodegraphState

DEFAULT_COMPARISON_REPOS = [
    "https://github.com/pallets/click.git",
    "https://github.com/pallets/jinja.git",
    "https://github.com/pallets/itsdangerous.git",
]


def _compute_graph_metrics(nodes: list[dict], edges: list[dict], unresolved_call_count: int) -> dict:
    """Same arithmetic as graph_builder.summarize(), just returned as a
    dict instead of printed - summarize() itself is left untouched since
    it's already verified/working, this is a small local duplicate of
    its math rather than a risky edit to existing code."""
    resolved = sum(1 for e in edges if e["confidence"] == "resolved")
    ambiguous = sum(1 for e in edges if e["confidence"] == "ambiguous")
    globals_count = sum(1 for n in nodes if n["mutates_globals"])
    return {
        "num_functions": len(nodes),
        "num_edges": len(edges),
        "resolved_edges": resolved,
        "ambiguous_edges": ambiguous,
        "unresolved_calls": unresolved_call_count,
        "functions_mutating_globals": globals_count,
    }


async def _benchmark_one_repo(repo_url: str, work_dir: Path) -> dict:
    """Clone + parse + build-graph-shape + fetch GitHub metadata for one
    comparison repo. Returns a dict that always has "repo_url" and either
    a full result or an "error" key - never raises, so the caller can
    keep going through the rest of the comparison set."""
    repo_dir = work_dir / repo_url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")

    try:
        async with filesystem_git_session() as fs_session:
            clone_result = await fs_session.call_tool(
                "clone_repo_tool", {"repo_url": repo_url, "repo_dir": str(repo_dir)}
            )
            unwrap_tool_result(clone_result)  # raises via unwrap if the tool itself errored oddly
    except Exception as e:
        return {"repo_url": repo_url, "error": f"clone failed: {e}"}

    target_dir = repo_dir / "src"
    if not target_dir.exists():
        target_dir = repo_dir

    try:
        parsed_files = parse_repo(str(target_dir))
        graph_nodes, graph_edges, unresolved_count = build_graph(parsed_files)
        graph_metrics = _compute_graph_metrics(graph_nodes, graph_edges, unresolved_count)
    except Exception as e:
        return {"repo_url": repo_url, "error": f"parse/build failed: {e}"}

    try:
        async with web_doc_session() as web_session:
            metadata_result = await web_session.call_tool(
                "fetch_github_repo_metadata_tool", {"repo_url": repo_url}
            )
            github_metadata = unwrap_tool_result(metadata_result)
    except Exception as e:
        github_metadata = {"repo_url": repo_url, "error": f"metadata fetch failed: {e}"}

    return {
        "repo_url": repo_url,
        "graph_metrics": graph_metrics,
        "github_metadata": github_metadata,
    }


async def benchmark_node(state: CodegraphState) -> dict:
    """
    LangGraph node: for each comparison repo (state["comparison_repo_urls"]
    or DEFAULT_COMPARISON_REPOS), clone + measure structure + fetch GitHub
    metadata, and return the target repo's own already-computed metrics
    alongside the comparison set for an apples-to-apples view.
    """
    comparison_urls = state.get("comparison_repo_urls") or DEFAULT_COMPARISON_REPOS

    target_metrics = _compute_graph_metrics(
        state["graph_nodes"], state["graph_edges"], state["unresolved_call_count"]
    )

    with tempfile.TemporaryDirectory(prefix="codegraph_benchmark_") as tmp:
        work_dir = Path(tmp)
        print(f"\n===== BENCHMARK: comparing against {len(comparison_urls)} repo(s) =====")

        results = []
        for repo_url in comparison_urls:
            print(f"[..] Benchmarking {repo_url}")
            result = await _benchmark_one_repo(repo_url, work_dir)
            if "error" in result:
                print(f"  [!] {result['error']}")
            else:
                gm = result["graph_metrics"]
                stars = result["github_metadata"].get("stars", "?")
                print(f"  functions={gm['num_functions']}  edges={gm['num_edges']}  stars={stars}")
            results.append(result)

    return {
        "benchmark_target_metrics": target_metrics,
        "benchmark_results": results,
    }
