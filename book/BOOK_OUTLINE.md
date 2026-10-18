# Book Outline — *Build Your Own Coding Agent*

A chapter-by-chapter plan for an ebook teaching readers how to build a Claude-Code-style
terminal AI agent in Python with a Textual TUI, using the Tiaga/Blockhost CLI codebase
(`/home/seems/Tiaga/blockhost_cli`) as the reference implementation.

---

## 1. Book concept

**Working titles** (pick one):
- *The Agent Loop: Build Your Own Claude Code in Python*
- *Building a Coding Agent: From LLM API Call to Terminal UI*
- *Terminal Intelligence: Engineering a Coding Agent with Textual*

**Audience:** Python developers comfortable with asyncio basics who want to understand
how agentic coding tools actually work — not a prompt-engineering book, an engineering book.

**Promise:** By the end, the reader has built a working agent from an empty folder:
multi-provider (Claude / GPT / GLM / DeepSeek / Gemini / Ollama), with tools, approvals,
session memory, subagents, MCP, and a full-screen Textual UI — roughly 3–5k lines.

**Format & size:** ~20 chapters, 6 parts, ~120–180k words. Each chapter ends with a
**working milestone** (Crafting Interpreters style) plus exercises.

**Pedagogy — the key structural decision:**
The book does **not** walk through Tiaga file-by-file. Tiaga is the *finished product*
readers consult; the book builds a companion agent from scratch, chapter by chapter,
and each chapter ends with "how the reference implementation does it" (pointing at real
Tiaga files) plus **war stories** — real bugs and design scars found in Tiaga, which are
the book's differentiator. Suggested companion repo: `agentbook/` with one commit per
chapter milestone, and Tiaga added as a git submodule or vendored copy named `reference/`.

---

## 2. What the reader builds (the architecture in one picture)

```
┌────────────────────────── Terminal UI (Textual, its own thread) ─────────┐
│  streaming markdown · tool-call cards · diff-before-approval · modals    │
└────────────△───────────────────────────────────────────△─────────────────┘
             │ AgentEvent stream (async generator)       │ blocking answers:
             │                                           │ next prompt, approval
┌────────────┴───────────────────────────────────────────┴─────────────────┐
│  Agent facade → Orchestrator (ReAct loop) → ToolExecutor                  │
│      │              │                                      │              │
│      │        ContextManager                  ToolRegistry/Catalog         │
│      │        (tokens, compaction,            (builtin tools, subagents,  │
│      │         pruning, prompts)               MCP, user tools)           │
│      ▼                                                                     │
│  Session (SQLite persistence, resume, titles)   Approval · Hooks · Trace   │
└────────────△───────────────────────────────────────────────────────────────┘
             │ unified StreamEvent (text deltas, tool calls, reasoning)
┌────────────┴───────────────────────────────────────────────────────────────┐
│  LLM client → Provider abstraction → OpenAI-compat / Anthropic / Gemini    │
│                                     + GLM/DeepSeek compatibility layer     │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Chapter lineup

### Part I — Foundations

**Ch 1. What Is a Coding Agent, Really?**
- *Goal:* demystify Claude Code: it's an LLM API + a while-loop + tools + a terminal UI. Nothing more, nothing less.
- *Content:* the ReAct loop on a whiteboard; anatomy tour of the finished Tiaga (~13.7k lines) with the layer diagram above; what we build vs what we skip (cloud deploy, auth).
- *Tiaga refs:* `agent/agent.py`, `core/orchestrator.py:63-175`, `main.py:418-479`.
- *Milestone:* none (reading chapter) + companion repo setup, "hello stream" smoke test of an API key.

**Ch 2. Streaming Chat with Any Model**
- *Goal:* raw conversation with streaming text deltas, no agent yet.
- *Content:* chat-completions shapes across vendors; async generators as the streaming abstraction; the unified `StreamEvent`/`StreamEventType` idea (`TEXT_DELTA`, `MESSAGE_COMPLETE`, `ERROR`); token usage.
- *Tiaga refs:* `client/response.py:15-78`, `client/providers/base.py`, `openai_provider.py:176-274`.
- *Milestone:* `chat.py` — streaming REPL against one OpenAI-compatible endpoint.
- *War story:* retry-with-backoff wrapped around the whole request, converting final failure into an `ERROR` event instead of raising (`openai_provider.py:155-174`).

**Ch 3. Teaching the Model to Act: Tool Calling**
- *Goal:* first tool use — the moment an LLM becomes an agent.
- *Content:* declaring tools as JSON schema; the model's `tool_calls` response; sending results back as `role:"tool"` messages; parsing arguments defensively.
- *Tiaga refs:* `client/response.py:40-78` (`ToolCall`, `parse_tool_call_arguments` degrading to `{"raw_arguments": ...}` instead of crashing — "a crash here used to kill the whole stream").
- *Milestone:* one-shot `read_file` tool driven by the model.
- *War story:* truncated JSON arguments from output-token limits; never let argument parsing raise.

### Part II — The Loop

**Ch 4. The ReAct Orchestrator**
- *Goal:* the actual agent loop — the heart of the book.
- *Content:* while-loop with `max_turns`; accumulate tool calls per turn; execute, append results, loop; exit condition = a turn with no tool calls; the `AgentEvent` enum and the async-generator pipeline orchestrator→agent→UI; defensive normalization (missing call ids → `call_{idx}`, coercing non-dict args).
- *Tiaga refs:* `core/orchestrator.py:63-175`, `agent/agent.py:25-40`, `agent/events.py:9-99`, `core/executor.py:71-96`, `tests/test_dynamic_orchestrator.py` (the loop's behavioral spec: 2 model calls, file lands on disk, exact event sequence).
- *Milestone:* working mini-agent that can read and write files to complete a task.
- *War story:* **the dead planner.** Tiaga once had plan-then-execute (`Planner`, `PlanStep`, `PLAN` events); ReAct replaced it but the remnants are still constructed and injected every session (`session.py:34`, `agent.py:81`) and the UI still listens for `PLAN` events nothing emits (`main.py:429`). Lesson: when you migrate architectures, delete the consumer-side wiring too.

**Ch 5. One Brain, Many Vendors: Provider Abstraction**
- *Goal:* support Claude, GPT, Gemini, Ollama, OpenRouter, any OpenAI-compatible endpoint.
- *Content:* the `BaseLLMProvider` interface (initialize / build_tools / normalize_messages / chat_completion); message normalization per vendor (Anthropic content-blocks + top-level `system` + mandatory `max_tokens`; Gemini `model` role and `functionCall`/`functionResponse` parts); capability matrix (`supports_tool_calls` gating, temperature ranges); the factory with detection heuristics and the "generic OpenAI-compatible" safety net.
- *Tiaga refs:* `client/providers/base.py`, `anthropic_provider.py:40-148`, `gemini_provider.py:68-120`, `capabilities.py:26-191`, `provider_factory.py:14-99`, `llm_client.py:25-100`.
- *Milestone:* two providers behind one interface; a capability-driven feature gate.
- *War story:* Anthropic provider accepts `tool_choice` and silently drops it (`anthropic_provider.py:138-148`); capability matrices drift from reality — treat them as hints, not contracts.

**Ch 6. Taming Thinking Models: GLM, DeepSeek & the XML Problem**
- *Goal:* the chapter nobody else has. Making reasoning models (GLM-4.5/5, Qwen, DeepSeek-R1) actually work in an agent.
- *Content:* why reasoning models "work" inside `<think>` blocks and emit tool calls as XML text; the three XML dialects (bare `name\n{json}`, Qwen/Hermes envelope, GLM-4 `<arg_key>/<arg_value>`); recovering truncated `<tool_call>` blocks; **history hygiene** — never resend leaked XML (it teaches the model to keep doing it), drop empty assistant turns and orphan tool results; the stateful `XMLStreamMask` that swallows markers split across token boundaries; `tool_choice="required"` as the antidote to narration; routing `reasoning_content` to a separate `REASONING_DELTA`.
- *Tiaga refs:* `client/glm_compat.py` (whole file, 203 lines), `openai_provider.py:65-118`, planner fallbacks at `core/planner.py:277-316`, `tests/test_glm_compat.py` (the spec), `tests/live_glm_integration.py`.
- *Milestone:* a `CompatLayer` that makes a reasoning model produce clean native tool calls.
- *War stories:* streaming XML suppression must be stateful — `<tool_call>` splits as `"hello <tool"` / `"_call>..."`; tool outputs >6k chars get head+tail truncated because huge outputs push reasoning models past their output limit mid-answer.

**Ch 7. Context Engineering**
- *Goal:* keep a long session inside the context window without the agent forgetting the goal.
- *Content:* per-message token accounting (tiktoken + `len//4` fallback); the 80%-of-window compaction trigger; structured compaction (ORIGINAL GOAL / COMPLETED / CURRENT STATE / REMAINING / NEXT STEP prompt); **seeding a fake user→assistant→user conversation as the replacement** (prompt engineering encoded as conversation state); tool-output pruning with protected-token windows; system-prompt assembly — identity, environment, tool guidelines, security, operational guidelines, project/user instructions, memory — and the fresh per-request "runtime context" message that keeps dates from going stale.
- *Tiaga refs:* `context/manager.py:34-227`, `context/compaction.py:24-90`, `context/prompts.py:7-47` (the 10-section assembly), `manager.py:105-119`, `manager.py:194-223`, `context/text.py`.
- *Milestone:* compaction + pruning wired into the reader's orchestrator.
- *War stories (rich chapter):* the trigger uses **cumulative session usage, not current context size** — so once crossed, compaction runs every single turn for the rest of the session; the pruning guard `if user_message_count > 2: return 0` plus a once-per-session flag makes pruning effectively first-turn-only; snapshots duplicate the whole system prompt on every save.

**Ch 8. Memory Between Runs: Sessions & Persistence**
- *Goal:* conversations survive restarts; `resume` works.
- *Content:* SQLite schema (sessions + checkpoints, JSON-TEXT message columns), WAL + `0o600`; snapshots as dataclasses; upsert saves; restore = fresh Session + replay (skipping stored `role=="system"` rows) + `swap_session`; LLM-generated session titles as a background task; checkpoints.
- *Tiaga refs:* `agent/persistence.py`, `main.py:47-77, 277-303`, `agent/agent.py:42-66`, `agent/session.py:67-92`.
- *Milestone:* `/resume` with a searchable session picker.
- *War story:* `swap_session` exists **only** to fix a stale-reference bug — the orchestrator captured the old `context_manager` by value in `__aenter__`. The orchestrator must own its runtime view of the session; document it (`agent/agent.py:43-49` says exactly this).

### Part III — The Toolbox

**Ch 9. Designing the Tool System**
- *Goal:* an architecture that survives 15+ tools, MCP, and user plugins.
- *Content:* the `Tool` ABC (name/description/`tool_kind`/schema/execute); **pydantic models as dual channel** — schema for the API *and* the validator for params, with a raw-dict escape hatch (and the consequence: dict-schema tools get zero validation); data-plane vs control-plane split (`ToolCatalog` vs `ToolExecutor` behind a facade registry); the invoke pipeline (lookup → validate → approve → hook → trace → execute → coerce result); **two-channel output** — `output` for the model, `display_output` (tiktoken-truncated) for the human, history pruning as the third audience; `ToolConfirmation` as the contract between tools and UI.
- *Tiaga refs:* `tools_manager/base.py:13-165`, `layers/catalog.py`, `layers/executor.py:19-90`, `registry.py:16-79`, `tools_manager/__init__.py:1-29` (lazy `__getattr__` to break the `approval → base → executor → approval` import cycle).
- *Milestone:* refactor Ch 3–4 tools into the framework; add `list_dir`, `grep`, `glob`.
- *War story:* **silent tool death.** The builtin loader swallows all import errors at debug level — one broken tool (`design_snippets.py`, currently dead from an `ImportError` plus a constructor-signature mismatch) simply vanishes and the agent runs without it. Tools must fail loud.

**Ch 10. File Tools & Diff-Before-Approval**
- *Goal:* the edit experience users actually judge an agent by.
- *Content:* read_file with line numbers, size caps, binary sniffing; write_file with auto-parent-dirs; **edit as exact-string replacement** (refuse ambiguous multi-matches with the occurrence count; on zero matches return didactic errors listing similar lines); `FileDiff` via `difflib.unified_diff`; **speculative execution** — compute the post-edit content at confirmation time so the user approves a real diff; new-file/deletion handling with `/dev/null` as the fake side.
- *Tiaga refs:* `tools_manager/buildin/readfile.py`, `writefile.py:26-49`, `editfile.py:38-201`, `base.py:19-45`.
- *Milestone:* the editor trio with diffs rendering in the terminal.
- *War story:* the diff is computed twice (confirmation-time and execution-time reads) — a benign TOCTOU if the file changes between approval and execution. Worth teaching, not hiding.

**Ch 11. The Shell Tool: Absolute Power, Absolute Responsibility**
- *Goal:* a terminal tool that doesn't torch the user's machine.
- *Content:* `/bin/bash -c` via `asyncio.create_subprocess_exec` with `start_new_session=True`; three safety layers — regex blocklist (rm -rf variants, dd/mkfs, fork bombs, curl|bash, `export PATH=`…), environment sanitization (fnmatch-stripping `*KEY*`/`*TOKEN*`/`*SECRET*`), timeout with **process-group SIGKILL**; exit-code semantics; stderr routing; output caps.
- *Tiaga refs:* `tools_manager/buildin/shell.py` (211 lines — teach it whole).
- *Milestone:* a shell tool with a blocklist, timeouts, and clean process-group teardown.
- *War story:* defense in depth means **two overlapping blocklists** (shell.py's hard block at execute time + approval.py's policy list) — safer, but two places to maintain; name the tradeoff explicitly.

**Ch 12. Search, Web & Memory Tools**
- *Goal:* the supporting cast that makes the agent feel omniscient.
- *Content:* pure-Python grep/glob over `os.walk` with ignore rules (node_modules, .git, .venv, binaries) and hard caps; webfetch (httpx, 100 KiB truncation, scheme allowlist) and websearch (DuckDuckGo, plus the recency guard that strips stale years from "latest" queries); the `memory` tool (persistent JSON injected into the system prompt — memory shapes behavior even when never called) vs the volatile in-instance `todo` tool.
- *Tiaga refs:* `grep.py:31-122`, `glob.py`, `webfetch.py:32-63`, `websearch.py:47-103`, `memory.py:31-126` + `session.py:96-118`, `todo.py`.
- *Milestone:* the full tool belt; the agent can now research and self-organize.
- *War story:* walk-based glob has subtly different `**` semantics from shell globs — and a 500-file cap that silently truncates.

**Ch 13. Subagents and MCP**
- *Goal:* divide labor (context isolation) and speak the ecosystem protocol.
- *Content:* subagents as **ordinary tools that spawn whole Sessions** — fresh ContextManager/ApprovalManager/hooks, tool restriction via `config.allowed_tools`, the parent's live `LLM_client` threaded through `ToolInvocation.parent_client`; consuming the child's event stream with a wall-clock deadline; MCP servers in config (stdio vs SSE), parallel connect with `asyncio.wait_for`, the `MCPTool` adapter, flattening content items; default subagents (read-only code reviewer / investigator).
- *Tiaga refs:* `tools_manager/subagent.py`, `tools_manager/mcp/mcp_manager.py`, `mcp/client.py:34-97`, `mcp/mcp_tool.py:11-54`, `config/config.py:22-44`.
- *Milestone:* a `code_reviewer` subagent + one MCP server wired in.
- *War stories:* the child's "final response" is its **last tool output, not its final text answer** (`subagent.py:89-90`); MCP tools get mangled names containing a space — invalid for OpenAI-style function-name patterns; `MCPManager.shutdown` builds `asyncio.gather(...)` without awaiting it; MCP servers are re-spawned per subagent (cost, not just feature).

### Part IV — Trust

**Ch 14. The Approval System: Human in the Loop**
- *Goal:* safety policy as a first-class, configurable subsystem.
- *Content:* policies (`ON_REQUEST`, `ON_FAILURE`, `AUTO`, `AUTO_EDIT`, `NEVER`, `YOLO`); the `check_approval` decision order (non-mutating → command safety → path containment `is_relative_to(cwd)` → danger flags → approve); dangerous/safe pattern lists; `ToolConfirmation` flowing into the UI; **deny-by-default when headless** ("a headless run must not auto-confirm destructive actions"); why `AUTO` is stronger than its name suggests.
- *Tiaga refs:* `safety/approval.py:27-131`, `config/config.py:47-53, 99`, `layers/executor.py:48-71`.
- *Milestone:* policy engine + the blocking UI prompt.
- *War story:* the approval path fires hooks even on rejections and exceptions — observability belongs on the refusal path too.

**Ch 15. Hooks, User Tools & Config Security**
- *Goal:* let users extend the agent without forking it — without handing cloned repos a remote-code-execution hole.
- *Content:* hook points (`before_agent/after_agent/before_tool/after_tool/on_error`); hooks as shell subprocesses receiving context via `AI_AGENT_*` env vars; fire-and-forget semantics (no veto — and what a veto design would look like); user tool discovery via `importlib` from `.blockhost/tools/*.py`; **the clone-RCE rule** — project config files may never set hooks/approval/MCP/shell-env keys; they're honored only from user config and stripped with a warning elsewhere.
- *Tiaga refs:* `hooks/hook_system.py`, `layers/discovery.py:15-61`, `config/loader.py:20-27, 175-186`, `tests/test_config_security.py`.
- *Milestone:* one custom hook + one user tool; the security test proving project config can't grant itself power.

### Part V — The Interface

**Ch 16. Textual Crash Course → the Streaming Chat Screen**
- *Goal:* from zero Textual to a flicker-free streaming chat.
- *Content:* App/Screen/Widget, compose, CSS, bindings; mounting the chat transcript dynamically; **the anti-flicker pattern: one `AssistantMessage` widget per turn, full-buffer rewrite per delta, never re-mount**; the "Thinking…" placeholder removed if no token ever arrives; scroll-following; input handling; responsive layout (hiding hints below width thresholds); a theme module as the shared contract (Textual CSS + Rich theme + tool-kind colors).
- *Tiaga refs:* `ui/app.py:155-459` (ChatScreen), `ui/widgets.py:47-274, 281-407`, `ui/theme.py`, `ui/app.py:605-706`.
- *Milestone:* the reader's TUI streams a real model response in a live widget.
- *War story:* `AssistantMessage` leaves Rich `markup=True` on — model output containing `[brackets]` can be misinterpreted as markup; header widgets pass `markup=False` for exactly this reason.

**Ch 17. The Bridge: Agent and TUI in One Process** *(the hardest chapter, the book's technical centerpiece)*
- *Goal:* run the agent loop and the Textual app concurrently without deadlocks.
- *Content:* the topology — agent on the main thread's asyncio loop, TUI on its own thread running `app.run_async()`; startup handshakes with `threading.Event`s; the two crossing primitives (`run_coroutine_threadsafe(...).result(timeout)` for ordered/mounting calls vs `call_from_thread` for per-token fire-and-forget) and when to use which; **the `_with_app_context` fix** — cross-thread coroutines lose Textual's `active_app` ContextVar and crash composing screens, fixed by setting `textual._context` tokens (private-API reliance, said out loud); the `ThreadSafeLinuxDriver` — `signal.signal` is illegal off the main thread (scoped monkeypatch to `SIG_DFL`) and SIGWINCH can't reach a worker thread, so a 0.2s polling thread synthesizes Resize events; **futures-for-modals** — every dialog (approval, provider, session picker) is an `asyncio.Future` the awaiting side parks on, guarded with `if fut and not fut.done()` against double-resolve races; approval = the agent loop deliberately parking itself; the per-token blocking call as the throughput hotspot where batching would go.
- *Tiaga refs:* `ui/render.py:82-183, 318-354` (TUI bridge), `ui/app.py:62-131` (driver), `app.py:545-568, 679-703` (approval future), `main.py:418-482` (event dispatch), `tests/test_ui_bridge.py`.
- *Milestone:* the reader's agent streams tokens into the TUI while remaining fully interactive; approval modal pauses and resumes the loop.
- *War stories:* don't shadow framework internals (`_mounted_event` is a cached_property on `MessagePump` — the attribute had to be renamed); both bridge primitives block — the difference is timeout and error handling, and swallowing exceptions on the timed variant makes failures silent.

**Ch 18. Plain Mode, the Event Contract & Testing the TUI**
- *Goal:* prove the UI is a sink, not the brain — and test it.
- *Content:* the minimal Rich fallback UI; the duck-typed adapter layer that maps its method names onto the same interface the event loop calls; `_process_message` as the UI-agnostic dispatcher (pinned by tests: rich fields forwarded, minimal adapter mapped); Textual's `run_test()` Pilot harness for driving screens (session-picker sorting/filtering test); what belongs in UI tests vs agent tests vs provider integration tests.
- *Tiaga refs:* `ui/minimal.py:32-185`, `main.py:116-204`, `tests/test_ui_bridge.py:84-241`.
- *Milestone:* `--tui minimal` (auto-selected when piped) + first Pilot-driven UI test.
- *War story:* presentation logic got duplicated (tool rendering lives separately in each UI) while only the *event contract* is shared — extract it early.

### Part VI — Shipping

**Ch 19. Configuration, Distribution & Polish**
- *Goal:* from script to installable product.
- *Content:* layered TOML (user + project config, deep merge); env precedence for keys (`BLOCKHOST_API_KEY` over legacy names) with setter side-effects into the process env; `AGENT.md` as developer instruction; `pyproject.toml` + console script; pipx; the once-a-day PyPI update check; startup banner and `--version`.
- *Tiaga refs:* `config/config.py:90-135`, `config/loader.py:29-210`, `pyproject.toml`, `update_check.py`, `main.py:756-839`.
- *Milestone:* `pipx install -e .` gives the reader a `myagent` command.

**Ch 20. Postmortem: Lessons From a Real Codebase**
- *Goal:* consolidate everything through an honest audit of the reference implementation.
- *Content:* the full war-story inventory retold as engineering lessons — dead planner wiring; compaction trigger on cumulative usage; first-turn-only pruning; snapshots duplicating the system prompt; unwired loop detector (including the sliced-deque bug at `loop_detector.py:31-34` — the exact-repeat check compares a *single* element, so it would always pass); silently dead tools; unawaited cleanup; capability-matrix drift; name sanitization at protocol boundaries. Then the frontier: evaluation harnesses for agents, sandboxing (containers), planner-vs-ReAct hybrid designs, multi-agent orchestration, and where Claude Code itself is heading.
- *Tiaga refs:* the audit trail across all four subsystem reports.
- *Milestone:* none — the reader runs the same audit on their own agent with a checklist provided in the chapter.

### Appendices
- **A. Field guide to the reference codebase** — module map of `blockhost_cli/` with one-liners and file:line anchors.
- **B. Provider cheat sheet** — per-vendor message/tool-call/streaming shapes, quirks, capability defaults.
- **C. The annotated system prompt** — `context/prompts.py` section by section with the reasoning for each block (incl. the frontend "zero-placeholder" design contract).
- **D. Debugging agent runs** — tracing, hook-based logging, replaying sessions from SQLite.

---

## 4. Writing this with Claude Sonnet — the per-chapter pipeline

1. **Context pack** (per chapter): the chapter entry above + the listed Tiaga files (paste
   the relevant line ranges) + the war-story bullets. Keep packs under ~60k tokens; Sonnet
   reads code better than it guesses it.
2. **Draft prompt template** (reuse verbatim, swap the chapter block):
   > You are co-authoring chapter N of a hands-on technical book. Audience: Python devs
   > who know asyncio basics. Style: second person, build-together (Crafting Interpreters),
   > no fluff, every code listing must run at this chapter's milestone. Write the chapter:
   > [paste chapter entry]. Treat the reference code below as ground truth for behavior
   > and file references; do not invent APIs. End with 3 exercises and a milestone checklist.
3. **Verify pass (separate Sonnet call or the agent CLI itself):** "Check every code claim
   and file:line reference in this draft against these sources; list contradictions" — feed
   the draft + the actual files. Then *run the milestone code*; a chapter that doesn't run
   isn't done.
4. **Voice pass:** human edit for rhythm and cut length by ~15%. Sonnet over-explains.
5. **Assets:** diagrams in Mermaid (render to PNG for the ebook); terminal captures via
   `asciinema`/`vhs` for the UI chapters; screenshot the TUI milestones in Ch 16–18.
6. **Assembly:** one markdown file per chapter; Pandoc → EPUB/PDF; milestone code lives in
   the companion repo at tag `ch-N`, so every listing has a runnable checkout.

**Style rules for consistency across ~20 Sonnet sessions:** fixed chapter skeleton
(Goal → Where we are → Build → How the reference does it → War story box → Milestone checklist → Exercises);
freeze terminology early (orchestrator, tool call, delta, compaction, approval, bridge);
file:line references point at the Tiaga repo, marked "reference implementation".

---

## 5. The war-story inventory (candidate callout boxes)

These are real, verified findings in Tiaga — each is a boxed sidebar in the matching chapter:

| # | Finding | Chapter |
|---|---------|---------|
| 1 | Dead planner: plan-then-execute remnants still constructed, `PLAN` events consumed but never emitted | 4 |
| 2 | Compaction trigger uses cumulative session usage → compacts every turn once crossed | 7 |
| 3 | Tool-output pruning gated to ≤2 user messages + once-per-session flag → effectively dead after turn 2 | 7 |
| 4 | Session snapshots store the full system prompt per save; restore skips `role=="system"` | 7, 8 |
| 5 | `swap_session` exists only to fix an orchestrator stale-reference bug | 8 |
| 6 | Builtin tool loader swallows import errors → a broken tool vanishes silently (verified: `design_snippets` is dead) | 9 |
| 7 | Diff computed twice (approval vs execution) — TOCTOU window | 10 |
| 8 | Two overlapping shell blocklists (execute-time + policy-time) | 11, 14 |
| 9 | Subagent returns its last *tool output* as the final answer, not its final text | 13 |
| 10 | MCP tool names mangled to contain a space — invalid function-name pattern for providers | 13 |
| 11 | `MCPManager.shutdown` builds `asyncio.gather(...)` without awaiting it | 13 |
| 12 | Headless approval is deny-by-default by explicit design | 14 |
| 13 | Cross-thread coroutines lose Textual's ContextVars → `_with_app_context` private-API fix | 17 |
| 14 | `signal.signal` illegal off main thread + SIGWINCH unreachable → polling driver | 17 |
| 15 | Renaming `_mounted_event` → `_tiaga_mounted_event` (framework attribute collision) | 17 |
| 16 | Per-token `call_from_thread` blocks the agent loop — the batching hotspot | 16, 17 |
| 17 | Rich `markup=True` left on for model text; `[brackets]` misinterpretation | 16 |
| 18 | Loop detector fully written, never wired (and its exact-repeat check slices one element) | 20 |
| 19 | Anthropic provider silently drops `tool_choice`; capability matrix drifts from request code | 5 |
| 20 | `parse_tool_call_arguments` never raises — degrades to `raw_arguments` ("a crash here used to kill the whole stream") | 3 |
