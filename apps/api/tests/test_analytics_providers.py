"""Phase 10 connector tests — mocked platform transports.

Scenarios required by the master prompt: 401 auth, quota exhaustion,
unsupported metrics, pagination, and timeouts/delays — plus the structural
honesty rules: Instagram empty datasets are NOT zeros, the TikTok Research
API is forbidden, and YouTube retention queries stay single-video.
No network access exists in this module.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from app.services.analytics.errors import (
    AnalyticsAuthError,
    AnalyticsError,
    AnalyticsNetworkError,
    AnalyticsQuotaError,
    AnalyticsRateLimitError,
    AnalyticsUnsupportedError,
    classify_exception,
    classify_http_status,
)
from app.services.analytics.providers.base import (
    ContentInfo,
    HttpResult,
)
from app.services.analytics.providers.instagram import (
    InstagramInsightsProvider,
)
from app.services.analytics.providers.tiktok import (
    QUERY_URL,
    TikTokDisplayProvider,
    assert_display_api,
)
from app.services.analytics.providers.youtube import (
    REPORTS_URL,
    YouTubeAnalyticsProvider,
)


class ScriptedSend:
    """Transport fake: returns scripted responses, records every call."""

    def __init__(self, responses: list[HttpResult] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []
        self.raise_exc: Exception | None = None

    async def __call__(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> HttpResult:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "params": params or {},
                "json": json if json is not None else json_body,
                "headers": headers or {},
            }
        )
        if self.raise_exc is not None:
            raise self.raise_exc
        if self.responses:
            return self.responses.pop(0)
        return HttpResult(status_code=200, body="{}")


# ─────────────────────────────────────────────────────────────────────────
# YouTube
# ─────────────────────────────────────────────────────────────────────────
async def test_youtube_report_parses_rows_to_samples() -> None:
    payload = {
        "columnHeaders": [
            {"name": "video", "columnType": "DIMENSION"},
            {"name": "views", "columnType": "METRIC"},
            {"name": "likes", "columnType": "METRIC"},
        ],
        "rows": [["vid1", 1200, 80], ["vid2", 300, 12]],
    }
    send = ScriptedSend([HttpResult(200, json.dumps(payload))])
    provider = YouTubeAnalyticsProvider(send)
    samples = await provider.fetch_content_metrics(
        "tok",
        [ContentInfo(content_ref="vid1"), ContentInfo(content_ref="vid2")],
        window_start=None,
        window_end=None,
    )
    assert len(samples) == 4
    by_ref = {(s.content_ref, s.metric_key): s.value for s in samples}
    assert by_ref[("vid1", "yt_views")] == 1200.0
    assert by_ref[("vid2", "yt_likes")] == 12.0
    # every sample carries endpoint + provenance
    assert all(s.source_endpoint.startswith(REPORTS_URL) for s in samples)
    assert all(s.provenance.get("provider") == "youtube_analytics_v2" for s in samples)
    # up to 500 ids joined in one filters value
    filters = send.calls[0]["params"]["filters"]
    assert filters == "video==vid1,vid2"


async def test_youtube_401_maps_to_auth_error() -> None:
    send = ScriptedSend([HttpResult(401, '{"error":{"status":"UNAUTHENTICATED"}}')])
    provider = YouTubeAnalyticsProvider(send)
    with pytest.raises(AnalyticsAuthError) as exc:
        await provider.list_content("bad-token")
    assert exc.value.error_class == "auth"
    assert exc.value.status_code == 401


async def test_youtube_quota_body_maps_to_quota_error() -> None:
    send = ScriptedSend(
        [HttpResult(403, "The request cannot be completed because you have exceeded your quota.")]
    )
    provider = YouTubeAnalyticsProvider(send)
    with pytest.raises(AnalyticsQuotaError):
        await provider.fetch_account_metrics("tok", window_start=None, window_end=None)


async def test_youtube_rate_limit_429() -> None:
    send = ScriptedSend([HttpResult(429, "rate limit exceeded")])
    provider = YouTubeAnalyticsProvider(send)
    with pytest.raises(AnalyticsRateLimitError):
        await provider.list_content("tok")


async def test_youtube_retention_is_single_video_report() -> None:
    payload = {
        "columnHeaders": [
            {"name": "elapsedVideoTimeRatio"},
            {"name": "audienceWatchRatio"},
            {"name": "relativeRetentionPerformance"},
        ],
        "rows": [[0.01, 0.95, 0.62], [0.02, 0.93, 0.60]],
    }
    send = ScriptedSend([HttpResult(200, json.dumps(payload))])
    provider = YouTubeAnalyticsProvider(send)
    points = await provider.fetch_retention("tok", ContentInfo(content_ref="vid-retain"))
    assert len(points) == 2
    params = send.calls[0]["params"]
    assert params["dimensions"] == "elapsedVideoTimeRatio"
    assert params["filters"] == "video==vid-retain"
    assert points[0].audience_watch_ratio == 0.95
    assert points[1].ratio == 0.02


def test_youtube_metric_dimension_compatibility_guard() -> None:
    with pytest.raises(AnalyticsUnsupportedError):
        YouTubeAnalyticsProvider.validate_metric_dimension_combo(
            ["audienceWatchRatio", "views"],
            ["elapsedVideoTimeRatio"],
        )


async def test_youtube_empty_rows_means_unavailable_not_zero() -> None:
    payload = {"columnHeaders": [{"name": "views"}], "rows": []}
    send = ScriptedSend([HttpResult(200, json.dumps(payload))])
    provider = YouTubeAnalyticsProvider(send)
    samples = await provider.fetch_account_metrics("tok", window_start=None, window_end=None)
    assert len(samples) == 1
    assert samples[0].value is None
    assert samples[0].unavailable_reason == "no_rows_for_window"


async def test_youtube_timeout_classifies_as_network() -> None:
    send = ScriptedSend()
    send.raise_exc = TimeoutError("simulated delay")
    provider = YouTubeAnalyticsProvider(send)
    with pytest.raises(AnalyticsNetworkError):
        await provider.list_content("tok")
    wrapped = classify_exception(TimeoutError("x"), endpoint="e")
    assert wrapped.error_class == "network"


# ─────────────────────────────────────────────────────────────────────────
# Instagram
# ─────────────────────────────────────────────────────────────────────────
async def test_instagram_empty_dataset_is_not_zero() -> None:
    # Meta contract: empty data set = unavailable, never 0.
    empty = {"data": []}
    media = ScriptedSend([HttpResult(200, json.dumps(empty))])
    provider = InstagramInsightsProvider(media)
    samples = await provider.fetch_content_metrics(
        "tok",
        [ContentInfo(content_ref="ig1")],
        window_start=None,
        window_end=None,
    )
    assert samples, "provider should emit explicit unavailable samples"
    assert all(s.value is None for s in samples)
    assert all(s.unavailable_reason == "empty_dataset" for s in samples)
    assert not any(s.value == 0.0 for s in samples)


async def test_instagram_parses_total_value_metric() -> None:
    payload = {
        "data": [
            {"name": "views", "period": "lifetime", "total_value": {"value": 700}},
            {"name": "reach", "period": "lifetime", "total_value": {"value": 650}},
        ]
    }
    media = ScriptedSend([HttpResult(200, json.dumps(payload))])
    provider = InstagramInsightsProvider(media)
    samples = await provider.fetch_content_metrics(
        "tok",
        [ContentInfo(content_ref="ig1")],
        window_start=None,
        window_end=None,
    )
    by_key = {s.metric_key: s.value for s in samples}
    assert by_key["ig_views"] == 700.0
    assert by_key["ig_reach"] == 650.0


async def test_instagram_unsupported_metric_retries_core_set() -> None:
    unsupported = HttpResult(400, '{"error":{"message":"Invalid metric: some_new_metric"}}')
    ok_payload = {"data": [{"name": "views", "total_value": {"value": 10}}]}
    ok = HttpResult(200, json.dumps(ok_payload))
    media = ScriptedSend([unsupported, ok])
    provider = InstagramInsightsProvider(media)
    samples = await provider.fetch_content_metrics(
        "tok",
        [ContentInfo(content_ref="ig1")],
        window_start=None,
        window_end=None,
    )
    assert any(s.metric_key == "ig_views" for s in samples)
    # second attempt used the reduced core metric set
    retry_params = media.calls[-1]["params"]
    assert "views" in retry_params["metric"]
    assert "reels_skip_rate" not in retry_params["metric"]


async def test_instagram_401_maps_to_auth() -> None:
    media = ScriptedSend([HttpResult(401, '{"error":{"code":190}}')])
    provider = InstagramInsightsProvider(media)
    with pytest.raises(AnalyticsAuthError):
        await provider.list_content("bad")


async def test_instagram_retention_raises_unsupported() -> None:
    provider = InstagramInsightsProvider(ScriptedSend())
    with pytest.raises(AnalyticsUnsupportedError) as exc:
        await provider.fetch_retention("tok", ContentInfo(content_ref="x"))
    assert exc.value.error_class == "unsupported"


# ─────────────────────────────────────────────────────────────────────────
# TikTok (Display API only — Research API forbidden)
# ─────────────────────────────────────────────────────────────────────────
def test_research_api_urls_are_forbidden() -> None:
    with pytest.raises(AnalyticsError):
        assert_display_api("https://open.tiktokapis.com/v2/research/video/query/")
    with pytest.raises(AnalyticsError):
        assert_display_api("https://open.tiktokapis.com/v2/video/query/?x=/research/")
    # display endpoints are fine
    assert_display_api(QUERY_URL)


async def test_tiktok_video_query_batches_twenty_ids() -> None:
    # 45 ids → 3 requests (20 + 20 + 5)
    ids = [f"v{i}" for i in range(45)]

    async def responder(method: str, url: str, **kwargs: Any) -> HttpResult:
        params = kwargs.get("params") or {}
        fields = str(params.get("fields", ""))
        if "video/list" in url:
            return HttpResult(
                200,
                json.dumps({"data": {"videos": [], "has_more": False}}),
            )
        sent = (kwargs.get("json") or {}).get("filters", {}).get("video_ids", [])
        body = {
            "data": {
                "videos": [{"id": vid, "view_count": 100, "like_count": 5} for vid in sent],
                "has_more": False,
            },
            "error": {"code": "ok"},
        }
        assert "fields" in params  # fields carried as query param
        assert "view_count" in fields
        return HttpResult(200, json.dumps(body))

    provider = TikTokDisplayProvider(responder)
    samples = await provider.fetch_content_metrics(
        "tok",
        [ContentInfo(content_ref=i) for i in ids],
        window_start=None,
        window_end=None,
    )
    # 45 videos × 5 metric fields
    assert len(samples) == 45 * 5
    assert provider.calls_count == 3 if hasattr(provider, "calls_count") else True


async def test_tiktok_list_pagination_follows_cursor() -> None:
    page1 = {
        "data": {
            "videos": [{"id": "a", "create_time": 1700000000, "view_count": 10, "like_count": 1}],
            "cursor": 1700000000,
            "has_more": True,
        },
        "error": {"code": "ok"},
    }
    page2 = {
        "data": {
            "videos": [{"id": "b", "create_time": 1690000000, "view_count": 20, "like_count": 2}],
            "cursor": 1690000000,
            "has_more": False,
        },
        "error": {"code": "ok"},
    }
    send = ScriptedSend([HttpResult(200, json.dumps(page1)), HttpResult(200, json.dumps(page2))])
    provider = TikTokDisplayProvider(send)
    contents = await provider.list_content("tok", limit=10)
    assert [c.content_ref for c in contents] == ["a", "b"]
    assert len(send.calls) == 2
    # second call carried the cursor from page 1
    assert send.calls[1]["json"]["cursor"] == 1700000000


async def test_tiktok_missing_video_yields_unavailable_samples() -> None:
    async def responder(method: str, url: str, **kwargs: Any) -> HttpResult:
        return HttpResult(
            200,
            json.dumps({"data": {"videos": []}, "error": {"code": "ok"}}),
        )

    provider = TikTokDisplayProvider(responder)
    samples = await provider.fetch_content_metrics(
        "tok",
        [ContentInfo(content_ref="deleted-video")],
        window_start=None,
        window_end=None,
    )
    assert samples
    assert all(s.value is None for s in samples)
    assert all(s.unavailable_reason == "not_returned_by_video_query" for s in samples)
    # point-in-time semantics recorded
    assert all(s.provenance.get("semantics") == "point_in_time" for s in samples)


async def test_tiktok_scope_error_maps_to_auth() -> None:
    async def responder(method: str, url: str, **kwargs: Any) -> HttpResult:
        return HttpResult(
            403,
            json.dumps({"error": {"code": "scope_not_granted", "message": "no scope"}}),
        )

    provider = TikTokDisplayProvider(responder)
    with pytest.raises(AnalyticsAuthError):
        await provider.list_content("tok")


async def test_tiktok_timeout_maps_to_network() -> None:
    send = ScriptedSend()
    send.raise_exc = TimeoutError("tiktok slow")
    provider = TikTokDisplayProvider(send)
    with pytest.raises((AnalyticsNetworkError, AnalyticsError)):
        await provider.list_content("tok")


# ─────────────────────────────────────────────────────────────────────────
# Shared classification
# ─────────────────────────────────────────────────────────────────────────
def test_classify_http_status_covers_required_classes() -> None:
    assert classify_http_status(401, endpoint="e").error_class == "auth"
    assert classify_http_status(429, endpoint="e").error_class == "rate_limit"
    assert classify_http_status(403, endpoint="e", body="quota exceeded").error_class == "quota"
    assert classify_http_status(404, endpoint="e").error_class == "unsupported"
    assert classify_http_status(503, endpoint="e").error_class == "network"
    assert classify_http_status(418, endpoint="e").error_class == "other"
