"""
src/mcp_servers/web_doc_server.py

Web/Doc MCP Server — Phase 2, step 3 (final server per the plan doc).

Unlike Graph/Memory and Filesystem/Git, this server wraps NO existing
function - "fetch metadata about a repo from GitHub's API" doesn't exist
anywhere in the codebase yet. This is genuinely new capability, per the
plan doc's own description of this server.

Scope, deliberately kept narrow: fetch_github_repo_metadata_tool pulls
stars/forks/license/last-push/README-presence for one repo URL via the
public GitHub REST API. It does NOT clone anything and does NOT touch
the local filesystem or git - that's Filesystem/Git server's job.
benchmark_node.py combines both servers' output rather than this one
trying to do everything itself.

Production-practical error handling: GitHub's API can 404 (repo doesn't
exist / typo), rate-limit (403 with a specific message, ~60 req/hr
unauthenticated), or just be unreachable. None of these should raise and
kill a whole benchmark run comparing multiple repos - every failure mode
returns a dict with an "error" key instead, so the caller can report a
per-repo failure and keep going with the rest.

Optional auth: if a GITHUB_TOKEN env var is set, it's sent as a Bearer
token, which raises the rate limit from 60/hr to 5000/hr. Not required -
works unauthenticated out of the box, same "sensible default, overridable"
principle as the comparison-repo list itself.
"""

import os
import re

import requests
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("web-doc")

GITHUB_API_BASE = "https://api.github.com"
REQUEST_TIMEOUT = 15


def _parse_github_url(repo_url: str) -> tuple[str, str]:
    """Extracts (owner, repo) from common GitHub URL shapes:
    https://github.com/owner/repo.git
    https://github.com/owner/repo
    git@github.com:owner/repo.git
    Raises ValueError on anything that doesn't match, so the caller gets
    a clear error instead of a confusing API 404 later."""
    match = re.search(r"github\.com[:/]([^/]+)/([^/.]+?)(?:\.git)?/?$", repo_url.strip())
    if not match:
        raise ValueError(f"Could not parse a GitHub owner/repo out of: {repo_url!r}")
    return match.group(1), match.group(2)


def _github_headers() -> dict:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


@mcp.tool()
def fetch_github_repo_metadata_tool(repo_url: str) -> dict:
    """Fetch stars/forks/open-issues/license/last-push/README-presence
    for a repo from the GitHub REST API. Never raises - every failure
    mode (bad URL, 404, rate limit, network error) comes back as
    {"repo_url": ..., "error": "..."} instead, so a caller comparing
    several repos can skip a failed one and keep going."""
    try:
        owner, repo = _parse_github_url(repo_url)
    except ValueError as e:
        return {"repo_url": repo_url, "error": str(e)}

    headers = _github_headers()

    try:
        resp = requests.get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}", headers=headers, timeout=REQUEST_TIMEOUT
        )
    except requests.exceptions.RequestException as e:
        return {"repo_url": repo_url, "error": f"network error contacting GitHub: {e}"}

    if resp.status_code == 404:
        return {"repo_url": repo_url, "error": f"repo not found on GitHub: {owner}/{repo}"}
    if resp.status_code == 403:
        return {"repo_url": repo_url, "error": "GitHub API rate limit hit (set GITHUB_TOKEN to raise the limit)"}
    if resp.status_code != 200:
        return {"repo_url": repo_url, "error": f"GitHub API returned HTTP {resp.status_code}"}

    data = resp.json()

    has_readme = False
    readme_size_bytes = 0
    try:
        readme_resp = requests.get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/readme", headers=headers, timeout=REQUEST_TIMEOUT
        )
        if readme_resp.status_code == 200:
            has_readme = True
            readme_size_bytes = readme_resp.json().get("size", 0)
    except requests.exceptions.RequestException:
        pass  # README check is a nice-to-have, not worth failing the whole tool over

    return {
        "repo_url": repo_url,
        "repo": f"{owner}/{repo}",
        "stars": data.get("stargazers_count"),
        "forks": data.get("forks_count"),
        "open_issues": data.get("open_issues_count"),
        "language": data.get("language"),
        "license": (data.get("license") or {}).get("name"),
        "description": data.get("description"),
        "last_push": data.get("pushed_at"),
        "archived": data.get("archived", False),
        "has_readme": has_readme,
        "readme_size_bytes": readme_size_bytes,
    }


if __name__ == "__main__":
    # stdio transport - no banner/output on start is expected and correct,
    # same as the other two servers.
    mcp.run()