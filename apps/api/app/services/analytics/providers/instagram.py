"""Instagram insights provider (Instagram Login host graph.instagram.com).

Official docs verified 2026-12-11:
- Media:  GET /{media-id}/insights?metric=...&period=...
- Account: GET /{user-id}/insights?metric=...&period=day
           &metric_type=total_value|time_series&since=<epoch>&until=<epoch>
- Empty data set means the metric is UNAVAILABLE for that row — it is never
  treated as zero (Meta's explicit contract).
- Data can be delayed up to 48 hours; user metrics stored 90 days; some
  metrics need >=100 followers; impressions deprecated for media created
  after 2024-07-02 (errors from 2025-04-21 for all versions).
- Scope: instagram_business_manage_insights (Instagram Login).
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
    epoch_seconds,
)

API_HOST = "https://graph.instagram.com"
API_VERSION = "v26.0"

MEDIA_METRICS = [
    "views",
    "reach",
    "likes",
    "comments",
    "shares",
    "saved",
    "total_interactions",
    "ig_reels_avg_watch_time",
    "ig_reels_video_view_total_time",
    "reels_skip_rate",
]
ACCOUNT_METRICS = [
    "reach",
    "views",
    "accounts_engaged",
    "total_interactions",
    "follower_count",
]

_METRIC_KEY_MAP = {
    "views": "ig_views",
    "reach": "ig_reach",
    "likes": "ig_likes",
    "comments": "ig_comments",
    "shares": "ig_shares",
    "saved": "ig_saved",
    "total_interactions": "ig_total_interactions",
    "ig_reels_avg_watch_time": "ig_reels_avg_watch_time_seconds",
    "ig_reels_video_view_total_time": "ig_reels_video_view_total_time_seconds",
    "reels_skip_rate": "ig_reels_skip_rate_percent",
    "accounts_engaged": "ig_accounts_engaged",
    "follower_count": "ig_follower_count",
}

# Metrics the API refuses for certain media/period combos — mapped to an
# honest "unavailable" sample instead of an exception.
_UNSUPPORTED_METRIC_MARKERS = (
    "unsupported metric",
    "invalid metric",
    "rate limit on this user",
)


class InstagramInsightsProvider:
    platform = "instagram"

    def __init__(self, send: SendCallable) -> None:
        self._send = send

    async def _get(self, token: str, path: str, params: dict[str, Any]) -> tuple[HttpResult, str]:
        url = f"{API_HOST}/{API_VERSION}/{path.lstrip('/')}"
        try:
            result: HttpResult = await self._send(
                "GET",
                url,
                params={**params, "access_token": token},
                headers={},
            )
        except Exception as exc:  # noqa: BLE001 — classified below
            from app.services.analytics.errors import classify_exception

            raise classify_exception(exc, endpoint=url) from exc
        return result, url

    @staticmethod
    def _extract_metric_values(payload: Any) -> dict[str, float | None]:
        """Parse insights payload → {metric: value|None (unavailable)}.

        Meta returns ``data: [{name, values|total_value, period}]``. An empty
        ``values``/``total_value`` means unavailable (missing ≠ zero).
        """
        out: dict[str, float | None] = {}
        if not isinstance(payload, dict):
            return out
        entries = payload.get("data")
        if not isinstance(entries, list):
            return out
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name", ""))
            if not name:
                continue
            value: float | None = None
            total_value = entry.get("total_value")
            if isinstance(total_value, dict):
                raw = total_value.get("value")
                if raw is not None:
                    try:
                        value = float(raw)
                    except (TypeError, ValueError):
                        value = None
            elif total_value is not None:
                try:
                    value = float(total_value)
                except (TypeError, ValueError):
                    value = None
            else:
                values = entry.get("values")
                if isinstance(values, list) and values:
                    last = values[-1]
                    if isinstance(last, dict):
                        raw = last.get("value")
                        if raw is not None:
                            try:
                                value = float(raw)
                            except (TypeError, ValueError):
                                value = None
            out[name] = value
        return out

    async def list_content(self, token: str, *, limit: int = 100) -> list[ContentInfo]:
        # Enumerate recent media for the connected IG user.
        user_payload_result, url = await self._get(token, "me", {"fields": "id"})
        if user_payload_result.status_code >= 400:
            raise classify_http_status(
                user_payload_result.status_code,
                endpoint=url,
                body=user_payload_result.body,
            )
        user = user_payload_result.json() or {}
        user_id = str(user.get("id", ""))
        if not user_id:
            return []
        result, media_url = await self._get(
            token,
            user_id + "/media",
            {"fields": "id,caption,timestamp,media_type", "limit": str(limit)},
        )
        if result.status_code >= 400:
            raise classify_http_status(result.status_code, endpoint=media_url, body=result.body)
        payload = result.json() or {}
        out: list[ContentInfo] = []
        for item in payload.get("data", []) if isinstance(payload, dict) else []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            ts = item.get("timestamp")
            published: datetime | None = None
            if isinstance(ts, str):
                try:
                    published = (
                        datetime.fromisoformat(ts.replace("Z", "+00:00"))
                        .astimezone(UTC)
                        .replace(tzinfo=None)
                    )
                except ValueError:
                    published = None
            out.append(
                ContentInfo(
                    content_ref=str(item["id"]),
                    title=str(item.get("caption") or "")[:200],
                    published_at=published,
                    extra={"media_type": item.get("media_type")},
                )
            )
        return out

    async def fetch_content_metrics(
        self,
        token: str,
        content: list[ContentInfo],
        *,
        window_start: datetime | None,
        window_end: datetime | None,
    ) -> list[MetricSample]:
        samples: list[MetricSample] = []
        for info in content:
            url = ""
            try:
                result, url = await self._get(
                    token,
                    f"{info.content_ref}/insights",
                    {"metric": ",".join(MEDIA_METRICS), "period": "lifetime"},
                )
            except Exception as exc:  # transport level
                from app.services.analytics.errors import classify_exception

                raise classify_exception(exc, endpoint=f"/{info.content_ref}/insights") from exc
            if result.status_code >= 400:
                body_l = result.body.lower()
                if any(marker in body_l for marker in _UNSUPPORTED_METRIC_MARKERS):
                    # Retry with the universally-supported core set.
                    result, url = await self._get(
                        token,
                        f"{info.content_ref}/insights",
                        {"metric": "views,reach,likes,comments,shares", "period": "lifetime"},
                    )
                    if result.status_code >= 400:
                        raise classify_http_status(
                            result.status_code, endpoint=url, body=result.body
                        )
                else:
                    raise classify_http_status(result.status_code, endpoint=url, body=result.body)
            values = self._extract_metric_values(result.json())
            if not values:
                # Empty data set for the whole request → every metric is
                # unavailable for this media (never zero).
                for api_metric, metric_key in _METRIC_KEY_MAP.items():
                    samples.append(
                        MetricSample(
                            metric_key=metric_key,
                            value=None,
                            content_ref=info.content_ref,
                            window_start=window_start,
                            window_end=window_end,
                            source_endpoint=url,
                            unavailable_reason="empty_dataset",
                            provenance={
                                "provider": "instagram_insights",
                                "api_metric": api_metric,
                            },
                        )
                    )
                continue
            for api_metric, metric_key in _METRIC_KEY_MAP.items():
                if api_metric not in values:
                    continue
                raw = values[api_metric]
                samples.append(
                    MetricSample(
                        metric_key=metric_key,
                        value=raw,
                        content_ref=info.content_ref,
                        window_start=window_start,
                        window_end=window_end,
                        source_endpoint=url,
                        unavailable_reason=(None if raw is not None else "empty_dataset"),
                        provenance={
                            "provider": "instagram_insights",
                            "api_metric": api_metric,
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
        user_result, user_url = await self._get(token, "me", {"fields": "id"})
        if user_result.status_code >= 400:
            raise classify_http_status(
                user_result.status_code,
                endpoint=user_url,
                body=user_result.body,
            )
        user_id = str((user_result.json() or {}).get("id", ""))
        if not user_id:
            raise AnalyticsUnsupportedError("instagram user id unavailable", endpoint=user_url)
        params: dict[str, Any] = {
            "metric": ",".join(ACCOUNT_METRICS),
            "period": "day",
            "metric_type": "total_value",
        }
        if window_start is not None:
            params["since"] = str(epoch_seconds(window_start))
        if window_end is not None:
            params["until"] = str(epoch_seconds(window_end))
        result, url = await self._get(token, f"{user_id}/insights", params)
        if result.status_code >= 400:
            raise classify_http_status(result.status_code, endpoint=url, body=result.body)
        values = self._extract_metric_values(result.json())
        out: list[MetricSample] = []
        for api_metric, metric_key in _METRIC_KEY_MAP.items():
            if api_metric not in ACCOUNT_METRICS:
                continue
            if api_metric not in values:
                out.append(
                    MetricSample(
                        metric_key=metric_key,
                        value=None,
                        window_start=window_start,
                        window_end=window_end,
                        source_endpoint=url,
                        unavailable_reason="empty_dataset",
                        provenance={
                            "provider": "instagram_insights",
                            "api_metric": api_metric,
                        },
                    )
                )
                continue
            out.append(
                MetricSample(
                    metric_key=metric_key,
                    value=values[api_metric],
                    window_start=window_start,
                    window_end=window_end,
                    source_endpoint=url,
                    provenance={
                        "provider": "instagram_insights",
                        "api_metric": api_metric,
                    },
                )
            )
        return out

    async def fetch_retention(self, token: str, content: ContentInfo) -> list[RetentionSample]:
        """Instagram exposes no retention curve — honest capability gap."""
        raise AnalyticsUnsupportedError(
            "instagram has no audience retention curve in the insights API",
            endpoint=f"/{content.content_ref}/insights",
        )
