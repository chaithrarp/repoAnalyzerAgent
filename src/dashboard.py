"""
Day 6: Streamlit dashboard.

Pure presentation layer - no new analysis logic lives here. It reads:
  - Neo4j directly, live (graph overview + impact analysis - both fast)
  - source files directly, live (code context - also fast)
  - generated_tests/baseline_results.json (Day 5's saved test results -
    instant to read, since re-running the LLM on every click would make
    the whole dashboard feel frozen)

The one genuinely slow step (re-running tests) only fires when you
explicitly click the "Re-run tests" button - never on page load, never
on an unrelated interaction.
"""

import json
from pathlib import Path

import streamlit as st
from neo4j import GraphDatabase

from impact_analysis import rank_impacted_functions
from graph_loader import find_impacted_functions
from code_context import get_code_snippet
from test_generation import rerun_and_compare

# ---- adjust these three to match main.py's existing connection setup ----

#NEO4J_URI="your_neo4j_connection_string_here"
#NEO4J_USER="your_neo4j_username_here"
#NEO4J_PASSWORD="your_neo4j_password_here"

NEO4J_URI="neo4j+s://733aea9f.databases.neo4j.io"
NEO4J_USERNAME="733aea9f
NEO4J_PASSWORD="7-J7wUPmjHGeyyysNFnb1WnuOsUd_KUmyxWexEI4mAM"
# ---------------------------------------------------------------------

REPO_SRC_DIR = Path(__file__).parent.parent / "data" / "repos" / "flask" / "src"
GENERATED_TESTS_DIR = Path(__file__).parent.parent / "generated_tests"

st.set_page_config(page_title="Codegraph", layout="wide")


@st.cache_resource
def get_driver():
    """Cached across reruns - Streamlit re-executes this script on nearly
    every interaction, so without caching we'd open a new driver on every
    click instead of reusing one connection."""
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


@st.cache_data(ttl=60)
def get_all_function_names(_driver):
    with _driver.session() as session:
        result = session.run("MATCH (f:Function) RETURN f.qualified_name AS name ORDER BY name")
        return [r["name"] for r in result]


@st.cache_data(ttl=60)
def get_callers_and_callees(_driver, qualified_name):
    with _driver.session() as session:
        callers = session.run(
            "MATCH (c:Function)-[:CALLS]->(f:Function {qualified_name: $name}) "
            "RETURN c.qualified_name AS name",
            name=qualified_name,
        )
        callees = session.run(
            "MATCH (f:Function {qualified_name: $name})-[:CALLS]->(c:Function) "
            "RETURN c.qualified_name AS name",
            name=qualified_name,
        )
        return [r["name"] for r in callers], [r["name"] for r in callees]


def load_baseline():
    baseline_path = GENERATED_TESTS_DIR / "baseline_results.json"
    if not baseline_path.exists():
        return None
    return json.loads(baseline_path.read_text())


driver = get_driver()

st.title("Codegraph")
st.caption("Impact analysis, code context, and regression tests for a call-graph of Flask")

all_names = get_all_function_names(driver)

st.header("1. Explore the graph")
selected = st.selectbox("Pick a function", all_names, index=None, placeholder="Search for a function...")

if selected:
    callers, callees = get_callers_and_callees(driver, selected)
    col1, col2 = st.columns(2)
    with col1:
        st.subheader(f"Called by ({len(callers)})")
        st.write(callers[:20] or "No callers")
    with col2:
        st.subheader(f"Calls ({len(callees)})")
        st.write(callees[:20] or "Calls nothing tracked")

st.divider()

st.header("2. Impact analysis")
target = st.selectbox(
    "If I change this function, what breaks?",
    all_names, index=None, placeholder="Pick a target function...", key="impact_target",
)

if target:
    raw_results = find_impacted_functions(driver, target, max_depth=5)
    impacted = rank_impacted_functions(raw_results)

    st.write(f"**{len(impacted)} functions** could be affected.")

    table_data = [
        {
            "Function": fn.qualified_name,
            "Risk": fn.risk_score,
            "Depth": fn.depth,
            "Mutates globals": fn.mutates_globals,
        }
        for fn in impacted[:20]
    ]
    st.dataframe(table_data, use_container_width=True, hide_index=True)

    st.subheader("Code context (top 5 riskiest)")
    for fn in impacted[:5]:
        with st.expander(f"{fn.qualified_name}  —  risk {fn.risk_score}, depth {fn.depth}"):
            try:
                snippet = get_code_snippet(str(REPO_SRC_DIR / fn.file_path), fn.start_line, fn.end_line)
                st.code(snippet.source, language="python")
            except FileNotFoundError:
                st.warning(f"Could not find file: {fn.file_path}")

st.divider()

st.header("3. Test results")
baseline = load_baseline()

if baseline is None:
    st.info("No baseline yet — run `python src/main.py` first to generate Day 5's tests.")
else:
    baseline_table = [
        {"Function": r["qualified_name"], "Baseline": "PASS" if r["passed"] else "FAIL"}
        for r in baseline
    ]
    st.dataframe(baseline_table, use_container_width=True, hide_index=True)

    if st.button("Re-run tests and compare to baseline"):
        with st.spinner("Re-running saved tests against current code..."):
            import io
            import contextlib

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rerun_and_compare(GENERATED_TESTS_DIR)
            output = buf.getvalue()

        st.subheader("Comparison")
        for line in output.strip().split("\n"):
            if "REGRESSION" in line:
                st.error(line)
            elif line.strip() and "=====" not in line:
                st.text(line)