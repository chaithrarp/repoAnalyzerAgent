"""
Phase 1: import-aware call resolution.

Day 1/2 matched every call by bare name across the WHOLE repo - a call to
`.get()` linked to every function literally named `get`, whether it was
`requests.get()`, `self.get()`, or a local `user_repo.get()`. That's the
single biggest source of false edges in the graph.

This module fixes that using the receiver + imports we now capture in
parser.py: if a call's receiver matches an import that points OUTSIDE our
repo (stdlib/third-party), we drop the call entirely - we have no
definition for it, and matching it against local functions is just noise.
If the receiver matches one of OUR modules, we narrow candidates to that
module. If we truly can't tell, we fall back to name-only matching, same
as Day 1/2 - but the edge is explicitly tagged "ambiguous" instead of
silently pretending to be confident.
"""

import os
from models import Call, FunctionDef, ImportInfo, ParsedFile

RESOLVED = "resolved"
AMBIGUOUS = "ambiguous"
UNRESOLVED = "unresolved"


def _module_prefix_for(file_path: str) -> str:
    """Same convention parser.py uses: 'path/to/file.py' -> 'path.to.file'."""
    if file_path.endswith(".py"):
        file_path = file_path[:-3]
    return file_path.replace(os.sep, ".").replace("/", ".")


class ImportResolver:
    """
    Built once from every parsed file in the repo. Answers, per call site:
    "does the receiver actually refer to one of OUR modules/classes, and
    if so, which function(s) does it plausibly resolve to?"
    """

    def __init__(self, parsed_files: list[ParsedFile]):
        self.by_short_name: dict[str, list[FunctionDef]] = {}
        self.by_module_prefix: dict[str, list[FunctionDef]] = {}
        self.known_module_prefixes: set[str] = set()

        for pf in parsed_files:
            module_prefix = _module_prefix_for(pf.file_path)
            self.known_module_prefixes.add(module_prefix)
            for fn in pf.functions:
                self.by_short_name.setdefault(fn.name, []).append(fn)
                self.by_module_prefix.setdefault(module_prefix, []).append(fn)

    def _is_local_module(self, source_module: str) -> bool:
        """Is this import's source a module we actually parsed, or an
        external package (stdlib / third-party) we have no visibility into?"""
        return any(
            mp == source_module or mp.startswith(source_module + ".")
            for mp in self.known_module_prefixes
        )

    def resolve_call(
        self,
        call: Call,
        caller: FunctionDef,
        caller_file_imports: list[ImportInfo],
    ) -> tuple[list[FunctionDef], str]:
        """
        Returns (candidate_functions, confidence), confidence one of
        RESOLVED / AMBIGUOUS / UNRESOLVED. UNRESOLVED candidates should
        produce NO edge at all in graph_builder.py - that's the actual
        noise-reduction win of this phase.
        """
        # Case 1: self.something() - restrict to methods on the same class
        # using the qualified_name prefixes we already have from parsing.
        if call.receiver == "self":
            class_prefix = caller.qualified_name.rsplit(".", 1)[0]
            same_class = [
                fn for fn in self.by_short_name.get(call.name, [])
                if fn.qualified_name.startswith(class_prefix + ".")
                and fn.qualified_name != caller.qualified_name
            ]
            if len(same_class) == 1:
                return same_class, RESOLVED
            elif same_class:
                return same_class, AMBIGUOUS
            # e.g. inherited from a base class we didn't resolve, or a
            # framework method - no confident local match.
            return [], UNRESOLVED

        # Case 2: receiver matches a known import alias in this file.
        if call.receiver is not None:
            matching_import = next(
                (imp for imp in caller_file_imports if imp.alias == call.receiver), None
            )
            if matching_import is not None:
                if not self._is_local_module(matching_import.source_module):
                    # e.g. `requests.get(...)`, `np.array(...)` - a real
                    # external call. Must NOT match against local `get`s.
                    return [], UNRESOLVED

                # local module - check both "function defined directly in
                # that module" and "receiver is itself a submodule" shapes.
                candidate_prefixes = [
                    matching_import.source_module,
                    f"{matching_import.source_module}.{matching_import.alias}",
                ]
                candidates = [
                    fn for prefix in candidate_prefixes
                    for fn in self.by_module_prefix.get(prefix, [])
                    if fn.name == call.name
                ]
                if len(candidates) == 1:
                    return candidates, RESOLVED
                elif candidates:
                    return candidates, AMBIGUOUS
                return [], UNRESOLVED

            # receiver isn't "self" and doesn't match any known import -
            # likely a local variable of unknown type (`user.get()`).
            # Fall through to name-only matching below, still ambiguous.

        # Case 3: bare call (no receiver) that matches something imported
        # by name, e.g. `from x import helper` then `helper()`, or a
        # renamed import `from x import get as get_user` then `get_user()`.
        # A bare call always refers to a specific symbol (never a
        # module/submodule - that would need a dotted receiver), so we can
        # resolve directly against the ORIGINAL name behind any alias.
        if call.receiver is None:
            imported = next(
                (imp for imp in caller_file_imports if imp.alias == call.name), None
            )
            if imported is not None:
                if not self._is_local_module(imported.source_module):
                    return [], UNRESOLVED  # imported from outside the repo
                original_name = imported.imported_name or imported.alias
                candidates = [
                    fn for fn in self.by_module_prefix.get(imported.source_module, [])
                    if fn.name == original_name
                ]
                if len(candidates) == 1:
                    return candidates, RESOLVED
                elif candidates:
                    return candidates, AMBIGUOUS
                return [], UNRESOLVED  # local module, but no matching function found in it

        # Fallback: Day 1/2's behavior, but explicitly labeled ambiguous
        # instead of silently presented as a confident match.
        candidates = [
            fn for fn in self.by_short_name.get(call.name, [])
            if fn.qualified_name != caller.qualified_name
        ]
        if len(candidates) == 1:
            return candidates, RESOLVED
        elif candidates:
            return candidates, AMBIGUOUS
        return [], UNRESOLVED