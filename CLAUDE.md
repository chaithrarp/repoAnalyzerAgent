# CLAUDE.md — READ FIRST

This file is the single source of truth for this project's plan and progress.
Always check Section 6 (Progress Tracker) and Section 7 (Session Log) before
doing anything. Do not deviate from the Phase/Step plan in Section 5 without
asking first. After completing any step, update Section 6 and append a new
Section 7 log entry in the existing template format.

Current position: Phase 4, Step 4.3 — Resume graph execution with the human's
selection folded into state (after completing Step 4.2).

---
## File-safety rules (mandatory)
- NEVER use the Write tool to modify an existing file. Use targeted edits
  (Edit/str_replace-style) that change only the specific lines needed.
- Before ANY edit to an existing file, first show the exact old_str and
  new_str you intend to change - the minimal diff - and wait for explicit
  confirmation before applying it.
- If a full-file rewrite is genuinely necessary, say so explicitly first
  ("this requires a full rewrite because X") and get confirmation before
  writing, never as a silent side effect of a smaller request.
- After any edit, read the file back and report its total line count and
  the names of every top-level function/class in it, so accidental
  deletions are caught immediately, not discovered later.
- Run `git status` / `git diff` before and after risky edits if this repo
  is git-initialized. If it isn't, initialize git now so every change is
  recoverable.

## Efficiency rules
- Don't re-read files you've already read this session unless you have a
  specific reason to believe they changed.
- Don't re-explain concepts already logged in Section 7 (Session Log).
- If a task needs a fact from a file (a field name, a value, a version),
  grep/view for that ONE fact — don't open the whole file to "get context"
  when you already know which file and which line range.
- If you're about to spend more than ~2 tool calls figuring out something
  the user already told you, stop and ask instead of investigating further.

# PROJECT: Agentic Repo Analyzer — LangGraph + MCP
### Master Plan & Session Log (Single Source of Truth)

> **HOW TO RESUME THIS PROJECT IN A NEW CHAT**
> 1. Upload this file to the new chat.
> 2. Say: *"Continue the repo analyzer project. We're at [Phase X, Step Y]. Here's my current code: [paste or upload files]."
> 3. Claude will read the Session Log at the bottom, understand every decision made and why, and pick up teaching from exactly that point — no re-explaining, no re-deciding things already settled.
> 4. **Every time we finish a step in the chat, I will give you an updated version of this file with the Session Log filled in. Save that version — it replaces this one.**

---

## 1. What We're Building

**This is a MIGRATION, not a from-scratch build.** We already have a working project called **Codegraph**:

> Parses a Python repo with `tree-sitter` → stores a call graph in **Neo4j** → does backward graph traversal to find "what breaks if I change this function" → risk-scores the results → generates regression tests with a **local LLM (Ollama)** → shows it all in a **Streamlit dashboard**.

Today it runs as a **linear script** (`main.py`: day1 → day2 → day3 → day4 → day5, straight through, no branching, no memory, no pause points). Our job is to transform it into:
- A **stateful LangGraph agent** (can branch, remember, pause, resume)
- With capabilities exposed as **MCP servers** (filesystem/git, graph/memory, web/benchmarking) instead of hardcoded function calls
- With a **human-in-the-loop** pause before the expensive/risky step (test generation)
- With a **new benchmarking feature** comparing the target repo against best-practice repos

The teaching goal is as important as the product: by the end, you should be able to **explain, in an interview, every box in the architecture diagram** — not just that it works, but why it's built that way, and why we chose to refactor rather than rewrite.

### 1.1 Source → Target File Mapping (our real audit)

| Current file | What it does today | Becomes |
|---|---|---|
| `main.py` (`day1_parse`, `day2_load_graph`) | Clones repo, tree-sitter parses it | **Discovery Node** (LangGraph) |
| `parser.py`, `models.py` | Parsing logic; `FunctionDef`/`ParsedFile` dataclasses | Called *by* Discovery Node; dataclasses migrate to Pydantic in Phase 3 |
| `graph_builder.py`, `graph_loader.py` | Builds graph shape, pushes/queries Neo4j | **Graph/Memory MCP Server** — this already IS the "Memory MCP" concept, just not exposed over MCP yet |
| `impact_analysis.py` | Risk scoring, ranking impacted functions | **Analysis Node** |
| `code_context.py` | Reads source lines off disk | Folded into the **Filesystem/Git MCP Server** with repo cloning |
| `test_generation.py` | Ollama LLM calls, baseline compare | **Synthesis Node** — also our **human-in-the-loop pause point** (approve which call sites get tests before the slow LLM step runs) |
| `verify.py` | Standalone regression re-check | Callable node/tool, triggered on demand, not part of the main graph run |
| `dashboard.py` | Streamlit UI | Stays; later becomes the UI surface for the HITL approval step |

**Genuinely new work** (doesn't exist in the repo today): LangGraph state/graph itself, checkpointing & pause/resume, conditional re-routing, MCP server wrappers, and the **Web/Doc MCP Server** for cross-repo structural benchmarking.

---

## 2. Architecture Decision Record (ADR)

Before writing code, a senior engineer always asks: *"What are the options, and why this one?"* Here's that evaluation, done once, so we never re-litigate it.

### Option A — Plain LangGraph, custom Python tool functions (no MCP)
- **How it works:** Agent nodes call regular Python functions (`clone_repo()`, `read_files()`) directly.
- **Pros:** Simplest to build. Fewer moving parts. Fastest to a demo.
- **Cons:** Tools are locked inside this one app. Nothing reusable. Doesn't teach the protocol that's becoming an industry standard (Claude Desktop, Cursor, and most agent platforms now speak MCP).
- **Verdict:** Good for a weekend hack. Not what we're building — it wouldn't stand out on a resume the way the source doc wants.

### Option B — LangGraph (orchestration) + MCP (tools), our target
- **How it works:** LangGraph owns *reasoning and state* (what to do next, remember what happened). MCP servers own *capabilities* (touching the filesystem, git, the web) and are exposed over a standard JSON-RPC protocol, so any MCP-compatible client could reuse them.
- **Pros:** Two industry-relevant skills learned separately and cleanly. Tools are decoupled and reusable — you can literally plug your MCP filesystem server into Claude Desktop later and demo that. Matches how production agent systems are actually being built in 2025-2026.
- **Cons:** More setup. Two protocols to learn instead of one. Slightly more debugging surface (is the bug in the graph, or in the MCP transport?).
- **Verdict:** ✅ **Chosen.** The extra complexity is exactly the kind that's valuable to understand — it's "real" complexity, not accidental complexity.

### Option C — Pure MCP, no LangGraph (simple agent loop)
- **How it works:** A single while-loop agent that calls an LLM, gets a tool call, executes it via MCP, repeats.
- **Pros:** Very simple mental model.
- **Cons:** No structured state graph, no conditional branching, no checkpointing/pause-resume without hand-rolling it. LangGraph exists specifically to solve those problems well — reinventing it teaches you less, not more.
- **Verdict:** Rejected — we'd be avoiding the exact skill (stateful graph orchestration) that's most valuable to learn.

### Decision
**We build Option B.** LangGraph = the brain (state, routing, memory, pausing for human input). MCP = the hands (filesystem, git, web, memory storage), exposed as standard servers.

---

## 3. Tech Stack (and why each piece)

| Layer | Tool | Why this and not an alternative |
|---|---|---|
| Orchestration | **LangGraph** (Python) | Purpose-built for stateful, branching agent workflows with checkpointing. Alternative (raw LangChain chains) can't easily branch/pause. |
| Tool protocol | **MCP (Model Context Protocol)** | Standard JSON-RPC interface for LLM tools, backed by Anthropic; makes tools reusable outside this app. |
| LLM | **Claude via Anthropic API** | Strong tool-use / structured output support. |
| Data contracts | **Pydantic** | Forces the LLM's output into a strict schema — no more "sometimes it forgets a field." |
| Language | **Python 3.11+** | LangGraph and the MCP Python SDK are both first-class here. |
| State persistence | **LangGraph `MemorySaver` (later: SQLite/Postgres checkpointer)** | Lets us pause a run and resume it later — required for the human-in-the-loop feature. |
| Package/env mgmt | **uv or venv + pip** | Standard, nothing exotic needed. |
| Parsing | **tree-sitter** *(already in repo)* | Fast, language-aware parsing; kept as-is, called from inside the Discovery Node. |
| Graph storage | **Neo4j (AuraDB free tier)** *(already in repo)* | Already doing exactly what a "Memory MCP Server" needs to do — we're exposing it over MCP, not replacing it. |
| Local test-gen LLM | **Ollama (`qwen2.5-coder`)** *(already in repo)* | Kept as-is inside the Synthesis Node — zero cost, and proves the pipeline is LLM-provider-agnostic. |
| Dashboard | **Streamlit** *(already in repo)* | Kept as-is; later wired to the HITL pause point. |

---

## 4. Concepts You'll Learn (mapped to phases)

You don't need to know these yet — each will be taught hands-on exactly when it's first used:
- Directed graphs & state machines (why agents are modeled as graphs)
- TypedDict / Pydantic schemas as "contracts" between code components
- Conditional edges / dynamic routing in a graph
- The client-server model, specifically JSON-RPC (what MCP is built on)
- Checkpointing & persistence (how an agent "remembers" across a pause)
- Human-in-the-loop (HITL) patterns in agentic systems
- Structured output enforcement with an LLM
- (Later) exposing a tool server that *other* AI apps can consume

---

## 5. Phase & Step Breakdown (Migration Plan)

Each step below gets its own teaching session in chat: I explain the concept from scratch, we edit the **real existing files**, then I fill in a **Session Log** entry (what we built, why, tech used, what to go learn more about). Nothing here is a rewrite — every step names the exact current file it touches.

### Phase 0 — Audit & Baseline (mostly done — finish the rest with me)
- [x] 0.1 Full repo audit — source→target file mapping (done, see Section 1.1)
- [x] 0.2 Confirm the existing pipeline still runs end-to-end as-is (Neo4j Aura reachable, Ollama model pulled, `python src/main.py` completes) — **we don't refactor a pipeline we haven't confirmed works**
- [x] 0.3 Sketch the new LangGraph **State schema** on paper, built from the dataclasses that already exist (`FunctionDef`, `ParsedFile` in `models.py`, `ImpactedFunction` in `impact_analysis.py`, `TestResult` in `test_generation.py`) — we are not inventing a new data shape, we are formalizing the one already implicit in the code
- [x] 0.4 Install new deps only: `langgraph`, `mcp` (Python SDK) — everything else (`tree-sitter`, `neo4j`, `streamlit`, etc.) is already in `requirements.txt`

### Phase 1 — LangGraph Foundation (the "brain")
- [ ] 1.1 Define `CodegraphState` (TypedDict/Pydantic) unifying the return values currently passed manually between `day1_parse` → `day2_load_graph` → `day3_impact_analysis` → `day4_show_code_context` → `day5_generate_tests` in `main.py`
- [ ] 1.2 Convert `day1_parse` + `day2_load_graph` into a single **Discovery Node** (still calls `parser.py`/`graph_builder.py`/`graph_loader.py` directly — no MCP yet)
- [ ] 1.3 Convert `day3_impact_analysis` into an **Analysis Node**
- [ ] 1.4 Convert `day4_show_code_context` into a **Context Node**
- [ ] 1.5 Convert `day5_generate_tests` into a **Synthesis Node**
- [ ] 1.6 Wire the four nodes into a graph with `START`/`END`, replacing the linear `main()` function
- [ ] 1.7 Add a **conditional edge**: if Analysis finds zero impacted functions (bad target function chosen), route back to Discovery to pick a different target instead of dead-ending
- [ ] 1.8 Run the new graph end-to-end and confirm it produces the same output `main.py` used to — this is our regression check for the migration itself

### Phase 2 — MCP Servers (the "hands")
- [ ] 2.1 Learn MCP basics: server, tool, JSON-RPC — taught against our own upcoming servers, not abstractly
- [ ] 2.2 Build the **Filesystem/Git MCP Server**: wraps `ensure_repo_cloned()` (from `main.py`) and `get_code_snippet()` (from `code_context.py`) as MCP tools `clone_repo` / `read_code_snippet`
- [ ] 2.3 Build the **Graph/Memory MCP Server**: wraps `graph_loader.py`'s `push_nodes`, `push_edges`, `find_impacted_functions` as MCP tools — this is the highest-leverage step, since it's the clearest "reusable capability" of the whole project
- [ ] 2.4 Test both servers standalone with an MCP inspector/client before touching LangGraph
- [ ] 2.5 Replace the Discovery/Context/Analysis nodes' direct function calls with MCP tool calls

### Phase 3 — Production Hardening
- [ ] 3.1 Add `MemorySaver` checkpointing to the compiled graph
- [ ] 3.2 Add an `error_log` field to state; wrap each node body in try/except that appends here instead of crashing (today, e.g., a bad Neo4j connection just throws)
- [ ] 3.3 Migrate `FunctionDef`, `ImpactedFunction`, `TestResult` from plain dataclasses to Pydantic models for strict validation

### Phase 4 — Human-in-the-Loop
- [x] 4.1 Learn LangGraph's interrupt/resume pattern
- [x] 4.2 Pause the graph **after the Context Node, before the Synthesis Node** (per Step 4.2 in the plan): show the ranked impacted functions from `impact_analysis.py`, let the user pick/confirm which `top_n` actually get tests generated, instead of the current hardcoded `top_n=5`
- [ ] 4.3 Resume graph execution with the human's selection folded into state
- [ ] 4.4 (Stretch) Surface this approval step inside `dashboard.py`

### Phase 5 — New Feature: Cross-Repo Benchmarking (genuinely new, not a migration)
- [ ] 5.1 Build a **Web/Doc MCP Server**: fetches structural stats (dir layout, test-file ratio, doc presence) for reference repos in the same framework
- [ ] 5.2 Add a **Benchmark Node** that compares the target repo's Neo4j graph shape (function count, avg call depth, global-mutation rate) against those references
- [ ] 5.3 Fold benchmark results into the final report alongside the impact analysis

### Phase 6 — Polish & Ship
- [ ] 6.1 Update `dashboard.py` to reflect the new graph-based flow and HITL step
- [ ] 6.2 Rewrite `README.md` architecture diagram to show LangGraph + MCP (you already write excellent READMEs — the current one is a good model to follow)
- [ ] 6.3 (Optional) Package the Filesystem and Graph MCP servers so they're connectable directly from Claude Desktop/Cursor as a standalone demo

---

## 6. Progress Tracker

| Phase | Status | Last Updated |
|---|---|---|
| 0 — Audit & Baseline | Complete | 2026-07-16 |
| 1 — LangGraph Foundation | Not started | — |
| 2 — MCP Servers | Not started | — |
| 3 — Production Hardening | Not started | — |
| 4 — Human-in-the-Loop | In progress | 2026-07-16 |
| 5 — Cross-Repo Benchmarking | Not started | — |
| 6 — Polish & Ship | Not started | — |

**Current position:** Phase 4, Step 4.3 — Resume graph execution with the human's selection folded into state (after completing Step 4.2).

---

## 7. Session Log

*(This is the part that makes resuming in a new chat work. After every step, this section gets a new entry. Nothing is assumed — a new Claude reading only this file should understand the full story.)*

### Template for each entry:
```
### Step X.Y — [Name]
- What we built: ...
- Why (design reasoning): ...
- Tech/APIs used: ...
- Concepts to go learn deeper: ...
- Files created/changed: ...
- Open issues / things to revisit: ...
```

### Step 0.1 — Repo Audit & Source→Target Mapping
- **What we built:** No code yet — a full audit of the existing "Codegraph" project (`repoAnalyzerAgent-master.zip`), mapping every current file to its role in the target LangGraph + MCP architecture. See Section 1.1 for the table.
- **Why (design reasoning):** You can't safely refactor what you haven't mapped. Doing this first means every later phase edits a *named, existing* file instead of guessing at new structure — lower risk of duplicating logic or breaking the working pipeline.
- **Tech/APIs used:** None — pure reading/analysis of `main.py`, `parser.py`, `models.py`, `graph_builder.py`, `graph_loader.py`, `impact_analysis.py`, `code_context.py`, `test_generation.py`, `verify.py`, `dashboard.py`.
- **Key finding:** `graph_loader.py` (Neo4j operations) is already functionally a "Memory MCP Server" in spirit — Phase 2 is about *exposing* it over MCP, not inventing new logic.
- **Concepts to go learn deeper:** What a linear script vs. a state graph actually differ in (control flow ownership); why "migration" and "rewrite" are different engineering decisions.
- **Files created/changed:** None yet.
- **Open issues / things to revisit:** Need to confirm the existing pipeline runs end-to-end (Neo4j Aura + Ollama reachable) before Phase 1 begins — this is Step 0.2.

### Step 0.2 — Confirm Existing Pipeline Runs
- **What we built:** Nothing new — verified `python src/main.py` completes successfully on the current setup (Neo4j AuraDB reachable, `.env` configured, Ollama with `qwen2.5-coder` pulled).
- **Why:** Establishes a known-good baseline. From this point forward, any error is caused by our migration work, not pre-existing environment issues — critical for debugging confidence.
- **Tech/APIs used:** Existing stack only (Neo4j, Ollama) — no new tools.
- **Concepts to go learn deeper:** N/A — this was a verification step, not a concept step.
- **Files created/changed:** None.
- **Open issues:** None.

### Step 0.3 — Sketch the LangGraph State Schema
- **What we built:** `src/state_DRAFT.py` — a `TypedDict` named `CodegraphState` that unifies the data currently passed manually between `day1_parse` → `day5_generate_tests` in `main.py`, plus new fields for error logging and human-in-the-loop approval.
- **Why (design reasoning):** A LangGraph node reads and writes one shared `State` object instead of functions passing return values to each other directly. This is what makes branching (conditional edges) and pausing (checkpointing) possible — neither works with the current "manual variable threading" style in `main.py`. Every field was sourced from an existing dataclass (`FunctionDef`, `ImpactedFunction`, `TestResult`) rather than invented, to keep the migration low-risk.
- **Tech/APIs used:** Python `typing.TypedDict`, `typing.Annotated`, `operator.add` (as a LangGraph "reducer" — makes a list field append instead of overwrite across node calls).
- **Concepts to go learn deeper:** TypedDict vs. dataclass vs. Pydantic (why LangGraph specifically wants TypedDict-style partial-dict merging); what a "reducer" is in LangGraph and why `error_log` needs one but e.g. `impacted_functions` doesn't.
- **Files created/changed:** `src/state_DRAFT.py` (new, not yet wired into the app — will be finalized as `state.py` in Phase 1).
- **Open issues / things to revisit:** None yet — will only know if the schema is complete once we build the first node against it in Phase 1.

### Step 0.4 — Install Dependencies
- **What we built:** Installed `langgraph` and `mcp` Python packages using the virtual environment's pip. Everything else (`tree-sitter`, `neo4j`, `streamlit`, etc.) was already present in `requirements.txt`.
- **Why (design reasoning):** LangGraph provides the stateful graph orchestration framework needed for branching, memory, and pause/resume capabilities. The MCP (Model Context Protocol) SDK allows us to expose existing functionality as reusable servers. Installing these dependencies is prerequisite to all subsequent phases.
- **Tech/APIs used:** pip (Python package manager), langgraph v1.2.8, mcp SDK
- **Concepts to go learn deeper:** How LangGraph's StateGraph and checkpointing work; what MCP servers and clients are and how they enable tool reuse across different LLM applications.
- **Files created/changed:** None (packages installed in virtual environment)
- **Open issues / things to revisit:** Verify that the installed versions are compatible with the existing codebase—particularly checking for any breaking changes in langgraph 1.x vs potential 0.x expectations in legacy code.

### Step 4.1 — Learn LangGraph's interrupt/resume pattern
- **What we built:** No code changes yet — focused on learning and understanding the interrupt/resume pattern in LangGraph v1.2.8 through documentation review and analysis of existing code patterns in the codebase (particularly the MemorySaver checkpointing already implemented in Step 3.1).
- **Why (design reasoning):** Before implementing the human-in-the-loop pause point, we needed to understand how LangGraph's interrupt/resume mechanism works in the specific version we're using (v1.2.8). This ensures we implement it correctly according to the current API, avoiding potential issues from version mismatches or deprecated patterns.
- **Tech/APIs used:** LangGraph v1.2.8 documentation, existing code in `graph.py` (MemorySaver checkpointing), LangGraph concepts: StateGraph, Checkpointer, Interrupt, Command
- **Concepts to go learn deeper:** 
  - The difference between static breakpoints (using interrupt() calls) vs. dynamic breaking points
  - How to properly serialize/deserialize interrupt values for complex objects
  - Best practices for designing interrupt/resume flows that maintain good user experience
  - How LangGraph's time-travel debugging works with interrupted graphs
- **Files created/changed:** None
- **Open issues / things to revisit:** None — ready to proceed to Step 4.2 to implement the actual pause point after Context Node before Synthesis Node in graph.py.

### Step 4.2 — Implement Human-in-the-Loop Pause Point
- **What we built:** Added a `human_approval_node` in `src/graph.py` that implements the interrupt/resume pattern for human-in-the-loop approval. The node:
  1. Takes ranked impacted functions from `impact_analysis.py` (via state)
  2. Converts Pydantic dataclasses (ImpactedFunction) to serializable dicts using `dataclasses.asdict()` for proper checkpointer serialization
  3. Uses `interrupt()` to pause execution and display the functions to the user
  4. Waits for user input via `Command(resume=...)`
  5. Processes user selection (format: comma-separated numbers, "all", or "none")
  6. Updates state with `approved_function_names` and sets `awaiting_approval: false`
- **Why (design reasoning):** 
  - Placing the pause after Context Node and before Synthesis Node follows the natural seam in the pipeline where the expensive LLM-dependent test generation begins
  - Using existing state fields (`approved_function_names`, `awaiting_approval`) maintains consistency with the Phase 0.3 state schema design
  - Converting Pydantic dataclasses to dicts before interrupt() ensures proper serialization with the MemorySaver checkpointer (requirement from Step 3.3 migration)
  - The implementation supports flexible user input while maintaining backward compatibility with the existing top_n logic in synthesis_node.py
- **Tech/APIs used:** 
  - LangGraph v1.2.8: StateGraph, MemorySaver, interrupt, Command
  - Python dataclasses: asdict() for Pydantic dataclass serialization
  - Existing nodes: discovery_node, analysis_node, context_node, synthesis_node, benchmark_node
- **Concepts to go learn deeper:** 
  - Best practices for designing clear interrupt prompts that guide user input
  - Error handling strategies for invalid user input during resume
  - How to extend this pattern for more complex multi-step approval workflows
  - Relationship between interrupt data size and checkpointing performance
- **Files created/changed:** `src/graph.py` (added human_approval_node and updated graph edges)
- **Open issues / things to revisit:** 
  - Need to update main.py or provide instructions for manual resume using Command(resume=...)
  - Consider adding timeout/interrupt expiration for stalled workflows
  - Step 4.3: Implement the resume logic to actually continue execution with user input
  - Step 4.4 (stretch): Move this approval step to the Streamlit dashboard UI

**How to run with human-in-the-loop pause:**
1. First run: `python src/main.py`
   - Executes through discovery → analysis → context → human_approval
   - Pauses at human_approval_node, displaying ranked functions for approval
   - The `ainvoke()` call returns when interrupt() is hit
   - Console shows: "HUMAN-IN-THE-LOOP APPROVAL REQUIRED" with function list and prompt
2. To resume with selection: 
   ```python
   from graph import build_graph
   from langgraph.types import Command
   
   app = build_graph()
   # User input example: "1,3,5" to select first, third, and fifth functions
   # Or "all" to select all, or "none" to select none
   user_input = "1,3,5"  # <-- Replace with actual user choice
   
   # MUST use same thread_id/config as original run
   config = {"configurable": {"thread_id": "https://github.com/pallets/flask.git"}}
   final_state = await app.ainvoke(Command(resume=user_input), config=config)
   ```
   - Continues from human_approval_node → synthesis → benchmark → END
   - Uses `approved_function_names` from state to determine which functions get tests generated
   - Falls back to original `top_n=5` behavior if no approval given (maintains backward compatibility)

Note: For full automation, this resume logic would eventually be integrated into main.py or handled via a wrapper script, but the core interrupt/resume mechanism is now functional as required in Step 4.2.