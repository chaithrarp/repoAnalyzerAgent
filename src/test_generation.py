"""
Day 5: test generation.

Day 3 found the risky call sites. Day 4 showed you the actual code.
Today: for the top N riskiest call sites, ask a LOCAL LLM (via Ollama -
no API key, no cost) to write a pytest test that captures the function's
CURRENT behavior - not whether it's "correct," just what it does now.

Two phases, run as separate commands:
  1. generate_and_baseline() - write a test per call site, run it once,
     save the result as the "before" baseline (baseline_results.json).
  2. rerun_and_compare() - re-run the same saved tests after you've made
     your edit, and diff against the baseline. Plain pass/fail per site.

Step 3.3: TestResult migrated to pydantic.dataclasses.dataclass. It's
still constructed positionally below (TestResult(fn.qualified_name,
str(test_path), passed, output)) - that keeps working unchanged, since
pydantic dataclasses accept positional args exactly like stdlib
dataclasses do. asdict(r) below also keeps working unchanged, since a
pydantic dataclass is a real dataclass under the hood.
"""

import ast
import json
import subprocess
import requests
from dataclasses import asdict
from pydantic.dataclasses import dataclass
from pathlib import Path
import re


FENCE_RE = re.compile(r"^```[a-zA-Z]*\n|\n```$|```", re.MULTILINE)

OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5-coder:3b"  # change to qwen2.5-coder:3b if you pulled the smaller one


@dataclass
class TestResult:
    qualified_name: str
    test_file: str
    passed: bool
    output: str


TEST_PROMPT = """You are writing a pytest test that captures the CURRENT
behavior of the function below - you are not judging whether the code is
"correct," you are pinning down what it actually does right now.

Function: {qualified_name}
File: {file_path}

Source:
{source}

STRICT RULES - your output will be saved directly as a .py file and run:
- Output ONLY raw Python source code. No markdown fences, no ```python,
  no explanations before or after.
- Start the file with any imports you need (import pytest, etc). If the
  function needs objects you don't have (a real Flask app, a request
  context, click's Context, etc), do NOT invent or guess at them -
  instead write:
      import pytest
      def test_{safe_name}():
          pytest.skip("needs live app/request context - cannot construct in isolation")
- If the function IS simple enough to call directly with plain Python
  values (no framework objects needed), write a real test with real
  assert statements.
- Do not invent behavior, return types, attribute names, or internal
  structures you cannot see in the source above (e.g. do not assume how
  a third-party class stores its data, or what a keyword defaults to,
  unless it's visible in the snippet). If you're not sure a call is
  supported, prefer the skip() form instead of guessing.
- Do not redefine or copy the original function into the test file.
- The very first line of your output must be "import pytest" or another
  import statement - nothing else before it.
"""
def _clean_code(raw: str) -> str:
    """Strip markdown code fences properly (regex, not char-strip)."""
    return FENCE_RE.sub("", raw).strip()


def _looks_like_valid_test(code: str) -> bool:
    """Checks both that the code has the shape of a test AND that it's
    actually valid Python. The substring checks alone previously let
    syntactically broken output (e.g. a positional arg after a keyword
    arg) through, because "def test_" and "import pytest" can both be
    present in code that doesn't even parse. ast.parse is the ground
    truth check - if Python itself can't parse it, it's not a valid test,
    full stop, regardless of what strings appear in it."""
    if "def test_" not in code:
        return False
    if "import pytest" not in code and "pytest.skip" not in code:
        return False
    try:
        ast.parse(code)
    except SyntaxError:
        return False
    return True
def _call_ollama_stream(prompt: str) -> str:
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": True,
            "options": {"temperature": 0.2},
        },
        timeout=300,
        stream=True,
    )
    response.raise_for_status()

    chunks = []
    first_token = True
    for line in response.iter_lines():
        if not line:
            continue
        piece = json.loads(line)
        token = piece.get("response", "")
        if token:
            if first_token:
                print()
                first_token = False
            print(token, end="", flush=True)
            chunks.append(token)
        if piece.get("done"):
            break
    print()
    return "".join(chunks)


def generate_pytest_test(qualified_name: str, file_path: str, source: str) -> str:
    """Ask the LOCAL Ollama model for one test file's worth of Python
    source. Streams live, cleans markdown fences with regex, and retries
    once with a stricter instruction if the output doesn't look like a
    real test (now including a real ast.parse check, not just substring
    matching). Falls back to an honest skipped test rather than saving
    garbage.
    """
    safe_name = qualified_name.replace(".", "_").replace(":", "_")
    prompt = TEST_PROMPT.format(
        qualified_name=qualified_name,
        file_path=file_path,
        source=source,
        safe_name=safe_name,
    )
    print(f"  generating (streaming)...", end="", flush=True)
    code = _clean_code(_call_ollama_stream(prompt))

    if not _looks_like_valid_test(code):
        print(f"  [!] first attempt didn't look like a valid test (or failed to parse), retrying once...")
        retry_prompt = prompt + (
            f"\n\nYour previous attempt was invalid (either not a real test, or it had "
            f"a Python syntax error). Return ONLY:\n"
            f"import pytest\n"
            f"def test_{safe_name}():\n"
            f'    pytest.skip("could not safely construct isolated test")\n'
        )
        code = _clean_code(_call_ollama_stream(retry_prompt))

    if not _looks_like_valid_test(code):
        code = (
            "import pytest\n\n"
            f"def test_{safe_name}():\n"
            f'    pytest.skip("model could not produce a valid isolated test")\n'
        )

    return code


def _safe_name(qualified_name: str) -> str:
    return "test_" + qualified_name.replace(".", "_").replace(":", "_") + ".py"


def save_test(test_code: str, qualified_name: str, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / _safe_name(qualified_name)
    path.write_text(test_code, encoding="utf-8")
    return path


def run_pytest(test_path: Path) -> tuple[bool, str]:
    """Runs a single test file via subprocess. Returns (passed, combined
    stdout+stderr) so a failure is fully visible, not just a bool."""
    result = subprocess.run(
        ["pytest", str(test_path), "-q"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.returncode == 0, result.stdout + result.stderr


def generate_and_baseline(impacted, base_dir: Path, output_dir: Path, top_n: int = 5) -> list[TestResult]:
    """Phase 1: generate + run tests now, before you touch any source,
    and save the results as the baseline to compare against later."""
    from code_context import get_code_snippet

    results = []
    for fn in impacted[:top_n]:
        full_path = base_dir / fn.file_path
        try:
            snippet = get_code_snippet(str(full_path), fn.start_line, fn.end_line)
        except FileNotFoundError:
            continue

        try:
            test_code = generate_pytest_test(fn.qualified_name, fn.file_path, snippet.source)
        except requests.exceptions.ConnectionError:
            print("[!] Could not reach Ollama at localhost:11434 - is it running? "
                  "Try `ollama serve` in another terminal.")
            break

        test_path = save_test(test_code, fn.qualified_name, output_dir)
        passed, output = run_pytest(test_path)
        results.append(TestResult(fn.qualified_name, str(test_path), passed, output))
        print(f"[{'PASS' if passed else 'FAIL'}] {fn.qualified_name} -> {test_path.name}")

    baseline_path = output_dir / "baseline_results.json"
    baseline_path.write_text(json.dumps([asdict(r) for r in results], indent=2), encoding="utf-8")
    print(f"\nBaseline saved to {baseline_path}")
    return results


def rerun_and_compare(output_dir: Path) -> None:
    """Phase 2: run this AFTER making your edit. Re-runs the exact same
    test files and diffs each result against the saved baseline."""
    baseline_path = output_dir / "baseline_results.json"
    baseline = {r["qualified_name"]: r for r in json.loads(baseline_path.read_text())}

    print("\n===== DAY 5: BEFORE/AFTER COMPARISON =====")
    for qualified_name, before in baseline.items():
        test_path = Path(before["test_file"])
        passed_after, output_after = run_pytest(test_path)
        before_status = "PASS" if before["passed"] else "FAIL"
        after_status = "PASS" if passed_after else "FAIL"
        flag = "  <-- REGRESSION" if before["passed"] and not passed_after else ""
        print(f"{qualified_name}: {before_status} -> {after_status}{flag}")