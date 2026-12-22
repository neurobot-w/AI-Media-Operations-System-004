from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr, ValidationError

from app.connectors.base import ConnectorError, SearchRequest, SearchResult, UsageRecorder
from app.connectors.cache import ConnectorCache

logger = logging.getLogger(__name__)


class TavilySearchProvider:
    """Tavily Search API adapter behind the provider-neutral SearchProvider interface."""

    name = "tavily"
    endpoint = "https://api.tavily.com/search"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        timeout_seconds: float = 15,
        max_retries: int = 2,
        cache: ConnectorCache | None = None,
        cache_ttl_seconds: int = 1800,
        usage_recorder: UsageRecorder | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self.cache = cache
        self.cache_ttl_seconds = cache_ttl_seconds
        self.usage_recorder = usage_recorder
        self._client = client or httpx.AsyncClient(timeout=timeout_seconds)
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip())

    async def search(self, request: SearchRequest) -> list[SearchResult]:
        if not self.configured:
            raise ConnectorError(
                self.name,
                "not_configured",
                safe_message=(
                    "Web search is not configured. Add a Tavily API key "
                    "or use manual research leads."
                ),
            )
        query_data = request.model_dump(mode="json", exclude_none=True)
        cache_identity = {"query": query_data}
        if self.cache:
            cached = await self.cache.get(self.name, cache_identity)
            if isinstance(cached, list):
                try:
                    return [SearchResult.model_validate(item) for item in cached]
                except ValidationError:
                    logger.warning("search_cache_entry_invalid", extra={"provider": self.name})

        body: dict[str, Any] = {
            "api_key": self._api_key.get_secret_value(),
            "query": request.query,
            "search_depth": request.search_depth,
            "max_results": request.max_results,
            "include_answer": False,
            "include_raw_content": bool(request.include_raw_content),
            "include_images": False,
        }
        if request.include_domains:
            body["include_domains"] = request.include_domains
        if request.topic:
            body["topic"] = request.topic
        if request.days and request.topic == "news":
            body["days"] = request.days
        results = await self._request(body)
        if self.cache:
            await self.cache.set(
                self.name,
                cache_identity,
                [result.model_dump(mode="json") for result in results],
                ttl_seconds=self.cache_ttl_seconds,
            )
        return results

    async def _request(self, body: dict[str, Any]) -> list[SearchResult]:
        for attempt in range(self._max_retries + 1):
            outcome = "success"
            try:
                response = await self._client.post(self.endpoint, json=body)
                if response.status_code == 429 or response.status_code >= 500:
                    outcome = "retryable_error"
                    if attempt < self._max_retries:
                        await asyncio.sleep(min(0.5 * (2**attempt), 4.0))
                        continue
                    raise ConnectorError(
                        self.name,
                        "rate_limited" if response.status_code == 429 else "service_unavailable",
                        retryable=True,
                    )
                if response.status_code in {401, 403}:
                    outcome = "authentication_error"
                    raise ConnectorError(
                        self.name,
                        "authentication",
                        safe_message=(
                            "Web search authentication failed; check the configured key "
                            "and provider access."
                        ),
                    )
                if response.status_code >= 400:
                    outcome = "request_error"
                    raise ConnectorError(
                        self.name,
                        "invalid_request",
                        safe_message="The web-search provider rejected the request.",
                    )
                payload = response.json()
                raw_results = payload.get("results") if isinstance(payload, dict) else None
                if not isinstance(raw_results, list):
                    outcome = "malformed_response"
                    raise ConnectorError(
                        self.name,
                        "malformed_response",
                        safe_message=(
                            "The web-search provider returned an unexpected response shape."
                        ),
                    )
                results: list[SearchResult] = []
                for item in raw_results:
                    if not isinstance(item, dict):
                        continue
                    raw_url = item.get("url")
                    raw_title = item.get("title")
                    if (
                        not isinstance(raw_url, str)
                        or not isinstance(raw_title, str)
                        or not raw_title.strip()
                    ):
                        continue
                    published = item.get("published_date")
                    published_at = (
                        self._parse_date(published) if isinstance(published, str) else None
                    )
                    publisher = urlsplit(raw_url).hostname or "Unknown"
                    excerpt = item.get("content")
                    if not isinstance(excerpt, str):
                        excerpt = ""
                    page_text = item.get("raw_content")
                    full_text = isinstance(page_text, str) and len(page_text.split()) >= 80
                    if full_text:
                        excerpt = page_passage(page_text, excerpt)
                    results.append(
                        SearchResult(
                            title=raw_title.strip()[:1000],
                            url=raw_url,
                            publisher=publisher[:300],
                            published_at=published_at,
                            excerpt=excerpt[:5000],
                            source_type="search_snippet",
                            provider=self.name,
                            metadata={
                                "relevance_score": item.get("score")
                                if isinstance(item.get("score"), (int, float))
                                else None,
                                "published_date_available": published_at is not None,
                                "full_text": full_text,
                            },
                        )
                    )
                if self.usage_recorder:
                    await self.usage_recorder(
                        provider=self.name,
                        operation="search",
                        outcome=outcome,
                        quota_units=None,
                        usage_metadata={"result_count": len(results)},
                    )
                return results
            except ConnectorError:
                if self.usage_recorder:
                    await self.usage_recorder(
                        provider=self.name,
                        operation="search",
                        outcome=outcome,
                        quota_units=None,
                        usage_metadata={},
                    )
                raise
            except httpx.TimeoutException:
                outcome = "timeout"
                if attempt < self._max_retries:
                    await asyncio.sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                if self.usage_recorder:
                    await self.usage_recorder(
                        provider=self.name,
                        operation="search",
                        outcome=outcome,
                        quota_units=None,
                        usage_metadata={},
                    )
                raise ConnectorError(self.name, "timeout", retryable=True) from None
            except httpx.NetworkError:
                outcome = "network_error"
                if attempt < self._max_retries:
                    await asyncio.sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                if self.usage_recorder:
                    await self.usage_recorder(
                        provider=self.name,
                        operation="search",
                        outcome=outcome,
                        quota_units=None,
                        usage_metadata={},
                    )
                raise ConnectorError(self.name, "network", retryable=True) from None
            except (ValueError, TypeError):
                if self.usage_recorder:
                    await self.usage_recorder(
                        provider=self.name,
                        operation="search",
                        outcome="malformed_response",
                        quota_units=None,
                        usage_metadata={},
                    )
                raise ConnectorError(self.name, "malformed_response") from None
        raise ConnectorError(self.name, "unknown")

    @staticmethod
    def _parse_date(value: str) -> datetime | None:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)

    async def test_connection(self) -> bool:
        return bool(
            await self.search(SearchRequest(query="history international relations", max_results=1))
        )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


_PAGE_NOISE = re.compile(
    r"^(?:\W*(?:subscribe|sign up|sign in|log in|advertisement|share this|read more|"
    r"related|cookie|newsletter|follow us|skip to|menu|search|privacy|terms)\b.*|"
    r"!?\[.*?\]\(.*?\)|https?://\S+|[#*|>\-=_ ]*)$",
    re.I,
)


def page_passage(page_text: str, snippet: str, *, limit: int = 5000) -> str:
    """The readable prose of a fetched page, starting near what the search matched.

    Menus, link lists and sign-up prompts are dropped; what is left is cut to ``limit``
    characters at a sentence end, beginning with the paragraph that holds the snippet
    so the part of a long article that is about the subject is the part that is kept.
    """
    lines = []
    for raw in page_text.splitlines():
        line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", raw)
        line = " ".join(re.sub(r"[#*_`>|]+", " ", line).split())
        if len(line.split()) < 8 or _PAGE_NOISE.match(line):
            continue
        lines.append(line)
    if not lines:
        return snippet
    start = 0
    probe = " ".join(snippet.split()[:6]).casefold()
    if probe:
        for index, line in enumerate(lines):
            if probe in line.casefold():
                start = max(0, index - 2)
                break
    text = " ".join(lines[start:])
    if len(text) < 600 and start:
        text = " ".join(lines)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[: end + 1] if end > limit * 0.6 else cut
