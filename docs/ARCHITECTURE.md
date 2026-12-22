# Architecture

## Service boundaries and Railway-first topology

The default hosted topology keeps all first-party app and data services in one Railway project:

```text
Browser
  └─ Railway Web: Next.js dashboard + authenticated same-origin BFF
       └─ Railway private network
            └─ Railway API (FastAPI)
                 ├─ Railway PostgreSQL: operational, research, and writing state
                 └─ Railway Redis: cache/readiness

Railway intelligence-worker ── PostgreSQL job leases/checkpoints + Redis cache
```

- **API (`apps/api`)** owns configuration, validated operations, provider/connector clients, orchestration, and database access.
- **Web (`apps/web`)** owns the dashboard and authenticated same-origin backend-for-frontend (BFF). Browser JavaScript never calls `localhost`, receives `ADMIN_API_TOKEN`, or connects directly to PostgreSQL.
- **PostgreSQL** owns foundation activity plus durable intelligence sources, research dossiers, writing projects/versions, runs/checkpoints, jobs, scores, proposals, schedules, usage, and retention timestamps. Alembic is the only schema migration authority.
- **Redis** supports readiness/cache. Durable work is stored in PostgreSQL with leases and retries; Redis is not the job system of record.
- **Worker** is a distinct long-lived process (`python -m app.intelligence.worker`). It runs on Railway, not as a Vercel serverless function.

The all-Railway topology is the recommended target for the current Phase 4 research-and-writing app. The existing Vercel config and Supabase connection support are optional alternatives; neither is required. If the web app is moved off Railway, it must call an API origin reachable from that host and the token stays server-side.

## Request and security flow

```text
Browser dashboard
  └─ same-origin /api/backend/api/v1/*
       └─ Next.js BFF validates signed dashboard session
            └─ server-side X-Admin-Token
                 └─ FastAPI /api/v1/* validates token
                      ├─ PostgreSQL metadata and intelligence records
                      ├─ Redis readiness/cache
                      └─ service layer
```

`/health/live` and `/health/ready` are public and return a minimal status. `/api/v1/*` is protected by `X-Admin-Token` when configured; production startup rejects a token shorter than 32 characters. Production web auth fails closed without `DASHBOARD_ACCESS_PASSWORD` and a 32-character `SESSION_SECRET`. The signed dashboard session expires after eight hours and uses an HTTP-only, secure-in-production cookie. Admin, PostgreSQL, provider, and research credentials are server-only variables.

CORS accepts explicit origins only and does not enable credentials. With the BFF pattern the browser calls only the same-origin web host, so web-to-API traffic is server-to-server and does not rely on browser CORS. Request IDs are correlated without logging request bodies. Error responses omit stack traces and upstream response text; JSON logs use allow-listed metadata fields.

Railway PostgreSQL is the default database. The application can also use Supabase PostgreSQL through the asyncpg-compatible URL normalization, but it does not use Supabase Auth, Data API, Storage, or a browser-side Supabase SDK. Keep database credentials off the web service's browser bundle and avoid exposing application tables through a Supabase API without RLS/grants.

## Provider adapters and router

The provider interface in `services/llm/base.py` provides generation and connection testing. Each implementation returns a normalized `LLMResponse` with content, provider, model, duration, request ID, and fallback flag.

- `OpenAIProvider` uses the asynchronous OpenAI Responses API; SDK retries are disabled so retry policy is centralized.
- `OllamaProvider` uses a stateless OpenAI-compatible `/v1/chat/completions` endpoint.
- Structured requests ask for JSON Schema output where supported; the common router validates responses with Pydantic. Invalid or missing fields fail explicitly.
- Retries and fallback are bounded and classified. Authentication and malformed-request failures do not silently fail over. Prompt/response bodies are not persisted in ordinary operational logs or activity rows.

## Phase 1 workflow and state

The foundation LangGraph workflow is a manual test path that submits a short task to the configured LLM router and persists workflow/attempt metadata. Its graph execution state is in memory and is not a crash-resumable checkpoint store. It is separate from Phase 2's durable discovery workflow and Phase 3's dossier checkpoints.

## Phase 2 intelligence workflow

The research workflow has bounded stages for configuration snapshot, niche profiling, query planning, collection/normalization, clustering, trend analysis, competitor analysis, evidence-aware scoring, optional proposal generation, quality checks, and finalization. Each stage persists checkpoints. PostgreSQL-backed jobs use atomic claims, leases, bounded retry/backoff, cancellation, and schedule claiming. The worker can resume by skipping completed stages.

Source text and search results are untrusted evidence, never model instructions. Provenance retains provider, URL, publisher, timestamps, classification, bounded excerpt, and expiry. Scores distinguish observed/estimated/unknown evidence; unknown values are not silently treated as zero. Trends report insufficient history instead of inventing momentum. YouTube data is limited to public API fields, while unsupported private audience/competitor insights are not inferred. Meta and TikTok integrations remain disabled unless eligible authorization/configuration is confirmed.

Phase 2 provides opportunity, competitor, trend, proposal-review, discovery-run, and settings views. It does not provide end-to-end documentary writing, media generation, editing, publishing, or audience analytics.

## Phase 3 research dossiers

Phase 3 lives in `app/intelligence/research_workflow.py`, `app/intelligence/research_service.py`, and the `/api/v1/research` router. It can only be started from a human-approved Phase 2 proposal. The dossier, run checkpoints, source/claim/citation ledger, chronology, gates, and review record are durable PostgreSQL rows; the existing intelligence worker claims `research_dossier` jobs alongside Phase 2 jobs.

The research graph persists checkpoints and control flags in `ResearchRun.state_json` and stage status. External provider query hashes/outcomes, source IDs, warnings, budget counters, and agent outputs are persisted; raw source bodies are not. Pause/cancel checks occur at stage boundaries, while source/claim validation prevents a model from creating a citation unless its quote matches an in-scope stored excerpt/title/date. The graph applies explicit per-run query, source, external-request, model-call, and token caps. It uses selected catalog/search connectors only; a public-page extractor checks URL policy, DNS/address class, robots rules, redirects, access-control responses, byte/page limits, and document type.

`Research Studio` is the Phase 3 UI. It requires an explicit connector selection to queue from the page, defaults model processing off, exposes provenance and evidence relationships, and lets an admin record human review or export Markdown. Gates are explainable process thresholds, not a historical fact-certification system. Phase 3 creates no script, media, or production job.

See [`PHASE_3_IMPLEMENTATION.md`](PHASE_3_IMPLEMENTATION.md) for the connectors, data model, gate criteria, application defaults, API surface, and test scope.

## Phase 4 documentary writing

Phase 4 is implemented in `app/storytelling/agents.py`, `app/storytelling/workflow.py`, `app/storytelling/service.py`, and the protected `/api/v1/scripts` router. It consumes only a human-approved Phase 2 proposal linked to a completed, human-reviewed, ready Phase 3 dossier. The workflow rechecks readiness before execution and when context is reloaded; model processing is disabled by default and must be explicitly enabled per project before project creation and start.

The existing intelligence worker dispatches `script_development` jobs using PostgreSQL leases. `ScriptRun.state_json` and `stage_status` retain workflow checkpoints, model-budget counters, and completed durable work. The sequence runs bounded research synthesis, narrative architecture, retention planning, a human story-approval checkpoint, chapter-by-chapter narration, textual scene planning, editorial voice review, integrity checks, and version persistence. Worker pause/cancel controls are checked at stage boundaries. Workflow outputs and approvals are stored against immutable numbered versions; revisions create a new version and rerun affected editorial/integrity stages.

`Script Studio` (`/intelligence/scripts`) displays the readiness gate, durable run status, script versions, claim references/qualifications, editorial findings, integrity coverage, supplemental research requests, and textual scene concepts. There is one human approval: the finished script, after integrity and editorial checks, which sends it to production. The story structure is no longer approved separately (`SCRIPT_STORY_APPROVAL_REQUIRED=true` brings that pause back). Major/critical defects and open research requests block final approval. Export is structured JSON. No media assets are generated or stored, and no publishing/production job is created.

Phase 4 integrity/coverage checks are process safeguards, not source authentication or historical-truth certification. See [`PHASE_4_IMPLEMENTATION.md`](PHASE_4_IMPLEMENTATION.md) for configuration limits, persistence models, API routes, and test coverage.

## Persistence and privacy

Alembic revisions create and evolve the Phase 1 foundation, Phase 2 intelligence tables, Phase 3 research dossier tables, and Phase 4 documentary-writing tables. Application startup never runs `metadata.create_all()`. Railway's API service owns `alembic upgrade head`; verify that migration before starting the worker. Production database connection pool limits are configurable to fit the Railway PostgreSQL connection budget; if using another host such as Supabase, tune them for that service's connection limit. Supabase-style `sslmode` URI options are normalized for asyncpg.

API/provider secrets are not stored in application rows. Source excerpts and public metadata have configured retention limits. Provider quota limits and any external API costs remain subject to the upstream provider's current terms and account limits.

## Deployment configuration

- `infrastructure/railway/api.toml`: API container, migrations, and HTTP health check.
- `infrastructure/railway/intelligence-worker.toml`: separate long-running worker.
- `infrastructure/railway/web.toml`: standalone Next.js web service (default deployment).
- `apps/web/vercel.json`: optional Vercel build settings; `next.config.ts` uses standard Vercel output and standalone output for Docker/Railway.
- `docker-compose.yml`: local PostgreSQL/Redis/API/worker/web stack; no hosted platform credentials are needed for deterministic tests.

See [`DEPLOYMENT_GUIDE.md`](DEPLOYMENT_GUIDE.md) and [`RAILWAY_DEPLOYMENT.md`](RAILWAY_DEPLOYMENT.md) for the Railway-only path. Optional alternatives are documented in [`SUPABASE_DEPLOYMENT.md`](SUPABASE_DEPLOYMENT.md) and [`VERCEL_DEPLOYMENT.md`](VERCEL_DEPLOYMENT.md).
