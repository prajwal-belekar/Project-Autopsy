# Project Autopsy

## Overview

Project Autopsy is an evidence-driven engineering investigation console for
software repositories. You give it a public GitHub repository URL; it clones
the repository server-side, analyzes its source code and Git history, and
opens a workspace that explains — with evidence — how the codebase evolved,
where development friction concentrates, and which areas carry the most
structural risk.

How it works:

1. **Submit** a GitHub URL on the Analyze page (`/analyze`).
2. **Clone & collect evidence** — the backend performs a full-history clone,
   runs per-file static analysis (Python AST / JS-TS heuristics), and reads
   the commit log in a single aggregated pass. Everything is persisted in
   SQLite, so analyses survive restarts.
3. **Track the job** at `/analysis/:id` while the deterministic pipeline
   (normalization → hotspot/friction/correlation engines → findings →
   recommendations) runs.
4. **Investigate** in the repository workspace: **Overview** (health,
   primary attention area, friction trend), **Code Health**, **Git
   Forensics**, **Development Friction**, **Hotspots**, **Architecture**,
   **Technical Debt**, **Testing**, **Documentation**, **Issues & PRs**,
   **Evolution**, **Findings**, and per-file investigation pages — every
   metric links back to the commits, files, or markers behind it, and data
   can be exported as JSON/CSV/print.

Product principles: deterministic signals only (no invented numbers —
missing data renders an explicit empty state), transparent scoring
weights, and neutral, evidence-based language (friction/rework/risk
*signals*; never developer blame or ranking).

**Stack:** React 19 + TypeScript (strict) + Vite 6 + Tailwind CSS v4 +
Recharts (frontend) · FastAPI + SQLAlchemy/SQLite + Pydantic v2
(backend). Supported sources: Python and JavaScript/TypeScript.

## Commands to run the project

Quick start — two terminals, backend first:

```bash
# Terminal 1 — backend  →  http://localhost:8000
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload

# Terminal 2 — frontend  →  http://localhost:5173
cd frontend
npm install
npm run dev
```

Other useful commands:

```bash
# Production-style run
cd backend  && uvicorn app.main:app --host 0.0.0.0 --port 8000
cd frontend && npm run build && npm run preview        # http://localhost:4173

# Tests & checks
python -m pytest backend/tests -q                      # from repo root
cd frontend && npm run typecheck && npm run build
```

Detailed setup (prerequisites, virtualenv, environment variables,
troubleshooting) follows below.

## How to run the project (step by step)

The project runs as two local services: the FastAPI backend
(`http://localhost:8000`) and the Vite frontend (`http://localhost:5173`).
Start the backend first, then the frontend — keep both terminals open while
you use the app, and press `Ctrl+C` in each to stop them.

### Prerequisites

| Tool | Version | Why |
| --- | --- | --- |
| Python | 3.11 or newer | Backend (`pip` must be available) |
| Node.js + npm | 20 LTS recommended (18+ works) | Frontend |
| Git | any recent version | The backend clones repositories with the `git` CLI, so `git` must be on your `PATH` |

### 1. Start the backend (terminal 1)

From the repository root:

```bash
cd backend
```

Create and activate a virtual environment (recommended), then install:

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Optional: copy `backend/.env.example` to `backend/.env` and edit it
(`DATABASE_URL`, `CORS_ORIGINS`, `GITHUB_TOKEN` — a GitHub token only raises
API rate limits for the Issues/PRs pages; it is not required).

Then run the server **from the `backend/` directory** (the app imports
require this working directory):

```bash
uvicorn app.main:app --reload
```

Verify it is up: open http://localhost:8000/api/health (expect
`{"status": "ok", ...}`) or the interactive API docs at
http://localhost:8000/docs. On startup the backend creates the SQLite
database (`backend/project_autopsy.db`) if needed and seeds a small demo
repository (`/repository/project-atlas`) so the Landing sample link works
without cloning anything.

### 2. Start the frontend (terminal 2)

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The frontend talks to
`http://localhost:8000/api` by default; to point it elsewhere, create
`frontend/.env.local` with `VITE_API_URL=https://your-api-host/api` and
restart `npm run dev`.

### 3. Use it

1. On the Landing page, click **View sample analysis** to explore the demo
   dataset immediately, or
2. click **Analyze a repository**, paste a public GitHub URL
   (e.g. `github.com/facebook/react`), and wait for the job to complete —
   you'll be redirected to that repository's workspace.
   Private repositories are not supported; only Python and
   JavaScript/TypeScript sources are analyzed. Real analyses persist in
   SQLite and survive backend restarts.

### Production-style run (optional)

```bash
# Backend (no auto-reload)
cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000

# Frontend: build, then serve the static bundle
cd frontend && npm run build && npm run preview   # http://localhost:4173
```

### Troubleshooting

- **`ModuleNotFoundError: No module named 'app'`** — start the backend with
  `uvicorn app.main:app --reload` from inside `backend/`, not the repo root.
- **Frontend loads but every page is empty/errors** — the backend isn't
  running, or `VITE_API_URL` points at the wrong host. Check
  http://localhost:8000/api/health first.
- **Port already in use** (5173/8000) — stop the other process, or start the
  backend with `uvicorn app.main:app --reload --port 8001` and set
  `VITE_API_URL=http://localhost:8001/api` in `frontend/.env.local`.
- **`git` clone failed / analysis job failed immediately** — Git is not on
  your `PATH`, the URL is private, or it isn't a `github.com/owner/repo` URL.
- **PowerShell refuses to activate the venv** — run
  `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` once in that
  terminal, then activate again.

## Analysis flow

```text
Landing → /analyze → submit GitHub URL
        → POST /api/analysis creates a job (in the background: full-history
          clone, per-file static analysis, one aggregated git-log pass)
        → GET /api/analysis/:id polls step status (queued/running/completed/failed)
        → completed job resolves repositoryId
        → /repository/:repositoryId workspace (Overview, Code Health, Git,
          Friction, Hotspots, Architecture, Technical Debt, Testing,
          Documentation, Issues & PRs, Evolution, Findings, File pages)
```

Every workspace page reads persisted evidence for that repository id from
`repository_artifacts` in SQLite; unknown ids return 404 and missing signals
render explicit empty states. Supported sources are Python and
JavaScript/TypeScript (other files are skipped, by design).

## Tests

```bash
python -m pytest backend/tests -q        # from repo root (59 tests)
cd frontend && npm run typecheck && npm run build
```

Backend tests cover the evidence engines plus an end-to-end API test that
analyzes a real local git fixture (no network) through the HTTP surface.

See `backend/README.md` for the backend/evidence-model details.
