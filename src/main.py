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
    final_state = await app.ainvoke(state, config=config)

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
