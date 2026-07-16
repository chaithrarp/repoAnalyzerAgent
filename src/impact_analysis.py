"""
Day 3: impact analysis.

Given the name of one function, answer the question every engineer asks
before touching old code: "if I change this, what breaks?"

We answer it by walking the graph backwards from the target function -
first find everyone who calls it directly, then everyone who calls THOSE
functions, and so on, up to a few hops out. Then we rank the results so
the most dangerous ones show up first instead of a wall of 80 names.

This file has zero database code in it on purpose - same split as Day 2.
Everything here is plain Python we can test without touching Neo4j.

Step 3.3: ImpactedFunction migrated to pydantic.dataclasses.dataclass -
same reasoning as models.py. rank_impacted_functions constructs these
with keyword args already, so no call-site change needed; the only
difference now is each field is validated on construction (e.g.
depth must actually be an int, risk_score a float) instead of silently
accepting whatever the Graph/Memory MCP server's raw dict happened to
contain.
"""

from pydantic.dataclasses import dataclass


@dataclass
class ImpactedFunction:
    qualified_name: str
    depth: int
    mutates_globals: bool
    risk_score: float
    file_path: str
    start_line: int
    end_line: int


def score_risk(depth: int, mutates_globals: bool) -> float:
    """
    A simple, explainable score - plain arithmetic, not machine learning,
    so it's easy to defend in an interview.

    - Closer to the target function (lower depth) = riskier. A direct
      caller breaks immediately; something three hops away might not
      even be reachable in practice.
    - A caller that also mutates global state is riskier, because a bug
      there doesn't just break itself - it can leave shared state wrong
      for other unrelated code too.
    """
    base = 10 / depth  # depth 1 -> 10, depth 2 -> 5, depth 3 -> 3.33 ...
    bonus = 5 if mutates_globals else 0
    return round(base + bonus, 2)


def rank_impacted_functions(raw_results: list[dict]) -> list[ImpactedFunction]:
    impacted = [
        ImpactedFunction(
            qualified_name=r["qualified_name"],
            depth=r["depth"],
            mutates_globals=bool(r["mutates_globals"]),
            risk_score=score_risk(r["depth"], bool(r["mutates_globals"])),
            file_path=r["file_path"],
            start_line=r["start_line"],
            end_line=r["end_line"],
        )
        for r in raw_results
    ]
    impacted.sort(key=lambda x: x.risk_score, reverse=True)
    return impacted


def print_impact_report(target_function: str, impacted: list[ImpactedFunction]):
    print(f"\n===== IMPACT ANALYSIS: {target_function} =====")
    print(f"Total functions that could be affected: {len(impacted)}")
    if not impacted:
        print("Nothing calls this function directly or indirectly.")
        return

    print("\nTop 10 riskiest call sites:")
    for fn in impacted[:10]:
        tag = " [mutates globals]" if fn.mutates_globals else ""
        print(f"  risk {fn.risk_score:>5}  depth {fn.depth}  {fn.qualified_name}{tag}")