# Optional Supabase PostgreSQL deployment

Supabase is an optional alternative to Railway PostgreSQL, not part of the default deployment. The application connects through SQLAlchemy/asyncpg; it does **not** use Supabase Auth, the Supabase Data API, or Supabase client SDKs. No `anon`, `service_role`, or `NEXT_PUBLIC_SUPABASE_*` key is needed.

## Configure the database

1. Create a Supabase project and copy the **Session pooler** connection URI for a long-lived API/worker, or use the direct database URI if the application host can reach it.
2. Keep `sslmode=require` in the supplied connection URI. The API normalizes `postgresql://` or `postgres://` to `postgresql+asyncpg://` and maps `sslmode` to asyncpg's `ssl` option; Alembic uses the same normalization.
3. URL-encode special characters in the database username/password. Store the connection URI only in the Railway API and worker secret variables.
4. Set the same `DATABASE_URL` on API and worker. Tune `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`, and `DATABASE_POOL_TIMEOUT_SECONDS` for the Supabase connection limit and number of application processes.

The app's authoritative schema history is `apps/api/alembic/versions/`. The Railway API service runs `alembic upgrade head` as its pre-deploy command. Do not also create a second Supabase CLI migration history for these application tables.

## API and table exposure

The app only needs PostgreSQL wire protocol. If the Supabase Data API is enabled, explicitly protect application tables in exposed schemas with row-level security and remove unintended `anon`/`authenticated` grants. The Next.js browser must never connect directly to the database. Supabase Storage is not integrated; research records, checkpoints, job state, and configuration live in PostgreSQL, while media asset storage is out of scope for this phase.

## Verify

After deploying the Railway API, verify `/health/live`, `/health/ready`, and the Alembic logs. This workspace has verified a temporary SQLite migration and URI normalization only; a live Supabase connection and PostgreSQL migration have not been run.
