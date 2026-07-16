"""
src/synthesis_node.py

Synthesis Node - converts day5_generate_tests (which just called
test_generation.generate_and_baseline) into a LangGraph node.

One deliberate change from the original: generate_and_baseline() used to
call code_context.get_code_snippet() itself, re-reading each file off
disk a second time. Context Node (1.4) already did that read and put the
result in state["code_snippets"], so this node reuses that instead of
duplicating the disk I/O. Everything else - the Ollama call, the retry
logic, saving the test file, running pytest, writing baseline_results.json
- is untouched, just imported straight from test_generation.py.

Phase 2 fix: context_node.py now stores code_snippets as plain dicts
(e.g. {"source": ..., "file_path": ...}) instead of CodeSnippet dataclass
instances - it has to, since MCP tool results must be JSON-serializable,
so the dataclass doesn't survive the trip through the Filesystem/Git MCP
server. This node is the consumer, so it reads snippet["source"] (dict
access) instead of the old snippet.source (attribute access). This is
the only change in this file caused by the MCP rewrite - everything else
below is unchanged from Phase 1.

This is also the node Phase 4 will pause BEFORE running (the HITL
interrupt goes between Context and Synthesis, since this is the slow,
LLM-dependent, costs-you-something step). state["approved_function_names"]
is read here now so the wiring is ready - if it's set, we synthesize
tests only for those qualified names instead of the raw top_n slice. The
actual pause/resume interrupt() call comes in Phase 4.1-4.3; right now
nothing sets approved_function_names, so this node behaves exactly like
the old hardcoded top_n=5 always did.

Step 3.2: error handling widened. Previously only
requests.exceptions.ConnectionError from generate_pytest_test was
caught (correctly ending the whole loop, since Ollama being down means
every remaining generation call will fail identically too - no point
continuing). Everything else was unprotected: any other exception from
generate_pytest_test, and ALL of save_test/run_pytest, would crash the
node and the whole graph run. Now:
  - ConnectionError to Ollama still breaks the loop entirely (unchanged
    behavior - retrying per-function against a dead server is pointless).
  - Any other exception from generation is caught, logged, and that one
    function is skipped - the rest of the loop still runs.
  - save_test/run_pytest failures (disk permissions, pytest crashing on
    a specific generated file, etc.) are caught per-function too, rather
    than taking down the whole run.
  - Writing baseline_results.json is wrapped so a disk-write failure at
    the very end doesn't erase the fact that test generation itself
    succeeded - results still come back in state either way.
"""

import json
from dataclasses import asdict
from pathlib import Path

import requests

from test_generation import generate_pytest_test, save_test, run_pytest, TestResult
from state import CodegraphState


def synthesis_node(state: CodegraphState) -> dict:
    impacted = state["impacted_functions"]
    top_n = state["top_n"]
    code_snippets = state["code_snippets"]
    approved = state.get("approved_function_names")

    # Phase 4 will set this via the HITL pause; today it's always None,
    # so this falls back to the same top_n slice day5_generate_tests used.
    if approved:
        targets = [fn for fn in impacted if fn.qualified_name in approved]
    else:
        targets = impacted[:top_n]

    repo_dir = Path(state["repo_dir"])
    output_dir = repo_dir.parent.parent / "generated_tests"

    results: list[TestResult] = []
    errors: list[str] = []

    for fn in targets:
        snippet = code_snippets.get(fn.qualified_name)
        if snippet is None:
            errors.append(f"[synthesis_node] no code snippet available for {fn.qualified_name}, skipping")
            continue

        try:
            # dict access ("source") - snippet is now a plain dict from
            # the Filesystem/Git MCP server, not a CodeSnippet dataclass
            test_code = generate_pytest_test(fn.qualified_name, fn.file_path, snippet["source"])
        except requests.exceptions.ConnectionError:
            errors.append(
                "[synthesis_node] could not reach Ollama at localhost:11434 - is it running? "
                "Try `ollama serve` in another terminal."
            )
            break
        except Exception as e:
            errors.append(f"[synthesis_node] test generation failed for {fn.qualified_name}: {e}")
            continue

        try:
            test_path = save_test(test_code, fn.qualified_name, output_dir)
            passed, output = run_pytest(test_path)
        except Exception as e:
            errors.append(f"[synthesis_node] save/run failed for {fn.qualified_name}: {e}")
            continue

        results.append(TestResult(fn.qualified_name, str(test_path), passed, output))
        print(f"[{'PASS' if passed else 'FAIL'}] {fn.qualified_name} -> {test_path.name}")

    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        baseline_path = output_dir / "baseline_results.json"
        baseline_path.write_text(json.dumps([asdict(r) for r in results], indent=2), encoding="utf-8")
        print(f"\nBaseline saved to {baseline_path}")
    except Exception as e:
        errors.append(f"[synthesis_node] failed to write baseline_results.json: {e}")

    update: dict = {"test_results": results}
    if errors:
        update["error_log"] = errors
    return update