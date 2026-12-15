"""YouTube analytics provider (Analytics API v2 + Reporting API reach).

Endpoints (official docs verified 2026-12-11):
- GET https://youtubeanalytics.googleapis.com/v2/reports
  (ids=channel==MINE|channel==ID, startDate/endDate YYYY-MM-DD, metrics,
  dimensions, filters — metric/dimension compatibility enforced per report
  table; unsupported combinations return 400 "The query is not supported").
- Audience retention: dimensions=elapsedVideoTimeRatio + filters=video==<id>
  (single video only) → 100 points with exclusive interval ends.
- Thumbnail reach: Reporting API bulk job (channel_reach_basic_a1) —
  registered as capability; collection surfaces an honest "pending job"
  state when no report blob is available yet.

Dates are interpreted in Pacific time by the API (documented); NEURO passes
plain YYYY-MM-DD strings and records the convention in provenance.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.services.analytics.errors import (
    AnalyticsUnsupportedError,
    classify_http_status,
)
from app.services.analytics.providers.base import (
    ContentInfo,
    HttpResult,
    MetricSample,
    RetentionSample,
    SendCallable,
)

REPORTS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"

# Metric keys NEURO can request per report family (compatibility enforced
# client-side before hitting the API so we never send doomed queries).
VIDEO_REPORT_METRICS = [
    "views",
    "engagedViews",
    "estimatedMinutesWatched",
    "averageViewDuration",
    "averageViewPercentage",
    "likes",
    "comments",
    "shares",
    "subscribersGained",
    "subscribersLost",
]
RETENTION_METRICS = [
    "audienceWatchRatio",
    "relativeRetentionPerformance",
    "startedWatching",
    "stoppedWatching",
    "totalSegmentImpressions",
]

_METRIC_KEY_MAP = {
    "views": "yt_views",
    "engagedViews": "yt_engaged_views",
    "estimatedMinutesWatched": "yt_estimated_minutes_watched",
    "averageViewDuration": "yt_average_view_duration_seconds",
    "averageViewPercentage": "yt_average_view_percentage",
    "likes": "yt_likes",
    "comments": "yt_comments",
    "shares": "yt_shares",
    "subscribersGained": "yt_subscribers_gained",
    "subscribersLost": "yt_subscribers_lost",
    "audienceWatchRatio": "yt_audience_watch_ratio",
    "relativeRetentionPerformance": "yt_relative_retention_performance",
    "startedWatching": "yt_started_watching",
    "stoppedWatching": "yt_stopped_watching",
    "totalSegmentImpressions": "yt_total_segment_impressions",
}


class YouTubeAnalyticsProvider:
    platform = "youtube"

    def __init__(self, send: SendCallable) -> None:
        self._send = send

    # ── low level ────────────────────────────────────────────────────────
    async def _query(
        self,
        token: str,
        *,
        metrics: str,
        dimensions: str = "",
        start: str,
        end: str,
        filters: str = "",
        max_results: int = 0,
        sort: str = "",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "ids": "channel==MINE",
            "startDate": start,
            "endDate": end,
            "metrics": metrics,
        }
        if dimensions:
            params["dimensions"] = dimensions
        if filters:
            params["filters"] = filters
        if max_results:
            params["maxResults"] = max_results
        if sort:
            params["sort"] = sort
        try:
            result: HttpResult = await self._send(
                "GET",
                REPORTS_URL,
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
        except Exception as exc:  # noqa: BLE001 — classified below
            from app.services.analytics.errors import classify_exception

            raise classify_exception(exc, endpoint=REPORTS_URL) from exc
        if result.status_code >= 400:
            raise classify_http_status(
                result.status_code,
                endpoint=REPORTS_URL,
                body=result.body,
            )
        payload = result.json() or {}
        if not isinstance(payload, dict):
            raise AnalyticsUnsupportedError(
                "unexpected YouTube Analytics payload", endpoint=REPORTS_URL
            )
        return payload

    @staticmethod
    def _rows(payload: dict[str, Any]) -> list[list[Any]]:
        rows = payload.get("rows")
        return [list(r) for r in rows] if isinstance(rows, list) else []

    @staticmethod
    def _headers(payload: dict[str, Any]) -> list[str]:
        headers = payload.get("columnHeaders") or []
        return [str(h.get("name", "")) for h in headers if isinstance(h, dict)]

    # ── protocol ─────────────────────────────────────────────────────────
    async def list_content(self, token: str, *, limit: int = 100) -> list[ContentInfo]:
        """Enumerate videos seen in analytics (dimensions=video, sorted by views).

        Note: Analytics API returns videos with activity in the requested
        range; NEURO supplements with published records in the collector.
        """
        payload = await self._query(
            token,
            metrics="views",
            dimensions="video",
            start="2005-01-01",
            end=datetime.now(UTC).date().isoformat(),
            max_results=min(limit, 500),
            sort="-views",
        )
        names = self._headers(payload)
        try:
            video_idx = names.index("video")
        except ValueError:
            return []
        out: list[ContentInfo] = []
        for row in self._rows(payload):
            if len(row) > video_idx:
                out.append(ContentInfo(content_ref=str(row[video_idx])))
        return out

    async def fetch_content_metrics(
        self,
        token: str,
        content: list[ContentInfo],
        *,
        window_start: datetime | None,
        window_end: datetime | None,
    ) -> list[MetricSample]:
        if not content:
            return []
        start = window_start.date().isoformat() if window_start else "2005-01-01"
        end = window_end.date().isoformat() if window_end else datetime.now(UTC).date().isoformat()
        # YouTube accepts up to 500 video ids in one filters value.
        samples: list[MetricSample] = []
        ids = [c.content_ref for c in content][:500]
        filters = "video==" + ",".join(ids)
        payload = await self._query(
            token,
            metrics=",".join(VIDEO_REPORT_METRICS),
            dimensions="video",
            start=start,
            end=end,
            filters=filters,
        )
        names = self._headers(payload)
        if "video" not in names:
            return []
        idx = {name: i for i, name in enumerate(names)}
        for row in self._rows(payload):
            video_id = str(row[idx["video"]])
            for api_metric, metric_key in _METRIC_KEY_MAP.items():
                if api_metric not in idx:
                    continue
                raw = row[idx[api_metric]]
                value: float | None
                try:
                    value = float(raw) if raw is not None else None
                except (TypeError, ValueError):
                    value = None
                samples.append(
                    MetricSample(
                        metric_key=metric_key,
                        value=value,
                        content_ref=video_id,
                        window_start=window_start,
                        window_end=window_end,
                        source_endpoint=f"{REPORTS_URL}?metrics={api_metric}",
                        provenance={
                            "provider": "youtube_analytics_v2",
                            "api_metric": api_metric,
                            "date_convention": "america/los_angeles_days",
                        },
                    )
                )
        return samples

    async def fetch_account_metrics(
        self,
        token: str,
        *,
        window_start: datetime | None,
        window_end: datetime | None,
    ) -> list[MetricSample]:
        start = window_start.date().isoformat() if window_start else "2005-01-01"
        end = window_end.date().isoformat() if window_end else datetime.now(UTC).date().isoformat()
        payload = await self._query(
            token,
            metrics="views,estimatedMinutesWatched,subscribersGained,subscribersLost",
            start=start,
            end=end,
        )
        names = self._headers(payload)
        rows = self._rows(payload)
        if not rows:
            # No activity rows = the window genuinely has no data (YouTube
            # returns empty rows rather than zeros) → unavailable, not zero.
            return [
                MetricSample(
                    metric_key="yt_views",
                    value=None,
                    window_start=window_start,
                    window_end=window_end,
                    source_endpoint=REPORTS_URL,
                    unavailable_reason="no_rows_for_window",
                    provenance={"provider": "youtube_analytics_v2"},
                )
            ]
        out: list[MetricSample] = []
        row0 = rows[0]
        for i, name in enumerate(names):
            if name not in _METRIC_KEY_MAP or i >= len(row0):
                continue
            try:
                value = float(row0[i])
            except (TypeError, ValueError):
                value = None
            out.append(
                MetricSample(
                    metric_key=_METRIC_KEY_MAP[name],
                    value=value,
                    window_start=window_start,
                    window_end=window_end,
                    source_endpoint=REPORTS_URL,
                    provenance={"provider": "youtube_analytics_v2"},
                )
            )
        return out

    async def fetch_retention(self, token: str, content: ContentInfo) -> list[RetentionSample]:
        end = datetime.now(UTC).date().isoformat()
        start = content.published_at.date().isoformat() if content.published_at else "2005-01-01"
        payload = await self._query(
            token,
            metrics=",".join(RETENTION_METRICS),
            dimensions="elapsedVideoTimeRatio",
            start=start,
            end=end,
            filters=f"video=={content.content_ref}",
        )
        names = self._headers(payload)
        idx = {name: i for i, name in enumerate(names)}
        if "elapsedVideoTimeRatio" not in idx:
            return []
        out: list[RetentionSample] = []
        for order, row in enumerate(self._rows(payload)):
            ratio_raw = row[idx["elapsedVideoTimeRatio"]]
            try:
                ratio = float(ratio_raw)
            except (TypeError, ValueError):
                continue

            def pick(metric: str, _row: list[Any] = row) -> float | None:
                i = idx.get(metric)
                if i is None or i >= len(_row):
                    return None
                try:
                    return float(_row[i])
                except (TypeError, ValueError):
                    return None

            out.append(
                RetentionSample(
                    ratio=ratio,
                    segment_index=order,
                    audience_watch_ratio=pick("audienceWatchRatio"),
                    relative_retention_performance=pick("relativeRetentionPerformance"),
                    started_watching=pick("startedWatching"),
                    stopped_watching=pick("stoppedWatching"),
                    total_segment_impressions=pick("totalSegmentImpressions"),
                )
            )
        return out

    # ── capability probe (used by tests + /platforms) ────────────────────
    @staticmethod
    def validate_metric_dimension_combo(metrics: list[str], dimensions: list[str]) -> None:
        """Client-side compatibility guard (subset of the API's rules)."""
        retention_dims = {"elapsedVideoTimeRatio"}
        if retention_dims.intersection(dimensions):
            bad = [m for m in metrics if m not in RETENTION_METRICS]
            if bad:
                raise AnalyticsUnsupportedError(
                    "metrics not supported on the retention report: " + ",".join(bad),
                    endpoint=REPORTS_URL,
                )
            if "video" not in dimensions and "elapsedVideoTimeRatio" in dimensions:
                return
        overlap = set(metrics).intersection(RETENTION_METRICS) - set(metrics)
        if overlap:
            raise AnalyticsUnsupportedError("unsupported metric combination", endpoint=REPORTS_URL)
