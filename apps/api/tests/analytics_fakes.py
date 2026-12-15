"""Synthetic fixtures + fake providers for Phase 10 analytics tests.

EVERY value in this module is labelled ``SYNTHETIC_DATASET`` — these fixtures
never mix with live platform data (the fakes replace the HTTP transport
entirely, so no network path exists in tests).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.services.analytics.providers.base import (
    ContentInfo,
    MetricSample,
    RetentionSample,
)

SYNTHETIC_DATASET = "synthetic_phase10_test_fixture"
SYNTHETIC_PROVENANCE = {"dataset": SYNTHETIC_DATASET, "live": False}

_NOW = datetime.now(UTC).replace(tzinfo=None)
WINDOW_END = _NOW - timedelta(hours=72)
WINDOW_START = WINDOW_END - timedelta(days=7)

# 1 YouTube long-form + 2 shorts, 1 IG Reel, 1 TikTok video.
YT_LONG = "synthetic-yt-long-1"
YT_SHORT_1 = "synthetic-yt-short-1"
YT_SHORT_2 = "synthetic-yt-short-2"  # comments deliberately missing
IG_REEL = "synthetic-ig-reel-1"
TT_VIDEO = "synthetic-tt-video-1"

YT_CONTENT = [
    ContentInfo(
        content_ref=YT_LONG,
        title="Synthetic Long-form: The Full Story #documentary",
        published_at=_NOW - timedelta(days=10),
        duration_seconds=600,
        extra={"video_description": "A synthetic long-form fixture #synthetic"},
    ),
    ContentInfo(
        content_ref=YT_SHORT_1,
        title="Synthetic Short One: 5 facts",
        published_at=_NOW - timedelta(days=5),
        duration_seconds=45,
        extra={"video_description": "short #synthetic"},
    ),
    ContentInfo(
        content_ref=YT_SHORT_2,
        title="Synthetic Short Two: 8 facts?",
        published_at=_NOW - timedelta(days=3),
        duration_seconds=50,
        extra={"video_description": "short two #synthetic #facts"},
    ),
]

IG_CONTENT = [
    ContentInfo(
        content_ref=IG_REEL,
        title="Synthetic Reel: morning routine",
        published_at=_NOW - timedelta(days=4),
        duration_seconds=30,
        extra={"caption": "Synthetic reel caption #synthetic"},
    ),
]

TT_CONTENT = [
    ContentInfo(
        content_ref=TT_VIDEO,
        title="Synthetic TikTok: 3 beats",
        published_at=_NOW - timedelta(days=6),
        duration_seconds=28,
        extra={"video_description": "synthetic tiktok #synthetic"},
    ),
]


def _sample(
    metric_key: str,
    value: float | None,
    content_ref: str | None,
    *,
    account_ref: str | None = None,
    reason: str | None = None,
) -> MetricSample:
    return MetricSample(
        metric_key=metric_key,
        value=value,
        content_ref=content_ref,
        account_ref=account_ref,
        window_start=WINDOW_START,
        window_end=WINDOW_END,
        source_endpoint="fake://synthetic",
        unavailable_reason=reason,
        provenance=dict(SYNTHETIC_PROVENANCE),
    )


class FakeAnalyticsProvider:
    """In-memory provider returning the synthetic dataset (per platform)."""

    def __init__(self, platform: str) -> None:
        self.platform = platform
        self.calls: list[str] = []

    def _content(self) -> list[ContentInfo]:
        return {
            "youtube": YT_CONTENT,
            "instagram": IG_CONTENT,
            "tiktok": TT_CONTENT,
        }[self.platform]

    async def list_content(self, token: str, *, limit: int = 100) -> list[ContentInfo]:
        self.calls.append("list_content")
        return list(self._content())[:limit]

    async def fetch_content_metrics(
        self,
        token: str,
        content: list[ContentInfo],
        *,
        window_start: datetime | None,
        window_end: datetime | None,
    ) -> list[MetricSample]:
        self.calls.append("fetch_content_metrics")
        out: list[MetricSample] = []
        for info in content:
            ref = info.content_ref
            if self.platform == "youtube":
                base: dict[str, float | None] = {
                    "yt_views": 400.0
                    if ref == YT_LONG
                    else (1200.0 if ref == YT_SHORT_1 else 900.0),
                    "yt_likes": 40.0,
                    "yt_comments": 8.0 if ref != YT_SHORT_2 else None,
                    "yt_shares": 4.0,
                    "yt_average_view_duration_seconds": 180.0,
                    "yt_subscribers_gained": 3.0,
                }
                if ref == YT_LONG:
                    base["yt_views"] = 400.0  # below baseline candidate
                for key, value in base.items():
                    out.append(
                        _sample(
                            key,
                            value,
                            ref,
                            account_ref="synthetic-yt-channel",
                            reason=("synthetic_missing" if value is None else None),
                        )
                    )
            elif self.platform == "instagram":
                for key, value in {
                    "ig_views": 700.0,
                    "ig_reach": 650.0,
                    "ig_likes": 90.0,
                    "ig_comments": 12.0,
                    "ig_shares": 10.0,
                    "ig_saved": 15.0,
                    "ig_total_interactions": 127.0,
                }.items():
                    out.append(
                        _sample(
                            key,
                            value,
                            ref,
                            account_ref="synthetic-ig-account",
                        )
                    )
            else:  # tiktok
                for key, value in {
                    "tt_views": 1500.0,
                    "tt_likes": 220.0,
                    "tt_comments": 30.0,
                    "tt_shares": 45.0,
                    "tt_duration_seconds": 28.0,
                }.items():
                    out.append(
                        _sample(
                            key,
                            value,
                            ref,
                            account_ref="synthetic-tt-account",
                        )
                    )
        return out

    async def fetch_account_metrics(
        self,
        token: str,
        *,
        window_start: datetime | None,
        window_end: datetime | None,
    ) -> list[MetricSample]:
        self.calls.append("fetch_account_metrics")
        if self.platform == "youtube":
            return [
                _sample("yt_views", 2500.0, None, account_ref="synthetic-yt-channel"),
                _sample("yt_subscribers_gained", 12.0, None, account_ref="synthetic-yt-channel"),
            ]
        if self.platform == "instagram":
            return [
                _sample("ig_follower_count", 480.0, None, account_ref="synthetic-ig-account"),
                _sample("ig_accounts_engaged", 210.0, None, account_ref="synthetic-ig-account"),
            ]
        return [
            _sample("tt_views", 1500.0, None, account_ref="synthetic-tt-account"),
        ]

    async def fetch_retention(self, token: str, content: ContentInfo) -> list[RetentionSample]:
        self.calls.append("fetch_retention")
        if self.platform != "youtube" or content.content_ref != YT_LONG:
            from app.services.analytics.errors import AnalyticsUnsupportedError

            raise AnalyticsUnsupportedError(
                f"{self.platform} exposes no retention curve",
                endpoint="fake://retention",
            )
        out: list[RetentionSample] = []
        for i in range(10):
            ratio = round(0.05 + i * 0.1, 2)
            out.append(
                RetentionSample(
                    ratio=ratio,
                    segment_index=i,
                    audience_watch_ratio=round(0.95 - i * 0.065, 3),
                    relative_retention_performance=round(0.62 - i * 0.035, 3),
                    started_watching=100.0 - i * 8,
                    stopped_watching=10.0 + i * 6,
                    total_segment_impressions=400.0 - i * 25,
                )
            )
        return out


def all_fake_providers() -> dict[str, FakeAnalyticsProvider]:
    return {
        "youtube": FakeAnalyticsProvider("youtube"),
        "instagram": FakeAnalyticsProvider("instagram"),
        "tiktok": FakeAnalyticsProvider("tiktok"),
    }


async def fake_token_resolver(platform: str, account_ref: str | None) -> str:
    return f"synthetic-token-{platform}"


def make_settings(**overrides: Any) -> Any:
    from app.core.config import Settings
    from pydantic import SecretStr

    base: dict[str, Any] = {
        "environment": "test",
        "database_url": "sqlite+aiosqlite:///:memory:",
        "redis_url": "redis://localhost:6379/0",
        "admin_api_token": SecretStr("unit-test-admin-token-0123456789"),
        "analytics_min_sample_size": 2,
        "analytics_llm_interpretation_enabled": False,
    }
    base.update(overrides)
    return Settings(**base)
