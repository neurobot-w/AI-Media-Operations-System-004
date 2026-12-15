# Railway deployment

Railway is the preferred single-platform deployment for this project. It hosts the Next.js dashboard, FastAPI API, durable intelligence worker, PostgreSQL, and Redis as separate services within one Railway project. Vercel and Supabase remain optional alternatives, not prerequisites.

## 1. Provision PostgreSQL and Redis

Create Railway PostgreSQL and Redis services. Use Railway's service-variable references for `DATABASE_URL` and `REDIS_URL` in the app services; keep credentials out of source control. Begin with `DATABASE_POOL_SIZE=5`, `DATABASE_MAX_OVERFLOW=0`, and `DATABASE_POOL_TIMEOUT_SECONDS=30`, then adjust to fit connection limits and replica counts. `DATABASE_URL` also accepts hosted PostgreSQL URIs using `postgres://` or `postgresql://`.

## 2. API service

- Create a service from the repository root and set its config path to `infrastructure/railway/api.toml`. It builds with `apps/api/Dockerfile`.
- Set `ENVIRONMENT=production`, `DATABASE_URL`, `REDIS_URL`, and a random `ADMIN_API_TOKEN` (at least 32 characters). Add only the LLM and Phase 2 connector credentials you intend to use.
- The configured pre-deploy command runs `alembic upgrade head`; the API service owns migrations. Its HTTP health check uses `/health/live`; `/health/ready` also checks PostgreSQL and Redis.
- Keep the API private inside the Railway project when only the Railway web service uses it. If an external client needs access, expose an HTTPS domain and keep `/api/v1/*` protected by the admin token.

## 3. Intelligence worker

Create a second long-running service from the same repository with config path `infrastructure/railway/intelligence-worker.toml`. It uses `apps/api/Dockerfile` and runs `python -m app.intelligence.worker`. Give it the same `DATABASE_URL`, `REDIS_URL`, LLM settings, and authorized research-provider settings as the API. The worker needs no public domain or HTTP port. Deploy it only after the API's Alembic migration succeeds. Keep `INTELLIGENCE_SCHEDULE_ENABLED=false` until scheduled research is approved.

## 4. Web dashboard

Create a third service with config path `infrastructure/railway/web.toml`; it uses `apps/web/Dockerfile` and the standalone Next.js server. Set:

- `BACKEND_API_URL` to the API's Railway private service hostname and the port it listens on. The API start command uses Railway's `$PORT`, falling back to port `8000`; use the actual configured port. If private networking is not used, set this to the public Railway HTTPS API origin.
- `ADMIN_API_TOKEN` to the same secret as the API service.
- `DASHBOARD_ACCESS_PASSWORD` to a strong dashboard login password.
- `SESSION_SECRET` to a random value of at least 32 characters.

Add a public HTTPS domain to the **web** service. The browser calls the web service's same-origin BFF; the BFF adds the admin token server-side. No browser-side Railway API token or database credential is needed.

## Network and secret handling

Railway private networking can keep web-to-API and app-to-database/cache traffic inside the project. Verify the private host and port from the Railway service settings; do not guess the internal URL. Health checks return minimal status publicly. If you expose the API, keep admin-token validation enabled, use HTTPS, and apply available rate limiting or edge controls. Store secrets only in Railway Variables, not `NEXT_PUBLIC_*` values, Docker build arguments, or logs.

## Storage scope

PostgreSQL stores relational state, source provenance, discovery/research/writing checkpoints, script versions, job leases, and configuration. Redis is for cache/readiness; durable jobs are in PostgreSQL. Phase 4 stores structured scripts and textual scene concepts, not generated media files. If a later scope adds media assets, define persistent storage, backup, and delivery separately; do not store large binary assets in relational rows or ephemeral container filesystems.

## Verify

Check Railway logs for the Alembic upgrade, API health, web startup, and worker startup. Sign in to the public dashboard and load the intelligence sections. Run provider/connector checks only with authorized credentials; those requests may incur costs. Docker and live Railway/PostgreSQL connectivity were not verified in this workspace, and no hosted deployment or paid provider call was performed.
