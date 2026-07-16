# Codegraph

**A tool that answers: "if I change this function, what might break — and how do I check?"**

Codegraph parses a real Python codebase into a call graph, stores it in a graph database, and uses that graph to do impact analysis: given a target function, it finds every function that could be affected by changing it, ranks those call sites by risk, pulls the actual source code at each one, and generates regression tests to catch breakage — all viewable in a live dashboard.

Built against [Flask](https://github.com/pallets/flask) as the target codebase, but the pipeline itself is codebase-agnostic.

---

## Why this exists

Most codebases don't have a fast, honest answer to "what depends on this function?" beyond grep and hope. Static analysis tools exist, but they're often heavyweight, IDE-locked, or don't expose the underlying graph for custom queries. Codegraph is a from-scratch answer to that question: parse once, store as a graph, then run whatever analysis you want on top of it.

---

## Architecture

```
┌─────────────┐     ┌──────────────┐     ┌────────────────────┐
│ tree-sitter │ --> │   Neo4j      │ --> │  Impact analysis    │
│  (parsing)  │     │ (call graph) │     │ (graph traversal +  │
└─────────────┘     └──────────────┘     │  risk scoring)      │
                                          └──────────┬───────────┘
                                                     │
                     ┌───────────────────────────────┼───────────────────┐
                     ▼                               ▼                   ▼
              ┌─────────────┐              ┌──────────────────┐  ┌──────────────┐
              │ Code context │              │  Test generation  │  │  Streamlit    │
              │ (read source │              │  (local LLM via   │  │  dashboard    │
              │  from disk)  │              │   Ollama)         │  │  (all of the  │
              └─────────────┘              └──────────────────┘  │  above, live) │
                                                                   └──────────────┘
```

**What's stored where:**

| Data | Location |
|---|---|
| Parsed functions, calls, global mutations | Neo4j (AuraDB free tier) |
| Source code itself | Untouched, read live from disk each time |
| Generated tests | `generated_tests/*.py` (real files, runnable independently) |
| Test baseline results | `generated_tests/baseline_results.json` |

Nothing is duplicated into a local database — Neo4j is the single source of truth for the graph, and the filesystem is the single source of truth for code.

---

## Pipeline stages

1. **Parsing** — `tree-sitter` walks the target repo, extracting every function definition, every call it makes, and any global variables it mutates. Output: a flat list of functions with metadata (file path, line range, calls, mutates_globals).

2. **Graph loading** — that flat list becomes a Neo4j graph: one `Function` node per function, one `CALLS` edge per call relationship. This is what makes multi-hop questions ("who calls the callers of this function?") a single Cypher query instead of a manual loop.

3. **Impact analysis** — given a target function, `[:CALLS*1..5]` finds every function within 5 hops upstream (i.e., every function that could be affected by a change, directly or indirectly). Each result gets a risk score: `10 / depth`, `+5` if the caller also mutates global state. Direct callers (depth 1) are riskiest by construction; global-state mutation is weighted extra because its failure mode doesn't stay contained to one function.

4. **Code context** — for the top N riskiest call sites, the actual source lines (plus a little padding) are read straight off disk, so review happens against real code, not just a function name in a list.

5. **Test generation** — for those same top N call sites, a **local LLM (Ollama, running `qwen2.5-coder`)** writes a pytest test that captures the function's *current* behavior. This step deliberately uses no paid API — it's a fully free, local, provider-agnostic step. The test is generated with streaming output (visible token-by-token, since local generation is slower than a hosted API), cleaned of markdown fences via regex, and validated — if the model's first attempt doesn't look like a real test, it gets one retry with a stricter prompt, then falls back to an honest `pytest.skip(...)` rather than saving something broken. Tests run once immediately to form a baseline; re-running them later (e.g. after making an edit) diffs against that baseline and flags any PASS → FAIL regression.

6. **Dashboard** — a Streamlit app that surfaces all of the above. Graph exploration and impact analysis query Neo4j live (fast, no caching needed). Test results are read from the saved baseline instantly; re-running tests is the one deliberately slow action, gated behind an explicit button so it never freezes the UI unexpectedly.

---

## Setup

### Prerequisites
- Python 3.11+
- A free [Neo4j AuraDB](https://neo4j.com/cloud/aura/) instance
- [Ollama](https://ollama.com/download) installed locally

### 1. Clone and install dependencies

```bash
git clone <your-repo-url>
cd codegraph
python -m venv venv
.\venv\Scripts\Activate.ps1      # Windows PowerShell
pip install -r requirements.txt
```

### 2. Pull the local model

```bash
ollama pull qwen2.5-coder:3b
```

(`3b` is the faster variant used by default; `7b` is available for higher-quality generation if you have the RAM/patience to spare — swap `OLLAMA_MODEL` in `test_generation.py`.)

### 3. Configure environment

Create a `.env` file in the project root:

```dotenv
NEO4J_URI=neo4j+ssc://your-instance-id.databases.neo4j.io
NEO4J_USER=neo4j
NEO4J_PASSWORD=your-password
NEO4J_DATABASE=your-instance-id
OLLAMA_MODEL=qwen2.5-coder:3b
```

`.env` is gitignored — never commit real credentials.

### 4. Run the pipeline

```bash
python src/main.py
```

This parses the repo, loads the graph, runs impact analysis on the most-called function (or pass a specific one), shows code context for the riskiest call sites, and generates + baselines regression tests.

### 5. Launch the dashboard

```bash
streamlit run src/dashboard.py
```

Opens at `localhost:8501`. Explore the graph, run impact analysis on any function interactively, and re-run tests against the saved baseline whenever you've made a change.

### 6. After making a code edit, verify nothing broke

```bash
python src/verify.py
```

Re-runs the saved tests and reports any PASS → FAIL regressions against the baseline — or use the "Re-run tests" button in the dashboard for the same check with a visible UI.

---

## Project structure

```
codegraph/
├── src/
│   ├── main.py              # orchestrates the full pipeline, one DB connection
│   ├── parser.py            # tree-sitter parsing (Day 1)
│   ├── models.py            # FunctionDef and related dataclasses
│   ├── graph_loader.py      # Neo4j loading + queries (Day 2-3)
│   ├── impact_analysis.py   # risk scoring, pure Python, no DB (Day 3)
│   ├── code_context.py      # reads source snippets off disk (Day 4)
│   ├── test_generation.py   # local-LLM test generation + baseline compare (Day 5)
│   ├── verify.py            # standalone re-run-and-compare script
│   └── dashboard.py         # Streamlit UI (Day 6)
├── generated_tests/         # LLM-generated pytest files + baseline_results.json
├── data/repos/               # cloned target repo (e.g. Flask)
├── .env                      # not committed
├── requirements.txt
└── README.md
```

---

## Design decisions worth calling out

- **Risk scoring is plain arithmetic, not a black box.** `10 / depth` plus a flat bonus for global mutation. Every number is explainable in one sentence, which matters more than marginal ranking accuracy for a project like this.
- **Walking the graph backwards, not forwards.** "What does this function call" doesn't answer "what breaks if I change it" — only the reverse direction does.
- **Local LLM instead of a hosted API.** Zero cost, zero API key, and it proves the pipeline's LLM step is swappable — the prompt/response contract is the same regardless of which model answers it.
- **Honest test failures over hidden ones.** A 3B local model sometimes produces plausible-looking but logically wrong tests. Rather than silently accept or hide that, the pipeline validates output, retries once, and falls back to an explicit `pytest.skip(...)` — so a FAIL in the report always means something real (either the model's test logic is wrong, or the function genuinely needs live context), never a corrupted file.
- **Dashboard reads, it doesn't recompute.** Neo4j queries and disk reads are fast enough to run live on every interaction; the one genuinely slow step (LLM test generation) is never triggered by simply opening or clicking around the UI.

---

## Known limitations

- Risk scoring only accounts for call depth and global mutation — it doesn't yet weight things like function size, test coverage, or how recently a function changed.
- Test generation quality depends on the local model's size; smaller/faster models occasionally produce tests with correct syntax but incorrect mocked behavior. This is a model-capability limit, not a pipeline bug — the baseline/compare design is built to tolerate it.
- Currently single-language (Python via tree-sitter's Python grammar) and single-repo per run.
- Impact analysis depth is capped at 5 hops for query performance; extremely distant transitive callers beyond that aren't surfaced.

---

## Roadmap (not built — ideas for a v2)

- **Diff generation**: given a risky call site, have an LLM propose the actual code change needed to accommodate a signature/behavior change, not just flag the site.
- **LangGraph orchestration**: replace the current linear pipeline with an agent graph that can re-plan (e.g., re-run analysis automatically after a proposed diff, instead of requiring a manual `verify.py` call).
- **Multi-language support**: tree-sitter supports many grammars; extending parsing to JS/TS or Go would make this useful beyond Python projects.
- **Auto-PR**: once diffs and tests are trustworthy enough, open a draft PR automatically with the proposed change + generated tests attached.
- **Coverage-aware risk scoring**: weight a call site's risk down if it already has strong existing test coverage, up if it doesn't.

---

## Tools & stack

`tree-sitter` (parsing) · `neo4j` Python driver + AuraDB (graph storage/queries) · `Ollama` + `qwen2.5-coder` (local LLM, test generation) · `pytest` (test execution) · `streamlit` (dashboard) · `python-dotenv` (config) · `requests` (Ollama HTTP streaming)

No paid APIs. No cloud LLM dependency. Runs entirely on a local machine plus a free-tier hosted graph database.