# Troubleshooting

## Compose is unavailable

Install Docker Engine and the Compose plugin, then verify `docker compose version`. Docker could not be executed in the implementation workspace because the `docker` binary is absent. Without Docker, run backend tests and frontend checks separately; local production-style integration needs PostgreSQL and Redis.

## API live check passes, ready check fails

`/health/live` only means the process is running. `/health/ready` requires PostgreSQL and Redis. Check `DATABASE_URL`, `REDIS_URL`, service health and network/DNS names. Compose uses `postgres` and `redis` as hostnames; a host-run API normally uses `localhost`.

## Migrations fail

Confirm the API can connect to PostgreSQL and that `DATABASE_URL` is an async SQLAlchemy URL. Run `python -m alembic -c apps/api/alembic.ini current` and `upgrade head` from the repository root. Do not fix a migration issue by calling `Base.metadata.create_all()` in production.

## Provider says not configured

Set a provider model and required key/endpoint. A blank `OPENAI_API_KEY` or missing model is intentionally reported as not configured. Ollama must already have the model available; the application does not download it.

## Provider unavailable or fallback did not occur

Use the sanitized `last_error_category`. Fallback is enabled only for retryable availability failures and an unconfigured primary. Authentication, invalid request, malformed output and unsupported capabilities intentionally fail visibly without silently switching. Verify the endpoint from the API container, not from the browser. Each manual test sends a small live request.

## Dashboard cannot reach the backend

The browser calls only same-origin `/api/backend/*`. Confirm `BACKEND_API_URL` is reachable from the Next.js server (Compose: `http://api:8000`; local host: `http://127.0.0.1:8000`) and that both services share the same server-side `ADMIN_API_TOKEN`. Never set the token as `NEXT_PUBLIC_*`.

## Production dashboard access is blocked

Set both `DASHBOARD_ACCESS_PASSWORD` and `SESSION_SECRET` (32+ characters). API production also requires `ADMIN_API_TOKEN` (32+ characters). These checks intentionally fail closed; no default production credentials are supplied.

## LangGraph workflow returns a failed result

Inspect the returned `error_category`, provider status and recent activity. The workflow is a real graph but has only one router-invocation node. It requires a configured reachable AI provider and currently does not resume from durable graph checkpoints after a process restart.
