# AutoSciPlot

AutoSciPlot is an agent framework for generating scientific figures and technical presentation visuals. The initial implementation provides a production-shaped scaffold: a FastAPI agent runtime, provider adapters for multiple LLM vendors, a tool boundary for figure rendering, async job endpoints, and a React workspace for interactive use.

Repository target:

```text
https://github.com/Prado-learning/AutoSciPlot.git
```

## What This Framework Provides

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
```

The agent is intentionally split into orchestration, model providers, domain schemas, services, and tools. That separation keeps API keys isolated, avoids provider lock-in, and makes it straightforward to add new renderers such as Matplotlib, Plotly, Mermaid, PPTX, or a sandboxed code executor.

## Project Layout

```text
.
├── backend
│   ├── app
│   │   ├── agents              # Agent orchestration and state
│   │   ├── api                 # FastAPI routes
│   │   ├── core                # Settings and infrastructure
│   │   ├── models              # Request/response schemas
│   │   ├── providers           # LLM provider adapters
│   │   ├── services            # Job store and app services
│   │   └── tools               # Figure rendering tools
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

The mock provider works without API keys. To use real models, fill the corresponding key in `.env` and choose the provider in the UI or request payload.

### 2. Start backend

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .\backend[dev]
uvicorn app.main:app --app-dir backend --reload --host 0.0.0.0 --port 8000
```

Health check:

```powershell
Invoke-RestMethod http://localhost:8000/health
```

### 3. Start frontend

```powershell
npm --prefix frontend install
npm --prefix frontend run dev
```

Open:

```text
http://localhost:5173
```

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
