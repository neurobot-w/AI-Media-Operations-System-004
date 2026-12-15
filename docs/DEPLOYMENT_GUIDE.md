# Railway-first deployment

Railway is the default single-platform target for the current application. The repository has separate Railway service configurations for the web dashboard, FastAPI API, and intelligence worker; Railway can also provision the PostgreSQL and Redis services they need.

```text
Browser
  └─ Railway Web: Next.js dashboard + signed-session BFF
       └─ Railway private network (or protected HTTPS)
            └─ Railway API: FastAPI ────────┐
                 Railway worker ────────────┼─ Railway PostgreSQL
                 Railway Redis (cache) ─────┘
```

This keeps all first-party app services and data services in one platform. The app does not require Vercel or Supabase. OpenAI/Ollama, Tavily, and YouTube remain optional third-party provider integrations, not hosting requirements. Phase 4 stores script and scene-plan records but does not create media files. If media storage is added in a future scope, decide its storage, backup, and delivery needs rather than treating PostgreSQL as a media bucket.

## Deploy in order

1. **Provision Railway PostgreSQL and Redis.** Use Railway's service variables/references so credentials are not hard-coded or copied into Git. `DATABASE_URL` and `REDIS_URL` must be available to API and worker. Keep `DATABASE_POOL_SIZE=5`, `DATABASE_MAX_OVERFLOW=0`, and `DATABASE_POOL_TIMEOUT_SECONDS=30` initially; tune per process and replica count to fit the database connection limit.
2. **Create the API service** from this repository with config path `infrastructure/railway/api.toml`, repository root as build context, and `apps/api/Dockerfile`. Set `ENVIRONMENT=production`, `DATABASE_URL`, `REDIS_URL`, a random `ADMIN_API_TOKEN` of at least 32 characters, and only the provider/connector variables you intend to use. The service's pre-deploy command runs `alembic upgrade head`; Alembic is the sole schema migration authority.
3. **Deploy and verify the API.** Wait for the Alembic migration to succeed. Confirm `/health/live` and `/health/ready` are healthy; readiness requires both PostgreSQL and Redis. Keep the API private to the Railway project when only the Railway web service will call it. If you need external API clients, add a public HTTPS Railway domain and retain the admin-token protection and appropriate rate limits.
4. **Create the intelligence-worker service** using `infrastructure/railway/intelligence-worker.toml`. Give it the same `DATABASE_URL`, `REDIS_URL`, provider/model settings, and approved research connector settings. It is a long-running process and needs no public domain. Start/roll it only after the API migration is confirmed. Leave `INTELLIGENCE_SCHEDULE_ENABLED=false` until scheduled external research is deliberately approved.
5. **Create the web service** using config path `infrastructure/railway/web.toml` and `apps/web/Dockerfile`. Set server-only `BACKEND_API_URL` to the API service's Railway private origin and the port that API binds to (the API start command uses Railway's `$PORT`, falling back to 8000). If using a public API instead, use its HTTPS origin. Also set the matching `ADMIN_API_TOKEN`, `DASHBOARD_ACCESS_PASSWORD`, and a random `SESSION_SECRET` of at least 32 characters.
6. **Expose the dashboard.** Add a Railway public HTTPS domain to the web service. Keep database, Redis, API-token, and provider credentials in Railway Variables; never use a `NEXT_PUBLIC_*` variable for secrets. Rotate the admin token in both API and web services together.
7. **Smoke test.** Sign in at the dashboard, load the overview and `/intelligence/opportunities`, check connector configuration, then queue a small discovery run only after providers, quotas, retention, and costs have been reviewed.

## Operations and limits

Back up PostgreSQL and test restore before production data is important. Review Alembic changes before deployment. The worker uses durable PostgreSQL jobs/checkpoints; Redis is for cache/readiness, not the job system of record. Keep external connector schedules disabled by default. Future generated audio/video/images need an explicit persistent asset strategy; this phase does not upload media.

The repo retains optional Vercel and Supabase compatibility guides/configuration if you later want a split deployment. For an all-Railway deployment, those services are not required. See [Railway deployment](RAILWAY_DEPLOYMENT.md), [optional Vercel deployment](VERCEL_DEPLOYMENT.md), and [optional Supabase PostgreSQL](SUPABASE_DEPLOYMENT.md). No hosted deployment or paid provider call has been performed from this workspace.
