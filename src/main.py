"""
src/main.py

Phase 1.8: driver script for the new LangGraph pipeline. Replaces the old
linear main() that called day1_parse -> day2_load_graph ->
day3_impact_analysis -> day4_show_code_context -> day5_generate_tests by
hand, with no branching, memory, or pause points.

Phase 2 update: discovery_node is now an MCP client (async def), so it
can no longer be run through the graph's synchronous .invoke() path -
LangGraph's sync invoke cannot execute an async node function. main()
is now async and drives the graph with .ainvoke() instead. analysis_node
is still a plain sync function at this point (not yet rewired) - that's
fine, LangGraph's ainvoke runs sync and async nodes side by side in the
same graph without any extra wiring.

Phase 5 (benchmarking, built ahead of schedule per session log): prints
how many comparison repos were benchmarked, alongside the existing
run-summary lines.

Step 3.1 update: build_graph() now compiles with a MemorySaver
checkpointer, which means every ainvoke() call must pass a `config`
dict containing a thread_id - that's the key LangGraph uses to save/
load this run's state. We use the repo URL as the thread_id for now
(one thread per repo), since that's the natural identity of a run in
this app; a UUID-per-run would also be valid but would make "resume my
last run on this repo" harder to do by hand later in Phase 4.

Same REPO_URL / REPO_DIR / top_n=5 as the original script - this run is
the regression check for the migration itself: it should walk the same
Flask repo, find the same kind of impacted-function report, and generate
the same kind of tests the old script did.
"""

import asyncio
import uuid
from pathlib import Path

from graph import build_graph
from state import initial_state
from langgraph.types import Command

REPO_URL = "https://github.com/pallets/flask.git"
REPO_DIR = Path(__file__).parent.parent / "data" / "repos" / "flask"


async def main():
    app = build_graph()
    state = initial_state(repo_url=REPO_URL, repo_dir=str(REPO_DIR), top_n=5)

    # Step 3.1: thread_id is required once the graph is compiled with a
    # checkpointer - it's the key LangGraph saves/loads this run's state
    # under. Using REPO_URL with a UUID ensures each run gets a unique thread.
    # A timestamp-based approach could collide if started in the same second.
    # A UUID-per-run would also be valid and makes "resume my last run on this repo"
    # easier to do by hand later in Phase 4 (you'd store the last used UUID).
    config = {"configurable": {"thread_id": f"{REPO_URL}:{uuid.uuid4()}"}}

    # First run - will execute until human_approval_node interrupts (if approval needed)
    current_state = await app.ainvoke(state, config=config)

    # Check if we're waiting for human approval at the human_approval_node
    # This is indicated by approved_function_names being None (unchanged from initial state)
    # which means we've processed through context_node but human_approval_node is paused at interrupt()
    if current_state["approved_function_names"] is None:

        # Extract the data we need to show the user from current state
        impacted = current_state["impacted_functions"]
        top_n = current_state["top_n"]

        # Take the top N functions for consideration
        top_functions = impacted[:top_n] if impacted else []

        # Display the options to the user
        print("\n" + "="*60)
        print("HUMAN-IN-THE-LOOP APPROVAL REQUIRED")
        print("="*60)
        print(f"Top {len(top_functions)} functions by risk score:")
        for i, func in enumerate(top_functions, 1):
            mut_str = " [MUTATES GLOBALS]" if func.mutates_globals else ""
            print(f"  {i}. {func.qualified_name} (risk: {func.risk_score}, depth: {func.depth}{mut_str})")
        print("\nEnter your selection (e.g., '1,3,5' or 'all' or 'none'):")
        print("="*60)

        # Get user input
        user_input = input().strip()

        # Process the user input (same logic as in human_approval_node)
        approved_names = []
        if user_input is not None:
            user_input = user_input.strip().lower()
            if user_input == "all":
                approved_names = [f.qualified_name for f in top_functions]
            elif user_input == "none":
                approved_names = []  # No functions selected
            else:
                # Parse comma-separated numbers
                try:
                    indices = [int(x.strip())-1 for x in user_input.split(",") if x.strip().isdigit()]
                    # We need to get the qualified_name from the actual ImpactedFunction objects
                    approved_names = [top_functions[i].qualified_name
                                    for i in indices if 0 <= i < len(top_functions)]
                except (ValueError, IndexError):
                    # If parsing fails, default to empty list (no functions)
                    print("WARNING: Invalid input received. No functions will be selected for testing.")
                    approved_names = []

        print(f"\nSelected {len(approved_names)} functions for test generation.")

        # Resume the graph with the user's input
        final_state = await app.ainvoke(Command(resume=user_input), config=config)
    else:
        # No interruption occurred - we already have the final state
        final_state = current_state

    print("\n===== RUN COMPLETE =====")
    print(f"Functions parsed:     {sum(len(f.functions) for f in final_state['parsed_files'])}")
    print(f"Target function:      {final_state['target_function_name']}")
    print(f"Impacted functions:   {len(final_state['impacted_functions'])}")
    print(f"Tests generated:      {len(final_state['test_results'])}")
    print(f"Repos benchmarked:    {len(final_state['benchmark_results'])}")

    if final_state["error_log"]:
        print(f"\nErrors logged during run ({len(final_state['error_log'])}):")
        for e in final_state["error_log"]:
            print(f"  - {e}")


if __name__ == "__main__":
    asyncio.run(main())
