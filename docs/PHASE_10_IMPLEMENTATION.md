# Phase 10 — Growth Intelligence & Performance Analytics

Date: 2026-12-11 · Status: implemented, tested (69 backend + 14 frontend tests), verified

## Research-backed platform capabilities

| Capability | Source | Notes |
| --- | --- | --- |
| YouTube Analytics v2 | `youtubeanalytics.googleapis.com/v2/reports` (scope `yt-analytics.readonly`) | Core metrics `views, engagedViews, estimatedMinutesWatched, averageViewDuration, averageViewPercentage, likes, comments, shares, subscribersGained, subscribersLost`. **Retention**: `dimensions=elapsedVideoTimeRatio` + `filters=video==<one id>` → 100-point curve (`audienceWatchRatio,relativeRetentionPerformance,startedWatching,stoppedWatching,totalSegmentImpressions`). Dates = Pacific midnight. Thumbnail reach is **Reporting API only** (`channel_reach_basic_a1`, 30-day backfill) → `unavailable` in real-time v2. |
| Instagram Insights (v26.0) | `graph.instagram.com` (scopes `instagram_business_basic`, `instagram_business_manage_insights`) | Account insights `/{ig-user-id}/insights?metric=…&period=day`; media insights per media id. **`impressions` deprecated** for media after 2024-07-02 (hard error after 2025-04-21) → not collected. Reels: `views, reach, likes, comments, shares, saved, total_interactions, ig_reels_avg_watch_time, ig_reels_video_view_total_time, reels_skip_rate` (skip rate added 2025-12-03). Empty dataset ≠ 0; delay ≤48 h; carousel children have no insights. |
| TikTok Display API | `open.tiktokapis.com/v2/video/query/` + `/v2/video/list/` (scope `video.list`) | `POST` body `{"filters":{"video_ids":[…]}}` ≤20 ids/request, cursor pagination on list. `create_time` Unix UTC. **Research API (`/v2/research/video/query/`) forbidden by NEURO policy — never requested.** |

Verified: `GET /analytics/platforms` returns **39 metrics + 10 capabilities** with
`source_url`/`last_verified=2026-12-11`; the route hard-codes
`research_api_forbidden: true` with the Research API source URL.

## Governance rules (implemented + enforced by tests)

1. **Missing ≠ zero** — providers raise unavailable (`no_rows_for_window`,
   `empty_dataset`) instead of returning 0; normalisation writes
   `missing_value` rows; `engagement_rate` without views →
   `denominator_unavailable`.
2. **Correlation ≠ causation** — diagnostics hypotheses carry
   `association_only`; creative patterns are labelled `association only`;
   `growth_strategy` outputs `no_guarantee`; reports use a 90-day baseline
   minimum age.
3. **No secret material in payloads** — API responses tested for absence of
   tokens/passwords/client secrets; providers never log tokens.
4. **Approval gates** — experiments require human approval (`approve` with
   `actor`, `start` blocked otherwise); learning lifecycle is
   append-only/versioned; feedback to other phases is approval-gated; console
   Start buttons only render in `approved` state.
5. **Data quality** — every skipped/unavailable/error sync reason is written
   as `AnalyticsDataQuality` with provider error classification
   (auth, rate_limit, quota, unsupported, permission, transport, invalid_data);
   snapshots carry `freshness_hours`; baselines publish only when
   `min_sample_met`.
6. **Reversibility** — recommendations/decisions are structured with
   `reversible`/`revert_action`; learnings can `reverse` back to
   `under_review`; no irreversible autonomous actions exist in the console.

## Endpoints (49 under `/api/v1/analytics`, admin-guarded)

- `POST /sync/run`, `GET /sync/runs[/{id}]` — collection; window validation,
  quota-aware provider backoff; raw immutable → quality rows.
- `GET /platforms` — catalog (seeds metric definitions idempotently).
- `GET /accounts`, `GET /accounts/{platform}/performance`, `/snapshots`.
- `GET /content`, `/content/{platform}/{ref}`, `/…/retention`, `/…/diagnose`.
- `GET|POST /diagnostics[/run]`, `/creative/features|capture|patterns|compute`.
- `GET|POST /baselines[/recompute]`.
- Experiments CRUD + `/{id}/submit|approve|reject|start|pause|complete|evaluate`.
- `POST /strategy/generate`, `GET /strategy/recommendations`,
  `POST /strategy/recommendations/{id}/decide`.
- Learnings `GET|POST`, `/{id}/patch-decision`, `/feedback/{phase}`,
  `/{id}/act`.
- Reports `GET|POST /reports[/generate|/{id}]` (8-section structure).
- Alerts `configs[/{id}/enabled]`, `history`, `evaluate`, `digest`.
- `GET /quality`, `/errors`, `/observations`.

Error contract: structured 400 `invalid_window|invalid_platform|invalid_body`,
409 `illegal_transition`, 502 upstream (typed `AnalyticsUpstreamError`).

## Services (`app/services/analytics/`)

- `providers/{youtube,instagram,tiktok}.py` — token resolution via
  publishing `ensure_fresh_token`; every request carries classification;
  transport exceptions wrapped (`classify_exception`).
- `collectors/sync.py` — bounded runs (`analytics_max_sync_content`), per-item
  quality records, skip-on-unavailable.
- `normalisation/engine.py` — missing≠zero, comparability groups, derived
  metrics, version stamp `analytics_normalisation_version`.
- `aggregation.py` — window rollups (content/account/snapshot) with freshness.
- `baselines/{stats,compute}.py` — percentile/median/CI/outliers (modified z),
  two-proportion z, Welch (via `erfc`), Pearson; maturity gate
  (`reporting_delay + min_age_hours`), `best_baseline_for` channel→platform.
- `diagnostics/engine.py` — ±15/±50 % bands, confidence scoring, association
  hypotheses, gated LLM restatement (numbers-only, failures swallowed).
- `audience/retention.py` — scene mapping (ratio bands → script chapters),
  drops per scene; Instagram/TikTok report unavailable honestly.
- `creative/features.py` + pattern computation with min-sample gate.
- `experiments/service.py`, `strategy/service.py`, `learning/service.py`,
  `reporting/service.py` (8 sections + provenance), `alerts/service.py`
  (cooldown, hour-bucket dedupe, digest grouping).
- `agents/nodes.py` — 9 workflow nodes (`analytics_collection` →
  `reporting_alerts`) building a compiled LangGraph workflow;
  `agent_context.py` supplies session/settings/token_resolver/provider_overrides.
- `worker.py` — default-off `analytics_worker_enabled` loop: sync → baselines →
  alerts → digest (`analytics_daily_digest_hour`).

## Frontend

- `lib/analytics-api.ts` — typed client + `SNAPSHOT_WINDOWS`,
  `availabilityTone/classificationTone/formatMetric/formatPct`.
- `components/growth-intelligence-studio.tsx` — 11 screens (growth overview
  with window selector, platforms per-platform matrix, long-form, short-form,
  audience & retention with scene table, content library + baselines, creative
  intelligence, experimentation with approval gates, growth strategy with
  no-guarantee cards, learning center with lifecycle + gated patches, reports
  & alerts with 8-section viewer). Honest "—" for unavailable data;
  association-only labelling throughout.
- Wired into `intelligence-console.tsx` (nav `growth`, `sectionMeta`) and
  `app/intelligence/[section]/page.tsx` sections set.

## Tests

- Backend `pytest tests/test_analytics*.py` — 69 tests (187 API tests total):
  provider contract mocks (401/quota/429/unsupported/pagination/timeout),
  normalisation gates, diagnostics maths, experiment approval enforcement,
  recommendation rejection of causality, report 8-section validation,
  alert cooldown/dedupe, missing≠zero, secret leakage, API flows,
  full 9-node workflow.
- Frontend `cd apps/web && npx vitest run` — 45 tests (14 new): all eleven
  screens, window selector, platform separation, unavailable metrics,
  retention scene drops, approval gates in the UI, lifecycle + feedback
  patches, 8/8 report badge, console wiring.

## Configuration (`config.py`, mirrored in `.env.example`)

`analytics_worker_enabled=False`, `analytics_backfill_days=28`,
`analytics_snapshot_windows="24h,48h,7d,28d,90d,lifetime"`,
`analytics_min_sample_size=5`, `analytics_baseline_min_age_hours=24`,
`analytics_alert_cooldown_minutes=360`, `analytics_daily_digest_hour=8`,
`analytics_llm_interpretation_enabled=True`,
`analytics_normalisation_version="1.0.0"`,
`analytics_max_sync_content=100`, `analytics_page_size=50`.

## Migration

`002954cb0782_phase_10_growth_intelligence` (down `f5cc563c0c0f`) — 23
analytics tables; `alembic check` → 0. Metric definitions are seeded by code
(not migration) so provider catalogs stay editable.
