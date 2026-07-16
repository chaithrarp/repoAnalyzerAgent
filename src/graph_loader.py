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

load_dotenv()  # reads NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD / NEO4J_DATABASE from .env


def _normalize_neo4j_uri(uri: str) -> str:
    """Normalize the Neo4j URI to use self-signed certificate mode when needed."""
    if uri.startswith("neo4j+s://"):
        return "neo4j+ssc://" + uri[len("neo4j+s://") :]
    return uri

URI = _normalize_neo4j_uri(os.environ["NEO4J_URI"])
USER = os.environ["NEO4J_USER"]
PASSWORD = os.environ["NEO4J_PASSWORD"]
NEO4J_DATABASE = os.environ.get("NEO4J_DATABASE")


def get_driver():
    return GraphDatabase.driver(URI, auth=(USER, PASSWORD))


def _session(driver):
    return driver.session(database=NEO4J_DATABASE) if NEO4J_DATABASE else driver.session()


def wipe_and_setup(driver):
    """Clear old data and add a uniqueness constraint so re-runs don't duplicate nodes."""
    with _session(driver) as session:
        session.run("MATCH (n) DETACH DELETE n")
        session.run(
            "CREATE CONSTRAINT function_qname IF NOT EXISTS "
            "FOR (f:Function) REQUIRE f.qualified_name IS UNIQUE"
        )

import time
from neo4j.exceptions import ServiceUnavailable, SessionExpired


def _run_with_retry(driver, query, max_attempts=3, **params):
    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            with _session(driver) as session:
                result = session.run(query, **params)
                return [dict(record) for record in result]
        except (ServiceUnavailable, SessionExpired) as e:
            last_exc = e
            print(f"[graph_loader] transient Neo4j error (attempt {attempt}/{max_attempts}): {e}")
            time.sleep(1.5 * attempt)  # simple backoff
    raise last_exc

def push_nodes(driver, nodes: list[dict], batch_size: int = 500) -> dict:
    query = """
    UNWIND $batch AS row
    MERGE (f:Function {qualified_name: row.qualified_name})
    SET f.name = row.name,
        f.file_path = row.file_path,
        f.start_line = row.start_line,
        f.end_line = row.end_line,
        f.mutates_globals = row.mutates_globals
    """
    total_created = 0
    with _session(driver) as session:
        for i in range(0, len(nodes), batch_size):
            result = session.run(query, batch=nodes[i:i + batch_size])
            summary = result.consume()
            total_created += summary.counters.nodes_created
    return {"nodes_created": total_created}


def push_edges(driver, edges: list[dict], batch_size: int = 500) -> dict:
    query = """
    UNWIND $batch AS row
    MATCH (a:Function {qualified_name: row.caller})
    MATCH (b:Function {qualified_name: row.callee})
    MERGE (a)-[r:CALLS]->(b)
    SET r.confidence = row.confidence,
        r.in_loop = row.in_loop,
        r.in_try_except = row.in_try_except
    """
    total_created = 0
    with _session(driver) as session:
        for i in range(0, len(edges), batch_size):
            result = session.run(query, batch=edges[i:i + batch_size])
            summary = result.consume()
            total_created += summary.counters.relationships_created
    return {"relationships_created": total_created}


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
    with _session(driver) as session:
        result = session.run(query, target=target_qualified_name)
        return [dict(record) for record in result]


def sample_queries(driver):
    """Run the first two 'real' graph questions to prove the load worked."""
    with _session(driver) as session:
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