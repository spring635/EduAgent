# EduAGent Backend

FastAPI backend for EduAGent. The phase 0–3 user flow covers authentication,
learner profiles, asynchronous RAG course generation, course assets, learning
records, reports, and feedback.

## Local setup

```powershell
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m uvicorn app.main:app --reload --port 8080
```

SQLite is supported for local development:

```text
DATABASE_URL=sqlite:///./zhixue.db
```

PostgreSQL deployments may use a SQLAlchemy PostgreSQL URL after installing the
required driver. Schema changes are managed with Alembic:

```powershell
python -m alembic current
python -m alembic revision --autogenerate -m "message"
python -m alembic upgrade head
```

## Tests

Run the full backend suite:

```powershell
python -m pytest -q
```

The phase 3 gate also names these focused suites:

```powershell
python -m pytest tests/test_llm_client.py tests/test_services_llm_service.py -q
python -m pytest tests/test_generation.py tests/test_agent_chain_api.py -q
```

## Generation API

The user-facing generation controller uses the authenticated asynchronous API:

1. `POST /api/v1/goals/recognize`
2. when required, `POST /api/v1/goals/{goal_id}/clarification`
3. `POST /api/v1/goals/{goal_id}/confirm`
4. `POST /api/v1/generation/tasks` with a client-generated
   `Idempotency-Key`
5. poll `GET /api/v1/generation/tasks/{task_id}` and
   `GET /api/v1/generation/tasks/{task_id}/agent-progress`; consume safe
   runtime events from
   `GET /api/v1/generation/tasks/{task_id}/events?after_event_id=...`
6. after completion, fetch
   `GET /api/v1/generation/tasks/{task_id}/result` once

Cancellation uses `POST /api/v1/generation/tasks/{task_id}/cancel`. The
frontend route `/generation/:taskId` is separate from these backend routes and
supports refresh recovery.

Generation tasks are claimed by the database-backed worker during the FastAPI
lifespan. A fixed deadline, persisted request/repair budget, lease heartbeat,
fencing token, stage checkpoint, and append-only safe event stream survive
process restarts. An expired non-terminal task may be woken with
`POST /api/v1/generation/tasks/{task_id}/resume`; terminal tasks are immutable.
The public API never returns worker identity, lease token, or private checkpoint
payload.

Task, result, course detail, my courses, and learning-path responses reuse the
backend-authored `GenerationSourceSummary` contract. It distinguishes profile
source from content source and exposes safe stage, provider/model, attempt,
retry, repair, fallback, partial-output, completion, Seed, and reuse metadata.
The frontend must not infer REAL_LLM from content shape or quality scores.

## LLM configuration

Real model calls are opt-in. `LLM_PROVIDER=none` disables the Provider and
causes the implemented rule fallback path to be reported as fallback, never as
REAL_LLM. Supported real modes are `ollama` and `openai_compatible` (including
the hyphenated alias). Put credentials only in the local ignored environment,
never in source control.

Relevant runtime bounds include:

- `LLM_MAX_ATTEMPTS`
- `LLM_TIMEOUT_SECONDS`
- `LLM_TASK_MAX_PROVIDER_REQUESTS`
- `LLM_TASK_MAX_SECONDS`
- `LLM_TASK_MAX_MODEL_REPAIRS`
- `LLM_STRUCTURED_MAX_LOCAL_REPAIRS`
- `LLM_STRUCTURED_MAX_MODEL_REPAIRS`

The HTTP client accounts for each actual Provider request and does not use an
SDK with hidden retries. Local structured repair is representation-only and is
bounded independently from model repair.

## Demo and RAG Seed data

`python scripts/seed_demo_data.py` is idempotent, but demo accounts require
passwords supplied at runtime; no fixed demo password is stored in the frontend
or this documentation. The three-profile RAG fixtures are additionally gated by
`ENABLE_RAG_DEMO_SEED=true` and require runtime-only usernames and password.
The switch defaults to false.

Seed profiles and Seed course content are different provenance dimensions. A
Seed profile may be input to a live generation without making the resulting
course Seed. Seed fixtures use stable family/key/version metadata, synthetic
traces, and `execution_mode=seed_fixture`; they never aggregate to REAL_LLM.

## Scope and measurement notes

Phase 0–3 does not add vector retrieval, prompt-version management, an AI tutor,
or new administration features. Metrics that were not actually measured are
returned as `not_measured`/null rather than fabricated numeric scores.
