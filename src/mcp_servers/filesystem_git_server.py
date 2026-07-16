"""
src/mcp_servers/filesystem_git_server.py

Filesystem/Git MCP Server — Phase 2, step 2.

Wraps two things as MCP tools:
  1. Repo cloning - currently ensure_repo_cloned() living directly inside
     discovery_node.py.
  2. Source reading - code_context.py's get_code_snippet(), currently
     imported directly by context_node.py (and test_generation.py).

Same rule as the Graph/Memory server: this file contains no new logic,
only existing functions moved behind MCP tool wrappers. The one
deliberate omission is code_context.py's print_snippet() - that's pure
console formatting, not a capability, so it stays client-side in
context_node.py, which prints the returned snippet data itself. Same
call I made for graph_memory_server.py's sample_queries_tool.

Import path fix: same reasoning as graph_memory_server.py. This file
lives in src/mcp_servers/, but git_utils / code_context live directly in
src/. An MCP client spawns this as a subprocess, so we can't rely on
PYTHONPATH being set correctly at launch - sys.path is fixed up from
this file's own location before anything under src/ is imported.
"""

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent  # mcp_servers/ -> src/
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import git
from mcp.server.fastmcp import FastMCP

from code_context import get_code_snippet

mcp = FastMCP("filesystem-git")


@mcp.tool()
def clone_repo_tool(repo_url: str, repo_dir: str) -> dict:
    """Clone repo_url into repo_dir if it isn't already present, exactly
    matching discovery_node.py's original ensure_repo_cloned() behavior:
    a no-op if the directory already exists and is non-empty, otherwise
    a shallow clone (depth=1)."""
    repo_path = Path(repo_dir)
    if repo_path.exists() and any(repo_path.iterdir()):
        return {"cloned": False, "already_present": True, "repo_dir": str(repo_path)}

    repo_path.parent.mkdir(parents=True, exist_ok=True)
    git.Repo.clone_from(repo_url, repo_path, depth=1)
    return {"cloned": True, "already_present": False, "repo_dir": str(repo_path)}


@mcp.tool()
def get_code_snippet_tool(
    file_path: str, start_line: int, end_line: int, context_lines: int = 2
) -> dict:
    """Direct wrap of code_context.get_code_snippet. Returns the snippet
    as a plain dict (file_path, start_line, end_line, source) instead of
    a CodeSnippet dataclass, since MCP tool results must be
    JSON-serializable - the caller (context_node.py) reconstructs
    whatever shape it needs from this dict."""
    snippet = get_code_snippet(file_path, start_line, end_line, context_lines=context_lines)
    return {
        "file_path": snippet.file_path,
        "start_line": snippet.start_line,
        "end_line": snippet.end_line,
        "source": snippet.source,
    }


if __name__ == "__main__":
    # stdio transport - no banner/output on start is expected and correct,
    # same as graph_memory_server.py.
    mcp.run()