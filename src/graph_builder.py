"""
A node = one function.
An edge = "function A calls something that resolves to function B."

Phase 1 change: resolution now goes through ImportResolver instead of
matching every call by bare name across the whole repo. Edges carry a
`confidence` tag ("resolved" / "ambiguous") plus the call site's control
context (in_loop / in_try_except) - Phase 2 uses these for risk weighting.
Calls that resolve to something OUTSIDE our repo (stdlib, third-party)
produce NO edge at all - that's the actual noise-reduction win here.
"""

from models import ParsedFile
from import_resolver import ImportResolver, UNRESOLVED


def build_graph(parsed_files: list[ParsedFile]):
    """
    Returns (nodes, edges, unresolved_count):
      nodes: list of dicts, one per function, ready to become Neo4j nodes
      edges: list of dicts, one per resolved/ambiguous call, ready to
             become Neo4j :CALLS relationships with properties
      unresolved_count: how many call sites were confidently identified as
             external (stdlib/third-party) and therefore dropped - report
             this number, it's the direct evidence Phase 1 worked
    """
    all_functions = [fn for pf in parsed_files for fn in pf.functions]
    imports_by_file = {pf.file_path: pf.imports for pf in parsed_files}

    resolver = ImportResolver(parsed_files)

    nodes = [
        {
            "qualified_name": fn.qualified_name,
            "name": fn.name,
            "file_path": fn.file_path,
            "start_line": fn.start_line,
            "end_line": fn.end_line,
            "mutates_globals": bool(fn.globals_mutated),
        }
        for fn in all_functions
    ]

    edges = []
    unresolved_count = 0
    for fn in all_functions:
        file_imports = imports_by_file.get(fn.file_path, [])
        for call in fn.calls:
            candidates, confidence = resolver.resolve_call(call, fn, file_imports)
            if confidence == UNRESOLVED:
                unresolved_count += 1
                continue
            for target in candidates:
                if target.qualified_name == fn.qualified_name:
                    continue  # skip self-loops from recursion
                edges.append({
                    "caller": fn.qualified_name,
                    "callee": target.qualified_name,
                    "confidence": confidence,
                    "in_loop": call.in_loop,
                    "in_try_except": call.in_try_except,
                })

    return nodes, edges, unresolved_count


def summarize(nodes, edges, unresolved_count=0):
    resolved = sum(1 for e in edges if e["confidence"] == "resolved")
    ambiguous = sum(1 for e in edges if e["confidence"] == "ambiguous")
    print(f"Nodes (functions):                    {len(nodes)}")
    print(f"Edges (calls links):                  {len(edges)}")
    print(f"  resolved (confident, import-based):  {resolved}")
    print(f"  ambiguous (name-only fallback):       {ambiguous}")
    print(f"Calls dropped as external/unresolved:  {unresolved_count}")
    globals_nodes = [n for n in nodes if n["mutates_globals"]]
    print(f"Functions that mutate globals:         {len(globals_nodes)}")