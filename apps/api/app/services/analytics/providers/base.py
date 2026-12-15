"""Provider protocol + shared value objects for Phase 10 collection.

Providers are transport-injected: production code passes an httpx-backed
``send`` callable, tests pass fakes (401/quota/unsupported/pagination/delay
scenarios) without any network access. Providers never touch the database —
collectors persist what providers return.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol


@dataclass(slots=True)
class HttpResult:
    status_code: int
    body: str = ""

    def json(self) -> Any:
        import json as _json

        try:
            return _json.loads(self.body) if self.body else None
        except _json.JSONDecodeError:
            return None


SendCallable = Callable[..., Awaitable[HttpResult]]


@dataclass(slots=True)
class MetricSample:
    """One collected metric value exactly as the platform reported it."""

    metric_key: str
    value: float | None  # None = platform said "unavailable" (missing ≠ zero)
    content_ref: str | None = None
    account_ref: str | None = None
    dimensions: dict[str, Any] = field(default_factory=dict)
    window_start: datetime | None = None
    window_end: datetime | None = None
    source_endpoint: str = ""
    unavailable_reason: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RetentionSample:
    """One structurally-intact retention curve point."""

    ratio: float
    segment_index: int
    audience_watch_ratio: float | None = None
    relative_retention_performance: float | None = None
    started_watching: float | None = None
    stopped_watching: float | None = None
    total_segment_impressions: float | None = None


@dataclass(slots=True)
class ContentInfo:
    """Published-content descriptor discovered during enumeration."""

    content_ref: str
    title: str = ""
    published_at: datetime | None = None
    duration_seconds: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class AnalyticsProvider(Protocol):
    platform: str

    async def list_content(self, token: str, *, limit: int = 100) -> list[ContentInfo]: ...

    async def fetch_content_metrics(
        self,
        token: str,
        content: list[ContentInfo],
        *,
        window_start: datetime | None,
        window_end: datetime | None,
    ) -> list[MetricSample]: ...

    async def fetch_account_metrics(
        self,
        token: str,
        *,
        window_start: datetime | None,
        window_end: datetime | None,
    ) -> list[MetricSample]: ...

    async def fetch_retention(self, token: str, content: ContentInfo) -> list[RetentionSample]: ...


def as_date(value: datetime | None) -> date | None:
    return value.date() if value is not None else None


def epoch_seconds(value: datetime) -> int:
    """Naive-UTC datetime → unix epoch seconds."""
    from datetime import UTC

    return int(value.replace(tzinfo=UTC).timestamp())
