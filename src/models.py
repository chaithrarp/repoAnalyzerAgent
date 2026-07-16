"""
Plain data containers for what we extract from a codebase.

Step 3.3: migrated from stdlib @dataclass to Pydantic's dataclass
decorator (pydantic.dataclasses.dataclass), not pydantic.BaseModel.
This was a deliberate choice, not the default option:

  - pydantic.dataclasses.dataclass produces a REAL stdlib dataclass
    under the hood (it has __dataclass_fields__), so every existing
    call site keeps working with zero changes: positional construction
    in parser.py, dataclasses.asdict() in test_generation.py and
    synthesis_node.py, all unchanged.
  - pydantic.BaseModel would have required rewriting every positional
    construction to keyword-only AND replacing every asdict() call
    with .model_dump() - a much larger, riskier diff for the same
    validation benefit.
  - What you gain: every field is now validated on construction (wrong
    type, missing required field, etc raises immediately instead of
    silently producing a broken object three steps downstream).

All six dataclasses migrate together (Call, ImportInfo, FunctionDef,
ParsedFile) - not just the ones the plan doc names by name - because
FunctionDef.calls is List[Call] and ParsedFile.functions is
List[FunctionDef]. Migrating only the outer classes would validate the
containers but not the objects nested inside them, which defeats most
of the point.
"""

from pydantic.dataclasses import dataclass
from pydantic import Field
from typing import List, Optional


@dataclass
class ImportInfo:
    """One import statement, normalized to (alias -> source_module)."""
    alias: str
    source_module: str
    is_from_import: bool
    imported_name: Optional[str] = None


@dataclass
class Call:
    """One function/method call site inside a function body."""
    name: str
    receiver: Optional[str]
    line: int
    in_loop: bool = False
    in_try_except: bool = False


@dataclass
class FunctionDef:
    name: str
    qualified_name: str
    file_path: str
    start_line: int
    end_line: int
    calls: List[Call] = Field(default_factory=list)
    globals_mutated: List[str] = Field(default_factory=list)


@dataclass
class ParsedFile:
    file_path: str
    functions: List[FunctionDef] = Field(default_factory=list)
    imports: List[ImportInfo] = Field(default_factory=list)
    parse_error: Optional[str] = None