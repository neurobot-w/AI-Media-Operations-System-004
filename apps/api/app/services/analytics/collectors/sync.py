"""Analytics collection orchestration (Phase 10).

``AnalyticsCollector.run_sync`` records an ``AnalyticsSyncRun``, resolves the
Phase 9 account token (same OAuth connections — no competing auth store),
drives the platform provider (pagination/backfill handled inside providers),
persists immutable raw observations with provenance, then hands samples to
the normalisation engine. Failures are classified and stored on
``AnalyticsApiError``; the run ends `succeeded`, `partial` or `failed`.

Idempotency: raw rows are append-only; normalisation dedupes via the
``ux_analytics_norm_dedupe`` unique index (update-in-place when the same
(window, metric, version) arrives again), so re-running a sync never
duplicates downstream numbers.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import Settings
from app.models.analytics import (
    AnalyticsApiError,
    AnalyticsDataQuality,
    AnalyticsRawObservation,
    AnalyticsSyncRun,
    _utcnow,
)
from app.services.analytics.errors import AnalyticsError, classify_exception
from app.services.analytics.normalisation.engine import normalise_samples
from app.services.analytics.providers.base import (
    AnalyticsProvider,
    ContentInfo,
    MetricSample,
    SendCallable,
)
from app.services.analytics.providers.instagram import InstagramInsightsProvider
from app.services.analytics.providers.tiktok import TikTokDisplayProvider
from app.services.analytics.providers.youtube import YouTubeAnalyticsProvider
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# token resolver: (platform, account_ref) -> access token
TokenResolver = Callable[[str, str | None], Awaitable[str]]
SendFactory = Callable[[str], SendCallable]  # platform -> send callable


def default_send_factory(platform: str) -> SendCallable:
    """httpx-backed transport (production)."""
    import httpx

    client = httpx.AsyncClient(timeout=30.0)

    async def send(
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        from app.services.analytics.providers.base import HttpResult

        response = await client.request(
            method,
            url,
            params=params,
            json=json if json is not None else json_body,
            headers=headers or {},
        )
        return HttpResult(status_code=response.status_code, body=response.text)

    return send


def provider_for(platform: str, send: SendCallable) -> AnalyticsProvider:
    if platform == "youtube":
        return YouTubeAnalyticsProvider(send)
    if platform == "instagram":
        return InstagramInsightsProvider(send)
    if platform == "tiktok":
        return TikTokDisplayProvider(send)
    raise AnalyticsError(f"unsupported analytics platform: {platform}")


def _payload_hash(sample: MetricSample) -> str:
    canonical = json.dumps(
        {
            "m": sample.metric_key,
            "c": sample.content_ref,
            "a": sample.account_ref,
            "v": sample.value,
            "w": sample.window_start.isoformat() if sample.window_start else None,
            "e": sample.window_end.isoformat() if sample.window_end else None,
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class AnalyticsCollector:
    """Drives one sync run per call. Safe to call repeatedly."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        token_resolver: TokenResolver | None = None,
        send_factory: SendFactory | None = None,
        provider_overrides: dict[str, AnalyticsProvider] | None = None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._token_resolver = token_resolver
        self._send_factory = send_factory or default_send_factory
        self._provider_overrides = provider_overrides or {}

    async def _resolve_token(self, platform: str, account_ref: str | None) -> str:
        if self._token_resolver is not None:
            return await self._token_resolver(platform, account_ref)
        # Production path: reuse Phase 9 publishing accounts + token refresh.
        from app.services.publishing.accounts import AccountService

        manager = AccountService(self._settings, self._session)
        from app.models.publishing import PublishingAccount

        stmt = select(PublishingAccount).where(PublishingAccount.platform == platform)
        if account_ref:
            stmt = stmt.where(PublishingAccount.id == account_ref)
        account = (
            (await self._session.execute(stmt.order_by(PublishingAccount.created_at)))
            .scalars()
            .first()
        )
        if account is None:
            raise AnalyticsError(
                f"no connected {platform} account",
                detail={"platform": platform},
            )
        import httpx

        async with httpx.AsyncClient(timeout=30.0) as http:
            tokens = await manager.ensure_fresh_token(account, http)
        token = tokens.get("access_token") if isinstance(tokens, dict) else None
        if not token:
            raise AnalyticsError(
                f"no access token for {platform} account",
                detail={"platform": platform},
            )
        return str(token)

    def _provider(self, platform: str, token: str) -> AnalyticsProvider:
        if platform in self._provider_overrides:
            return self._provider_overrides[platform]
        return provider_for(platform, self._send_factory(platform))

    async def run_sync(
        self,
        platform: str,
        *,
        account_ref: str | None = None,
        trigger: str = "manual",
        backfill: bool = False,
        content_refs: list[str] | None = None,
    ) -> AnalyticsSyncRun:
        settings = self._settings
        run = AnalyticsSyncRun(
            id=f"run-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
            platform=platform,
            account_ref=account_ref,
            trigger="backfill" if backfill else trigger,
            status="running",
        )
        backfill_days = settings.analytics_backfill_days if backfill else None
        window_end = datetime.now(UTC).replace(tzinfo=None)
        window_start = (
            window_end - timedelta(days=backfill_days)
            if backfill_days
            else window_end - timedelta(days=7)
        )
        run.window_start = window_start
        run.window_end = window_end
        self._session.add(run)
        await self._session.commit()

        warnings: list[Any] = []
        try:
            token = await self._resolve_token(platform, account_ref)
            provider = self._provider(platform, token)

            content = await self._enumerate_content(
                provider, token, content_refs, limit=settings.analytics_max_sync_content
            )
            samples: list[MetricSample] = []
            content_samples = await provider.fetch_content_metrics(
                token,
                content,
                window_start=window_start,
                window_end=window_end,
            )
            samples.extend(content_samples)
            try:
                account_samples = await provider.fetch_account_metrics(
                    token, window_start=window_start, window_end=window_end
                )
                samples.extend(account_samples)
            except AnalyticsError as exc:
                if exc.error_class == "unsupported":
                    warnings.append({"stage": "account_metrics", "detail": exc.message})
                else:
                    raise

            # Retention is best-effort per content (YT supports it; others
            # raise unsupported which we record as an honest gap).
            retention_count = 0
            for info in content:
                try:
                    points = await provider.fetch_retention(token, info)
                except AnalyticsError as exc:
                    if exc.error_class == "unsupported":
                        if not any(w.get("detail", "").startswith("retention") for w in warnings):
                            warnings.append(
                                {
                                    "stage": "retention",
                                    "platform": platform,
                                    "detail": exc.message,
                                }
                            )
                        continue
                    raise
                retention_count += len(points)
                await self._persist_retention(platform, info, points, run.id)

            raw_ids = await self._persist_raw(platform, account_ref, samples, run.id)
            run.items_collected = len(samples)
            run.items_skipped = max(0, len(samples) - len(raw_ids))
            normalised = await normalise_samples(
                self._session,
                samples,
                sync_run_id=run.id,
                settings=settings,
            )
            run.items_normalised = normalised
            from app.services.analytics.aggregation import aggregate_window

            await aggregate_window(
                self._session,
                platform=platform,
                window_label="7d",
                window_start=window_start,
                window_end=window_end,
                settings=settings,
                sync_run_id=run.id,
            )
            run.warnings = warnings + [{"stage": "retention_points", "count": retention_count}]
            run.status = "partial" if warnings else "succeeded"
            run.finished_at = _utcnow()
            await self._session.commit()
        except Exception as exc:  # noqa: BLE001 — classified below
            error = classify_exception(exc)
            self._session.add(
                AnalyticsApiError(
                    id=f"err-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
                    platform=platform,
                    endpoint=getattr(error, "endpoint", "") or "",
                    status_code=error.status_code,
                    error_class=error.error_class,
                    detail=error.message,
                    sync_run_id=run.id,
                )
            )
            run.status = "failed"
            run.error_summary = f"[{error.error_class}] {error.message}"
            run.finished_at = _utcnow()
            await self._session.commit()
        return run

    async def _enumerate_content(
        self,
        provider: AnalyticsProvider,
        token: str,
        content_refs: list[str] | None,
        *,
        limit: int,
    ) -> list[ContentInfo]:
        listed = await provider.list_content(token, limit=limit)
        if content_refs:
            wanted = set(content_refs)
            listed = [c for c in listed if c.content_ref in wanted]
            have = {c.content_ref for c in listed}
            listed.extend(ContentInfo(content_ref=ref) for ref in sorted(wanted - have))
        return listed[:limit]

    async def _persist_raw(
        self,
        platform: str,
        account_ref: str | None,
        samples: list[MetricSample],
        run_id: str,
    ) -> list[str]:
        ids: list[str] = []
        for i, sample in enumerate(samples):
            row = AnalyticsRawObservation(
                id=f"raw-{run_id}-{i:04d}",
                sync_run_id=run_id,
                platform=platform,
                account_ref=account_ref or sample.account_ref,
                content_ref=sample.content_ref,
                metric_key=sample.metric_key,
                dimensions=sample.dimensions,
                value_num=sample.value,
                value_str=sample.unavailable_reason,
                window_start=sample.window_start,
                window_end=sample.window_end,
                collected_at=_utcnow(),
                source_endpoint=sample.source_endpoint,
                payload_hash=_payload_hash(sample),
                provenance={
                    **sample.provenance,
                    "unavailable_reason": sample.unavailable_reason,
                },
            )
            self._session.add(row)
            ids.append(row.id)
        await self._session.commit()
        return ids

    async def _persist_retention(
        self,
        platform: str,
        info: ContentInfo,
        points: list[Any],
        run_id: str,
    ) -> None:
        from app.models.analytics import AnalyticsRetentionPoint

        now = _utcnow()
        for point in points:
            existing = (
                (
                    await self._session.execute(
                        select(AnalyticsRetentionPoint).where(
                            AnalyticsRetentionPoint.platform == platform,
                            AnalyticsRetentionPoint.content_ref == info.content_ref,
                            AnalyticsRetentionPoint.ratio == point.ratio,
                            AnalyticsRetentionPoint.collected_at == now,
                        )
                    )
                )
                .scalars()
                .first()
            )
            if existing is not None:
                continue
            self._session.add(
                AnalyticsRetentionPoint(
                    id=(
                        f"ret-{now.strftime('%Y%m%d%H%M%S%f')}-"
                        f"{platform}-{info.content_ref}-{point.segment_index}"
                    )[:150],
                    platform=platform,
                    content_ref=info.content_ref,
                    ratio=point.ratio,
                    segment_index=point.segment_index,
                    audience_watch_ratio=point.audience_watch_ratio,
                    relative_retention_performance=(point.relative_retention_performance),
                    started_watching=point.started_watching,
                    stopped_watching=point.stopped_watching,
                    total_segment_impressions=point.total_segment_impressions,
                    collected_at=now,
                    sync_run_id=run_id,
                )
            )
        await self._session.commit()

    async def record_data_quality(
        self,
        *,
        scope_type: str,
        scope_ref: str,
        issue_type: str,
        detail: str,
        severity: str = "warning",
        sync_run_id: str | None = None,
    ) -> None:
        self._session.add(
            AnalyticsDataQuality(
                id=(f"dq-{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}"),
                scope_type=scope_type,
                scope_ref=scope_ref,
                issue_type=issue_type,
                severity=severity,
                detail=detail,
                sync_run_id=sync_run_id,
            )
        )
        await self._session.commit()
