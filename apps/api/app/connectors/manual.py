from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.connectors.base import SearchResult


class ManualResearchConnector:
    """Normalizes user-supplied research leads without treating them as verified facts."""

    name = "manual"

    @property
    def configured(self) -> bool:
        return True

    def normalize(
        self,
        *,
        title: str,
        source_url: str | None = None,
        publisher: str | None = None,
        excerpt: str = "",
        publication_date: datetime | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SearchResult | None:
        if not source_url:
            return None
        return SearchResult(
            title=title,
            url=source_url,
            publisher=publisher or "User-provided lead",
            published_at=publication_date,
            excerpt=excerpt[:5000],
            source_type="manual_lead",
            provider=self.name,
            metadata={
                **(metadata or {}),
                "manual": True,
                "retrieved_at": datetime.now(UTC).isoformat(),
            },
        )
