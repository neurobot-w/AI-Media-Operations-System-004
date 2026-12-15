"""Provider contract shared by the YouTube/Instagram/TikTok adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol


@dataclass(slots=True)
class PublishRequest:
    """Everything a provider needs to transfer one publication."""

    publication_id: str
    platform: str
    title: str
    description: str
    privacy: str
    media_path: Path
    scheduled_at: datetime | None = None  # naive UTC
    cover_path: Path | None = None
    media_url: str | None = None  # public/pull URL when the provider fetches remote media
    disclosures: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    consent_confirmed: bool = False
    subtitle_paths: list[Path] = field(default_factory=list)  # SRT/VTT where authorized


@dataclass(slots=True)
class PublishResult:
    """Outcome of a provider operation — remote identifiers only on success."""

    state: str  # platform-mapped publication state
    remote_id: str | None = None
    remote_url: str | None = None
    provider_status: str | None = None
    session_ref: str | None = None  # resumable URI / container id / publish id
    session_kind: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)
    message: str = ""


@dataclass(slots=True)
class StatusResult:
    state: str
    provider_status: str
    remote_id: str | None = None
    remote_url: str | None = None
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class PublishingProvider(Protocol):
    platform: str

    async def publish(
        self, request: PublishRequest, tokens: dict[str, Any], http: Any
    ) -> PublishResult: ...

    async def poll(
        self, session_ref: str, tokens: dict[str, Any], http: Any, *, kind: str = ""
    ) -> StatusResult: ...
