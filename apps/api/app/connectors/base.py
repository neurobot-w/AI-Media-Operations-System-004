from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class ConnectorError(Exception):
    def __init__(
        self,
        provider: str,
        category: str,
        *,
        retryable: bool = False,
        safe_message: str | None = None,
    ) -> None:
        self.provider = provider
        self.category = category
        self.retryable = retryable
        self.safe_message = safe_message or f"{provider} connector failed ({category})."
        super().__init__(self.safe_message)


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=500)
    max_results: int = Field(default=5, ge=1, le=20)
    published_after: datetime | None = None
    search_depth: Literal["basic", "advanced"] = "basic"
    topic: Literal["general", "news"] | None = None
    days: int | None = Field(default=None, ge=1, le=30)
    # Only these sites ("newyorker.com"); a provider without the filter ignores it.
    include_domains: list[str] | None = Field(default=None, max_length=300)
    # Ask for the text of each page, not only the search engine's snippet. Research
    # needs sentences it can quote; a snippet is two lines chosen by the engine.
    include_raw_content: bool = False


class SearchResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(min_length=1, max_length=1000)
    url: HttpUrl
    publisher: str = Field(default="Unknown", max_length=300)
    author: str | None = Field(default=None, max_length=300)
    published_at: datetime | None = None
    excerpt: str = Field(default="", max_length=5000)
    source_type: str = "search_snippet"
    provider: str
    metadata: dict[str, object] = Field(default_factory=dict)


class SearchProvider(Protocol):
    name: str

    @property
    def configured(self) -> bool: ...

    async def search(self, request: SearchRequest) -> list[SearchResult]: ...

    async def close(self) -> None: ...


class ChannelMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")

    channel_id: str
    channel_url: str
    title: str
    description: str | None = None
    handle: str | None = None
    thumbnail_url: HttpUrl | None = None
    uploads_playlist_id: str | None = None
    subscriber_count: int | None = None
    view_count: int | None = None
    video_count: int | None = None
    hidden_subscriber_count: bool = False
    metadata: dict[str, object] = Field(default_factory=dict)


class VideoMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")

    video_id: str
    channel_id: str
    title: str
    description: str = ""
    published_at: datetime | None = None
    duration_seconds: int | None = None
    view_count: int | None = None
    like_count: int | None = None
    comment_count: int | None = None
    thumbnail_url: HttpUrl | None = None
    category_id: str | None = None
    video_url: HttpUrl
    metrics_available: list[str] = Field(default_factory=list)
    metadata: dict[str, object] = Field(default_factory=dict)


class PlatformConnector(Protocol):
    name: str

    def status(self) -> dict[str, object]: ...


UsageRecorder = Callable[..., Awaitable[object]]
