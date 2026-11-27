# ReAct Agent — Full-Stack

Full-stack ReAct agent: FastAPI + LangGraph backend with visible reasoning trace, React + Vite frontend with live SSE streaming, resizable sidebar panels, and a portfolio landing page. Free/freemium model providers only, zero OpenAI/Anthropic dependency.

![Python 3.11](https://img.shields.io/badge/Python-3.11-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115.4-009688)
![LangGraph](https://img.shields.io/badge/LangGraph-0.2.45-purple)
![React 19](https://img.shields.io/badge/React-19-61DAFB)
![Vite 8](https://img.shields.io/badge/Vite-8-646CFF)
![TailwindCSS](https://img.shields.io/badge/TailwindCSS-3.4-06B6D4)
![Vercel](https://img.shields.io/badge/Deploy-Vercel-black)

## Architecture

```text
react-agent/
├── backend/              FastAPI app, LangGraph ReAct agent, tools, tests
│   ├── agent/
│   │   ├── graph.py      StateGraph: agent_node, tool_node, should_continue
│   │   ├── llms.py       FreeModelFallback chain + per-role provider preference, usage tracking
│   │   ├── tools.py      web_search, python_executor, calculator
│   │   ├── suggestions.py Conversation-aware prompt suggester (Groq-preferred, static fallback)
│   │   ├── prompts.py    SYSTEM_PROMPT for native tool calling
│   │   ├── redaction.py  Secret redaction for logs and error messages
│   │   └── state.py      AgentState TypedDict, MaxIterationsError
│   ├── api.py            FastAPI routes, SSE streaming, CORS, rate limiting, trace store
│   ├── main.py           Scripted ReAct demo runner (fake LLM, no API keys)
│   ├── evals/            Agent evaluation harness (task success + tool selection)
│   └── tests/            Unit tests (agent, API, LLMs, redaction)
├── frontend/             React 19, TypeScript, Vite, TailwindCSS
│   └── src/
│       ├── App.tsx           Shell: resizable left sidebar, tab navigation (Chat / About)
│       ├── hooks/useAgent.ts SSE client, session persistence (localStorage), mock fallback
│       ├── hooks/useAuth.ts  Supabase guest session, magic link, legacy history claim
│       ├── lib/identity.ts   Request identity: Bearer token (Supabase) or X-Session-Id
│       ├── components/
│       │   ├── ChatWorkspace.tsx     Chat + reasoning trace layout
│       │   ├── demo/ChatPanel.tsx    Message list, static starter prompts, server-generated suggestions
│       │   ├── demo/ReasoningPanel.tsx  Trace timeline with Thought/Action/Observe steps
│       │   ├── demo/TraceDock.tsx    Telemetry strip, progress bar, run metadata
│       │   ├── ui/animated-ai-chat.tsx  Auto-resizing input with send/clear controls
│       │   ├── PortfolioView.tsx     Landing page shell (Hero + HowItWorks + Stack + Footer)
│       │   ├── HeroSection.tsx       Above-the-fold hero with animated agent flow preview
│       │   ├── HowItWorksSection.tsx Three-card explainer + flow pipeline strip
│       │   └── StackSection.tsx      Technology table + GitHub CTA card
│       └── types/index.ts  Step, StreamEvent, AgentResponse, AgentState, AgentConfig
├── api/index.py          Vercel Python Function entrypoint (imports backend/api.py)
├── scripts/dev-vercel.mjs  Full-stack local dev wrapper (builds frontend, runs Vercel or uvicorn)
└── vercel.json           Build config + SPA rewrite rules
```

### Backend flow

`agent_node` calls the LLM with the `SYSTEM_PROMPT` (which includes the current date and current-fact rules) and the tool schemas, using native function calling. If the model returns tool calls, the graph routes to the tool node; otherwise the content is the final answer. When the query requires current facts, it forces `web_search` before answering, even if the model tries to answer directly. A cap of 2 searches per run prevents search loops.

`tool_node` executes each tool call, appends a `ToolMessage` for the model, and creates a `Step` with `thought` (the model's text alongside the call), `action`, `action_input`, `observation`, and `timestamp`, then increments `iteration_count`.

`should_continue` is the graph router: it routes to `tool_node` when an `Action` exists, ends when a `Final Answer` exists, and raises `MaxIterationsError` at 10 iterations. Without this, a bad agent becomes a while loop with self-esteem.

### Frontend flow

The `useAgent` hook POSTs to `/api/run` with `stream: true`, parses SSE progressively (`parseSseEvents` + `sseDataFromEvent`), and converts each payload into a `Step` on the timeline. The session (messages + steps + runSummary) persists in `localStorage`. If `VITE_AGENT_MOCK=true`, it runs a mock sequence without an API. Connection state (`checking`, `online`, `mock`, `error`) is loaded via `/api/config`. After a run completes, it fetches `/api/suggestions` with the conversation and renders the returned follow-up prompts.

The interface has two tabs: **Chat** (conversation workspace with reasoning panel) and **About** (portfolio landing with hero, how it works, stack). The left sidebar is drag-resizable. The reasoning panel (right side on desktop) or bottom sheet (mobile) shows each step with a colored badge (Thought / Action / Observe / Final), timestamp, cycle, and tool/input/elapsed metadata.

## Diagram

```mermaid
flowchart TB
    subgraph Frontend["Frontend (React + Vite)"]
        UI["Chat UI"]
        Hook["useAgent Hook"]
        Trace["Reasoning Panel"]
        Portfolio["Portfolio View"]
    end

    subgraph Backend["Backend (FastAPI)"]
        API["POST /agent/invoke"]
        subgraph LangGraph["LangGraph StateGraph"]
            AN["Agent Node<br/>(LLM + native tools)"]
            TN["Tool Node<br/>(Execute)"]
            Router{"should_continue"}
        end
        Store["Trace Store<br/>(last 100 runs)"]
        SUG["POST /suggestions<br/>(suggester)"]
    end

    subgraph Tools["Tools"]
        WS["web_search<br/>(Tavily API)"]
        PE["python_executor<br/>(Subprocess sandbox)"]
        CA["calculator<br/>(AST-validated eval)"]
    end

    subgraph Providers["LLM Providers (fallback chain)"]
        G["Gemini"]
        GR["Groq"]
        GH["GitHub Models"]
    end

    UI -->|"query + history"| Hook
    Hook -->|"POST SSE"| API
    API -->|"initial state"| AN
    AN -->|"tool calls or final"| Router
    Router -->|"has tool calls"| TN
    Router -->|"final answer"| Store
    Router -->|"≥ 10 iterations"| Store
    TN -->|"tool results"| AN
    TN --> WS
    TN --> PE
    TN --> CA
    AN -->|"invoke + tools (prefers)"| G
    G -.->|"fallback"| GR
    GR -.->|"fallback"| GH
    Store -->|"SSE events"| Hook
    Hook -->|"steps"| Trace
    Hook -->|"messages"| UI
    Hook -->|"after answer"| SUG
    SUG -.->|"prefers"| GR
    SUG -->|"3 prompts"| Hook

    style Frontend fill:#1a1a2e,stroke:#8BD3FF,color:#fff
    style Backend fill:#1a1a2e,stroke:#F6C177,color:#fff
    style LangGraph fill:#0d0d1a,stroke:#D6FF7F,color:#fff
    style Tools fill:#1a1a2e,stroke:#7EE787,color:#fff
    style Providers fill:#1a1a2e,stroke:#A78BFA,color:#fff
```

## Tools

| Tool | Description | API |
| --- | --- | --- |
| `web_search` | Web search via Tavily returning compact results with title, URL, and truncated snippet. Defaults: `TAVILY_MAX_RESULTS=2`, `TAVILY_SNIPPET_CHARS=360`. | Tavily API (`TAVILY_API_KEY`) |
| `python_executor` | Runs code in an isolated subprocess with AST validation, import whitelist (`math`, `json`, `re`, `statistics`, `random`, `itertools`, `functools`, `sympy`, `numpy`), blocked builtins (`open`, `exec`, `eval`, `compile`, `__import__`, etc.), an empty environment (no server secrets), sockets disabled, and CPU / memory / output / wall-clock limits (10s CPU, 256 MB, 64 KB, 30s by default). Automatically strips Markdown fences and redundant safe imports. | Local subprocess sandbox |
| `calculator` | Evaluates math expressions with `eval()` and no builtins, AST validation of every node, and full access to the `math` module. Only arithmetic operators, constants, and `math.*` functions are allowed. | Local `math` module |

## MCP

The agent is its own **MCP (Model Context Protocol) client**. A companion MCP server is mounted at `/mcp` inside the **same** FastAPI app (no second deployment), so the agent calls back into its own Vercel Function over **Streamable HTTP** (JSON-RPC: `initialize` / `tools/list` / `tools/call`).

- **Companion server** (`backend/agent/mcp_server.py`): a `FastMCP` instance (`stateless_http=True`, so no session state must survive across serverless instances) exposing one real tool, `fetch_url` — a webpage reader hardened against SSRF (scheme allow-list + private/loopback/link-local host blocking), DoS (byte/char caps + timeout), and prompt injection (output wrapped in `--- BEGIN/END FETCHED PAGE ---` delimiters the system prompt treats as untrusted content).
- **Dynamic discovery** (`backend/agent/mcp_client.py::discover_mcp_tools`): once per warm instance the agent runs `tools/list` through `MultiServerMCPClient` and converts the result to OpenAI-style schemas — tools are discovered, never hardcoded.
- **Trace parity**: an MCP tool call produces the same `Step` (thought / action / observation / timing) as a native tool, so it renders identically in the Reasoning Panel — zero frontend special-casing.

**Toggle & graceful degradation** — `MCP_FETCH_SERVER_URL` is the off-switch. Set (to the deployed `/mcp/` route) → the agent discovers and offers `fetch_url`. Unset → zero network calls at startup, no latency, no error banner; the agent runs with only its native tools. The route is exposed via a `/mcp/:path*` rewrite in `vercel.json`; the reachable endpoint is `/mcp/` (trailing slash — `discover_mcp_tools` normalizes the configured URL to it).

```mermaid
flowchart LR
    subgraph App["Same Vercel Function (FastAPI)"]
        Agent["Agent<br/>(tool_node)"]
        Client["MultiServerMCPClient<br/>(discover_mcp_tools)"]
        subgraph MCPServer["Mounted /mcp (FastMCP)"]
            Server["Streamable HTTP app<br/>stateless_http=True"]
            Fetch["fetch_url<br/>(SSRF / DoS hardened)"]
        end
    end

    Agent -->|"tools/list + tools/call"| Client
    Client -->|"Streamable HTTP (JSON-RPC)"| Server
    Server --> Fetch
    Fetch -.->|"page text (delimiter-wrapped)"| Server
    Server -.->|"observation"| Client
    Client -.->|"BaseTool result → Step"| Agent

    style App fill:#1a1a2e,stroke:#F6C177,color:#fff
    style MCPServer fill:#0d0d1a,stroke:#D6FF7F,color:#fff
```

## Model Providers

The agent does not use OpenAI or Anthropic. The default chain uses only providers configured in `.env`, in this fallback order:

1. `GEMINI_API_KEY` with `GEMINI_MODEL`, default `gemini-2.5-flash`
2. `GROQ_API_KEY` with `GROQ_MODEL`, default `openai/gpt-oss-120b` (Groq retired `llama-3.3-70b-versatile`)
3. `GITHUB_MODELS_TOKEN` + `GITHUB_MODELS_MODEL`

All three are reached through one OpenAI-compatible tool-calling path (Gemini via its OpenAI-compat endpoint), so the agent uses native function calling, not text parsing. `FreeModelFallback` tries each provider in order. If one fails, it skips to the next. If all fail, it raises `RuntimeError` with concatenated errors (secrets redacted).

### Per-role provider preference

Two roles each prefer a different provider while still falling back across the whole chain, via `providers_preferring(name)`:

- **Responder** (the agent's answers) prefers **Gemini** — more accurate on knowledge questions. Override with `RESPONDER_PROVIDER`.
- **Suggester** (the prompt suggestions, below) prefers **Groq** — fast, with a generous free tier, so the frequent suggestion calls do not compete with the responder for Gemini's tighter quota. Override with `SUGGESTER_PROVIDER`.

The preference only reorders the front of the chain. If the preferred provider is missing or fails, the role degrades to the next available one, so a single-key setup still works. `/config` reports the responder's active model, which the frontend shows in the chat status bar.

These providers may have their own quotas, terms, and limits. For absolute zero cost, run a local model and adapt `agent/llms.py`; a free cloud API is still a cloud API, not a contractual miracle.

## Prompt suggestions

After each answer, the frontend POSTs the recent conversation to `/suggestions`. The suggester (`agent/suggestions.py`) makes one Groq-preferred LLM call that, given the conversation plus the agent's live tool list, returns up to three short follow-up prompts as JSON. It is tool-agnostic — the tool list is passed in at call time, not hardcoded with per-tool rules — so it generalizes to any toolset. The call is non-blocking (the answer renders first), exempt from the rate limit, and degrades to a small generic static list on any failure, empty conversation, or unparseable model output. The empty-chat screen keeps a fixed set of starter prompts, since there is no conversation to analyze yet.

## Frontend

| Component | Responsibility |
| --- | --- |
| `App.tsx` | Shell: resizable left sidebar, desktop/mobile toggle, Chat/About tabs, shell state persistence in localStorage |
| `ChatWorkspace` | Two-column layout: chat + reasoning panel. Header with status, active model, and available tools |
| `ChatPanel` | Message list, empty state with static starter prompts, server-generated post-response suggestions, auto-scroll |
| `ReasoningPanel` | Animated timeline (Framer Motion) of steps with color-coded badges by type, cycle, timestamp, tool metadata. Telemetry strip with steps/tools/time. Progress bar. Desktop: resizable right sidebar. Mobile: Radix Dialog bottom sheet |
| `AnimatedAIChat` | Auto-resize textarea, Enter to submit, clear history, loading state |
| `PortfolioView` | Landing page: HeroSection (title + CTA + animated agent flow preview), HowItWorksSection (3 cards + pipeline strip), StackSection (stack table + GitHub card), PageFooter |
| `useAgent` | Core hook: fetch config, SSE streaming, post-answer suggestions fetch, session persistence, mock fallback, state machine (checking → online/mock/error) |

## API Endpoints

| Endpoint | Method | Description |
| --- | --- | --- |
| `/agent/invoke` | POST | Run agent (JSON or SSE with `stream:true`). Accepts `query`, `stream`, `history[]`. |
| `/run` | POST | Backward-compatible alias for `/agent/invoke` |
| `/run` | GET | Streaming via query param `?query=...&stream=true` |
| `/health` | GET | Status + list of available tools |
| `/config` | GET | Active model (the responder's preferred provider), fallbacks, tools. Used by the frontend on boot |
| `/suggestions` | POST | Conversation-aware follow-up prompts. Accepts `history[]`, `tools_used[]`; returns `suggestions[]`. Rate-limit exempt |
| `/trace/{run_id}` | GET | Returns the stored `AgentResponse` for a previous run lookup |
| `/auth/claim` | POST | `AUTH_MODE=supabase` only. Moves runs, documents and memories stored under a pre-login browser id (`legacy_session_id`) to the signed-in user. Refuses ids that belong to a registered user |

All endpoints are duplicated with an `/api/` prefix for Vercel routing compatibility.

Streaming emits SSE payloads in this shape:

```json
{"type":"thought|action|observation|final","content":"...","step":1,"timestamp":"...","status":"running","tool":"web_search","action_input":"...","run_id":"abc123","elapsed_ms":142}
```

## Quick Start

### Backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate  # Linux/macOS
# .venv\Scripts\Activate.ps1  # Windows PowerShell
pip install -r requirements.txt
cp .env.example .env  # fill in your keys
python -m uvicorn api:app --reload --port 8000
```

`python main.py` is not the server — it runs scripted ReAct examples with a fake LLM (no API keys required), useful for inspecting the graph flow.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

### Full-stack (Vercel local)

```bash
npm run dev:vercel
```

The wrapper `scripts/dev-vercel.mjs` builds `frontend/dist`, clears `VIRTUAL_ENV` so Vercel detects the correct venv, binds to `127.0.0.1:3000`, and falls back to `uvicorn api.index:app` if `@vercel/python` fails to start on Windows/Git Bash.

## Deploy

```bash
vercel
```

Vercel builds the frontend via `cd frontend && npm install && npm run build`, serves static assets from `frontend/dist`, and routes everything to `api/index.py` which imports the FastAPI app from the backend.

## Accounts (optional)

By default the backend runs with `AUTH_MODE=anonymous`: the browser keeps a random id in `localStorage` and sends it as `X-Session-Id`. It costs nothing to set up, but anyone who knows an id can read that history, documents and memories.

`AUTH_MODE=supabase` switches to Supabase Auth (free tier):

- Every request carries `Authorization: Bearer <access token>`. The backend verifies it against `{SUPABASE_URL}/auth/v1/user` (cached for 60s per token) and uses the auth user id; `X-Session-Id` is ignored. A thread or path id that belongs to another user returns 403.
- Visitors start as Supabase anonymous users, so the demo stays one click. "Save your history with an email" attaches an email to the same user id (magic link), so nothing moves. An email that already has an account signs in to that account instead.
- On first sign-in the frontend calls `/auth/claim` once with the old browser id, so history created before accounts existed follows the user.
- If anonymous sign-ins are disabled in Supabase, the app shows an email sign-in form instead.

The two modes are exclusive. Switch both sides together: `AUTH_MODE`, `SUPABASE_URL`, `SUPABASE_ANON_KEY` on the backend and `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY` on the frontend. In the Supabase dashboard: enable Anonymous sign-ins and the Email provider (Authentication -> Sign In / Providers), and set Site URL plus redirect URLs to the deployed origin and `http://localhost:5173` (Authentication -> URL Configuration). The built-in email sender is heavily rate-limited; add custom SMTP for real traffic.

## Validate

```bash
# Backend tests
cd backend && python -m unittest discover -s tests -v

# Frontend lint + build
cd frontend && npm run lint && npm run build

# Agent eval with the same gate CI uses (needs a model key)
cd backend && python -m evals.evaluate --offline --delay 10 --retries 3 --backoff 30 --threshold 0.85 --tool-threshold 0.80
```

### CI and the eval gate

`.github/workflows/ci.yml` runs on every push to `main` (and on pull requests, minus the eval):

- **Backend tests**: the unit suite, no keys needed.
- **Frontend lint and build**.
- **Eval gate**: the real agent on the 19 offline cases of `backend/evals/cases.jsonl`, on free-tier models. It fails when task success drops below 85% or tool selection below 80%, and posts the results table to the run summary. Pushes that touch only Markdown skip it (and pass), because each run spends roughly 40 model calls of the daily free quota. Run it by hand from the Actions tab with "Run workflow" (tick *force_eval* to ignore the docs-only skip).

Repository secrets (Settings -> Secrets and variables -> Actions): `GEMINI_API_KEY` and/or `GROQ_API_KEY` (free keys; set both so a rate limit on one falls back to the other). `GITHUB_MODELS_TOKEN` is optional, with the model name in the repository variable `GITHUB_MODELS_MODEL`. Without any key the gate fails on purpose instead of passing silently.

**Making the gate block production.** A red check alone does not stop Vercel, which deploys every push to `main`. Two ways to connect them:

1. **Vercel Deployment Checks** (no code change): Project Settings -> Deployment Checks, add the GitHub check `Eval gate` (add `Backend tests` and `Frontend lint and build` too if you like). Vercel still builds each push, but keeps the production domain on the previous deployment until the checks pass. A failing gate can be overridden from the deployment page when a free-tier outage, not a regression, caused it.
2. **Deploy from CI** (if Deployment Checks are not available on the plan): set `"git": { "deploymentEnabled": false }` in `vercel.json`, add a job that `needs: [backend-tests, frontend, eval]` and runs `vercel pull --yes --environment=production && vercel build --prod && vercel deploy --prebuilt --prod`, with the secrets `VERCEL_TOKEN`, `VERCEL_ORG_ID` and `VERCEL_PROJECT_ID`.

## Problem

LLM agents usually fail in the boring places: invisible reasoning, unbounded loops, mixed tool side effects, and APIs that return only the final answer. That is cute in a demo and radioactive in anything operational. On the frontend side, most agent demos either dump raw JSON or show a loading spinner until everything is done. Neither tells the user anything useful while the agent is still working.

## Solution

This project wraps a ReAct loop in LangGraph, exposes it through FastAPI with both sync and SSE modes, and stores the last 100 runs in memory for trace lookup. The React frontend consumes the SSE stream progressively, rendering each Thought, Action, and Observation step in a colored timeline as it arrives. The chat answer and the reasoning trace that produced it are always visible side by side.

`/agent/invoke` is the portfolio-facing endpoint, `/run` remains as a backward-compatible alias, `/health` lists available tools, `/config` gives the frontend everything it needs to render model status, and `/trace/{run_id}` returns the stored `AgentResponse`.

## Why This Solves It

**Backend:** LangGraph makes control flow explicit: reason, route, execute tool, observe, repeat, stop. Each tool call becomes a `Step`, so debugging is not archaeology. SSE exposes progress while the run is happening, which matters when a user needs to see whether the agent is thinking, acting, or stuck writing fanfic about acting.

**Frontend:** The split-pane layout (chat + reasoning trace) eliminates the "black box" problem. The timeline is not an afterthought panel — it is the core differentiation. Framer Motion animations, step badges, telemetry counters, and resizable panels make the reasoning visible and inspectable without requiring the user to open DevTools.

**Observability:** Every run reports token usage, estimated cost, latency, and the provider that served each call, surfaced on the API response and in the reasoning-trace header. An evaluation harness (`backend/evals/`) scores task success and tool-selection accuracy against a labelled dataset.

**Security:** `python_executor` runs in a subprocess with AST validation, import whitelist, blocked builtins, an empty environment, disabled sockets, and OS resource limits (see the sandbox note below). `redaction.py` scrubs secrets from all log output and error messages. Rate limiting via slowapi caps at 10 req/min/IP. Memory content stored in Supabase via `memory_write` is **not auto-redacted** — the global secret redaction covers logs and error messages, not stored memory values. Per-session memory is capped at `MEMORY_MAX_STORED` entries (default 20) to bound Supabase free-tier storage growth.

## Metrics

| Metric | Value |
| --- | --- |
| Max ReAct iterations | `10` |
| Stored traces | Last `100` runs |
| Rate limit | `10 req/min/IP` |
| Tool calling | Native function calling (OpenAI-compatible) |
| Web search context | `2` results, `360` chars per snippet by default |
| Web search cap per run | `2` (prevents search loops) |
| Tools available | `3` (`web_search`, `python_executor`, `calculator`) |
| API modes | Sync JSON + SSE streaming |
| Chat history sent | Last `8` messages |
| Session persistence | localStorage (messages + steps + runSummary) |
| Frontend tabs | Chat, About (portfolio) |
| Test coverage | Unit tests for tools, graph flow, health, run, stream, trace, LLMs, redaction; agent eval harness |

## Key Decisions

**Why LangGraph over AgentExecutor:** LangGraph gives explicit nodes, router logic, state transitions, and a hard iteration boundary. `AgentExecutor` is convenient, but the control flow is more implicit. Implicit agent control flow is how debugging becomes interpretive dance.

**Why SSE over WebSockets:** The agent already produces sequential events: thought, action, observation, final. SSE maps to that shape without WebSocket ceremony. One request, ordered events, easy `curl -N`, done. The frontend parses SSE chunks progressively with a manual buffer, not EventSource, to handle Vercel edge proxying and partial flushes.

**Why subprocess for python_executor:** `exec()` in-process is a sandbox escape waiting to happen. A subprocess with AST validation, import whitelisting, and a 30s timeout by default is defense in depth. The child also starts in isolated mode (`python -I`) with an empty environment, so even an escape from the import allowlist finds no API keys or database URLs to read; it lowers its own `RLIMIT_CPU`, `RLIMIT_AS` and `RLIMIT_FSIZE` before running user code (hard limits, so user code cannot raise them back), and its `socket` module refuses to connect. Tunables: `PYTHON_EXECUTOR_TIMEOUT_SECONDS`, `PYTHON_EXECUTOR_CPU_SECONDS`, `PYTHON_EXECUTOR_MEMORY_MB`, `PYTHON_EXECUTOR_OUTPUT_KB`. Limits: Vercel functions give no network namespace or seccomp, so the socket block is in-process (it stops ordinary code, not native code that issues raw syscalls), and on Windows the `resource` module does not exist, so local dev there keeps only the clean env, allowlist and wall-clock timeout. The subprocess pre-loads sympy and numpy (when available) so the agent does not waste a step importing them.

**Why FreeModelFallback:** Portfolio projects should not cost money to run. The fallback chain means if Gemini's free tier rate-limits, Groq picks up. If Groq is down, GitHub Models gets a shot. The user never sees a failed run unless every provider is genuinely unreachable.

**How MaxIterationsError works:** `should_continue` checks `iteration_count` before routing back into tools. At `10`, it raises `MaxIterationsError` instead of letting the loop continue. This makes runaway reasoning fail loudly instead of charging rent in your process.

**Why redaction exists:** API keys leak through error messages more often than through `.env` files. `redaction.py` scrubs all configured secret values from log output and exception strings, including query parameters and Bearer tokens. The log record factory is monkey-patched at startup so every log line is automatically redacted.

## Environment

Copy `backend/.env.example` to `backend/.env` and configure:

```env
# At least one LLM provider required
GEMINI_API_KEY=
GROQ_API_KEY=
GITHUB_MODELS_TOKEN=
GITHUB_MODELS_MODEL=

# Optional per-role provider preference (defaults shown; each still falls back)
RESPONDER_PROVIDER=gemini   # provider the agent prefers for answers
SUGGESTER_PROVIDER=groq     # provider the suggester prefers for prompt suggestions

# Web search (optional but recommended)
TAVILY_API_KEY=

# MCP companion tool (optional): the deployed /mcp/ route, trailing slash.
# Unset cleanly disables MCP — the agent runs with only its native tools.
MCP_FETCH_SERVER_URL=

# Identity (see Accounts). Default: anonymous X-Session-Id.
AUTH_MODE=anonymous
SUPABASE_URL=
SUPABASE_ANON_KEY=
```

Frontend env (optional):

```env
VITE_API_URL=http://localhost:8000   # default: /api
VITE_AGENT_MOCK=true                 # run without backend
VITE_SUPABASE_URL=                   # with VITE_SUPABASE_ANON_KEY: Supabase Auth
VITE_SUPABASE_ANON_KEY=
```
