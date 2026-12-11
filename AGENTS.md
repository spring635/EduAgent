# AGENTS.md — EduAgent

Read this before any task. Then read the code relevant to your task — do not rely on filenames or docs alone.

## Quick reference

| What | Command |
|---|---|
| One-click start (Windows) | `start-project.bat` (installs deps, migrates DB, seeds demos, starts both) |
| Backend install | `cd backend && pip install -r requirements.txt` |
| DB migrate | `cd backend && python -m alembic upgrade head` |
| Backend run | `cd backend && python -m uvicorn app.main:app --reload --port 8002` |
| Backend tests (all) | `cd backend && python -m pytest -q` |
| Backend tests (single) | `cd backend && python -m pytest tests/test_xxx.py -q` |
| Seed demo accounts | `cd backend && python scripts/seed_demo_data.py` |
| Frontend install | `cd frontend && npm install` |
| Frontend dev | `cd frontend && npm run dev -- --port 3000` |
| Frontend unit tests | `cd frontend && npm test` |
| Frontend lint | `cd frontend && npm run lint` |
| Frontend E2E | `cd frontend && npm run e2e` |
| Frontend build check | `cd frontend && npm run build` |

Ports: backend `8002`, frontend `3000`. Health endpoint: `http://localhost:8002/api/v1/health`.

## Architecture

```
backend/              FastAPI + SQLAlchemy + Alembic (Python 3.13+)
  app/
    main.py           Entrypoint — lifespan starts embedded generation worker
    agents/           Agent implementations (one file per agent)
    api/v1/           Route handlers (27 modules)
    api/router.py     Top-level router aggregation
    core/config.py    Pydantic Settings — loads backend/.env via custom loader (NOT python-dotenv)
    services/         Business logic layer
    models/           SQLAlchemy ORM models
    schemas/          Pydantic request/response schemas
    llm/              LLM HTTP client (no SDK, counts every Provider request)
    data/knowledge_base/  Built-in RAG knowledge base files
    db/               Session and migration helpers
  tests/              pytest suite (~169 test files, no conftest.py)
  scripts/            Operational scripts (seed, eval, preflight, acceptance)
  alembic/            Migration scripts
frontend/             Vue 3 + Vite + TailwindCSS 4 + Element Plus
  src/
    api/              Axios API calls (proxied via Vite dev server)
    views/            Page components
    stores/           Pinia state management
  e2e/                Playwright smoke tests (auto-starts backend with isolated SQLite)
```

## Environment configuration

- Backend reads `backend/.env` through a custom `_load_env_file()` in `config.py`, not python-dotenv.
- `get_settings()` is `@lru_cache` — env vars are read once at import time. Changing `.env` requires a process restart.
- Set `LLM_PROVIDER=none` (default) for offline development; agents use rule-based fallback.
- Real LLM options: `ollama` (local) or `openai_compatible` (DeepSeek, SiliconFlow, etc.).
- `APP_ENV=production|formal|competition` triggers strict validation: SECRET_KEY must be 32+ bytes, secrets must use `_FILE` mounted paths, and pricing config is required for real providers.
- `APP_ENV=competition_local` locks many settings to fixed values (see `_validate_competition_local_settings` in config.py).

## Knowledge base settings

The knowledge retrieval subsystem has coupled settings that must be consistent:
- `KNOWLEDGE_RETRIEVAL_MODE=keyword` (default) needs no embedding.
- `KNOWLEDGE_RETRIEVAL_MODE=hybrid` requires `EMBEDDING_PROVIDER=local_bge` AND `EMBEDDGE_MODEL_PATH` set.
- `KNOWLEDGE_BASE_ID`, `KNOWLEDGE_DATA_SCOPE`, `KNOWLEDGE_INDEX_KEY` must match the provisioned index.

## Testing notes

- Backend tests use `fastapi.testclient.TestClient` and `monkeypatch` heavily — no conftest.py, no fixtures directory convention.
- Tests directly import `from app.main import app` and can register extra routes on it.
- `monkeypatch.setattr("app.module.path.fn", ...)` is the standard pattern for mocking services.
- `app.dependency_overrides[get_settings]` swaps Settings in tests; always restore in a `finally` block.
- E2E tests (Playwright) auto-launch backend + frontend with `LLM_PROVIDER=none` and an isolated temporary SQLite DB. They do not need a running dev server.
- Frontend unit tests use Vitest with jsdom; setup file at `frontend/src/test/setup.ts`.

## Generation system

- Generation tasks are async: client creates a task, then polls for status/events/result.
- A database-backed worker claims tasks during FastAPI lifespan (embedded by default, can be external via `GENERATION_WORKER_EXTERNAL=true`).
- Tasks have a fixed deadline, lease heartbeat, fencing token, and append-only event stream that survive restarts.
- The generation API uses `Idempotency-Key` header for deduplication.

## Agent development constraints

Follow the established agent ordering. Do not skip ahead or build features not yet authorized:

1. Goal Recognition Agent (done)
2. Profile Diagnosis Agent
3. Course Planning Agent
4. Content Generation Agent MVP
5. Assessment Agent
6. Quality Audit Agent
7. Minimal agent orchestration chain

**Do not implement** unless explicitly authorized in a task: RAG Agent, Learning Recommendation Agent, AI Tutor Agent, complex multi-agent parallel scheduling, Prompt version management, Agent config center, or large-scale task queues.

Each agent must have: input schema, output schema, independent file in `app/agents/`, service/API entry point, LLM failure fallback, and at least one verification method.

## Project naming

- Current name: `EduAgent` / `EduAGent`. Legacy name `智学工坊` / `zhixuegongfang` still appears in config defaults (`app_name`), database filenames, and some env vars.
- The SQLite default DB is `zhixue.db` (in `backend/`).

## Deployment

- `deploy/compose/preprod.compose.yml` — Docker Compose for preprod.
- `deploy/docker/` — Dockerfiles.
- `deploy/nginx/` — Nginx config.
- Formal deployments require PostgreSQL (`DATABASE_URL_FILE`), mounted secret files, and pricing configuration.
- `backend/scripts/run_generation_worker.py` runs the worker as a standalone process.

## Key references

- `AGent开发原则.md` — Historical agent development ordering and "do not build" constraints. Treat as active guidance for agent work.
- `backend/README.md` — API flow, generation lifecycle, LLM config details.
- `backend/app/core/config.py` — All supported settings with validation rules.
