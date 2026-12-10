# AutoSciPlot

AutoSciPlot pairs a research workspace with scientific figure generation. The research employee plans a task, searches for sources, reads and saves evidence, revises its plan, and writes a cited Markdown report. A separate Worker and SQLite keep research runs independent of browser and API restarts.

Repository target:

```text
https://github.com/Prado-learning/AutoSciPlot.git
```

## What This Framework Provides

- Research Harness with durable actions, recovery, call and time budgets, and a trace for each run.
- StepFun research preset plus configurable OpenAI-compatible endpoints in the React model settings.
- Agent workflow: planner -> renderer tool -> critic.
- Provider abstraction: OpenAI-compatible APIs, Claude, Gemini, DeepSeek, and a local mock provider.
- Scientific figure schema: intent, audience, style, constraints, data context, output format.
- Tool boundary: deterministic SVG renderer today, export/rendering tools can be extended later.
- API surface: synchronous figure generation and async job execution.
- Frontend: React + Vite console with provider selection, prompt controls, preview, and artifact download.
- Deployment base: Dockerfile and docker-compose for backend/frontend development.

## Architecture

```mermaid
flowchart LR
  UI[React workspace] --> API[FastAPI API]
  API --> Agent[ResearchFigureAgent]
  Agent --> Router[ProviderRouter]
  Router --> OpenAI[OpenAI]
  Router --> Claude[Claude]
  Router --> Gemini[Gemini]
  Router --> DeepSeek[DeepSeek]
  Router --> Mock[Mock provider]
  Agent --> Tools[Figure tools]
  Tools --> SVG[Editable SVG artifact]
  API --> Jobs[In-memory job store]
  API --> DB[(Research queue, checkpoints and reports)]
  DB --> Worker[Research Worker]
  Worker --> Harness[Research Harness]
  Harness --> Gateway[StepFun or custom model relay]
  Harness --> Evidence[Search, read, save findings]
  Harness --> DB
```

The agent is intentionally split into orchestration, model providers, domain schemas, services, and tools. That separation keeps API keys isolated, avoids provider lock-in, and makes it straightforward to add new renderers such as Matplotlib, Plotly, Mermaid, PPTX, or a sandboxed code executor.

## Project Layout

```text
.
├── backend
│   ├── app
│   │   ├── agents              # Figure orchestration and state
│   │   ├── api                 # FastAPI routes
│   │   ├── core                # Settings and infrastructure
│   │   ├── employees           # Research role, tools, and report verification
│   │   ├── harness             # Model decisions, context, and execution loop
│   │   ├── infra               # Research gateway, queue, storage, tools, and export
│   │   ├── models              # Request/response schemas
│   │   ├── providers           # LLM provider adapters
│   │   ├── services            # Job store and app services
│   │   ├── tools               # Figure rendering tools
│   │   └── worker.py           # Independent research worker
│   ├── tests
│   ├── Dockerfile
│   └── pyproject.toml
├── frontend
│   ├── src
│   ├── package.json
│   └── vite.config.ts
├── docker-compose.yml
├── .env.example
└── package.json
```

## Quick Start

### 1. Configure environment

```powershell
Copy-Item .env.example .env
```

The figure generation workspace offers a local mock provider. The research workspace requires a configured StepFun or OpenAI-compatible model profile.

### 2. Start backend

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .\backend[dev]
uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

Health check:

```powershell
Invoke-RestMethod http://localhost:8000/health
```

### 3. Start frontend

```powershell
npm --prefix frontend install
npm --prefix frontend run dev -- --host 127.0.0.1
```

Open:

```text
http://localhost:5173
```

### 4. Start the research Worker

From the same workspace and Python environment in a separate terminal:

```powershell
python -m app.worker
```

The backend and Worker both read `RESEARCH_DB_PATH`, which defaults to `storage/research.sqlite3`. Keep their working directory or absolute database path consistent. Docker Compose runs both processes and shares `./storage` between them.

### Run a research task

1. On the **研究任务** tab, open **模型设置** to save a StepFun profile or an OpenAI-compatible relay. Enter the provider's model ID, API key, and base URL or complete `/chat/completions` URL. You can also set `STEPFUN_API_KEY` in `.env` before starting both processes. Use **测试连接** to check the model before submitting.
2. Enter the research question and submit it. For open-ended research, enter the topic and desired comparison dimensions. The run starts with an empty candidate list. The model generates search queries, chooses subjects from the live results, reads public sources, and writes a cited report. The selected run shows its report above the event trace when available, with a Markdown download. If research stalls or reaches its final request after reading sources, the Worker can spend the remaining model budget drafting from those sources.

Research runs require a configured model profile. Profiles are available to the Worker after the browser closes. Saved keys are encrypted on the server and profile responses omit the key. Preserve the `*.model-key` file alongside its database when moving saved profiles.

For broad web search, add `BRAVE_SEARCH_API_KEY` to `.env`. Without it, live runs search public GitHub repositories, which is useful for software research. Reading is limited to supported public HTTPS hosts configured through `RESEARCH_ALLOWED_HOSTS`. Custom model relay hosts use HTTPS. A trusted loopback relay can be enabled explicitly with `RESEARCH_ALLOW_LOCAL_MODEL_ENDPOINTS=true` for development. A trusted TUN network that returns synthetic DNS addresses for custom HTTPS relays can be enabled with `RESEARCH_ALLOW_FAKE_IP_MODEL_ENDPOINTS=true`.

The model configuration routes are intended for local use. Run the API on `127.0.0.1` unless you have added authentication. To export a completed run's plan, notes, source text, trace, and report from SQLite:

```powershell
python -m app.infra.artifacts.export YOUR_RUN_ID
```

The [research action protocol](backend/app/models/research.py) defines the decisions and tool arguments accepted by the Harness. The [SQLite store](backend/app/infra/state/sqlite.py) persists checkpoints, budgets, leases, and events for recovery. The [research worker tests](backend/tests/test_research.py) include a process interruption and recovery case.

## API Examples

Create a figure synchronously:

```powershell
$body = @{
  prompt = "Create a three-panel research figure comparing baseline and agent-assisted analysis."
  provider = "mock"
  intent = "research_figure"
  output_format = "svg"
  audience = "scientific peers"
  style = "clean journal style"
  constraints = @("editable SVG", "colorblind-safe palette", "labeled panels")
} | ConvertTo-Json

Invoke-RestMethod http://localhost:8000/api/figures -Method Post -ContentType "application/json" -Body $body
```

Create an async job:

```powershell
Invoke-RestMethod http://localhost:8000/api/jobs -Method Post -ContentType "application/json" -Body $body
```

## Provider Configuration

Supported provider names:

```text
mock
openai
claude
gemini
deepseek
```

Environment variables:

```text
OPENAI_API_KEY
ANTHROPIC_API_KEY
GEMINI_API_KEY
DEEPSEEK_API_KEY
```

OpenAI and DeepSeek share the OpenAI-compatible chat-completions adapter. Claude and Gemini use separate provider classes because their message formats differ.

## Agent Design Principles

- Deterministic boundaries: model calls create plans and critiques; renderer tools produce artifacts.
- Inspectable state: every run returns structured steps, warnings, artifacts, provider, and model.
- Provider portability: new vendors implement the `LLMProvider` interface.
- Tool extensibility: new figure generators should live under `backend/app/tools`.
- Reproducibility: final artifacts should record renderer metadata and generation constraints.
- Safety: production code execution for plotting should run in a sandboxed worker, not inside the API process.

## Extension Roadmap

Recommended next steps:

1. Add a Matplotlib or Plotly renderer for data-driven plots.
2. Add a PPTX exporter for report slides.
3. Persist jobs and artifacts with SQLite/Postgres plus object storage.
4. Add streaming progress events with Server-Sent Events.
5. Add a sandboxed Python execution tool for generated plotting code.
6. Add visual QA checks for label overlap, contrast, and missing axes.
7. Add auth, per-user API key vaulting, and rate limits before deployment.

## Development Checks

```powershell
pytest backend/tests
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

## GitHub Setup

If this folder is not already a git repository:

```powershell
git init
git remote add origin https://github.com/Prado-learning/AutoSciPlot.git
git add .
git commit -m "Initial AutoSciPlot framework"
```

Then push when your GitHub credentials are configured:

```powershell
git branch -M main
git push -u origin main
```
