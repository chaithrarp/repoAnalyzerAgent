"""
src/graph.py

Phase 1.6: wires discovery_node -> analysis_node -> context_node ->
synthesis_node into an actual LangGraph StateGraph, replacing the linear
main() in main.py that called each day-function in a straight line.

Phase 1.7: adds one conditional edge. After Analysis, if 0 functions were
impacted (bad target picked), route back to Discovery for another attempt
instead of dead-ending at Context/Synthesis with nothing to show. This
matches the plan's stated design (route back to Discovery, not just
retry Analysis directly) - worth knowing the tradeoff: Discovery re-clones
(no-ops if already present), re-parses, and re-pushes the whole graph to
Neo4j every retry, even though only the target function selection needs
to change. That's wasted work if a repo is large. If you'd rather have
retries loop back to analysis_node directly (cheap, no re-parse/re-push),
say so and I'll change the edge - it's a one-line difference.

Phase 5 (benchmarking, built ahead of schedule per session log): adds
benchmark_node after synthesis, comparing the target repo's graph shape
against a set of comparison repos via the Filesystem/Git and Web/Doc MCP
servers. benchmark_node is async (it's an MCP client), which is fine -
LangGraph runs sync and async nodes in the same graph without special
wiring as long as the graph itself is driven with .ainvoke() (see
main.py).

Step 3.1: compiles the graph with a MemorySaver checkpointer. This saves
CodegraphState after every node completes, keyed by a thread_id supplied
in the config dict passed to ainvoke() (see main.py). MemorySaver is
in-process/RAM-only - state is lost when the script exits. That's
deliberate for now: the plan doc (Section 3, tech stack table) calls out
swapping to a persistent SQLite/Postgres checkpointer as a later step,
not this one. What checkpointing buys us right now: a foundation for
Phase 4's human-in-the-loop pause/resume, which cannot work without
somewhere to save state to when the graph interrupts.
"""

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver

from state import CodegraphState
from discovery_node import discovery_node
from analysis_node import analysis_node
from context_node import context_node
from synthesis_node import synthesis_node
from benchmark_node import benchmark_node

MAX_RETRIES = 2


def route_after_analysis(state: CodegraphState) -> str:
    """Conditional edge function: LangGraph calls this after analysis_node
    runs and uses the returned string to pick the next node. Cannot mutate
    state itself - all the retry_count/tried_target_names bookkeeping
    happens inside analysis_node's own return value, not here."""
    # retry_count is already incremented INSIDE analysis_node before this
    # runs, so we compare with <= here, not < - otherwise MAX_RETRIES=2
    # would only ever allow 1 actual retry.
    if not state["impacted_functions"] and state["retry_count"] <= MAX_RETRIES:
        print(f"[..] 0 impacted functions found - retrying (attempt {state['retry_count']}/{MAX_RETRIES})")
        return "retry"
    return "continue"


def build_graph():
    graph = StateGraph(CodegraphState)

    graph.add_node("discovery", discovery_node)
    graph.add_node("analysis", analysis_node)
    graph.add_node("context", context_node)
    graph.add_node("synthesis", synthesis_node)
    graph.add_node("benchmark", benchmark_node)

    graph.add_edge(START, "discovery")
    graph.add_edge("discovery", "analysis")
    graph.add_conditional_edges(
        "analysis",
        route_after_analysis,
        {"retry": "discovery", "continue": "context"},
    )
    graph.add_edge("context", "synthesis")
    graph.add_edge("synthesis", "benchmark")
    graph.add_edge("benchmark", END)

    # Step 3.1: in-memory checkpointing. State is saved after every node
    # completes, keyed by the thread_id passed in ainvoke's config. This
    # is what makes Phase 4's pause/resume possible - without a
    # checkpointer, interrupt() has nothing to save state INTO. MemorySaver
    # is RAM-only (lost on process exit) - deliberate for now, per the
    # plan doc's "later: SQLite/Postgres" note in Section 3.
    checkpointer = MemorySaver()

    return graph.compile(checkpointer=checkpointer)