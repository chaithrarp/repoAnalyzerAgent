"""
Day 1 goal: turn a folder of Python files into a list of FunctionDef objects,
each knowing:
  - its own name and location
  - what other functions it calls, and (Phase 1) who the receiver is and
    whether the call sits inside a loop or a try/except
  - which module-level (global) variables it mutates
  - (Phase 1) what this file imports, so calls can later be resolved
    against real modules instead of matched by bare name only

We use tree-sitter because it gives us a real syntax tree (like a compiler
would build) instead of guessing with regex. Regex breaks the moment someone
writes `def foo(x=1):` vs `def  foo( x = 1 ):` - a real parser doesn't care
about that kind of formatting noise.
"""

import os
from pathlib import Path
from typing import Optional

import tree_sitter_python as tspython
from tree_sitter import Language, Parser

from models import Call, FunctionDef, ImportInfo, ParsedFile

# Build the parser once and reuse it for every file (cheap to reuse, not cheap to rebuild).
PY_LANGUAGE = Language(tspython.language())
parser = Parser(PY_LANGUAGE)

# node types that mean "anything inside here runs 0-or-many times, or might
# raise" - used by _find_calls to tag call sites with control context.
_LOOP_TYPES = {"for_statement", "while_statement"}
_TRY_TYPES = {"try_statement"}


def _text(node, source: bytes) -> str:
    """tree-sitter gives us byte offsets, not strings - this converts a node to text."""
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _leftmost_identifier_text(node, source: bytes) -> Optional[str]:
    """
    For an attribute node's `object` field, which can itself be a chain
    (`a.b.c` parses as attribute(attribute(a, b), c)), walk down to the
    leftmost identifier. That's the name that would actually match an
    import alias - `a` in `a.b.c()`, not `b` or `c`.
    """
    while node.type == "attribute":
        obj = node.child_by_field_name("object")
        if obj is None:
            return None
        node = obj
    if node.type == "identifier":
        return _text(node, source)
    return None


def _find_calls(func_node, source: bytes) -> list[Call]:
    """
    Walk everything inside a function body and collect every call, keeping
    the receiver and control-flow context - this is the information Day 1
    used to throw away, and it's what lets Phase 1's resolver tell
    `requests.get(url)` apart from `self.get()` apart from a bare `get()`.
    """
    calls: list[Call] = []

    def visit(node, in_loop: bool, in_try_except: bool):
        node_in_loop = in_loop or node.type in _LOOP_TYPES
        node_in_try = in_try_except or node.type in _TRY_TYPES

        if node.type == "call":
            fn = node.child_by_field_name("function")
            if fn is not None:
                if fn.type == "identifier":
                    calls.append(Call(
                        name=_text(fn, source),
                        receiver=None,
                        line=node.start_point[0] + 1,
                        in_loop=in_loop,
                        in_try_except=in_try_except,
                    ))
                elif fn.type == "attribute":
                    attr = fn.child_by_field_name("attribute")
                    obj = fn.child_by_field_name("object")
                    if attr is not None:
                        receiver = _leftmost_identifier_text(obj, source) if obj is not None else None
                        calls.append(Call(
                            name=_text(attr, source),
                            receiver=receiver,
                            line=node.start_point[0] + 1,
                            in_loop=in_loop,
                            in_try_except=in_try_except,
                        ))

        for child in node.children:
            visit(child, node_in_loop, node_in_try)

    visit(func_node, in_loop=False, in_try_except=False)
    return calls


def _find_global_mutations(func_node, source: bytes) -> list[str]:
    """
    Find names this function declares as `global` (the standard way a
    Python function says "I'm about to modify a module-level variable").
    """
    names = []

    def visit(node):
        if node.type == "global_statement":
            for child in node.children:
                if child.type == "identifier":
                    names.append(_text(child, source))
        for child in node.children:
            visit(child)

    visit(func_node)
    return names


def _find_imports(root_node, source: bytes) -> list[ImportInfo]:
    """
    Phase 1: collect every `import x`, `import x as y`, `from x import y`,
    and `from x import y as z` at module level. This is what lets the
    resolver later check "is this call site's receiver actually an alias
    for a module we know about?" instead of matching on bare name alone.
    """
    imports: list[ImportInfo] = []

    for node in root_node.children:
        if node.type == "import_statement":
            # `import os` -> dotted_name child directly
            # `import numpy as np` -> aliased_import child
            for child in node.children:
                if child.type == "dotted_name":
                    module = _text(child, source)
                    imports.append(ImportInfo(alias=module.split(".")[0], source_module=module, is_from_import=False))
                elif child.type == "aliased_import":
                    dotted = child.child_by_field_name("name")
                    alias_node = None
                    for c in child.children:
                        if c.type == "identifier" and c != dotted:
                            alias_node = c
                    if dotted is not None and alias_node is not None:
                        module = _text(dotted, source)
                        alias = _text(alias_node, source)
                        imports.append(ImportInfo(alias=alias, source_module=module, is_from_import=False))

        elif node.type == "import_from_statement":
            module_node = node.child_by_field_name("module_name")
            module = _text(module_node, source) if module_node is not None else ""
            for name_node in node.children_by_field_name("name"):
                if name_node.type == "dotted_name":
                    imported = _text(name_node, source)
                    imports.append(ImportInfo(
                        alias=imported,
                        source_module=module,
                        is_from_import=True,
                        imported_name=imported,  # no rename, alias == original
                    ))
                elif name_node.type == "aliased_import":
                    original = name_node.child_by_field_name("name")
                    alias_node = None
                    for c in name_node.children:
                        if c.type == "identifier" and c != original:
                            alias_node = c
                    if alias_node is not None and original is not None:
                        imports.append(ImportInfo(
                            alias=_text(alias_node, source),
                            source_module=module,
                            is_from_import=True,
                            imported_name=_text(original, source),
                        ))

    return imports


def _walk_functions(node, source: bytes, file_path: str, scope_prefix: str, out: list[FunctionDef]):
    """
    Recursively walk the tree looking for function_definition nodes.
    scope_prefix builds up a dotted path, e.g. "app.MyClass" so nested/
    class methods get a unique qualified_name like "app.MyClass.save".
    """
    for child in node.children:
        if child.type == "function_definition":
            name_node = child.child_by_field_name("name")
            name = _text(name_node, source) if name_node else "<anonymous>"
            qualified_name = f"{scope_prefix}.{name}" if scope_prefix else name

            func_def = FunctionDef(
                name=name,
                qualified_name=qualified_name,
                file_path=file_path,
                start_line=child.start_point[0] + 1,
                end_line=child.end_point[0] + 1,
                calls=_find_calls(child, source),
                globals_mutated=_find_global_mutations(child, source),
            )
            out.append(func_def)
            # a function can contain nested functions - recurse with updated prefix
            _walk_functions(child, source, file_path, qualified_name, out)

        elif child.type == "class_definition":
            name_node = child.child_by_field_name("name")
            class_name = _text(name_node, source) if name_node else "<anonymous>"
            new_prefix = f"{scope_prefix}.{class_name}" if scope_prefix else class_name
            _walk_functions(child, source, file_path, new_prefix, out)

        else:
            _walk_functions(child, source, file_path, scope_prefix, out)


def parse_file(file_path: Path, repo_root: Path) -> ParsedFile:
    """Parse a single .py file and return everything we found in it."""
    rel_path = str(file_path.relative_to(repo_root))
    try:
        source = file_path.read_bytes()
        tree = parser.parse(source)
        # module-level "qualified name" prefix: turn path/to/file.py into path.to.file
        module_prefix = rel_path[:-3].replace(os.sep, ".").replace("/", ".")

        functions: list[FunctionDef] = []
        _walk_functions(tree.root_node, source, rel_path, module_prefix, functions)
        imports = _find_imports(tree.root_node, source)

        return ParsedFile(file_path=rel_path, functions=functions, imports=imports)
    except Exception as e:
        return ParsedFile(file_path=rel_path, parse_error=str(e))


def parse_repo(repo_path: str, ignore_dirs: set[str] | None = None) -> list[ParsedFile]:
    """
    Walk a whole repo folder and parse every .py file we find.
    ignore_dirs lets us skip things like tests/, venv/, .git/ if we want to.
    """
    if ignore_dirs is None:
        ignore_dirs = {".git", "venv", ".venv", "__pycache__", "node_modules"}

    repo_root = Path(repo_path)
    results = []

    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = [d for d in dirnames if d not in ignore_dirs]
        for fname in filenames:
            if fname.endswith(".py"):
                file_path = Path(dirpath) / fname
                results.append(parse_file(file_path, repo_root))

    return results