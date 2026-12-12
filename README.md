# Project Autopsy

An evidence-driven engineering investigation console. Project Autopsy clones a
public GitHub repository, reconstructs its history and structure, and presents
findings that are always traceable to observable evidence (commits, churn,
complexity, debt markers) — never to invented numbers or developer rankings.

**Stack:** React 19 + TypeScript (strict) + Vite 6 + Tailwind CSS v4 + Recharts
(frontend) · FastAPI + SQLAlchemy/SQLite + Pydantic v2 (backend).

## Run it (two terminals)

Backend (http://localhost:8000):

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Frontend (http://localhost:5173):

```bash
cd frontend
npm install
npm run dev
```

Optional env: copy `backend/.env.example` to `backend/.env` to set
`DATABASE_URL`, `CORS_ORIGINS`, or a `GITHUB_TOKEN` (for higher GitHub API
limits on the Issues/PRs pages). The frontend reads `VITE_API_URL`
(default `http://localhost:8000/api`).

On startup the backend seeds a small demo repository
(`/repository/project-atlas`) so the Landing sample link works without
cloning anything. Real analyses persist in SQLite
(`backend/project_autopsy.db`) and survive restarts.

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
