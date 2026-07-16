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

Phase 4.2: Adds a human_approval node between context and synthesis for
human-in-the-loop pause. This node uses interrupt() to pause execution
and present the ranked impacted functions for user approval before
proceeding to the expensive test generation step.
"""

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import interrupt, Command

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


def human_approval_node(state: CodegraphState) -> dict:
    """
    Human-in-the-loop pause point between Context and Synthesis Nodes.
    Displays the ranked impacted functions and waits for user approval
    on which functions should proceed to test generation.

    This node:
    1. Takes the impacted functions from state
    2. If approved_function_names is None, skips approval and passes through all impacted functions
    3. If approved_function_names is already a list, skips approval and uses that list
    4. Otherwise converts any Pydantic dataclasses to serializable dicts
    5. Uses interrupt() to pause and present options to the user
    6. Waits for user input via Command(resume=...)
    7. Updates state with approved_function_names
    """
    # Guard: if approved_function_names is already a list, skip approval and reuse it
    approved = state.get("approved_function_names")
    if isinstance(approved, list):
        return {
            "approved_function_names": approved,
            "awaiting_approval": False,
        }
    # Otherwise (None or not a list), proceed to approval prompt

    impacted = state["impacted_functions"]
    top_n = state["top_n"]

    # Take the top N functions for consideration
    top_functions = impacted[:top_n] if impacted else []

    # Prepare data for interrupt - convert Pydantic dataclasses to dicts
    # Since ImpactedFunction and other dataclasses were migrated to pydantic.dataclasses
    # in Step 3.3, we need to convert them to dicts for proper serialization
    # with the checkpointer. We use the dataclasses.asdict() function which works
    # with both standard library dataclasses and pydantic dataclasses.
    from dataclasses import asdict

    serializable_functions = [asdict(f) for f in top_functions]

    # Prepare the interrupt payload
    interrupt_data = {
        "task": "Select functions for test generation",
        "impacted_functions": serializable_functions,
        "top_n": top_n,
        "message": f"Review the top {len(top_functions)} impacted functions ranked by risk. "
                  f"Enter the numbers of functions to test (comma-separated) or 'all' to select all, "
                  f"or 'none' to skip test generation:",
    }

    # Display the options to the user (this will be shown when the graph pauses)
    print("\n" + "="*60)
    print("HUMAN-IN-THE-LOOP APPROVAL REQUIRED")
    print("="*60)
    print(f"Top {len(top_functions)} functions by risk score:")
    for i, func in enumerate(top_functions, 1):
        mut_str = " [MUTATES GLOBALS]" if func.mutates_globals else ""
        print(f"  {i}. {func.qualified_name} (risk: {func.risk_score}, depth: {func.depth}{mut_str})")
    print("\nEnter your selection (e.g., '1,3,5' or 'all' or 'none'):")
    print("="*60)

    # Pauses execution here and waits for human input via Command(resume=...)
    user_input = interrupt(interrupt_data)

    # Process the user input when the graph resumes
    approved_names = []
    if user_input is not None:
        user_input = user_input.strip().lower()
        if user_input == "all":
            approved_names = [f["qualified_name"] for f in serializable_functions]
        elif user_input == "none":
            approved_names = []  # No functions selected
        else:
            # Parse comma-separated numbers
            try:
                indices = [int(x.strip())-1 for x in user_input.split(",") if x.strip().isdigit()]
                approved_names = [serializable_functions[i]["qualified_name"]
                                for i in indices if 0 <= i < len(serializable_functions)]
            except (ValueError, IndexError):
                # If parsing fails, default to empty list (no functions)
                print("WARNING: Invalid input received. No functions will be selected for testing.")
                approved_names = []

    print(f"\nSelected {len(approved_names)} functions for test generation.")

    # Update state with the user's selections
    return {
        "approved_function_names": approved_names,
        "awaiting_approval": False,  # We're no longer awaiting approval
    }


def build_graph():
    graph = StateGraph(CodegraphState)

    graph.add_node("discovery", discovery_node)
    graph.add_node("analysis", analysis_node)
    graph.add_node("context", context_node)
    graph.add_node("human_approval", human_approval_node)  # New HITL node
    graph.add_node("synthesis", synthesis_node)
    graph.add_node("benchmark", benchmark_node)

    graph.add_edge(START, "discovery")
    graph.add_edge("discovery", "analysis")
    graph.add_conditional_edges(
        "analysis",
        route_after_analysis,
        {"retry": "discovery", "continue": "context"},
    )
    graph.add_edge("context", "human_approval")  # Changed: now goes to human_approval
    graph.add_edge("human_approval", "synthesis")  # New: from human_approval to synthesis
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