"""
Day 2, part 2: push the nodes/edges from graph_builder.py into Neo4j (AuraDB),
and run the first real graph queries.

Split from graph_builder.py on purpose: this file is the ONLY place that
touches a database connection. Everything else stays pure and testable
without needing credentials or a live server.
"""

import os
from neo4j import GraphDatabase
from dotenv import load_dotenv

load_dotenv()  # reads NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD from .env

URI = os.environ["NEO4J_URI"]
USER = os.environ["NEO4J_USER"]
PASSWORD = os.environ["NEO4J_PASSWORD"]


def get_driver():
    return GraphDatabase.driver(URI, auth=(USER, PASSWORD))


def wipe_and_setup(driver):
    """Clear old data and add a uniqueness constraint so re-runs don't duplicate nodes."""
    with driver.session() as session:
        session.run("MATCH (n) DETACH DELETE n")
        session.run(
            "CREATE CONSTRAINT function_qname IF NOT EXISTS "
            "FOR (f:Function) REQUIRE f.qualified_name IS UNIQUE"
        )


def push_nodes(driver, nodes: list[dict], batch_size: int = 500):
    """
    Push all function nodes in batches using UNWIND, which is Neo4j's way of
    saying "run this same Cypher pattern once per item in this list" - much
    faster than one round-trip per node.
    """
    query = """
    UNWIND $batch AS row
    MERGE (f:Function {qualified_name: row.qualified_name})
    SET f.name = row.name,
        f.file_path = row.file_path,
        f.start_line = row.start_line,
        f.end_line = row.end_line,
        f.mutates_globals = row.mutates_globals
    """
    with driver.session() as session:
        for i in range(0, len(nodes), batch_size):
            session.run(query, batch=nodes[i:i + batch_size])


def push_edges(driver, edges: list[dict], batch_size: int = 500):
    print(f"DEBUG: push_edges loaded from {__file__}")
    """
    Push CALLS relationships, including confidence + control-context
    properties (Phase 1). We MATCH both ends by qualified_name (already
    created by push_nodes) rather than MERGE-creating new nodes here, so a
    typo in matching can never silently invent a phantom function.
    """
    query = """
    UNWIND $batch AS row
    MATCH (a:Function {qualified_name: row.caller})
    MATCH (b:Function {qualified_name: row.callee})
    MERGE (a)-[r:CALLS]->(b)
    SET r.confidence = row.confidence,
        r.in_loop = row.in_loop,
        r.in_try_except = row.in_try_except
    """
    with driver.session() as session:
        for i in range(0, len(edges), batch_size):
            session.run(query, batch=edges[i:i + batch_size])

def find_impacted_functions(driver, target_qualified_name: str, max_depth: int = 5):
    """
    Walks the graph backwards from target_qualified_name to find every
    function that calls it, directly or indirectly, up to max_depth hops
    away.

    [:CALLS*1..N] is Neo4j's syntax for "follow 1 up to N CALLS edges in
    a row" - that's what lets us find not just direct callers, but
    callers-of-callers too. Neo4j can't take max_depth as a normal query
    parameter inside that *1..N part, so we build it into the query text
    ourselves (safe here since it's just a number we control, not user text).
    """
    max_depth = int(max_depth)
    query = f"""
    MATCH path = (caller:Function)-[:CALLS*1..{max_depth}]->(target:Function {{qualified_name: $target}})
    WITH caller, min(length(path)) AS depth
    RETURN caller.qualified_name AS qualified_name,
           depth,
           caller.mutates_globals AS mutates_globals,
           caller.file_path AS file_path,
           caller.start_line AS start_line,
           caller.end_line AS end_line
    ORDER BY depth
    """
    with driver.session() as session:
        result = session.run(query, target=target_qualified_name)
        return [dict(record) for record in result]


def sample_queries(driver):
    """Run the first two 'real' graph questions to prove the load worked."""
    with driver.session() as session:
        print("\n===== Function with the most callers (who depends on it most) =====")
        result = session.run("""
            MATCH (caller:Function)-[:CALLS]->(f:Function)
            RETURN f.qualified_name AS fn, count(caller) AS num_callers
            ORDER BY num_callers DESC
            LIMIT 5
        """)
        for record in result:
            print(f"  {record['fn']}  <-  called by {record['num_callers']} functions")

        print("\n===== Example: who calls a specific function? =====")
        result = session.run("""
            MATCH (caller:Function)-[:CALLS]->(f:Function)
            RETURN f.qualified_name AS fn, collect(caller.qualified_name) AS callers
            ORDER BY size(callers) DESC
            LIMIT 1
        """)
        for record in result:
            print(f"  {record['fn']} is called by:")
            for c in record["callers"][:10]:
                print(f"    - {c}")