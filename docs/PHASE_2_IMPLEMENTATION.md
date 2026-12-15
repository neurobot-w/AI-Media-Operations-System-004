# Phase 2 intelligence department

## Phase 1 baseline

Phase 1 supplies FastAPI, async SQLAlchemy/Alembic, protected `/api/v1` operations, the provider-neutral `LLMRouter`, and the Next.js dashboard/proxy. Phase 2 extends that system; it does not replace the Phase 1 workflow or introduce another orchestration framework.

## Delivered components

- `apps/api/app/intelligence/types.py`, `taxonomy.py`, `scoring.py`, `deduplication.py`, and `agents.py`: structured agent payloads, editable taxonomy, deterministic evidence-aware scoring, duplicate clustering, and purpose-specific niche/trend/opportunity/competitor/content agents.
- `apps/api/app/intelligence/workflow.py`: an 11-stage discovery graph. Each stage checkpoints state to the database. Restarted runs skip completed stages; cancellation and bounded error reporting are persisted.
- `apps/api/app/intelligence/service.py` and `worker.py`: API/service operations, durable discovery and refresh jobs, PostgreSQL leases, atomic claiming, retry/backoff, schedule claiming, quota usage records, and retention sweeps.
- `apps/api/app/connectors/`: manual research, Tavily web search, official YouTube Data API v3 public metadata, optional embeddings, cache helpers, and explicitly disabled Meta/TikTok boundaries.
- `apps/api/app/models/intelligence.py`, `intelligence_jobs.py`, `apps/api/app/schemas/intelligence.py`, and Alembic revisions `262510cd9245` and `31ec5e21c84f`: taxonomy/configuration, sources/provenance, competitors/videos, discovery runs/checkpoints, signals/queries, candidates/clusters/scores, proposals, schedules/jobs, usage, and retention timestamps. Phase 1 tables are not recreated or dropped.
- `apps/api/app/api/routes/intelligence.py`: protected, validated API for connectors/usage, taxonomy/configuration, sources/manual leads, competitor watchlists, discovery runs, opportunities/trends, proposals, and schedules. The global Phase 1 admin-token guard remains authoritative.
- `apps/web/app/intelligence/[section]/page.tsx` and `apps/web/components/intelligence-console.tsx`: API-backed Opportunity Radar, Competitor Observatory, Trend Explorer, Proposal Review, Discovery Runs, and Intelligence Settings. Mutating requests pass through the authenticated same-origin proxy.
- `docker-compose.yml` and `infrastructure/railway/intelligence-worker.toml`: a separate persistent worker process for local Compose and Railway service deployments.
- `apps/web/vercel.json`, `apps/web/next.config.ts`, and the deployment guides: optional Vercel/Supabase compatibility alongside the recommended all-Railway web/API/worker/PostgreSQL/Redis topology.

## Workflow and data boundaries

The workflow order is: initialize/config snapshot, profile niche, plan queries, collect and normalize sources, cluster topics, analyze trends, analyze tracked competitors, score opportunities, generate optional proposals, quality-check, and finalize. Checkpoints and leases are application-managed PostgreSQL state, not a third-party LangGraph checkpointer.

Search text is untrusted evidence data, never agent instructions. Persisted source records retain provider, URL, publisher, dates, classification, bounded excerpts, and expiry. User-supplied leads and search snippets are not independently verified. Candidate rationales and proposals remain hypotheses until reviewed against sources.

Scores use editable weights that total 100. Dimensions retain observed/estimated/unknown basis, reason, and evidence references. Unknown values are not zero; the score is normalized over known dimensions and withheld below the configured completeness threshold. Confidence and completeness are separate from score.

YouTube figures are only public API fields returned for tracked videos. View-age rates are labeled estimates, never private analytics. Trend momentum uses persisted observations and reports insufficient history when comparison data is absent. No platform-wide demand, competitor coverage, or audience size is inferred. Meta and TikTok remain disabled until supported authorization and API eligibility are confirmed. External API access, quotas, and any provider costs remain subject to current provider rules.

## Running and deploying the worker

- Local Compose starts `intelligence-worker` after migrations and Redis health. Set `INTELLIGENCE_SCHEDULE_ENABLED=true` only when database schedules should be claimed.
- For a one-shot local worker with the API environment configured, run `python -m app.intelligence.worker --once` from the API environment.
- Production uses a separate worker service. The API deployment owns `alembic upgrade head`; deploy/confirm migrations before starting the worker. Share only the required private database, Redis, model, and connector settings.

## Verification notes

On the current Phase 2 worktree, `./scripts/verify.sh` passed: Ruff check/format, mypy (65 source files), backend pytest (42 passed), frontend TypeScript, ESLint, Vitest (3 files / 8 tests), and Next.js production build. The three focused intelligence workflow tests cover durable run execution/provenance/persistence, connector-status/taxonomy behavior, and cancellation of queued work. A separate `VERCEL=1 npm run build` passed; a Supabase-style URI check confirmed `sslmode=require` is translated for asyncpg while preserving URL-encoded credentials. A temporary SQLite upgrade reached Alembic head and `alembic check` reported no new operations. Compose YAML and Vercel JSON parse successfully; the Compose services and database pool settings are present.

Deployment wiring supports an all-Railway default and retains optional Vercel/Supabase adapters: the Next.js app uses standalone output for Railway, Supabase `sslmode` query values map to asyncpg, and SQLAlchemy pools are constrained per API/worker process. Docker/Compose container startup, hosted platform setup, and production PostgreSQL concurrency were not verified in this workspace. Live Tavily, YouTube, Meta/TikTok, Redis, Supabase, and LLM provider behavior requires authorized credentials and was not called; no deployment or paid provider request was performed.
