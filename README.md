# Neuro Documentary AI

A responsible AI documentary research and operations system focused on history, geopolitics, and world affairs. **Phases 1–8 are implemented:** foundations, research intelligence, human-reviewed research dossiers, durable documentary-writing operations, rights-aware visual production, gated audio mastering, professional video editing with FFmpeg-validated documentary rendering, and short-form vertical content production (discovery → story → platform strategy → vertical adaptation → render → QA) behind explicit human approvals. Nothing is published, uploaded, or distributed by the system.

## Current capabilities

- Async FastAPI operations API with health checks, request IDs, protected routes, and an authenticated same-origin dashboard proxy.
- Provider-neutral OpenAI/Ollama routing, bounded retries, explicit failure classification, schema-validated outputs, and manual provider/workflow tests.
- Phase 2 intelligence console: Opportunity Radar, Competitor Observatory, Trend Explorer, Proposal Review, Discovery Runs, and Intelligence Settings.
- Durable Phase 2 discovery with PostgreSQL checkpoints/jobs, leases, bounded retries, cancellation, source provenance, retention, evidence-aware scores, and reviewable proposals.
- Phase 3 Research Studio: dossiers linked only to human-approved proposals, opt-in bounded connectors/model processing, provenance and claim/citation ledgers, chronology, process gates, human review, and Markdown export.
- Phase 4 Script Studio: readiness-gated writing projects, default-off per-project model consent, durable job/checkpoint execution, a separate human story-approval checkpoint, chapter narration with claim links/qualifications, textual scene concepts, integrity review, supplemental research requests, immutable versions, and final human approval/export.
- Optional Tavily web search, OpenAlex/LOC/Smithsonian catalog sources, official YouTube Data API v3 public metadata, embeddings, and manual research inputs. Meta/TikTok stay disabled until eligible authorization is confirmed.
- Phase 5 Visual Production Studio: rights-aware asset planning, style versions, render jobs with cancellation/retry, human asset review, and quality reports.
- Phase 6 Audio Production Studio: narration preparation/generation gates, voice audition, cues, stems, loudness-controlled mixing with human listening review, and rights records.
- Phase 7 Video Editing Studio: eight-agent LangGraph editing orchestration, frame-accurate non-destructive timelines with immutable versions, readiness blocking across Phases 4–6, FFmpeg-first rendering (validated argument arrays/filter graphs, proxy→final profiles, chapters + SRT/VTT subtitles), a separate leased render worker with cancel/retry/crash recovery, delivery packaging, and explicit human final approval.
- Phase 8 Short-Form Production Studio: eight-agent LangGraph short-form workflow (opportunity discovery with explainable weighted scoring, claim-traceable mini-documentary storytelling with ≥5 verified hooks, versioned platform profiles with documented specs, real 9:16 adaptation — smart-crop/blur/stacked/PiP/label-preserving re-render —, audio/subtitle mastering from real timings, Phase 7 FFmpeg-based vertical rendering with ffprobe+decode validation, and five-dimension QA that can reject), a leased short-form render worker, and a nine-screen Short-Form Studio; no publishing or uploads (Phase 9 adds publishing).
- Phase 9 Publishing & Distribution Studio: official-account OAuth connection (state/PKCE, Fernet-encrypted tokens at rest, revocation, multi-account), content packaging against verified per-platform limits with source URLs and verification dates, a four-node LangGraph preparation pipeline (compliance → packaging → human approval gate → queue), UTC scheduling with IANA display (default Africa/Nairobi), platform adapters (YouTube resumable insert with explicit `privacyStatus` and native `publishAt`, Instagram container flow with signed asset URLs, TikTok direct-post vs upload-to-inbox with `is_aigc`), a durable leased worker with global pause, retry backoff, duplicate-safe remote-state reconciliation, a 16-state publication machine with full audit history, HMAC webhooks, and a nine-screen Publishing Studio; every publication requires explicit human approval, and uploads are only executed against real platforms when credentials are configured (mock-tested by default).
- Production quality upgrade (runtime-matched scripts, 1080p source-driven scene renderer, synthesized sound design, -14 LUFS master, thumbnails and captions, caption styles for shorts, keyless image fallbacks, built-in publish queue): see `docs/PRODUCTION_QUALITY_UPGRADE.md`.
- Reference Intelligence & Production Direction: frame-accurate analysis of an uploaded reference documentary (every native frame, shots, transitions, on-screen text, transcript, audio events, AV sync), versioned and approval-gated style profiles with provenance, a profile-driven renderer (grade, pacing, 3D globe, split-flap dates, callouts, transitions, captions), style QC against the profile, and a Reference Studio: see `docs/REFERENCE_INTELLIGENCE.md`.
- Separate long-running intelligence, audio, and video render workers; migrations managed by Alembic.
- Docker Compose development stack and Railway service configurations for the web, API, and worker, alongside Railway PostgreSQL/Redis services.

- Phase 10 Growth Intelligence & Performance Analytics: research-backed metric catalogs for YouTube Analytics v2 / Instagram Insights (v26.0) / TikTok Display API (39 metrics + 10 capabilities with source URLs and verification dates; TikTok Research API forbidden and never requested), bounded sync collection with missing≠zero normalisation and data-quality records, windowed aggregation (24h–lifetime), baseline computation with min-sample maturity gates, retention curve → script-scene mapping, creative feature extraction with association-only patterns, experiment lifecycle with human approval gates, evidence-backed strategy recommendations with explicit no-guarantee, an append-only learning lifecycle with approval-gated cross-phase patches, 8-section reports with provenance, and threshold alerts with cooldowns/dedupes/digests — surfaced in an eleven-screen Growth Intelligence Studio wired into the console; correlations are labelled association-only and no outcome is guaranteed.
**Not included:** automated certification of historical truth. Phase 10 analytics measure what official platform APIs report — they never fabricate metrics, never treat missing data as zero, and never claim causal growth guarantees. Publishing exists from Phase 9 onward, but only through official platform APIs, only after explicit human approval, and only with configured credentials — the test suite never posts to a real platform. Vertical (TikTok/Reels) reframing exists in Phase 8 as local production; Phase 9 uploads it only when a human approves a publication. Phase 2 scores/proposals, Phase 3 readiness gates, and Phase 4 integrity checks are decision support and process controls—not verified truth or platform-wide audience estimates. Phase 4 produces writing drafts only; human editors must review sources, claims, rights, and qualifications.

## Railway-first deployment

```text
Browser → Railway Web (Next.js dashboard + signed-session BFF)
              → Railway private API (FastAPI)
                   ├─ Railway PostgreSQL
                   ├─ Railway Redis
                   └─ Railway intelligence-worker
```

For the current application, Railway can host all first-party web/API/worker services and the PostgreSQL/Redis services they need; **Vercel and Supabase are not required**. Keep the API private when only the Railway web service calls it. The web proxy keeps the admin token server-side. OpenAI/Ollama, Tavily, and YouTube remain optional external provider integrations. Phase 4 stores structured scripts and scene concepts in PostgreSQL but does not store generated media files; define persistent asset storage, backup, and delivery separately if that scope is added.

See [Railway-first deployment](docs/DEPLOYMENT_GUIDE.md) and the [Railway service setup](docs/RAILWAY_DEPLOYMENT.md). Optional [Vercel](docs/VERCEL_DEPLOYMENT.md) and [Supabase](docs/SUPABASE_DEPLOYMENT.md) guides/configs are retained if you later prefer separate platforms. No live deployment or credentialed provider call has been made from this workspace.

## Technology

- Python 3.11+ (container: 3.12), FastAPI, Pydantic Settings, SQLAlchemy async/asyncpg, Alembic, PostgreSQL, Redis, LangGraph.
- Next.js 16, React 19, TypeScript 5.9 (Node.js 22).
- Railway for the default hosted services; Docker Compose for local development. Vercel and Supabase are optional alternatives.

Direct dependencies and lockfiles are in `apps/api/requirements*.lock` and `apps/web/package-lock.json`.

## Project structure

```text
apps/
  api/
    app/api/routes/      # versioned operations, health and intelligence APIs
    app/connectors/      # search, public catalog, document extraction and optional-platform boundaries
    app/core/            # settings, safe structured logs and admin protection
    app/database/        # async engine/session lifecycle
    app/intelligence/    # Phase 2 discovery and Phase 3/4 durable research and writing workers
    app/storytelling/    # Phase 4 research-to-narrative agents and script workflow
    app/models/          # foundation, intelligence, storytelling, visual, audio, and video tables
    app/video/           # Phase 7 timeline model, FFmpeg processing, agents, worker, storage
    app/shorts/          # Phase 8 short-form agents, vertical rendering, QA, worker
    app/services/publishing/  # Phase 9 publishing agents, providers, OAuth, worker
    app/services/analytics/   # Phase 10 metrics, providers, baselines, diagnostics, experiments, reports
    app/services/        # activity, readiness and LLM provider routing
    alembic/             # authoritative versioned schema migrations
    tests/               # pytest suite with mocked providers and SQLite test DB
  web/
    app/                 # dashboard, intelligence/research/script sections and same-origin proxy
    components/          # dashboard, console, and Research/Script/Visual/Audio/Video studios
    lib/                 # typed API client and signed dashboard sessions
    tests/               # Vitest / Testing Library
    vercel.json          # optional Vercel build configuration
    Dockerfile           # standalone Next.js container for Railway
infrastructure/railway/  # separate API, worker and web service configurations
docs/                   # architecture, setup, phase records and deployment guides
scripts/verify.sh       # repeatable integrated quality gate
docker-compose.yml
.env.example
```

## Local Docker development

1. Install Docker Engine and the Docker Compose plugin.
2. Copy the local example and review it:

   ```bash
   cp .env.example .env
   ```

   Values are development-only. Change them before using any shared or hosted environment.
3. Start the stack:

   ```bash
   docker compose up --build
   ```

   Compose starts PostgreSQL and Redis, waits for health checks, runs the Alembic migration service, then starts the API, intelligence worker, and web dashboard. It does not download an Ollama model.
4. Open `http://localhost:3000`; the API is at `http://localhost:8000`. Development Swagger is at `http://localhost:8000/docs`.
5. Stop with `Ctrl+C` or `docker compose down`. PostgreSQL data is kept in the named `postgres_data` volume; `docker compose down -v` removes it.

The API's `/health/ready` requires PostgreSQL and Redis. `/api/v1/*` operational routes require `X-Admin-Token`; the Next.js server-side proxy attaches it without exposing it to browser JavaScript.

## Run services without Docker

You need a reachable PostgreSQL database and Redis. From the repository root:

```bash
cp .env.example .env
# Configure DATABASE_URL and REDIS_URL for reachable local services.
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r apps/api/requirements-dev.lock
python -m alembic -c apps/api/alembic.ini upgrade head
uvicorn app.main:app --app-dir apps/api --host 0.0.0.0 --port 8000
```

In another terminal:

```bash
cd apps/web
cp .env.example .env.local
npm ci
npm run dev -- --hostname 0.0.0.0 --port 3000
```

For direct host development the proxy defaults to `http://127.0.0.1:8000`. Browser requests still use the same-origin `/api/backend/*` path.

## Environment and providers

See [Environment setup](docs/ENVIRONMENT_SETUP.md) for variables and [AI provider setup](docs/AI_PROVIDER_SETUP.md) for credentials, endpoints, and test behavior. Provider credentials are optional for startup and automated tests. Live provider/connector tests may call paid services and should be run manually with authorized credentials.

## Migrations and checks

Alembic is the sole schema history. Apply migrations from repository root:

```bash
python -m alembic -c apps/api/alembic.ini upgrade head
```

Do not create production tables from application startup or create a second migration history for the same app tables. Railway's API service runs `alembic upgrade head` before deployment; confirm migrations before starting the worker.

Run the integrated quality gate after installing both dependency sets:

```bash
./scripts/verify.sh
```

The suite uses deterministic mocks, SQLite, and fake Redis where appropriate. It does not substitute for live PostgreSQL, Redis, Docker, or external provider verification.

## Scope and implementation records

- [Phase 1 foundation](docs/PHASE_1_IMPLEMENTATION.md)
- [Phase 2 intelligence implementation](docs/PHASE_2_IMPLEMENTATION.md)
- [Phase 3 research dossier implementation](docs/PHASE_3_IMPLEMENTATION.md)
- [Phase 4 documentary-writing implementation](docs/PHASE_4_IMPLEMENTATION.md)
- [Phase 7 video editing implementation](docs/PHASE_7_IMPLEMENTATION.md)
- [Phase 8 short-form production implementation](docs/PHASE_8_IMPLEMENTATION.md)
- [Phase 9 publishing & distribution implementation](docs/PHASE_9_IMPLEMENTATION.md)
- [Phase 10 growth intelligence & analytics implementation](docs/PHASE_10_IMPLEMENTATION.md)
- [Reference intelligence & production direction](docs/REFERENCE_INTELLIGENCE.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
