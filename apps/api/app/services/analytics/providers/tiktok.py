"""TikTok Display API provider (video/query + video/list).

Official docs verified 2026-12-11:
- POST https://open.tiktokapis.com/v2/video/query/?fields=...
  scope video.list, filters.video_ids <= 20 per request, Bearer token.
  Fields used: id, create_time, like_count, comment_count, share_count,
  view_count, duration, title, video_description.
- POST /v2/video/list/ for enumeration (cursor + has_more, max_count <= 20).

POLICY GUARD: the Research API (/v2/research/..., scope research.data.basic)
is FORBIDDEN — every outgoing URL is asserted to be a Display endpoint.
Counter values are point-in-time (TikTok does not window them); provenance
records ``semantics: point_in_time`` so normalisation never pretends they are
windowed deltas.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.services.analytics.errors import (
    AnalyticsError,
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

QUERY_URL = "https://open.tiktokapis.com/v2/video/query/"
LIST_URL = "https://open.tiktokapis.com/v2/video/list/"

QUERY_FIELDS = [
    "id",
    "create_time",
    "title",
    "video_description",
    "duration",
    "like_count",
    "comment_count",
    "share_count",
    "view_count",
]

_FIELD_METRIC_MAP = {
    "like_count": "tt_likes",
    "comment_count": "tt_comments",
    "share_count": "tt_shares",
    "view_count": "tt_views",
    "duration": "tt_duration_seconds",
}

FORBIDDEN_URL_MARKERS = ("/research/", "research.data")


def assert_display_api(url: str) -> None:
    """Hard guard: never call the TikTok Research API."""
    lowered = url.lower()
    if any(marker in lowered for marker in FORBIDDEN_URL_MARKERS):
        raise AnalyticsError(
            "TikTok Research API calls are forbidden by NEURO policy",
            endpoint=url,
        )


class TikTokDisplayProvider:
    platform = "tiktok"

    def __init__(self, send: SendCallable) -> None:
        self._send = send

    async def _post(
        self, token: str, url: str, body: dict[str, Any], fields: str
    ) -> dict[str, Any]:
        assert_display_api(url)
        try:
            result: HttpResult = await self._send(
                "POST",
                url,
                params={"fields": fields},
                json=body,
                headers={"Authorization": f"Bearer {token}"},
            )
        except Exception as exc:  # noqa: BLE001 — classified below
            from app.services.analytics.errors import classify_exception

            raise classify_exception(exc, endpoint=url) from exc
        if result.status_code >= 400:
            raise classify_http_status(result.status_code, endpoint=url, body=result.body)
        payload = result.json() or {}
        if not isinstance(payload, dict):
            raise AnalyticsUnsupportedError("unexpected TikTok payload", endpoint=url)
        error = payload.get("error")
        if isinstance(error, dict) and error.get("code") not in (None, "ok", 0):
            code = str(error.get("code", ""))
            message = str(error.get("message", ""))
            if code in ("scope_not_granted", "access_token_invalid", "oauth_error"):
                raise classify_http_status(401, endpoint=url, body=message or code)
            raise AnalyticsUnsupportedError(f"TikTok error {code}: {message}", endpoint=url)
        return payload

    async def list_content(self, token: str, *, limit: int = 100) -> list[ContentInfo]:
        out: list[ContentInfo] = []
        cursor: int | None = None
        while len(out) < limit:
            body: dict[str, Any] = {"max_count": min(20, limit - len(out))}
            if cursor is not None:
                body["cursor"] = cursor
            payload = await self._post(token, LIST_URL, body, ",".join(QUERY_FIELDS))
            data = payload.get("data") or {}
            videos = data.get("videos") or []
            for video in videos:
                if not isinstance(video, dict) or not video.get("id"):
                    continue
                created = video.get("create_time")
                published: datetime | None = None
                if isinstance(created, (int, float)):
                    published = datetime.fromtimestamp(int(created), tz=UTC).replace(tzinfo=None)
                out.append(
                    ContentInfo(
                        content_ref=str(video["id"]),
                        title=str(video.get("title") or "")[:200],
                        published_at=published,
                        duration_seconds=(
                            int(video["duration"])
                            if isinstance(video.get("duration"), (int, float))
                            else None
                        ),
                        extra={
                            "video_description": str(video.get("video_description") or "")[:300]
                        },
                    )
                )
            if not data.get("has_more") or not videos:
                break
            next_cursor = data.get("cursor")
            if not isinstance(next_cursor, (int, float)) or next_cursor == cursor:
                break
            cursor = int(next_cursor)
        return out

    async def _query_batch(self, token: str, video_ids: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for i in range(0, len(video_ids), 20):  # API max 20 ids/request
            batch = video_ids[i : i + 20]
            payload = await self._post(
                token,
                QUERY_URL,
                {"filters": {"video_ids": batch}},
                ",".join(QUERY_FIELDS),
            )
            data = payload.get("data") or {}
            videos = data.get("videos") or []
            out.extend(v for v in videos if isinstance(v, dict))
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
        videos = await self._query_batch(token, [c.content_ref for c in content])
        returned_ids = {str(v.get("id")) for v in videos}
        for info in content:
            if info.content_ref not in returned_ids:
                # Not returned → unavailable (deleted/private/not owned).
                for metric_key in _FIELD_METRIC_MAP.values():
                    samples.append(
                        MetricSample(
                            metric_key=metric_key,
                            value=None,
                            content_ref=info.content_ref,
                            window_start=window_start,
                            window_end=window_end,
                            source_endpoint=QUERY_URL,
                            unavailable_reason="not_returned_by_video_query",
                            provenance={
                                "provider": "tiktok_display",
                                "semantics": "point_in_time",
                            },
                        )
                    )
        for video in videos:
            video_id = str(video.get("id", ""))
            for field_name, metric_key in _FIELD_METRIC_MAP.items():
                raw = video.get(field_name)
                value: float | None
                if raw is None:
                    value = None
                else:
                    try:
                        value = float(raw)
                    except (TypeError, ValueError):
                        value = None
                samples.append(
                    MetricSample(
                        metric_key=metric_key,
                        value=value,
                        content_ref=video_id,
                        window_start=window_start,
                        window_end=window_end,
                        source_endpoint=QUERY_URL,
                        unavailable_reason=(None if value is not None else "field_absent"),
                        provenance={
                            "provider": "tiktok_display",
                            "api_field": field_name,
                            "semantics": "point_in_time",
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
        """Aggregate account metrics from enumerated video counters.

        TikTok Display API has no account insights endpoint (user.info.stats
        would be a different scope); NEURO sums the owned-video counters and
        labels them as derived-from-observed with point-in-time semantics.
        """
        videos = await self.list_content(token, limit=100)
        samples = await self.fetch_content_metrics(
            token, videos, window_start=window_start, window_end=window_end
        )
        totals: dict[str, float] = {}
        for sample in samples:
            if sample.value is None:
                continue
            totals[sample.metric_key] = totals.get(sample.metric_key, 0.0) + sample.value
        out: list[MetricSample] = []
        for metric_key, total in totals.items():
            out.append(
                MetricSample(
                    metric_key=metric_key,
                    value=total,
                    window_start=window_start,
                    window_end=window_end,
                    source_endpoint=LIST_URL,
                    provenance={
                        "provider": "tiktok_display",
                        "aggregation": "sum_of_owned_videos",
                        "semantics": "point_in_time",
                        "video_count": len(videos),
                    },
                )
            )
        if not out:
            out.append(
                MetricSample(
                    metric_key="tt_views",
                    value=None,
                    window_start=window_start,
                    window_end=window_end,
                    source_endpoint=LIST_URL,
                    unavailable_reason="no_public_videos",
                    provenance={"provider": "tiktok_display"},
                )
            )
        return out

    async def fetch_retention(self, token: str, content: ContentInfo) -> list[RetentionSample]:
        raise AnalyticsUnsupportedError(
            "tiktok display api exposes no audience retention curve (research api forbidden)",
            endpoint=QUERY_URL,
        )
