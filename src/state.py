"""
src/state.py

CodegraphState — the single shared object every LangGraph node reads from
and writes back to. This replaces the manual variable-threading currently
in main.py:

    day1_parse() -> day2_load_graph(parsed_files) -> day3_impact_analysis(driver)
    -> day4_show_code_context(impacted, base_dir) -> day5_generate_tests(impacted, base_dir)

Every field below is sourced from something that already exists in the repo -
nothing here is invented data:

    parsed_files              <- models.ParsedFile / FunctionDef   (day1_parse)
    graph_nodes, graph_edges  <- graph_builder.build_graph()       (day2_load_graph)
    impacted_functions        <- impact_analysis.ImpactedFunction  (day3_impact_analysis)
    code_snippets             <- code_context.CodeSnippet          (day4_show_code_context)
    test_results              <- test_generation.TestResult        (day5_generate_tests)

We keep FunctionDef / ParsedFile / ImpactedFunction / CodeSnippet / TestResult
as the plain dataclasses they already are - Phase 3.3 is where those
migrate to Pydantic for strict validation. Right now we're only unifying
the *shape* of the data flow, not changing the data itself.

Step 3.1 note: checkpointing (MemorySaver, wired in graph.py) does not
add any new fields here - it persists this whole TypedDict as-is after
every node, keyed by the thread_id passed in ainvoke's config. State
schema and checkpointing are orthogonal; nothing below changed for it.
"""

import operator
from typing import Annotated, TypedDict

from models import ParsedFile
from impact_analysis import ImpactedFunction
from code_context import CodeSnippet
from test_generation import TestResult


class CodegraphState(TypedDict):
    # ---- Discovery Node (day1_parse + day2_load_graph) ----
    repo_url: str
    repo_dir: str            # local path the repo was cloned to (REPO_DIR)
    target_dir: str          # subfolder actually parsed (repo_dir / "src", or repo_dir)
    parsed_files: list[ParsedFile]

    # Phase 1 (import-aware call resolution) changed build_graph() from
    # returning (nodes, edges) with plain (caller, callee) tuples to
    # returning (nodes, edges, unresolved_count), with edges now as dicts
    # carrying confidence + control-flow context. unresolved_call_count
    # is the number of calls confidently dropped as external (stdlib/
    # third-party) - the direct evidence that resolution is cutting noise.
    graph_nodes: list[dict]              # from graph_builder.build_graph()
    graph_edges: list[dict]              # each: {caller, callee, confidence, in_loop, in_try_except}
    unresolved_call_count: int

    # ---- Analysis Node (day3_impact_analysis) ----
    target_function_name: str | None
    impacted_functions: list[ImpactedFunction]

    # ---- Context Node (day4_show_code_context) ----
    top_n: int
    code_snippets: dict[str, CodeSnippet]   # keyed by qualified_name, top_n entries

    # ---- Synthesis Node (day5_generate_tests) ----
    test_results: list[TestResult]

    # ---- Phase 4 (Human-in-the-Loop) — fields sketched now, wired up later ----
    approved_function_names: list[str] | None   # human's picks; None = not yet asked
    awaiting_approval: bool                      # True while graph is paused at the HITL interrupt

    # ---- Phase 1.7 conditional edge: Analysis -> back to Discovery if 0 impacted ----
    retry_count: int
    tried_target_names: Annotated[list[str], operator.add]   # so a retry doesn't re-pick the same target

    # ---- Cross-cutting (Phase 3.2): every node appends here instead of crashing ----
    error_log: Annotated[list[str], operator.add]

    # ---- Benchmark Node (Phase 5, built ahead of schedule) ----
    comparison_repo_urls: list[str] | None      # None = use DEFAULT_COMPARISON_REPOS
    benchmark_target_metrics: dict               # target repo's own graph metrics, for apples-to-apples
    benchmark_results: list[dict]                 # one entry per comparison repo, each may carry "error"


def initial_state(repo_url: str, repo_dir: str, top_n: int = 5) -> CodegraphState:
    """Builds a fresh CodegraphState for a new graph run - use this instead
    of hand-assembling the dict at each call site (main.py, dashboard.py, tests)."""
    return CodegraphState(
        repo_url=repo_url,
        repo_dir=repo_dir,
        target_dir="",
        parsed_files=[],
        graph_nodes=[],
        graph_edges=[],
        unresolved_call_count=0,
        target_function_name=None,
        impacted_functions=[],
        top_n=top_n,
        code_snippets={},
        test_results=[],
        approved_function_names=None,
        awaiting_approval=False,
        retry_count=0,
        tried_target_names=[],
        error_log=[],
        comparison_repo_urls=None,
        benchmark_target_metrics={},
        benchmark_results=[],
    )