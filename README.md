# AutoSciPlot

AutoSciPlot provides a research workspace. The research employee plans a task, searches for sources, reads and saves evidence, revises its plan, and writes a cited Markdown report. A separate Worker and SQLite keep research runs independent of browser and API restarts. The original figure generation endpoint remains available through the API.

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
- Frontend: React + Vite research console with model settings, task history, execution traces, and Markdown preview and download.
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

The research workspace requires a configured StepFun or OpenAI-compatible model profile. The figure generation API offers a local mock provider.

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

The backend and Worker both read `RESEARCH_DB_PATH`, which defaults to `storage/research.sqlite3`. Keep their working directory or absolute database path consistent. Docker Compose runs both processes and shares `./storage` between them. Set `RESEARCH_WORKER_CONCURRENCY` to configure how many runs each Worker process can handle at once (default 2). The role's `max_concurrent_runs` in `employee.yaml` limits active runs for that role across Worker processes. `python -m app.worker --once` claims at most one run.

### Run a research task

1. Open **模型设置** to save a StepFun profile or an OpenAI-compatible relay. Enter the provider's model ID, API key, and base URL or complete `/chat/completions` URL. You can also set `STEPFUN_API_KEY` in `.env` before starting both processes. Use **测试连接** to check the model before submitting.
2. Enter the research question in the conversation composer. Use **＋** to attach TXT, Markdown, CSV, JSON, text PDF, DOCX, PNG, JPEG, or WebP files. A submission supports up to four files, at most 8 MiB each and 20 MiB combined. Image reading uses the selected model's vision capability. Open **资料读取设置** to change the maximum number of web sources and the timeout per read. The API snapshots these settings for retries and recovery.
3. The model starts open-ended research with an empty candidate list. Each decision uses the evidence and task state to choose a search, document read, note, plan revision, or report. The decision count is determined during execution. The limits on steps, requests, and elapsed time are upper bounds.
4. The selected conversation shows the running usage counts, **中间成果**, and execution records. When the task ends, the usage counts show the actual total for that run. Intermediate work includes the current plan, source excerpts, and findings with citation IDs. The final report can be previewed and downloaded as Markdown.

Drag the right edge of **任务历史** to resize it on a wide screen. The focused divider also accepts the left and right arrow keys. History actions support pinning, renaming the displayed title, and hiding a task from the list. Research briefs, job execution, and reports are stored separately from history metadata.

Research runs require a configured model profile. Profiles are available to the Worker after the browser closes. Saved keys are encrypted on the server and profile responses omit the key. Preserve the `*.model-key` file alongside its database when moving saved profiles.

For broad web search, add `BRAVE_SEARCH_API_KEY` to `.env`. Without it, live runs search public GitHub repositories, which is useful for software research. Reading is limited to supported public HTTPS hosts configured through `RESEARCH_ALLOWED_HOSTS`. Custom model relay hosts use HTTPS. A trusted loopback relay can be enabled explicitly with `RESEARCH_ALLOW_LOCAL_MODEL_ENDPOINTS=true` for development. A trusted TUN network that returns synthetic DNS addresses for custom HTTPS relays can be enabled with `RESEARCH_ALLOW_FAKE_IP_MODEL_ENDPOINTS=true`.

The model configuration routes are intended for local use. Run the API on `127.0.0.1` unless you have added authentication. To export a completed run's plan, notes, source text, trace, and report from SQLite:

```powershell
python -m app.infra.artifacts.export YOUR_RUN_ID
```

The [research action protocol](backend/app/models/research.py) defines the decisions and tool arguments accepted by the Harness. The [SQLite store](backend/app/infra/state/sqlite.py) persists checkpoints, budgets, leases, and events for recovery. The [research worker tests](backend/tests/test_research.py) include a process interruption and recovery case.

The research API exposes settings at `GET /api/research/read-settings`. Pass `read_settings` with `max_sources` and `timeout_seconds` when submitting a run. `GET /api/research/runs/{id}/progress` returns the saved plan, source previews and findings to the workbench while the run is active and after it ends.

See the [employee and platform boundaries](docs/employee-boundaries.md) for the current role inventory and the extension points for future roles.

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
