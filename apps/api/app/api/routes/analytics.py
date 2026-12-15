"""Phase 10 — Analytics & Growth Intelligence API (~45 endpoints).

All endpoints are admin-guarded by the default middleware (no exempt paths —
analytics never needs unauthenticated access). Responses use the standard
``{"data": ...}`` / error envelopes; tokens are never returned. Validation is
explicit: bad windows/designs/actions get structured 400/409 errors, list
endpoints are paginated with ``limit``/``offset``.
"""

from __future__ import annotations

from typing import Any, cast

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from app.core.config import Settings
from app.core.security import error_payload
from app.models.analytics import (
    AnalyticsAlertConfig,
    AnalyticsAlertHistory,
    AnalyticsApiError,
    AnalyticsBaseline,
    AnalyticsContentPerformance,
    AnalyticsCreativeFeature,
    AnalyticsCreativePattern,
    AnalyticsDataQuality,
    AnalyticsDiagnostic,
    AnalyticsExperiment,
    AnalyticsLearning,
    AnalyticsMetricDefinition,
    AnalyticsNormalisedObservation,
    AnalyticsPlatformCapability,
    AnalyticsRecommendation,
    AnalyticsReport,
    AnalyticsSyncRun,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])

VALID_WINDOWS = ("24h", "48h", "7d", "28d", "90d", "lifetime")
VALID_PLATFORMS = ("youtube", "instagram", "tiktok")


# ── envelope helpers (mirrors publishing) ─────────────────────────────────
def ok(payload: Any, code: int = 200) -> Response:
    return Response(
        content=_json({"data": payload}),
        status_code=code,
        media_type="application/json",
    )


def fail(request: Request, code: str, message: str, status: int = 400) -> Response:
    return Response(
        content=_json(error_payload(request, code=code, message=message)),
        status_code=status,
        media_type="application/json",
    )


def _json(payload: Any) -> str:
    import json

    return json.dumps(payload, default=str)


def _db(request: Request):
    return request.app.state.database


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


async def _actor(request: Request) -> str:
    return request.headers.get("x-actor", "console-user")


async def _body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001 — empty/invalid body
        return {}
    return data if isinstance(data, dict) else {}


def _paginate(data: dict[str, Any], default_limit: int = 50) -> tuple[int, int]:
    try:
        limit = max(1, min(int(data.get("limit", default_limit)), 200))
    except (TypeError, ValueError):
        limit = default_limit
    try:
        offset = max(0, int(data.get("offset", 0)))
    except (TypeError, ValueError):
        offset = 0
    return limit, offset


def _window_or_fail(request: Request, window: str) -> Response | None:
    if window not in VALID_WINDOWS:
        return fail(
            request,
            "invalid_window",
            f"window must be one of {', '.join(VALID_WINDOWS)}",
        )
    return None


def _platform_or_fail(request: Request, platform: str) -> Response | None:
    if platform not in VALID_PLATFORMS:
        return fail(
            request,
            "invalid_platform",
            f"platform must be one of {', '.join(VALID_PLATFORMS)}",
        )
    return None


# ── sync ─────────────────────────────────────────────────────────────────
@router.post("/sync/run")
async def trigger_sync(request: Request) -> Response:
    data = await _body(request)
    platform = str(data.get("platform", ""))
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    from app.services.analytics.collectors.sync import AnalyticsCollector

    async with _db(request).session_factory() as session:
        collector = AnalyticsCollector(session, _settings(request))
        run = await collector.run_sync(
            platform,
            account_ref=data.get("account_ref"),
            trigger="manual",
            backfill=bool(data.get("backfill")),
            content_refs=data.get("content_refs"),
        )
        return ok(_run_projection(run), 201)


@router.get("/sync/runs")
async def list_sync_runs(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsSyncRun).order_by(AnalyticsSyncRun.started_at.desc())
    if params.get("platform"):
        stmt = stmt.where(AnalyticsSyncRun.platform == params["platform"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok({"items": [_run_projection(r) for r in rows], "limit": limit, "offset": offset})


@router.get("/sync/runs/{run_id}")
async def get_sync_run(request: Request, run_id: str) -> Response:
    async with _db(request).session_factory() as session:
        row = (
            (await session.execute(select(AnalyticsSyncRun).where(AnalyticsSyncRun.id == run_id)))
            .scalars()
            .first()
        )
        if row is None:
            return fail(request, "not_found", "sync run not found", 404)
        return ok(_run_projection(row))


def _run_projection(run: AnalyticsSyncRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "platform": run.platform,
        "account_ref": run.account_ref,
        "status": run.status,
        "trigger": run.trigger,
        "window_start": run.window_start,
        "window_end": run.window_end,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "items_collected": run.items_collected,
        "items_normalised": run.items_normalised,
        "items_skipped": run.items_skipped,
        "warnings": run.warnings,
        "error_summary": run.error_summary,
    }


# ── platforms & metric governance ────────────────────────────────────────
@router.get("/platforms")
async def list_platforms(request: Request) -> Response:
    from app.services.analytics.metrics.registry import seed_metric_definitions

    async with _db(request).session_factory() as session:
        await seed_metric_definitions(session)
        metrics = (
            (
                await session.execute(
                    select(AnalyticsMetricDefinition).order_by(
                        AnalyticsMetricDefinition.platform,
                        AnalyticsMetricDefinition.metric_key,
                    )
                )
            )
            .scalars()
            .all()
        )
        capabilities = (await session.execute(select(AnalyticsPlatformCapability))).scalars().all()
        return ok(
            {
                "platforms": list(VALID_PLATFORMS),
                "metrics": [_metric_projection(m) for m in metrics],
                "capabilities": [
                    {
                        "platform": c.platform,
                        "capability_key": c.capability_key,
                        "supported": c.supported,
                        "detail": c.detail,
                        "source_url": c.source_url,
                        "last_verified": c.last_verified,
                        "constraints": c.constraints,
                    }
                    for c in capabilities
                ],
                "research_api_forbidden": True,
            }
        )


def _metric_projection(m: AnalyticsMetricDefinition) -> dict[str, Any]:
    return {
        "metric_key": m.metric_key,
        "platform": m.platform,
        "category": m.category,
        "unit": m.unit,
        "display_name": m.display_name,
        "description": m.description,
        "source_url": m.source_url,
        "last_verified": m.last_verified,
        "availability": m.availability,
        "reporting_delay_hours": m.reporting_delay_hours,
        "derivation": m.derivation,
        "notes": m.notes,
    }


@router.get("/accounts")
async def list_accounts(request: Request) -> Response:
    """Connected platform accounts (Phase 9) — projections only, no tokens."""
    from app.models.publishing import PublishingAccount

    async with _db(request).session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(PublishingAccount).order_by(PublishingAccount.created_at)
                )
            )
            .scalars()
            .all()
        )
        return ok(
            {
                "items": [
                    {
                        "id": str(r.id),
                        "platform": r.platform,
                        "display_name": r.display_name,
                        "status": r.status,
                        "connected": r.status == "connected",
                    }
                    for r in rows
                ]
            }
        )


@router.get("/accounts/{platform}/performance")
async def account_performance(request: Request, platform: str) -> Response:
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    window = request.query_params.get("window", "7d")
    bad = _window_or_fail(request, window)
    if bad:
        return bad
    from app.models.analytics import AnalyticsAccountPerformance

    async with _db(request).session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(AnalyticsAccountPerformance)
                    .where(
                        AnalyticsAccountPerformance.platform == platform,
                        AnalyticsAccountPerformance.window_label == window,
                    )
                    .order_by(AnalyticsAccountPerformance.updated_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return ok(
            {
                "items": [
                    {
                        "account_ref": r.account_ref,
                        "window": r.window_label,
                        "followers": r.followers,
                        "views": r.views,
                        "metrics": r.metrics,
                        "quality_warnings": r.quality_warnings,
                        "updated_at": r.updated_at,
                    }
                    for r in rows
                ]
            }
        )


@router.get("/accounts/{platform}/snapshots")
async def account_snapshots(request: Request, platform: str) -> Response:
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    from app.models.analytics import AnalyticsSnapshot

    async with _db(request).session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(AnalyticsSnapshot)
                    .where(AnalyticsSnapshot.platform == platform)
                    .order_by(AnalyticsSnapshot.collected_at.desc())
                    .limit(50)
                )
            )
            .scalars()
            .all()
        )
        return ok(
            {
                "items": [
                    {
                        "account_ref": r.account_ref,
                        "window": r.window_label,
                        "window_start": r.window_start,
                        "window_end": r.window_end,
                        "payload": r.payload,
                        "freshness_hours": r.freshness_hours,
                        "quality_warnings": r.quality_warnings,
                        "collected_at": r.collected_at,
                    }
                    for r in rows
                ]
            }
        )


# ── content ──────────────────────────────────────────────────────────────
@router.get("/content")
async def list_content(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    window = params.get("window", "7d")
    bad = _window_or_fail(request, window)
    if bad:
        return bad
    stmt = select(AnalyticsContentPerformance).where(
        AnalyticsContentPerformance.window_label == window
    )
    if params.get("platform"):
        bad = _platform_or_fail(request, params["platform"])
        if bad:
            return bad
        stmt = stmt.where(AnalyticsContentPerformance.platform == params["platform"])
    sort = params.get("sort", "views")
    sort_col = {
        "views": AnalyticsContentPerformance.views,
        "engagement_rate": AnalyticsContentPerformance.engagement_rate,
    }.get(sort, AnalyticsContentPerformance.views)
    stmt = stmt.order_by(sort_col.desc().nullslast())
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [_content_projection(r) for r in rows],
                "limit": limit,
                "offset": offset,
                "sort": sort,
            }
        )


def _content_projection(r: Any) -> dict[str, Any]:
    return {
        "platform": r.platform,
        "content_ref": r.content_ref,
        "account_ref": r.account_ref,
        "window": r.window_label,
        "views": r.views,
        "engagement": r.engagement,
        "engagement_rate": r.engagement_rate,
        "metrics": r.metrics,
        "quality_warnings": r.quality_warnings,
        "updated_at": r.updated_at,
    }


@router.get("/content/{platform}/{content_ref}")
async def content_detail(request: Request, platform: str, content_ref: str) -> Response:
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    async with _db(request).session_factory() as session:
        perf = (
            (
                await session.execute(
                    select(AnalyticsContentPerformance).where(
                        AnalyticsContentPerformance.platform == platform,
                        AnalyticsContentPerformance.content_ref == content_ref,
                    )
                )
            )
            .scalars()
            .first()
        )
        features = (
            (
                await session.execute(
                    select(AnalyticsCreativeFeature).where(
                        AnalyticsCreativeFeature.platform == platform,
                        AnalyticsCreativeFeature.content_ref == content_ref,
                    )
                )
            )
            .scalars()
            .all()
        )
        diagnostics = (
            (
                await session.execute(
                    select(AnalyticsDiagnostic)
                    .where(
                        AnalyticsDiagnostic.platform == platform,
                        AnalyticsDiagnostic.target_ref == content_ref,
                    )
                    .order_by(AnalyticsDiagnostic.created_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        return ok(
            {
                "performance": _content_projection(perf) if perf else None,
                "features": [
                    {
                        "feature_key": f.feature_key,
                        "feature_value": f.feature_value,
                        "source": f.source,
                        "captured_at": f.captured_at,
                    }
                    for f in features
                ],
                "diagnostics": [_diagnostic_projection(d) for d in diagnostics],
            }
        )


@router.get("/content/{platform}/{content_ref}/retention")
async def content_retention(request: Request, platform: str, content_ref: str) -> Response:
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    from app.services.analytics.audience.retention import (
        map_retention_to_scenes,
    )

    async with _db(request).session_factory() as session:
        mapping = await map_retention_to_scenes(session, platform=platform, content_ref=content_ref)
        return ok(mapping)


@router.post("/content/{platform}/{content_ref}/diagnose")
async def diagnose_content(request: Request, platform: str, content_ref: str) -> Response:
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    data = await _body(request)
    metric_keys = data.get("metric_keys") or ["views"]
    if not isinstance(metric_keys, list) or not metric_keys:
        return fail(request, "invalid_metrics", "metric_keys must be a non-empty list")
    window = str(data.get("window", "7d"))
    from app.services.analytics.diagnostics.engine import (
        diagnose_content_batch,
    )

    async with _db(request).session_factory() as session:
        diagnostics = await diagnose_content_batch(
            session,
            settings=_settings(request),
            platform=platform,
            content_refs=[content_ref],
            metric_keys=[str(m) for m in metric_keys],
            account_ref=data.get("account_ref"),
            window_label=window,
        )
        return ok(
            {"items": [_diagnostic_projection(d) for d in diagnostics]},
            201,
        )


# ── diagnostics ──────────────────────────────────────────────────────────
def _diagnostic_projection(d: AnalyticsDiagnostic) -> dict[str, Any]:
    return {
        "id": d.id,
        "target_type": d.target_type,
        "target_ref": d.target_ref,
        "platform": d.platform,
        "metric_key": d.metric_key,
        "observed_value": d.observed_value,
        "baseline_median": d.baseline_median,
        "delta_pct": d.delta_pct,
        "classification": d.classification,
        "confidence": d.confidence,
        "hypotheses": d.hypotheses,
        "evidence": d.evidence,
        "agent_version": d.agent_version,
        "created_at": d.created_at,
    }


@router.get("/diagnostics")
async def list_diagnostics(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsDiagnostic).order_by(AnalyticsDiagnostic.created_at.desc())
    if params.get("platform"):
        stmt = stmt.where(AnalyticsDiagnostic.platform == params["platform"])
    if params.get("target_ref"):
        stmt = stmt.where(AnalyticsDiagnostic.target_ref == params["target_ref"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {"items": [_diagnostic_projection(r) for r in rows], "limit": limit, "offset": offset}
        )


@router.post("/diagnostics/run")
async def run_account_diagnostics(request: Request) -> Response:
    data = await _body(request)
    platform = str(data.get("platform", ""))
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    content_refs = data.get("content_refs") or []
    metric_keys = data.get("metric_keys") or ["views"]
    if not isinstance(content_refs, list) or not isinstance(metric_keys, list):
        return fail(
            request,
            "invalid_body",
            "content_refs and metric_keys must be lists",
        )
    from app.services.analytics.diagnostics.engine import (
        diagnose_content_batch,
    )

    async with _db(request).session_factory() as session:
        diagnostics = await diagnose_content_batch(
            session,
            settings=_settings(request),
            platform=platform,
            content_refs=[str(c) for c in content_refs],
            metric_keys=[str(m) for m in metric_keys],
            account_ref=data.get("account_ref"),
            window_label=str(data.get("window", "7d")),
        )
        return ok(
            {"items": [_diagnostic_projection(d) for d in diagnostics]},
            201,
        )


# ── creative intelligence ────────────────────────────────────────────────
@router.get("/creative/features")
async def list_creative_features(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsCreativeFeature).order_by(AnalyticsCreativeFeature.captured_at.desc())
    if params.get("platform"):
        stmt = stmt.where(AnalyticsCreativeFeature.platform == params["platform"])
    if params.get("content_ref"):
        stmt = stmt.where(AnalyticsCreativeFeature.content_ref == params["content_ref"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [
                    {
                        "platform": r.platform,
                        "content_ref": r.content_ref,
                        "feature_key": r.feature_key,
                        "feature_value": r.feature_value,
                        "source": r.source,
                        "captured_at": r.captured_at,
                    }
                    for r in rows
                ],
                "limit": limit,
                "offset": offset,
            }
        )


@router.post("/creative/capture")
async def capture_creative_features(request: Request) -> Response:
    data = await _body(request)
    platform = str(data.get("platform", ""))
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    from app.services.analytics.collectors.sync import AnalyticsCollector
    from app.services.analytics.creative.features import capture_features

    async with _db(request).session_factory() as session:
        collector = AnalyticsCollector(session, _settings(request))
        try:
            token = await collector._resolve_token(platform, None)  # noqa: SLF001
            provider = collector._provider(platform, token)  # noqa: SLF001
            contents = await provider.list_content(token, limit=100)
        except Exception as exc:  # noqa: BLE001 — honest error envelope
            return fail(
                request,
                "collection_failed",
                f"could not enumerate content: {exc}",
                502,
            )
        changed = await capture_features(session, platform=platform, contents=contents)
        return ok({"captured": changed, "contents": len(contents)}, 201)


@router.get("/creative/patterns")
async def list_creative_patterns(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsCreativePattern).order_by(AnalyticsCreativePattern.computed_at.desc())
    if params.get("platform"):
        stmt = stmt.where(AnalyticsCreativePattern.platform == params["platform"])
    if params.get("metric_key"):
        stmt = stmt.where(AnalyticsCreativePattern.metric_key == params["metric_key"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [_pattern_projection(r) for r in rows],
                "limit": limit,
                "offset": offset,
                "causality_note": ("All patterns are associations, never proven causes."),
            }
        )


def _pattern_projection(p: AnalyticsCreativePattern) -> dict[str, Any]:
    return {
        "id": p.id,
        "platform": p.platform,
        "pattern_key": p.pattern_key,
        "feature_key": p.feature_key,
        "feature_value": p.feature_value,
        "direction": p.direction,
        "metric_key": p.metric_key,
        "delta_pct": p.delta_pct,
        "sample_size": p.sample_size,
        "min_sample": p.min_sample,
        "min_sample_met": p.min_sample_met,
        "association_only": p.association_only,
        "evidence": p.evidence,
        "computed_at": p.computed_at,
    }


@router.post("/creative/patterns/compute")
async def compute_patterns(request: Request) -> Response:
    data = await _body(request)
    platform = str(data.get("platform", ""))
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    from app.services.analytics.creative.features import compute_patterns

    async with _db(request).session_factory() as session:
        patterns = await compute_patterns(
            session,
            platform=platform,
            metric_key=str(data.get("metric_key", "engagement_rate_percent")),
            settings=_settings(request),
        )
        return ok({"items": [_pattern_projection(p) for p in patterns]}, 201)


# ── baselines ────────────────────────────────────────────────────────────
@router.get("/baselines")
async def list_baselines(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsBaseline).order_by(AnalyticsBaseline.computed_at.desc())
    if params.get("platform"):
        stmt = stmt.where(AnalyticsBaseline.platform == params["platform"])
    if params.get("metric_key"):
        stmt = stmt.where(AnalyticsBaseline.metric_key == params["metric_key"])
    if params.get("scope"):
        stmt = stmt.where(AnalyticsBaseline.scope == params["scope"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {"items": [_baseline_projection(r) for r in rows], "limit": limit, "offset": offset}
        )


def _baseline_projection(b: AnalyticsBaseline) -> dict[str, Any]:
    return {
        "id": b.id,
        "scope": b.scope,
        "scope_value": b.scope_value,
        "platform": b.platform,
        "metric_key": b.metric_key,
        "window": b.window_label,
        "sample_size": b.sample_size,
        "min_sample": b.min_sample,
        "min_sample_met": b.min_sample_met,
        "median": b.median,
        "p25": b.p25,
        "p75": b.p75,
        "mean": b.mean,
        "stddev": b.stddev,
        "age_window_hours": b.age_window_hours,
        "normalisation_version": b.normalisation_version,
        "computed_at": b.computed_at,
    }


@router.post("/baselines/recompute")
async def recompute_baselines(request: Request) -> Response:
    data = await _body(request)
    platform = str(data.get("platform", ""))
    bad = _platform_or_fail(request, platform)
    if bad:
        return bad
    from app.services.analytics.baselines.compute import compute_baselines

    async with _db(request).session_factory() as session:
        rows = await compute_baselines(
            session,
            platform=platform,
            settings=_settings(request),
            window_label=str(data.get("window", "7d")),
            scope=str(data.get("scope", "platform")),
            scope_value=str(data.get("scope_value", "")),
        )
        return ok({"items": [_baseline_projection(r) for r in rows]}, 201)


# ── experiments ──────────────────────────────────────────────────────────
def _experiment_projection(e: AnalyticsExperiment) -> dict[str, Any]:
    return {
        "id": e.id,
        "name": e.name,
        "hypothesis": e.hypothesis,
        "objective": e.objective,
        "platform": e.platform,
        "design": e.design,
        "status": e.status,
        "variant_a": e.variant_a,
        "variant_b": e.variant_b,
        "measurement_plan": e.measurement_plan,
        "approval_actor": e.approval_actor,
        "approval_at": e.approval_at,
        "created_by": e.created_by,
        "created_at": e.created_at,
        "started_at": e.started_at,
        "ended_at": e.ended_at,
        "notes": e.notes,
        "interpretation_constraints": {
            "causal_claims_allowed": e.design == "controlled",
            "guarantees_allowed": False,
            "requires_approval_to_start": True,
        },
    }


@router.get("/experiments")
async def list_experiments(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsExperiment).order_by(AnalyticsExperiment.created_at.desc())
    if params.get("status"):
        stmt = stmt.where(AnalyticsExperiment.status == params["status"])
    if params.get("platform"):
        stmt = stmt.where(AnalyticsExperiment.platform == params["platform"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {"items": [_experiment_projection(r) for r in rows], "limit": limit, "offset": offset}
        )


@router.post("/experiments")
async def create_experiment(request: Request) -> Response:
    data = await _body(request)
    if not data.get("name") or not data.get("hypothesis"):
        return fail(request, "invalid_body", "name and hypothesis are required")
    design = str(data.get("design", "observational"))
    from app.services.analytics.experiments.service import create_experiment

    try:
        experiment = create_experiment(
            name=str(data["name"]),
            hypothesis=str(data["hypothesis"]),
            objective=str(data.get("objective", "")),
            design=design,
            platform=data.get("platform"),
            variant_a=data.get("variant_a"),
            variant_b=data.get("variant_b"),
            measurement_plan=data.get("measurement_plan"),
            created_by=await _actor(request),
        )
    except ValueError as exc:
        return fail(request, "invalid_design", str(exc))
    async with _db(request).session_factory() as session:
        session.add(experiment)
        await session.commit()
        return ok(_experiment_projection(experiment), 201)


async def _load_experiment(session: Any, experiment_id: str) -> AnalyticsExperiment | None:
    row: Any = (
        (
            await session.execute(
                select(AnalyticsExperiment).where(AnalyticsExperiment.id == experiment_id)
            )
        )
        .scalars()
        .first()
    )
    return cast(AnalyticsExperiment | None, row)


@router.get("/experiments/{experiment_id}")
async def get_experiment(request: Request, experiment_id: str) -> Response:
    from app.models.analytics import AnalyticsExperimentResult
    from app.services.analytics.experiments.service import (
        interpretation_constraints,
    )

    async with _db(request).session_factory() as session:
        experiment = await _load_experiment(session, experiment_id)
        if experiment is None:
            return fail(request, "not_found", "experiment not found", 404)
        results = (
            (
                await session.execute(
                    select(AnalyticsExperimentResult).where(
                        AnalyticsExperimentResult.experiment_id == experiment.id
                    )
                )
            )
            .scalars()
            .all()
        )
        payload = _experiment_projection(experiment)
        payload["results"] = [
            {
                "metric_key": r.metric_key,
                "variant": r.variant,
                "value": r.value,
                "sample_size": r.sample_size,
                "ci_low": r.ci_low,
                "ci_high": r.ci_high,
                "p_value": r.p_value,
                "significant": r.significant,
                "method": r.method,
                "evaluated_at": r.evaluated_at,
                "notes": r.notes,
            }
            for r in results
        ]
        payload["constraints"] = interpretation_constraints(experiment)
        return ok(payload)


def _transition_response(
    request: Request,
    session: Any,
    experiment: AnalyticsExperiment,
    fn: Any,
    *args: Any,
    **kwargs: Any,
) -> Response:
    from app.services.analytics.experiments.service import (
        ExperimentTransitionError,
    )

    try:
        fn(experiment, *args, **kwargs)
    except (ExperimentTransitionError, ValueError) as exc:
        return fail(request, "illegal_transition", str(exc), 409)
    session.add(experiment)
    return ok(_experiment_projection(experiment))


@router.post("/experiments/{experiment_id}/submit")
async def submit_experiment(request: Request, experiment_id: str) -> Response:
    from app.services.analytics.experiments.service import submit_for_approval

    async with _db(request).session_factory() as session:
        experiment = await _load_experiment(session, experiment_id)
        if experiment is None:
            return fail(request, "not_found", "experiment not found", 404)
        response = _transition_response(request, session, experiment, submit_for_approval)
        if response.status_code != 200:
            return response
        await session.commit()
        return response


@router.post("/experiments/{experiment_id}/approve")
async def approve_experiment(request: Request, experiment_id: str) -> Response:
    data = await _body(request)
    actor = str(data.get("actor", "")).strip() or await _actor(request)
    from app.services.analytics.experiments.service import approve

    async with _db(request).session_factory() as session:
        experiment = await _load_experiment(session, experiment_id)
        if experiment is None:
            return fail(request, "not_found", "experiment not found", 404)
        response = _transition_response(request, session, experiment, approve, actor=actor)
        if response.status_code != 200:
            return response
        await session.commit()
        return response


@router.post("/experiments/{experiment_id}/reject")
async def reject_experiment(request: Request, experiment_id: str) -> Response:
    data = await _body(request)
    actor = str(data.get("actor", "")).strip() or await _actor(request)
    from app.services.analytics.experiments.service import reject

    async with _db(request).session_factory() as session:
        experiment = await _load_experiment(session, experiment_id)
        if experiment is None:
            return fail(request, "not_found", "experiment not found", 404)
        response = _transition_response(
            request,
            session,
            experiment,
            reject,
            actor=actor,
            reason=str(data.get("reason", "")),
        )
        if response.status_code != 200:
            return response
        await session.commit()
        return response


@router.post("/experiments/{experiment_id}/start")
async def start_experiment(request: Request, experiment_id: str) -> Response:
    from app.services.analytics.experiments.service import start

    async with _db(request).session_factory() as session:
        experiment = await _load_experiment(session, experiment_id)
        if experiment is None:
            return fail(request, "not_found", "experiment not found", 404)
        response = _transition_response(request, session, experiment, start)
        if response.status_code != 200:
            return response
        await session.commit()
        return response


@router.post("/experiments/{experiment_id}/pause")
async def pause_experiment(request: Request, experiment_id: str) -> Response:
    from app.services.analytics.experiments.service import transition

    async with _db(request).session_factory() as session:
        experiment = await _load_experiment(session, experiment_id)
        if experiment is None:
            return fail(request, "not_found", "experiment not found", 404)
        response = _transition_response(request, session, experiment, transition, "paused")
        if response.status_code != 200:
            return response
        await session.commit()
        return response


@router.post("/experiments/{experiment_id}/complete")
async def complete_experiment(request: Request, experiment_id: str) -> Response:
    from app.services.analytics.experiments.service import transition

    async with _db(request).session_factory() as session:
        experiment = await _load_experiment(session, experiment_id)
        if experiment is None:
            return fail(request, "not_found", "experiment not found", 404)
        response = _transition_response(request, session, experiment, transition, "completed")
        if response.status_code != 200:
            return response
        await session.commit()
        return response


@router.post("/experiments/{experiment_id}/evaluate")
async def evaluate_experiment(request: Request, experiment_id: str) -> Response:
    data = await _body(request)
    metric_key = str(data.get("metric_key", ""))
    values_a = data.get("values_a")
    values_b = data.get("values_b")
    if not metric_key or not isinstance(values_a, list) or not isinstance(values_b, list):
        return fail(
            request,
            "invalid_body",
            "metric_key, values_a and values_b are required",
        )
    try:
        numbers_a = [float(v) for v in values_a]
        numbers_b = [float(v) for v in values_b]
    except (TypeError, ValueError):
        return fail(request, "invalid_values", "values must be numeric")
    if not numbers_a or not numbers_b:
        return fail(request, "invalid_values", "both variants need samples")
    from app.services.analytics.experiments.service import (
        ExperimentTransitionError,
        evaluate,
    )

    async with _db(request).session_factory() as session:
        experiment = await _load_experiment(session, experiment_id)
        if experiment is None:
            return fail(request, "not_found", "experiment not found", 404)
        try:
            rows = await evaluate(
                session,
                experiment,
                metric_key=metric_key,
                values_a=numbers_a,
                values_b=numbers_b,
                proportion=bool(data.get("proportion")),
            )
        except ExperimentTransitionError as exc:
            return fail(request, "illegal_transition", str(exc), 409)
        return ok(
            {
                "items": [
                    {
                        "variant": r.variant,
                        "value": r.value,
                        "sample_size": r.sample_size,
                        "ci_low": r.ci_low,
                        "ci_high": r.ci_high,
                        "p_value": r.p_value,
                        "significant": r.significant,
                        "method": r.method,
                        "notes": r.notes,
                    }
                    for r in rows
                ]
            },
            201,
        )


# ── strategy ─────────────────────────────────────────────────────────────
def _recommendation_projection(r: AnalyticsRecommendation) -> dict[str, Any]:
    return {
        "id": r.id,
        "objective": r.objective,
        "platform": r.platform,
        "recommendation": r.recommendation,
        "rationale": r.rationale,
        "risks": r.risks,
        "confidence": r.confidence,
        "measurement_plan": r.measurement_plan,
        "status": r.status,
        "source_agent": r.source_agent,
        "created_at": r.created_at,
        "decided_at": r.decided_at,
        "decided_by": r.decided_by,
        "no_guarantee": True,
    }


@router.get("/strategy/recommendations")
async def list_recommendations(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsRecommendation).order_by(AnalyticsRecommendation.created_at.desc())
    if params.get("status"):
        stmt = stmt.where(AnalyticsRecommendation.status == params["status"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [_recommendation_projection(r) for r in rows],
                "limit": limit,
                "offset": offset,
            }
        )


@router.post("/strategy/generate")
async def generate_recommendations(request: Request) -> Response:
    data = await _body(request)
    from app.services.analytics.strategy.service import (
        generate_recommendations,
    )

    async with _db(request).session_factory() as session:
        rows = await generate_recommendations(
            session,
            objective=data.get("objective"),
            min_abs_delta=float(data.get("min_abs_delta", 15.0)),
        )
        return ok({"items": [_recommendation_projection(r) for r in rows]}, 201)


@router.post("/strategy/recommendations/{recommendation_id}/decide")
async def decide_recommendation(request: Request, recommendation_id: str) -> Response:
    data = await _body(request)
    action = str(data.get("action", ""))
    actor = str(data.get("actor", "")).strip() or await _actor(request)
    from app.services.analytics.strategy.service import decide

    async with _db(request).session_factory() as session:
        row = (
            (
                await session.execute(
                    select(AnalyticsRecommendation).where(
                        AnalyticsRecommendation.id == recommendation_id
                    )
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            return fail(request, "not_found", "recommendation not found", 404)
        try:
            decide(row, action=action, actor=actor)
        except ValueError as exc:
            return fail(request, "invalid_decision", str(exc), 409)
        session.add(row)
        await session.commit()
        return ok(_recommendation_projection(row))


# ── learning ─────────────────────────────────────────────────────────────
def _learning_projection(item: AnalyticsLearning) -> dict[str, Any]:
    return {
        "id": item.id,
        "learning_key": item.learning_key,
        "version": item.version,
        "title": item.title,
        "statement": item.statement,
        "lifecycle_state": item.lifecycle_state,
        "evidence": item.evidence,
        "applies_to": item.applies_to,
        "parent_id": item.parent_id,
        "superseded_by": item.superseded_by,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


@router.get("/learning")
async def list_learnings(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsLearning).order_by(AnalyticsLearning.updated_at.desc())
    if params.get("state"):
        stmt = stmt.where(AnalyticsLearning.lifecycle_state == params["state"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [_learning_projection(r) for r in rows],
                "limit": limit,
                "offset": offset,
                "lifecycle_states": list(_lifecycle_states()),
            }
        )


def _lifecycle_states() -> tuple[str, ...]:
    from app.services.analytics.learning.service import LIFECYCLE_STATES

    return LIFECYCLE_STATES


@router.get("/learning/{learning_id}")
async def get_learning(request: Request, learning_id: str) -> Response:
    from app.services.analytics.learning.service import approvals_for

    async with _db(request).session_factory() as session:
        row = (
            (
                await session.execute(
                    select(AnalyticsLearning).where(AnalyticsLearning.id == learning_id)
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            return fail(request, "not_found", "learning not found", 404)
        approvals = await approvals_for(session, row.id)
        return ok(
            {
                **_learning_projection(row),
                "approvals": [
                    {
                        "action": a.action,
                        "actor": a.actor,
                        "reason": a.reason,
                        "version": a.version,
                        "payload": a.payload,
                        "created_at": a.created_at,
                    }
                    for a in approvals
                ],
            }
        )


@router.get("/learning/versions/{learning_key}")
async def learning_versions(request: Request, learning_key: str) -> Response:
    from app.services.analytics.learning.service import versions_for

    async with _db(request).session_factory() as session:
        rows = await versions_for(session, learning_key)
        return ok({"items": [_learning_projection(r) for r in rows]})


@router.post("/learning/propose")
async def propose_learning(request: Request) -> Response:
    data = await _body(request)
    required = ("learning_key", "title", "statement")
    missing = [k for k in required if not data.get(k)]
    if missing:
        return fail(request, "invalid_body", f"missing fields: {', '.join(missing)}")
    applies_to = data.get("applies_to") or []
    if not isinstance(applies_to, list):
        return fail(request, "invalid_body", "applies_to must be a list")
    from app.services.analytics.learning.service import propose

    async with _db(request).session_factory() as session:
        learning = await propose(
            session,
            learning_key=str(data["learning_key"]),
            title=str(data["title"]),
            statement=str(data["statement"]),
            evidence=list(data.get("evidence") or []),
            applies_to=[int(p) for p in applies_to],
            actor=await _actor(request),
        )
        return ok(_learning_projection(learning), 201)


@router.post("/learning/{learning_id}/act")
async def act_on_learning(request: Request, learning_id: str) -> Response:
    data = await _body(request)
    action = str(data.get("action", ""))
    actor = str(data.get("actor", "")).strip() or await _actor(request)
    from app.services.analytics.learning.service import (
        LearningTransitionError,
        act,
    )

    async with _db(request).session_factory() as session:
        row = (
            (
                await session.execute(
                    select(AnalyticsLearning).where(AnalyticsLearning.id == learning_id)
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            return fail(request, "not_found", "learning not found", 404)
        try:
            updated = await act(
                session,
                row,
                action,
                actor=actor,
                reason=str(data.get("reason", "")),
            )
        except LearningTransitionError as exc:
            return fail(request, "illegal_transition", str(exc), 409)
        return ok(_learning_projection(updated))


@router.get("/learning/feedback/{phase}")
async def learning_feedback(request: Request, phase: int) -> Response:
    from app.services.analytics.learning.service import (
        active_learnings_for_phase,
    )

    if phase not in (2, 4, 5, 6, 8, 9):
        return fail(
            request,
            "invalid_phase",
            "phase must be one of 2, 4, 5, 6, 8, 9",
        )
    async with _db(request).session_factory() as session:
        patches = await active_learnings_for_phase(session, phase)
        return ok({"items": patches})


@router.post("/learning/{learning_id}/patch-decision")
async def learning_patch_decision(request: Request, learning_id: str) -> Response:
    data = await _body(request)
    phase = data.get("phase")
    actor = str(data.get("actor", "")).strip() or await _actor(request)
    if not isinstance(phase, int) or "applied" not in data:
        return fail(request, "invalid_body", "phase (int) and applied (bool) required")
    from app.services.analytics.learning.service import record_patch_decision

    async with _db(request).session_factory() as session:
        row = (
            (
                await session.execute(
                    select(AnalyticsLearning).where(AnalyticsLearning.id == learning_id)
                )
            )
            .scalars()
            .first()
        )
        if row is None:
            return fail(request, "not_found", "learning not found", 404)
        approval = await record_patch_decision(
            session,
            row,
            phase=phase,
            actor=actor,
            applied=bool(data["applied"]),
            reason=str(data.get("reason", "")),
        )
        return ok(
            {
                "learning_id": row.id,
                "action": approval.action,
                "actor": approval.actor,
                "requires_approval": True,
                "reversible": True,
            },
            201,
        )


# ── reports ──────────────────────────────────────────────────────────────
def _report_projection(r: AnalyticsReport, *, full: bool = False) -> dict[str, Any]:
    payload = {
        "id": r.id,
        "title": r.title,
        "window": r.window_label,
        "window_start": r.window_start,
        "window_end": r.window_end,
        "generated_at": r.generated_at,
        "generated_by": r.generated_by,
        "section_count": len(r.sections or []),
        "section_keys": [s.get("key") for s in (r.sections or [])],
        "provenance": r.provenance,
    }
    if full:
        payload["sections"] = r.sections
    return payload


@router.post("/reports/generate")
async def generate_report(request: Request) -> Response:
    data = await _body(request)
    window = str(data.get("window", "7d"))
    bad = _window_or_fail(request, window)
    if bad:
        return bad
    from app.services.analytics.reporting.service import (
        generate_report,
        validate_report_sections,
    )

    async with _db(request).session_factory() as session:
        report = await generate_report(
            session,
            settings=_settings(request),
            window_label=window,
            title=data.get("title"),
        )
        payload = _report_projection(report, full=True)
        payload["sections_valid"] = validate_report_sections(report)
        return ok(payload, 201)


@router.get("/reports")
async def list_reports(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsReport).order_by(AnalyticsReport.generated_at.desc())
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {"items": [_report_projection(r) for r in rows], "limit": limit, "offset": offset}
        )


@router.get("/reports/{report_id}")
async def get_report(request: Request, report_id: str) -> Response:
    from app.services.analytics.reporting.service import (
        validate_report_sections,
    )

    async with _db(request).session_factory() as session:
        row = (
            (await session.execute(select(AnalyticsReport).where(AnalyticsReport.id == report_id)))
            .scalars()
            .first()
        )
        if row is None:
            return fail(request, "not_found", "report not found", 404)
        payload = _report_projection(row, full=True)
        payload["sections_valid"] = validate_report_sections(row)
        return ok(payload)


# ── alerts ───────────────────────────────────────────────────────────────
def _alert_config_projection(c: AnalyticsAlertConfig) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "metric_key": c.metric_key,
        "platform": c.platform,
        "account_ref": c.account_ref,
        "direction": c.direction,
        "threshold": c.threshold,
        "window": c.window_label,
        "cooldown_minutes": c.cooldown_minutes,
        "enabled": c.enabled,
        "last_fired_at": c.last_fired_at,
        "created_at": c.created_at,
    }


@router.get("/alerts/configs")
async def list_alert_configs(request: Request) -> Response:
    async with _db(request).session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(AnalyticsAlertConfig).order_by(AnalyticsAlertConfig.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return ok({"items": [_alert_config_projection(r) for r in rows]})


@router.post("/alerts/configs")
async def create_alert_config(request: Request) -> Response:
    data = await _body(request)
    required = ("name", "metric_key", "threshold")
    missing = [k for k in required if k not in data]
    if missing:
        return fail(request, "invalid_body", f"missing fields: {', '.join(missing)}")
    from app.services.analytics.alerts.service import create_config

    try:
        config = create_config(
            name=str(data["name"]),
            metric_key=str(data["metric_key"]),
            threshold=float(data["threshold"]),
            direction=str(data.get("direction", "below")),
            platform=data.get("platform"),
            account_ref=data.get("account_ref"),
            window_label=str(data.get("window", "7d")),
            cooldown_minutes=(
                int(data["cooldown_minutes"]) if data.get("cooldown_minutes") is not None else None
            ),
            settings=_settings(request),
        )
    except (TypeError, ValueError) as exc:
        return fail(request, "invalid_config", str(exc))
    async with _db(request).session_factory() as session:
        session.add(config)
        await session.commit()
        return ok(_alert_config_projection(config), 201)


@router.post("/alerts/configs/{config_id}/enabled")
async def set_alert_enabled(request: Request, config_id: str) -> Response:
    data = await _body(request)
    if "enabled" not in data:
        return fail(request, "invalid_body", "enabled (bool) required")
    from app.services.analytics.alerts.service import set_enabled

    async with _db(request).session_factory() as session:
        config = (
            (
                await session.execute(
                    select(AnalyticsAlertConfig).where(AnalyticsAlertConfig.id == config_id)
                )
            )
            .scalars()
            .first()
        )
        if config is None:
            return fail(request, "not_found", "alert config not found", 404)
        updated = await set_enabled(session, config, bool(data["enabled"]))
        return ok(_alert_config_projection(updated))


@router.get("/alerts/history")
async def alert_history(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsAlertHistory).order_by(AnalyticsAlertHistory.fired_at.desc())
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [
                    {
                        "id": r.id,
                        "config_id": r.config_id,
                        "fired_at": r.fired_at,
                        "value": r.value,
                        "message": r.message,
                        "resolved_at": r.resolved_at,
                    }
                    for r in rows
                ],
                "limit": limit,
                "offset": offset,
            }
        )


@router.post("/alerts/evaluate")
async def evaluate_alerts_now(request: Request) -> Response:
    from app.services.analytics.alerts.service import evaluate_alerts

    async with _db(request).session_factory() as session:
        fired = await evaluate_alerts(session, settings=_settings(request))
        return ok({"fired": [h.id for h in fired], "count": len(fired)}, 201)


@router.get("/alerts/digest")
async def alert_digest(request: Request) -> Response:
    hours = int(request.query_params.get("hours", 24))
    from app.services.analytics.alerts.service import build_digest

    async with _db(request).session_factory() as session:
        digest = await build_digest(session, since_hours=max(1, min(hours, 720)))
        return ok(digest)


# ── data quality & api errors ────────────────────────────────────────────
@router.get("/quality")
async def data_quality(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsDataQuality).order_by(AnalyticsDataQuality.raised_at.desc())
    if params.get("issue_type"):
        stmt = stmt.where(AnalyticsDataQuality.issue_type == params["issue_type"])
    if params.get("severity"):
        stmt = stmt.where(AnalyticsDataQuality.severity == params["severity"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [
                    {
                        "id": r.id,
                        "scope_type": r.scope_type,
                        "scope_ref": r.scope_ref,
                        "issue_type": r.issue_type,
                        "severity": r.severity,
                        "detail": r.detail,
                        "raised_at": r.raised_at,
                        "resolved_at": r.resolved_at,
                    }
                    for r in rows
                ],
                "limit": limit,
                "offset": offset,
                "note": "missing values are recorded here, never as zeros",
            }
        )


@router.get("/errors")
async def api_errors(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsApiError).order_by(AnalyticsApiError.occurred_at.desc())
    if params.get("platform"):
        stmt = stmt.where(AnalyticsApiError.platform == params["platform"])
    if params.get("error_class"):
        stmt = stmt.where(AnalyticsApiError.error_class == params["error_class"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [
                    {
                        "id": r.id,
                        "platform": r.platform,
                        "endpoint": r.endpoint,
                        "status_code": r.status_code,
                        "error_class": r.error_class,
                        "detail": r.detail,
                        "occurred_at": r.occurred_at,
                    }
                    for r in rows
                ],
                "limit": limit,
                "offset": offset,
            }
        )


# ── normalised observations (governance read) ────────────────────────────
@router.get("/observations")
async def list_observations(request: Request) -> Response:
    params = dict(request.query_params)
    limit, offset = _paginate(params)
    stmt = select(AnalyticsNormalisedObservation).order_by(
        AnalyticsNormalisedObservation.created_at.desc()
    )
    if params.get("platform"):
        stmt = stmt.where(AnalyticsNormalisedObservation.platform == params["platform"])
    if params.get("metric_key"):
        stmt = stmt.where(AnalyticsNormalisedObservation.metric_key == params["metric_key"])
    if params.get("content_ref"):
        stmt = stmt.where(AnalyticsNormalisedObservation.content_ref == params["content_ref"])
    async with _db(request).session_factory() as session:
        rows = (await session.execute(stmt.limit(limit).offset(offset))).scalars().all()
        return ok(
            {
                "items": [
                    {
                        "platform": r.platform,
                        "content_ref": r.content_ref,
                        "account_ref": r.account_ref,
                        "metric_key": r.metric_key,
                        "value": r.value,
                        "unit": r.unit,
                        "quality": r.quality,
                        "warnings": r.warnings,
                        "comparability_group": r.comparability_group,
                        "normalisation_version": r.normalisation_version,
                        "window_start": r.window_start,
                        "window_end": r.window_end,
                        "created_at": r.created_at,
                    }
                    for r in rows
                ],
                "limit": limit,
                "offset": offset,
            }
        )
