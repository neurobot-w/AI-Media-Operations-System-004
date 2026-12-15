# Phase 9 — Autonomous Publishing, Official Platform Integrations, Account
# Authorization, Scheduling, Distribution, Upload Monitoring and Publication
# Management

> Status: **implemented and tested** with mocked platform responses; live
> OAuth/upload paths are implemented but **not authorized with real
> credentials** in this environment (see the honesty ledger). Branch:
> `arena/7f5b1935-ai-media-operations-system-001` — committed and pushed
> without merging, per instruction. Phase 10 was **not** started.

## What Phase 9 adds

A publishing department that operates only on **human-approved Phase 7/8
deliverables**: it connects official platform accounts (OAuth, encrypted
tokens), packages content against verified per-platform limits, runs a
LangGraph preparation pipeline (compliance → packaging → approval gate →
queue), schedules in UTC with IANA display, executes uploads through a
durable leased worker, and monitors the 16-state publication machine until
the platform confirms — never marking anything published early.

```
Approved Phase 7 film / approved Phase 8 clip
        │
        ▼
┌─ Package preparation (Distribution Director) ──────────────────────────┐
│ disclosures (AI/kids/commercial) + rights + per-platform metadata      │
└────────────────────────────────────────────────────────────────────────┘
        │  plan(distribution strategy, target accounts)
        ▼
   DRAFT publication ── human approval ──► APPROVED
        │
        ▼
┌─ LangGraph pipeline (4 nodes, StateGraph) ─────────────────────────────┐
│ compliance → packaging → approval_gate → enqueue                       │
│ (blocked/qualified states stop here — nothing auto-publishes)           │
└────────────────────────────────────────────────────────────────────────┘
        │ immediate → UPLOAD_QUEUED │ scheduled → SCHEDULED_IN_NEURO (UTC)
        ▼
┌─ Publishing worker (lease, global pause, retry backoff) ───────────────┐
│ YouTube resumable insert │ Instagram container flow │ TikTok init/FILE │
│ duplicate guard: remote_id ⇒ reconcile, never re-upload                │
└────────────────────────────────────────────────────────────────────────┘
        │
        ▼
UPLOADED_TO_PLATFORM → PLATFORM_PROCESSING → PUBLISHED (remote URL recorded)
        or FAILED / REQUIRES_MANUAL_ACTION (classified, audited, notified)
```

## The 16-state machine

| From \ To | allowed targets |
|---|---|
| DRAFT | READY_FOR_REVIEW, **APPROVED**, BLOCKED, CANCELLED |
| READY_FOR_REVIEW | APPROVED, REJECTED, BLOCKED, DRAFT, CANCELLED |
| BLOCKED | READY_FOR_REVIEW, DRAFT, CANCELLED |
| APPROVED | SCHEDULED_IN_NEURO, UPLOAD_QUEUED, CANCELLED, REJECTED |
| SCHEDULED_IN_NEURO | UPLOAD_QUEUED, APPROVED, CANCELLED, REJECTED, BLOCKED |
| UPLOAD_QUEUED | UPLOADING, **PLATFORM_PROCESSING** (reconcile), CANCELLED, BLOCKED, FAILED |
| UPLOADING | UPLOADED_TO_PLATFORM, PLATFORM_PROCESSING, AWAITING_CREATOR_COMPLETION, SCHEDULED_BY_PLATFORM, PUBLISHED, FAILED, REQUIRES_MANUAL_ACTION, **UPLOAD_QUEUED** (retry) |
| UPLOADED_TO_PLATFORM | PLATFORM_PROCESSING, PUBLISHED, SCHEDULED_BY_PLATFORM, FAILED, AWAITING_CREATOR_COMPLETION |
| PLATFORM_PROCESSING | PUBLISHED, FAILED, SCHEDULED_BY_PLATFORM, REQUIRES_MANUAL_ACTION, AWAITING_CREATOR_COMPLETION |
| AWAITING_CREATOR_COMPLETION | PUBLISHED, FAILED, CANCELLED, REQUIRES_MANUAL_ACTION |
| SCHEDULED_BY_PLATFORM | PUBLISHED, PLATFORM_PROCESSING, FAILED, CANCELLED |
| PUBLISHED / REJECTED / CANCELLED | (terminal) |
| FAILED | UPLOAD_QUEUED, PLATFORM_PROCESSING, REQUIRES_MANUAL_ACTION, CANCELLED, REJECTED |
| REQUIRES_MANUAL_ACTION | READY_FOR_REVIEW, UPLOAD_QUEUED, CANCELLED |

Every transition writes `publication_state_history` (from, to, reason, actor,
timestamp). Attempts are recorded per execution in `publication_attempts`.

**State meanings** — `SCHEDULED_IN_NEURO` = our durable scheduler owns the
time (stored UTC, displayed in the account timezone, default
`Africa/Nairobi`). `SCHEDULED_BY_PLATFORM` = the platform's native scheduler
owns it (YouTube `status.publishAt` with `privacyStatus=private`).
`AWAITING_CREATOR_COMPLETION` = TikTok upload-to-inbox flow where the creator
finishes in the TikTok app.

## Schema (Alembic `f5cc563c0c0f`, 13 tables)

`publishing_accounts`, `oauth_sessions`, `publishing_packages`,
`publications`, `publication_attempts`, `publication_state_history`,
`upload_sessions`, `publishing_settings`, `publishing_notifications`,
`publishing_events`, `publishing_platform_profiles`, `api_usage_records`,
`publishing_webhook_events` (see `app/models/publishing.py`).

The migration seeds three `publishing_platform_profiles` rows
(`last_verified = 2026-12-10`) carrying the specs below. `alembic check`
reports no drift (exit 0); downgrade/upgrade cycle verified.

## Platform specifications (source URL + verified date)

All verified **2026-12-10/11** against official documentation:

| Platform | Flow | Key limits / fields | Source |
|---|---|---|---|
| YouTube | resumable `videos.insert` (POST → Location → PUT chunks, 308 resume) | title ≤100 chars, description ≤5000 bytes, tags ≤500, `categoryId` required, explicit `status.privacyStatus` on every insert (**default `private`**), `publishAt` RFC3339 requires `private`, `selfDeclaredMadeForKids`, **`status.containsSyntheticMedia`**, quota 100 inserts/day (granular bucket) | [videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert), [revision history](https://developers.google.com/youtube/v3/docs/videos/insert/revision_history) |
| Instagram (Instagram Login) | `POST /{ig}/media` → poll `status_code` → `POST /{ig}/media_publish` | scopes `instagram_business_basic` + `instagram_business_content_publish`; caption ≤2200, ≤30 hashtags, ≤20 mentions; **100 API posts / rolling 24 h** at publish; poll ≤1/min, 5 min max; PPA blocks publishing; secure temporary asset URL required for Meta fetch | [Content publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing/) |
| TikTok (Content Posting API) | direct-post `POST /v2/post/publish/video/init/` (`video.publish`) vs upload-to-inbox (`video.upload` → `AWAITING_CREATOR_COMPLETION`) | title ≤2200 UTF-16 runes, `privacy_level` must match `creator_info/query` options, FILE_UPLOAD chunking (PULL_FROM_URL needs verified domain), **`is_aigc`**, init 6/min, creator-info 20/min, status 30/min, unaudited clients private-only (`unaudited_client_can_only_post_to_private_accounts`) + 5 users/day | [Direct post reference](https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post), [Login Kit](https://developers.tiktok.com/docs/en/login-kit-overview) |

Unverified-YouTube-project private-only rule: official docs (updated
2026-09-14) still state uploads are restricted to `private` for projects
created after 2020-07-28; a December 2026 blog post claims the rule was
removed on Nov 2. **The official docs win** — our default is `private`
regardless, which is safe under both readings.

## Security model

- **Official OAuth only.** Google `youtube.upload` (narrowest upload scope),
  `access_type=offline&prompt=consent`; Instagram Login scopes
  `instagram_business_basic` + `instagram_business_content_publish` (never
  mixed with Facebook Login); TikTok `user.info.basic,video.publish,video.upload`.
  State: `secrets.token_urlsafe(32)`, 10-minute TTL, **single-use**
  (`used_at` burned on first use; replay → `oauth_state_replayed`), redirect
  URI exact-match, optional PKCE verifier stored on the session row.
- **Tokens encrypted at rest** with Fernet (`TokenCipher`); the key comes from
  `PUBLISHING_TOKEN_ENCRYPTION_KEY` and is **required in production**
  (startup `ValueError` otherwise; development falls back to a key derived
  from the admin token with a warning). Tokens never appear in API responses,
  logs, URLs, or the frontend — account endpoints return status projections
  only (tested).
- **Revocation**: disconnect revokes where the provider supports it (Google
  revoke endpoint) and always destroys the stored ciphertext; status becomes
  `revoked`.
- **Multi-account per platform** with unique `(platform, platform_account_id)`,
  default-account flag, and **explicit account selection per publication**
  (targets carry `account_id`; no implicit "first account").
- **Admin guard**: all `/api/v1/publishing/*` routes sit behind the existing
  `X-Admin-Token` middleware except three platform-facing paths, each
  protected by its own credential: OAuth callback (single-use state), webhooks
  (HMAC-SHA256 over raw body, platform-bound, constant-time compare), signed
  media URLs (HMAC + expiry, per-storage-key).
- **Webhook signature**: `x-signature: sha256=<hex>` (or bare hex) computed as
  `HMAC(secret, platform + ":" + body)`; verification failure → 401.

## Automation modes (per account; global switches)

- `manual` — nothing queues without explicit human clicks (default).
- `approval` — scheduling allowed after package + publication approval;
  execution still waits for the human approval recorded on the publication.
- `automated` — **disabled by default** (`automation_enabled=false` on both
  the account and the global settings row); only controls *when* an
  already-approved job may execute. It never bypasses QA/rights/disclosure/
  approval gates, never flips `private` → `public`, and honours the global
  pause (`publishing_settings.global_pause` stops new claims).
- Frequency guard: per-account `max_per_day` and global
  `PUBLISHING_MAX_PUBLICATIONS_PER_DAY` are checked before queueing
  (429 `frequency_limit_reached`).

## Deterministic scheduling

- Storage: naive UTC datetimes (`scheduled_at`, `available_at`).
- Display: IANA timezone per publication (default `Africa/Nairobi`),
  converted with `zoneinfo` (DST-aware), `timezone` column stores the choice.
- Conflict guard: same account within ±15 minutes → 409 `schedule_conflict`.
- Past times → 400 `schedule_in_past`. The worker claims due rows
  (`SCHEDULED_IN_NEURO` + `available_at <= now`) — no in-memory timers.

## Endpoints (`/api/v1/publishing`, 38 routes)

- Dashboard: `GET /dashboard`, `GET /metrics`
- Content/packages: `GET /content`, `POST /content/prepare`,
  `GET|POST /packages…`, `PATCH /packages/{id}/disclosures|rights|metadata`,
  `POST /packages/{id}/approve|reject|plan`
- Publications: `GET /publications`, `GET /publications/{id}` (history +
  attempts), `POST …/approve|publish|cancel|retry`, `PUT …/schedule`
- Calendar/queue/history: `GET /calendar`, `GET /queue`, `GET /history`
- Platforms: `GET /platforms`, `GET /platforms/limits/{account_id}`,
  `GET /platforms/{platform}/validate`
- Accounts/OAuth: `GET /accounts`, `POST /accounts/connect`,
  `POST /accounts/{id}/test|disconnect`, `PATCH /accounts/{id}`,
  `GET /oauth/{platform}/start` (302 to provider),
  `GET /oauth/{platform}/callback` (state-protected)
- Settings/automation: `GET|PATCH /settings`
- Notifications: `GET /notifications`, `POST /notifications/{id}/read`
- Platform ingress: `POST /webhooks/{platform}` (HMAC),
  `GET /media` (signed, expiring)

## Worker

`PublishingWorkerLoop` (`app/services/publishing/worker.py`) mirrors the
Phase 7/8 worker pattern: poll → claim with `lease_until`/`worker_id` →
execute → monitor. One iteration = scheduler pass + one upload claim +
monitoring pass (≤10 due polls). Retries use exponential backoff
(`5 × attempts` seconds) up to `max_attempts`, then
`REQUIRES_MANUAL_ACTION`. **Duplicate prevention**: a publication with a
`remote_id` is never uploaded again — it transitions to
`PLATFORM_PROCESSING` for reconciliation (tested: provider publish call
count stays 0). The worker is **opt-in**
(`PUBLISHING_WORKER_ENABLED=false` by default).

## Frontend — Publishing & Distribution Studio

Nine screens under Intelligence → Publishing Studio
(`components/publishing-studio.tsx`, typed client
`lib/publishing-api.ts`): dashboard (real state counts only — no invented
metrics), Account Connection Center (connect navigates to the provider's own
domain; status/missing scopes/limits with source URLs and verification
dates), calendar (local-time column + timezone header), packaging studio
(disclosure decisions incl. made-for-kids and commercial confirmation,
rights status, JSON metadata editor with server-side validation issues,
strategy + target planning), approval center (approve & queue shows the real
pipeline gate result; schedule with local time; publication detail with
history/attempts/remote link), queue, history (platform links only after
confirmation), automation (pause, timezone, frequency, worker status),
notifications.

## Testing

- `apps/api/tests/test_publishing.py` — **22 tests**, all platform traffic
  mocked (fake provider objects; zero real posts): 15-step e2e
  (prepare → disclosures → approve → plan → approve → pipeline → worker
  upload → processing → PUBLISHED → remote id/URL → history → retry refused →
  dashboard → sources → history), token non-leakage, cipher roundtrip +
  production-key requirement, OAuth single-use/expiry, state-machine audit,
  metadata limits (YT/IG/TT incl. UTF-16), disclosure mapping, timezone
  roundtrip, schedule conflict/past, compliance blocking (unapproved,
  unresolved disclosure) and pass, webhook + media signature accept/reject,
  global pause, retry backoff, reconcile-not-reupload, duplicate plan 409,
  rejected content 409.
- `apps/api/tests/test_publishing_live.py` — live smoke gated by
  `PUBLISHING_LIVE_TESTS=true` (default: skipped; never posts).
- Web: `apps/web/tests/publishing-studio.test.tsx` (7 tests).
- Full gate (Phase 9): `./scripts/verify.sh` → exit 0
  (ruff, mypy 151 files, **117 API + 31 web tests**, Next build).
  Baseline before Phase 9 was 95 + 24 — zero regressions.

## Honesty ledger

| Area | Classification |
|---|---|
| Schema, state machine, scheduling, worker, pipeline, studio, tests | **implemented and live** (in this app) |
| YouTube/Instagram/TikTok upload + poll code paths | **implemented and mock-tested** — never executed against real platforms here |
| OAuth connect flows | **implemented, blocked-by-credentials** (no client IDs/secrets in this environment; `*_OAUTH_ENABLED=false`) |
| Webhook ingress | implemented; platform-side subscription requires credentials (partial) |
| Instagram disclosure field | **not available via API** — manual platform action required by design (warning in compliance) |
| Live integration tests | present but **disabled by default** (`PUBLISHING_LIVE_TESTS=false`) |
| Analytics/engagement metrics | **not implemented** (Phase 10 scope) |
| Token encryption in production | implemented; requires `PUBLISHING_TOKEN_ENCRYPTION_KEY` (blocked-by-credentials until configured) |

## Configuration

See `.env.example` → “Phase 9 — Publishing & Distribution”. Notable:
`PUBLISHING_WORKER_ENABLED` (default false), `PUBLISHING_TOKEN_ENCRYPTION_KEY`
(required in production), `PUBLISHING_PUBLIC_BASE_URL` (OAuth redirect base),
`YOUTUBE_*` / `INSTAGRAM_*` / `TIKTOK_OAUTH_ENABLED` (TikTok reuses the
Phase 2 `TIKTOK_CLIENT_KEY`/`SECRET`), `PUBLISHING_DEFAULT_TIMEZONE=
Africa/Nairobi`, `PUBLISHING_LIVE_TESTS=false`.
