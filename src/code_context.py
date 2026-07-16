"""
Day 4: code context.

Impact analysis (Day 3) tells you WHICH functions are risky to touch.
It doesn't show you the actual code. Today we fix that: for each risky
call site, we pull the real lines of source code around it, so you can
review the actual risk instead of just a function name in a list.

Same split as every other day: this file just reads text files off disk
and slices out line ranges. No database, no graph - easy to test on its
own with a throwaway file.
"""

from dataclasses import dataclass


@dataclass
class CodeSnippet:
    file_path: str
    start_line: int
    end_line: int
    source: str


def get_code_snippet(file_path: str, start_line: int, end_line: int, context_lines: int = 2) -> CodeSnippet:
    """
    Reads file_path off disk and returns the lines from start_line to
    end_line, plus a few extra lines of context before and after so you
    can see how the function is used, not just its own body.

    Line numbers from tree-sitter (Day 1) are 1-indexed, so we convert
    to 0-indexed list positions here.
    """
    with open(file_path, "r", encoding="utf-8") as f:
        all_lines = f.readlines()

    total_lines = len(all_lines)
    snippet_start = max(1, start_line - context_lines)
    snippet_end = min(total_lines, end_line + context_lines)

    chunk = all_lines[snippet_start - 1:snippet_end]

    numbered = []
    for i, line in enumerate(chunk, start=snippet_start):
        numbered.append(f"{i:>5} | {line.rstrip()}")

    return CodeSnippet(
        file_path=file_path,
        start_line=snippet_start,
        end_line=snippet_end,
        source="\n".join(numbered),
    )


def print_snippet(snippet: CodeSnippet):
    print(f"\n  --- {snippet.file_path} (lines {snippet.start_line}-{snippet.end_line}) ---")
    print(snippet.source)