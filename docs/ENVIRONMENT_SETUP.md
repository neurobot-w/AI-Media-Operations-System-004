# Environment setup

Copy `.env.example` to `.env` at the repository root for local Compose. `.env` is ignored by Git. Never commit live credentials.

## Core variables

| Variable | Purpose |
|---|---|
| `ENVIRONMENT` | `development`, `test`, `staging`, or `production`. Production requires a strong admin API token. |
| `LOG_LEVEL` | Python log level; application logs are structured and metadata-only. |
| `API_PORT`, `WEB_PORT` | Host ports for local Compose. |
| `CORS_ORIGINS` | Comma-separated explicit browser origins; wildcard is rejected. The same-origin BFF means the dashboard normally does not need direct browser-to-API CORS. |
| `ADMIN_API_TOKEN` | Protects `/api/v1/*`; at least 32 characters in production. Shared by the Railway API and web services; never expose it as `NEXT_PUBLIC_*`. |
| `BACKEND_API_URL` | Server-only API origin used by the Next.js proxy. For Railway, use the API's private service origin and its listening port (or an HTTPS public origin if intentionally exposed). |
| `DATABASE_URL` | Async SQLAlchemy PostgreSQL URI. Railway Postgres is the default. Optional Supabase `postgresql://`/`postgres://` URIs are normalized for asyncpg, including `sslmode=require`. URL-encode special characters in credentials. |
| `DATABASE_POOL_SIZE` | Per-process SQLAlchemy pool size; default 5. Tune for the database connection limit and number of API/worker replicas. |
| `DATABASE_MAX_OVERFLOW` | Per-process overflow connections; default 0 to bound hosted connection use. |
| `DATABASE_POOL_TIMEOUT_SECONDS` | Maximum wait for a pooled connection; default 30 seconds. |
| `REDIS_URL` | Redis URL. Railway Redis is the default and is shared by API/worker; readiness also checks Redis. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Local Compose PostgreSQL settings; not needed when using Railway PostgreSQL. |

## Web session and provider variables

| Variable | Purpose |
|---|---|
| `DASHBOARD_ACCESS_PASSWORD` | Production dashboard login password. |
| `SESSION_SECRET` | Random value of at least 32 characters for the signed HTTP-only dashboard cookie. |
| `LLM_PRIMARY_PROVIDER` | `openai` or `ollama`; default OpenAI. |
| `LLM_FALLBACK_PROVIDER` | `openai`, `ollama`, or `none`; must differ from primary. |
| `LLM_FALLBACK_ENABLED` | Enable or disable fallback routing. |
| `LLM_REQUEST_TIMEOUT`, `LLM_MAX_RETRIES`, `LLM_RETRY_BACKOFF_SECONDS` | Bounded provider request/retry behavior. |
| `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_BASE_URL` | Optional OpenAI credentials, model, and compatible API endpoint. |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_API_KEY` | Optional OpenAI-compatible Ollama endpoint, model, and hosted endpoint key. |
| `DIAGNOSTIC_CONTENT_LOGGING` | Reserved setting; operational logging does not persist full source bodies, prompts, or responses. |

## Phase 2 research and worker variables

| Variable | Purpose |
|---|---|
| `WEB_SEARCH_PROVIDER` | `tavily` or `none`; manual/user-supplied research works without a search provider. |
| `TAVILY_API_KEY`, `TAVILY_REQUEST_TIMEOUT_SECONDS`, `TAVILY_MAX_RESULTS`, `TAVILY_CACHE_TTL_SECONDS` | Optional search credentials and bounded search settings. Provider pricing/limits apply. |
| `YOUTUBE_DATA_API_KEY`, `YOUTUBE_REQUEST_TIMEOUT_SECONDS`, `YOUTUBE_MAX_PAGES_PER_REFRESH`, `YOUTUBE_CACHE_TTL_SECONDS` | Optional YouTube Data API v3 public metadata connector. |
| `YOUTUBE_DATA_RETENTION_DAYS` | Stored public-video metadata retention, limited to 30 days. |
| `YOUTUBE_DAILY_QUOTA_LIMIT` | Optional local quota-unit cap; blank disables the application-side cap, not upstream limits. |
| `YOUTUBE_QUOTA_UNIT_COSTS_JSON` | Optional JSON map of operations to operator-configured quota units. |
| `DISCOVERY_MAX_QUERIES`, `DISCOVERY_MAX_SIGNALS`, `SOURCE_RETENTION_DAYS` | Bound research workload, result count, and source-excerpt retention. |
| `INTELLIGENCE_WORKER_ENABLED` | Enables the separate durable worker process. |
| `INTELLIGENCE_WORKER_POLL_SECONDS`, `INTELLIGENCE_WORKER_LEASE_SECONDS`, `INTELLIGENCE_MAX_ATTEMPTS` | Polling, job lease, and retry settings. |
| `INTELLIGENCE_MIN_RUN_INTERVAL_SECONDS` | Minimum interval for queued discovery runs. |
| `INTELLIGENCE_SCHEDULE_ENABLED` | Schedule claiming; disabled by default. Enable only when scheduled research is approved. |
| `META_API_ENABLED`, `META_ACCESS_TOKEN` | Reserved Meta connector; disabled unless eligible authorization/configuration is supplied. |
| `TIKTOK_RESEARCH_ENABLED`, `TIKTOK_RESEARCH_APPROVED`, `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET` | TikTok remains disabled until approved Research API access is confirmed. |
| `OPENAI_EMBEDDING_MODEL` | Optional semantic deduplication model; lexical matching works without embeddings. |

## Phase 3 research dossier variables

| Variable | Purpose |
|---|---|
| `OPENALEX_API_KEY` | Required to enable the OpenAlex scholarly catalog connector. |
| `SMITHSONIAN_API_KEY` | Required to enable the Smithsonian Open Access connector; item-level rights still need to be checked. |
| `RESEARCH_CONNECTOR_TIMEOUT_SECONDS` | Per-request connector timeout, bounded to 1–60 seconds (default 12). |
| `RESEARCH_RESULTS_PER_QUERY` | Per-query provider result limit, 1–10 (default 5). |
| `RESEARCH_MAX_QUERIES`, `RESEARCH_MAX_SOURCES`, `RESEARCH_MAX_EXTERNAL_REQUESTS` | Per-run caps for planned queries, collected sources, and external requests. |
| `RESEARCH_MAX_MODEL_CALLS`, `RESEARCH_MODEL_TOKEN_BUDGET`, `RESEARCH_MAX_AGENT_OUTPUT_TOKENS` | Per-dossier model call and reported token budgets. A dossier reads every configured source and uses the model unless it is started with an explicit choice. |

Phase 3 connector use is opt-in per dossier. Connector credentials stay server-side; provider billing and quotas are separate from these application limits. See [`PHASE_3_IMPLEMENTATION.md`](PHASE_3_IMPLEMENTATION.md) for collection boundaries, readiness gates, quote/provenance handling, and non-production scope.

## Phase 4 documentary-writing variables

| Variable | Purpose |
|---|---|
| `SCRIPT_DEFAULT_RUNTIME_MINUTES`, `SCRIPT_WORDS_PER_MINUTE` | Runtime and script word-allocation defaults. |
| `SCRIPT_MAX_RUNTIME_MINUTES`, `SCRIPT_MAX_CHAPTERS` | Server-side ceilings for project runtime and chapter count. |
| `SCRIPT_MAX_REVISION_ATTEMPTS` | Maximum new script/narrative versions per project. |
| `SCRIPT_MAX_MODEL_CALLS`, `SCRIPT_MODEL_OUTPUT_TOKEN_BUDGET`, `SCRIPT_MAX_OUTPUT_TOKENS` | Per-run model-call, aggregate reserved output-token, and per-agent output ceilings. |
| `SCRIPT_MAX_CONTEXT_CHARS` | Maximum bounded research context supplied to writing agents. |

Phase 4 projects require explicit model-processing consent; both the schema and Script Studio default it off. This setting controls whether the workflow may send bounded proposal/dossier context to the configured model provider. It does not replace provider account quota, billing, data-retention, or privacy terms. See [`PHASE_4_IMPLEMENTATION.md`](PHASE_4_IMPLEMENTATION.md) for checkpoints, approvals, versioning, and writing safeguards.

## Platform placement

- **Railway (default):** configure the API and worker with `DATABASE_URL`, pool settings, `REDIS_URL`, `ADMIN_API_TOKEN`, and approved provider variables. Configure the web service with `BACKEND_API_URL`, the matching token, `DASHBOARD_ACCESS_PASSWORD`, and `SESSION_SECRET`. See [`RAILWAY_DEPLOYMENT.md`](RAILWAY_DEPLOYMENT.md).
- **Supabase (optional database alternative):** only `DATABASE_URL` is needed; this app does not use Supabase Auth/Data API/Storage keys. See [`SUPABASE_DEPLOYMENT.md`](SUPABASE_DEPLOYMENT.md).
- **Vercel (optional web alternative):** configure server-only `BACKEND_API_URL`, matching `ADMIN_API_TOKEN`, `DASHBOARD_ACCESS_PASSWORD`, and `SESSION_SECRET`. A Vercel-hosted web service needs an API origin reachable outside Railway's private network. See [`VERCEL_DEPLOYMENT.md`](VERCEL_DEPLOYMENT.md).

## Production and local development

In production set `ENVIRONMENT=production`, a random admin token of at least 32 characters, a strong dashboard password, and a random session secret of at least 32 characters. Keep all secrets in the hosting platforms' secret/environment UI, never in Git, frontend `NEXT_PUBLIC_*` variables, build arguments, or logs. Generate secrets with a password manager or `openssl rand -hex 32`; do not paste secrets into chat.

The local Compose stack uses local PostgreSQL and Redis. The default hosted plan uses Railway PostgreSQL and Redis; `.env.example` contains development values only. See [`DEPLOYMENT_GUIDE.md`](DEPLOYMENT_GUIDE.md) for deploy order and smoke tests.

## Docker-specific Ollama endpoint

Inside containers, `localhost` is the container itself. To use Ollama on the host, configure a host-reachable endpoint such as `http://host.docker.internal:11434/v1` and ensure the daemon listens on a reachable interface. Compose does not start Ollama, use GPU resources, or download models.
