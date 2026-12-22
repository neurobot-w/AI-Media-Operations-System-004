from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import socket
from collections.abc import Callable
from datetime import UTC, datetime
from html.parser import HTMLParser
from io import BytesIO
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.connectors.base import ConnectorError, SearchProvider, SearchRequest, UsageRecorder
from app.core.config import Settings


class ResearchDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=1000)
    url: str | None = Field(default=None, max_length=2000)
    publisher: str = Field(default="Unknown", max_length=300)
    author: str | None = Field(default=None, max_length=300)
    published_at: datetime | None = None
    event_date: datetime | None = None
    source_type: str = "unverified"
    provider: str
    access_level: str = "metadata_only"
    license_name: str | None = None
    excerpt: str = Field(default="", max_length=5000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ResearchSearchProvider:
    name = "research_provider"

    def __init__(
        self,
        *,
        timeout_seconds: float,
        max_results: int,
        usage_recorder: UsageRecorder | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_results = max_results
        self.usage_recorder = usage_recorder
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            headers={"User-Agent": "NeuroDocumentaryResearch/1.0 (+public catalog search)"},
        )

    @property
    def configured(self) -> bool:
        return True

    async def search(self, query: str, *, max_results: int) -> list[ResearchDocument]:
        raise NotImplementedError

    async def _record(self, outcome: str, result_count: int = 0) -> None:
        if self.usage_recorder is not None:
            await self.usage_recorder(
                provider=self.name,
                operation="research_search",
                outcome=outcome,
                quota_units=None,
                usage_metadata={"result_count": result_count},
            )

    def _max(self, max_results: int) -> int:
        return max(1, min(max_results, self.max_results))

    async def close(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _safe_url(value: object) -> str | None:
        if not isinstance(value, str) or len(value) > 2000:
            return None
        parsed = urlsplit(value.strip())
        if parsed.scheme.lower() not in {"https", "http"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password:
            return None
        return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path, parsed.query, ""))

    async def _get_json(self, url: str, params: dict[str, str | int]) -> dict[str, Any]:
        try:
            response = await self._client.get(url, params=params)
        except httpx.TimeoutException:
            raise ConnectorError(self.name, "timeout", retryable=True) from None
        except httpx.NetworkError:
            raise ConnectorError(self.name, "network", retryable=True) from None
        if response.status_code in {401, 403}:
            raise ConnectorError(
                self.name, "access_denied", safe_message="Provider access was denied."
            )
        if response.status_code == 429:
            raise ConnectorError(self.name, "rate_limited", retryable=True)
        if response.status_code >= 500:
            raise ConnectorError(self.name, "service_unavailable", retryable=True)
        if response.status_code >= 400:
            raise ConnectorError(self.name, "provider_request_rejected")
        try:
            parsed = response.json()
        except ValueError:
            raise ConnectorError(self.name, "malformed_response") from None
        if not isinstance(parsed, dict):
            raise ConnectorError(self.name, "malformed_response")
        return parsed


class OpenAlexResearchConnector(ResearchSearchProvider):
    name = "openalex"
    endpoint = "https://api.openalex.org/works"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        timeout_seconds: float,
        max_results: int,
        usage_recorder: UsageRecorder | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            timeout_seconds=timeout_seconds,
            max_results=max_results,
            usage_recorder=usage_recorder,
            transport=transport,
        )
        self._api_key = api_key

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip())

    async def search(self, query: str, *, max_results: int) -> list[ResearchDocument]:
        key = self._api_key.get_secret_value().strip()
        if not key:
            await self._record("not_configured")
            return []
        params: dict[str, str | int] = {
            "search": query[:500],
            "per-page": self._max(max_results),
            "select": (
                "id,doi,title,publication_date,authorships,primary_location,"
                "open_access,abstract_inverted_index,type"
            ),
        }
        if key:
            # OpenAlex's API accepts its API key as a query parameter, not a bearer token.
            params["api_key"] = key
        outcome = "success"
        try:
            response = await self._client.get(self.endpoint, params=params)
            if response.status_code in {401, 403}:
                raise ConnectorError(
                    self.name, "access_denied", safe_message="OpenAlex access was denied."
                )
            if response.status_code == 429:
                raise ConnectorError(self.name, "rate_limited", retryable=True)
            if response.status_code >= 500:
                raise ConnectorError(self.name, "service_unavailable", retryable=True)
            if response.status_code >= 400:
                raise ConnectorError(self.name, "provider_request_rejected")
            payload = response.json()
            items = payload.get("results", []) if isinstance(payload, dict) else []
            if not isinstance(items, list):
                raise ConnectorError(self.name, "malformed_response")
            output: list[ResearchDocument] = []
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get("title"), str):
                    continue
                location = item.get("primary_location")
                location = location if isinstance(location, dict) else {}
                source = location.get("source")
                source = source if isinstance(source, dict) else {}
                authorships = item.get("authorships")
                authorships = authorships if isinstance(authorships, list) else []
                author_names = [
                    str((entry.get("author") or {}).get("display_name", ""))
                    for entry in authorships[:3]
                    if isinstance(entry, dict) and isinstance(entry.get("author"), dict)
                ]
                published = _parse_provider_date(item.get("publication_date"))
                doi = item.get("doi")
                open_access = item.get("open_access")
                abstract = _abstract_from_inverted_index(item.get("abstract_inverted_index"))
                raw_url = location.get("landing_page_url")
                if not isinstance(raw_url, str) or not raw_url.strip():
                    raw_url = (
                        doi if isinstance(doi, str) and doi.startswith("http") else item.get("id")
                    )
                url = self._safe_url(raw_url)
                output.append(
                    ResearchDocument(
                        title=item["title"].strip()[:1000] or "Untitled scholarly work",
                        url=url,
                        publisher=str(source.get("display_name") or "Scholarly publisher")[:300],
                        author=", ".join(name for name in author_names if name)[:300] or None,
                        published_at=published,
                        source_type="academic",
                        provider=self.name,
                        access_level="catalog_metadata_and_abstract",
                        license_name=("OpenAlex catalog data: CC0; work license is not implied"),
                        excerpt=abstract[:1600],
                        metadata={
                            "openalex_id": str(item.get("id", ""))[:300],
                            "doi": str(doi)[:300] if doi else None,
                            "work_type": str(item.get("type", ""))[:80],
                            "is_oa": bool(open_access.get("is_oa"))
                            if isinstance(open_access, dict)
                            else None,
                            "oa_status": str(open_access.get("oa_status", ""))[:80]
                            if isinstance(open_access, dict)
                            else None,
                        },
                    )
                )
            await self._record(outcome, len(output))
            return output
        except ConnectorError:
            await self._record("provider_error")
            raise
        except (ValueError, TypeError, KeyError):
            await self._record("malformed_response")
            raise ConnectorError(self.name, "malformed_response") from None
        except httpx.TimeoutException:
            await self._record("timeout")
            raise ConnectorError(self.name, "timeout", retryable=True) from None
        except httpx.NetworkError:
            await self._record("network_error")
            raise ConnectorError(self.name, "network", retryable=True) from None


class LibraryOfCongressResearchConnector(ResearchSearchProvider):
    name = "library_of_congress"
    endpoint = "https://www.loc.gov/search/"

    async def search(self, query: str, *, max_results: int) -> list[ResearchDocument]:
        try:
            payload = await self._get_json(
                self.endpoint,
                {"q": query[:500], "fo": "json", "c": self._max(max_results)},
            )
            results = payload.get("results", [])
            if not isinstance(results, list):
                raise ConnectorError(self.name, "malformed_response")
            output: list[ResearchDocument] = []
            for item in results:
                if not isinstance(item, dict):
                    continue
                title = item.get("title")
                if not isinstance(title, str) or not title.strip():
                    continue
                description = item.get("description")
                if isinstance(description, list):
                    excerpt = " ".join(str(part) for part in description[:3])
                elif isinstance(description, str):
                    excerpt = description
                else:
                    excerpt = ""
                contributors = item.get("contributor")
                if isinstance(contributors, list):
                    author = ", ".join(str(value) for value in contributors[:3])[:300]
                elif isinstance(contributors, str):
                    author = contributors[:300]
                else:
                    author = None
                publisher = item.get("partof") or item.get("repository") or "Library of Congress"
                if isinstance(publisher, list):
                    publisher = publisher[0] if publisher else "Library of Congress"
                output.append(
                    ResearchDocument(
                        title=title.strip()[:1000],
                        url=self._safe_url(item.get("url") or item.get("id")),
                        publisher=str(publisher)[:300],
                        author=author or None,
                        published_at=_parse_provider_date(item.get("date")),
                        source_type="government_institutional",
                        provider=self.name,
                        access_level="public_catalog_metadata",
                        excerpt=excerpt[:1600],
                        metadata={
                            "item_id": str(item.get("id", ""))[:300],
                            "resource_type": str(item.get("original_format", ""))[:100],
                            "digitized": bool(item.get("digitized"))
                            if isinstance(item.get("digitized"), bool)
                            else None,
                        },
                    )
                )
            await self._record("success", len(output))
            return output
        except ConnectorError:
            await self._record("provider_error")
            raise
        except (ValueError, TypeError, KeyError):
            await self._record("malformed_response")
            raise ConnectorError(self.name, "malformed_response") from None


class SmithsonianResearchConnector(ResearchSearchProvider):
    name = "smithsonian"
    endpoint = "https://api.si.edu/openaccess/api/v1.0/search"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        timeout_seconds: float,
        max_results: int,
        usage_recorder: UsageRecorder | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            timeout_seconds=timeout_seconds,
            max_results=max_results,
            usage_recorder=usage_recorder,
            transport=transport,
        )
        self._api_key = api_key

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip())

    async def search(self, query: str, *, max_results: int) -> list[ResearchDocument]:
        key = self._api_key.get_secret_value().strip()
        if not key:
            await self._record("not_configured")
            return []
        try:
            payload = await self._get_json(
                self.endpoint,
                {"q": query[:500], "rows": self._max(max_results), "api_key": key},
            )
            response = payload.get("response")
            rows = response.get("rows", []) if isinstance(response, dict) else []
            if not isinstance(rows, list):
                raise ConnectorError(self.name, "malformed_response")
            output: list[ResearchDocument] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                content = row.get("content")
                content = content if isinstance(content, dict) else {}
                descriptive = content.get("descriptiveNonRepeating")
                descriptive = descriptive if isinstance(descriptive, dict) else {}
                freetext = content.get("freetext")
                freetext = freetext if isinstance(freetext, dict) else {}
                title_value = freetext.get("title")
                title = _smithsonian_text(title_value)
                if not title:
                    continue
                description = _smithsonian_text(freetext.get("notes")) or _smithsonian_text(
                    freetext.get("description")
                )
                date_text = _smithsonian_text(freetext.get("date"))
                record_link = descriptive.get("record_link") or descriptive.get("online_media")
                publisher = (
                    content.get("unitCode")
                    or content.get("data_source")
                    or "Smithsonian Institution"
                )
                output.append(
                    ResearchDocument(
                        title=title[:1000],
                        url=self._safe_url(record_link),
                        publisher=str(publisher)[:300],
                        published_at=_parse_provider_date(date_text),
                        source_type="government_institutional",
                        provider=self.name,
                        access_level="public_collection_metadata",
                        license_name=(
                            "Item-level rights and reuse terms must be checked at the record"
                        ),
                        excerpt=description[:1600],
                        metadata={
                            "record_id": str(row.get("id", ""))[:300],
                            "unit_code": str(content.get("unitCode", ""))[:80],
                            "media_count": len(
                                content.get("descriptiveNonRepeating", {})
                                .get("online_media", {})
                                .get("media", [])
                            )
                            if isinstance(content.get("descriptiveNonRepeating"), dict)
                            and isinstance(
                                content.get("descriptiveNonRepeating", {}).get("online_media"), dict
                            )
                            and isinstance(
                                content.get("descriptiveNonRepeating", {})
                                .get("online_media", {})
                                .get("media"),
                                list,
                            )
                            else None,
                        },
                    )
                )
            await self._record("success", len(output))
            return output
        except ConnectorError:
            await self._record("provider_error")
            raise
        except (ValueError, TypeError, KeyError):
            await self._record("malformed_response")
            raise ConnectorError(self.name, "malformed_response") from None


class WikipediaResearchConnector(ResearchSearchProvider):
    """English Wikipedia: free, keyless, full article text (CC BY-SA 4.0).

    Each matching article yields its lead and the sections that mention the query, one
    document per passage, so later stages can quote exact sentences. Wikipedia is a
    tertiary source: its sentences are leads to verify, not proof.
    """

    name = "wikipedia"
    endpoint = "https://en.wikipedia.org/w/api.php"
    _SKIP_SECTIONS = {
        "references", "external links", "see also", "notes", "further reading",
        "bibliography", "sources", "citations", "footnotes", "in popular culture",
    }

    async def search(self, query: str, *, max_results: int) -> list[ResearchDocument]:
        limit = self._max(max_results)
        try:
            found = await self._get_json(
                self.endpoint,
                {
                    "action": "query", "list": "search", "format": "json",
                    "srlimit": 3, "srsearch": query[:300],
                },
            )
            hits = (found.get("query") or {}).get("search") or []
            words = _query_words(query)
            output: list[ResearchDocument] = []
            for hit in hits[:3]:
                title = str(hit.get("title") or "").strip()
                if not title:
                    continue
                page = await self._get_json(
                    self.endpoint,
                    {
                        "action": "query", "prop": "extracts|info", "format": "json",
                        "explaintext": 1, "exsectionformat": "wiki", "inprop": "url",
                        "redirects": 1, "titles": title,
                    },
                )
                pages = (page.get("query") or {}).get("pages") or {}
                for item in pages.values():
                    text = str(item.get("extract") or "")
                    if not wikipedia_relevant(str(item.get("title") or title), text, words):
                        continue
                    url = self._safe_url(item.get("fullurl")) or (
                        "https://en.wikipedia.org/wiki/" + title.replace(" ", "_")
                    )
                    touched = _parse_provider_date(item.get("touched"))
                    for heading, passage in wikipedia_passages(text, words, self._SKIP_SECTIONS):
                        anchor = heading.replace(" ", "_")
                        output.append(
                            ResearchDocument(
                                title=f"{title}: {heading}" if heading else title,
                                url=f"{url}#{anchor}" if heading else url,
                                publisher="Wikipedia",
                                published_at=touched,
                                source_type="encyclopedia",
                                provider=self.name,
                                access_level="full_text_excerpt",
                                license_name="CC BY-SA 4.0",
                                excerpt=passage[:1600],
                                metadata={"article": title, "section": heading or "lead"},
                            )
                        )
                        if len(output) >= limit:
                            break
                if len(output) >= limit:
                    break
            await self._record("success", len(output))
            return output
        except ConnectorError:
            await self._record("provider_error")
            raise
        except (ValueError, TypeError, KeyError, AttributeError):
            await self._record("malformed_response")
            raise ConnectorError(self.name, "malformed_response") from None


_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "what", "how", "why", "who",
    "does", "did", "was", "were", "are", "into", "about", "after", "case", "story",
}


def wikipedia_relevant(title: str, text: str, words: list[str]) -> bool:
    """Keep an article only when it is about the query, not a namesake.

    Every word of the article title appears in the query ("D. B. Cooper" for a film
    about D. B. Cooper), or its lead shares at least two distinct query words
    ("Jilly Cooper" shares only "Cooper" with "The Hijacker Who Vanished").
    """
    title_words = _query_words(title)
    if title_words and all(word in words for word in title_words):
        return True
    lead = re.split(r"\n=+", text, maxsplit=1)[0].casefold()
    stems = {word[:5] for word in words}
    lead_stems = {word[:5] for word in re.findall(r"[a-z0-9]+", lead) if len(word) > 2}
    return len(stems & lead_stems) >= min(2, len(stems))


def _query_words(query: str) -> list[str]:
    return [
        word for word in re.findall(r"[a-z0-9]+", query.casefold())
        if len(word) > 2 and word not in _STOP
    ]


def wikipedia_passages(
    text: str, words: list[str], skip: set[str], *, size: int = 1500
) -> list[tuple[str, str]]:
    """The lead plus the sections that mention the query, each cut at a sentence end."""
    sections: list[tuple[str, str]] = []
    heading = ""
    buffer: list[str] = []
    for line in text.splitlines():
        match = re.match(r"^=+\s*(.+?)\s*=+$", line.strip())
        if match:
            sections.append((heading, " ".join(buffer)))
            heading, buffer = match.group(1), []
        elif line.strip():
            buffer.append(line.strip())
    sections.append((heading, " ".join(buffer)))
    scored: list[tuple[int, int, str, str]] = []
    for order, (name, body) in enumerate(sections):
        body = " ".join(body.split())
        if len(body) < 120 or name.casefold() in skip:
            continue
        hits = sum(body.casefold().count(word) for word in words)
        if order and not hits:
            continue
        passage = body[:size]
        if len(body) > size:
            cut = passage.rfind(". ")
            passage = passage[: cut + 1] if cut > size // 3 else passage
        # The lead always comes first; then the sections that say most about the query.
        scored.append((0 if order == 0 else 1, -hits, name, passage))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [(name, passage) for _, _, name, passage in scored]


class ExistingSearchResearchConnector:
    name = "existing_search"

    def __init__(self, provider: SearchProvider | None, preferred: list[str] | None = None) -> None:
        self.provider = provider
        # Our source sites ("newyorker.com"): searched first, on top of the open web.
        self.preferred = list(preferred or [])

    @property
    def configured(self) -> bool:
        return bool(self.provider and self.provider.configured)

    async def search(self, query: str, *, max_results: int) -> list[ResearchDocument]:
        if self.provider is None or not self.provider.configured:
            return []
        results = []
        if self.preferred:
            try:
                results = await self.provider.search(
                    SearchRequest(
                        query=query[:500],
                        max_results=max(1, min(max_results, 5)),
                        include_domains=self.preferred,
                        include_raw_content=True,
                    )
                )
            except ConnectorError as exc:
                if exc.category in {"authentication", "not_configured"}:
                    raise
                results = []
        seen = {str(result.url) for result in results}
        results += [
            result
            for result in await self.provider.search(
                SearchRequest(
                    query=query[:500],
                    max_results=max(1, min(max_results, 20)),
                    include_raw_content=True,
                )
            )
            if str(result.url) not in seen
        ]
        return [
            ResearchDocument(
                title=result.title,
                url=str(result.url),
                publisher=result.publisher,
                author=result.author,
                published_at=result.published_at,
                source_type=result.source_type,
                provider=self.name,
                # A page whose text came back is read in full; the rest stay snippets.
                access_level="public_page_text"
                if result.metadata.get("full_text")
                else "search_snippet_only",
                excerpt=result.excerpt[:5000],
                metadata={"upstream_provider": result.provider},
            )
            for result in results
        ]


class YouTubeResearchConnector:
    """Videos about the subject, through the official YouTube Data API.

    What comes back is what the uploader wrote: the title, the channel and the full
    description, which on news and documentary channels names the people, dates and
    places of the story and links the reporting behind it. It is not a transcript, so
    nothing said in the video is quoted from here. One search costs 100 quota units of
    the daily 10,000, which is why a dossier makes at most ``max_searches`` of them.
    """

    name = "youtube"

    def __init__(self, api: Any | None, *, max_searches: int = 3) -> None:
        self.api = api
        self.max_searches = max_searches
        self._searches: dict[str, int] = {}

    @property
    def configured(self) -> bool:
        return bool(self.api is not None and self.api.configured)

    async def search(self, query: str, *, max_results: int) -> list[ResearchDocument]:
        if not self.configured:
            return []
        videos = await self.api.search_videos(
            query[:200], max_results=max(1, min(max_results, 8)), order="relevance"
        )
        documents = []
        for video in videos:
            description = " ".join(str(video.description or "").split())
            if len(description.split()) < 25:
                continue  # a bare title is a lead for a person, not evidence to quote
            documents.append(
                ResearchDocument(
                    title=video.title[:1000],
                    url=str(video.video_url),
                    publisher=str(video.metadata.get("channel_title") or "YouTube")[:300],
                    published_at=video.published_at,
                    source_type="platform_metadata",
                    provider=self.name,
                    access_level="public_video_description",
                    excerpt=description[:5000],
                    metadata={"video_id": video.video_id, "channel_id": video.channel_id},
                )
            )
        return documents


class ResearchConnectorRegistry:
    def __init__(
        self,
        settings: Settings,
        *,
        existing_search: SearchProvider | None,
        youtube: Any | None = None,
        usage_recorder: UsageRecorder,
        transport_factory: Callable[[], httpx.AsyncBaseTransport | None] | None = None,
    ) -> None:
        transport = transport_factory or (lambda: None)
        self.openalex = OpenAlexResearchConnector(
            api_key=settings.openalex_api_key,
            timeout_seconds=settings.research_connector_timeout_seconds,
            max_results=settings.research_results_per_query,
            usage_recorder=usage_recorder,
            transport=transport(),
        )
        self.loc = LibraryOfCongressResearchConnector(
            timeout_seconds=settings.research_connector_timeout_seconds,
            max_results=settings.research_results_per_query,
            usage_recorder=usage_recorder,
            transport=transport(),
        )
        self.smithsonian = SmithsonianResearchConnector(
            api_key=settings.smithsonian_api_key,
            timeout_seconds=settings.research_connector_timeout_seconds,
            max_results=settings.research_results_per_query,
            usage_recorder=usage_recorder,
            transport=transport(),
        )
        self.wikipedia = WikipediaResearchConnector(
            timeout_seconds=settings.research_connector_timeout_seconds,
            max_results=settings.research_results_per_query,
            usage_recorder=usage_recorder,
            transport=transport(),
        )
        from app.core.source_sites import preferred_hosts

        self.search_provider = ExistingSearchResearchConnector(
            existing_search,
            preferred_hosts(settings.story_source_sites)
            if settings.story_source_sites_enabled
            else [],
        )

        self.youtube = YouTubeResearchConnector(youtube)

    def automatic(self) -> list[str]:
        """Every source that is ready to use, in the order research reads them: the
        open web first (it holds the reporting), then the encyclopedia, video
        descriptions and the catalogs. This is what a dossier uses unless told
        otherwise, so nobody has to tick boxes before each search."""
        order = ["existing_search", "wikipedia", "youtube", "openalex",
                 "library_of_congress", "smithsonian"]  # fmt: skip
        ready = {item["name"] for item in self.status() if item["configured"]}
        return [name for name in order if name in ready]

    def get(
        self, name: str
    ) -> (
        ExistingSearchResearchConnector | ResearchSearchProvider | YouTubeResearchConnector | None
    ):
        if name == "existing_search":
            return self.search_provider
        if name == "youtube":
            return self.youtube
        if name == "openalex":
            return self.openalex
        if name == "library_of_congress":
            return self.loc
        if name == "smithsonian":
            return self.smithsonian
        if name == "wikipedia":
            return self.wikipedia
        return None

    def status(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "existing_search",
                "configured": self.search_provider.configured,
                "status": "configured_not_live_tested"
                if self.search_provider.configured
                else "not_configured",
                "description": (
                    "The open web: news sites, court reporting, magazines and your source "
                    "sites. Reads the text of each page it finds, not only the snippet."
                ),
                "data_types": ["titles", "URLs", "publisher labels", "page text"],
            },
            {
                "name": "youtube",
                "configured": self.youtube.configured,
                "status": "configured_not_live_tested"
                if self.youtube.configured
                else "requires_api_key",
                "description": (
                    "YouTube videos about the subject, through the official Data API: "
                    "title, channel and the full description. Not a transcript."
                ),
                "data_types": ["video titles", "channels", "descriptions", "upload dates"],
            },
            {
                "name": "openalex",
                "configured": self.openalex.configured,
                "status": "configured_not_live_tested"
                if self.openalex.configured
                else "requires_api_key",
                "description": (
                    "Open scholarly-work catalog; requires an API key. Metadata does not grant "
                    "rights to underlying works."
                ),
                "data_types": [
                    "work metadata",
                    "authors",
                    "publication dates",
                    "abstract when indexed",
                    "open-access indicators",
                ],
            },
            {
                "name": "wikipedia",
                "configured": True,
                "status": "configured_not_live_tested",
                "description": (
                    "English Wikipedia full text (CC BY-SA 4.0), free and keyless. Gives "
                    "quotable sentences to build claims from; verify them against primary "
                    "sources."
                ),
                "data_types": ["article passages", "section links", "last edit date"],
            },
            {
                "name": "library_of_congress",
                "configured": True,
                "status": "configured_not_live_tested",
                "description": (
                    "Public loc.gov catalog search API; catalog metadata is not proof of an "
                    "item's claims or reuse rights."
                ),
                "data_types": ["catalog records", "item links", "descriptions", "record dates"],
            },
            {
                "name": "smithsonian",
                "configured": self.smithsonian.configured,
                "status": "configured_not_live_tested"
                if self.smithsonian.configured
                else "requires_api_key",
                "description": (
                    "Smithsonian Open Access API; item-level rights and reuse terms must be "
                    "checked on each record."
                ),
                "data_types": [
                    "collection metadata",
                    "record links",
                    "short descriptions",
                    "unit codes",
                ],
            },
        ]

    async def close(self) -> None:
        await asyncio.gather(
            self.openalex.close(),
            self.loc.close(),
            self.smithsonian.close(),
            self.wikipedia.close(),
            return_exceptions=True,
        )


class _TextExtractor(HTMLParser):
    _BLOCKED = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}
    _BREAKS = {"p", "br", "div", "li", "h1", "h2", "h3", "h4", "article", "section"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._blocked = 0
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._inside_title = False
        self.description = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._BLOCKED:
            self._blocked += 1
        if tag == "title":
            self._inside_title = True
        if tag == "meta" and self._blocked == 0:
            attributes = dict(attrs)
            if (attributes.get("name") or "").casefold() in {"description", "og:description"}:
                self.description = attributes.get("content") or ""
        if tag in self._BREAKS and self.parts and self.parts[-1] != "\n":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._BLOCKED and self._blocked:
            self._blocked -= 1
        if tag == "title":
            self._inside_title = False
        if tag in self._BREAKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        clean = " ".join(data.split())
        if not clean:
            return
        if self._inside_title:
            self.title_parts.append(clean)
        if self._blocked == 0:
            self.parts.append(clean)
            self.parts.append(" ")


def _parse_provider_date(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        match = re.search(r"\b(1[0-9]{3}|20[0-9]{2})\b", value)
        if match is None:
            return None
        return datetime(int(match.group(1)), 1, 1, tzinfo=UTC)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _abstract_from_inverted_index(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    words: list[tuple[int, str]] = []
    for word, positions in value.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            continue
        for position in positions:
            if isinstance(position, int) and 0 <= position < 10000:
                words.append((position, word))
    return " ".join(word for _, word in sorted(words)[:1000])[:1600]


def _smithsonian_text(value: object) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, list):
        parts: list[str] = []
        for item in value[:5]:
            if isinstance(item, dict):
                text = item.get("content") or item.get("label")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
        return " ".join(" ".join(parts).split())
    return ""


def canonical_public_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Only public HTTP or HTTPS source URLs without credentials are allowed.")
    if parsed.port not in {None, 80, 443}:
        raise ValueError("Source URLs may only use the standard HTTP or HTTPS ports.")
    blocked_keys = {
        "token",
        "access_token",
        "api_key",
        "key",
        "password",
        "passwd",
        "session",
        "signature",
        "auth",
    }
    query = parse_qsl(parsed.query, keep_blank_values=True)
    if any(key.casefold() in blocked_keys for key, _ in query):
        raise ValueError("URLs containing credential-like query parameters are not accepted.")
    query = [
        (key, part)
        for key, part in query
        if not key.casefold().startswith("utm_") and key.casefold() not in {"fbclid", "gclid"}
    ]
    return urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or "/", urlencode(query), "")
    )


class ResearchDocumentFetcher:
    """Bounded public-page extractor; never follows access controls or redirects blindly."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 8.0,
        max_bytes: int = 2_000_000,
        excerpt_chars: int = 3000,
        max_pdf_pages: int = 5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes
        self.excerpt_chars = excerpt_chars
        self.max_pdf_pages = max_pdf_pages
        self.transport = transport

    async def fetch(self, value: str) -> dict[str, str]:
        url = canonical_public_url(value)
        for _ in range(4):
            await self._assert_public_host(url)
            headers = {
                "User-Agent": "NeuroDocumentaryResearch/1.0 (+public source retrieval)",
                "Accept-Encoding": "identity",
            }
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout_seconds),
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
                headers=headers,
            ) as client:
                robots_url = self._robots_url(url)
                await self._assert_public_host(robots_url)
                async with client.stream("GET", robots_url) as robots_response:
                    if robots_response.status_code in {401, 403}:
                        raise ValueError(
                            "The site does not permit automated retrieval of its public page."
                        )
                    if robots_response.status_code not in {200, 404}:
                        raise ValueError(
                            "The site's access policy could not be checked; retrieval was stopped."
                        )
                    if robots_response.status_code == 200:
                        robots_body = await self._read_limited(robots_response, 20000)
                        robots_text = robots_body.decode("utf-8", errors="replace")
                        robots_parser = RobotFileParser(robots_url)
                        robots_parser.parse(robots_text.splitlines())
                        if not robots_parser.can_fetch("NeuroDocumentaryResearch", url):
                            raise ValueError(
                                "The site's robots policy disallows automated retrieval."
                            )

                async with client.stream(
                    "GET",
                    url,
                    headers={
                        "Range": f"bytes=0-{self.max_bytes - 1}",
                        "Accept-Encoding": "identity",
                    },
                ) as response:
                    if response.status_code in {401, 402, 403, 407}:
                        raise ValueError(
                            "The source is paywalled or access-controlled; no bypass was attempted."
                        )
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise ValueError("The public source returned an invalid redirect.")
                        from urllib.parse import urljoin

                        url = canonical_public_url(urljoin(url, location))
                        continue
                    if response.status_code >= 400:
                        raise ValueError("The public source could not be retrieved.")
                    content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                    content_encoding = response.headers.get(
                        "content-encoding", "identity"
                    ).casefold()
                    if content_encoding not in {"", "identity"}:
                        raise ValueError(
                            "Compressed public documents are not supported for extraction."
                        )
                    body = await self._read_limited(response, self.max_bytes)
                    if content_type in {"text/html", "application/xhtml+xml"}:
                        html_parser = _TextExtractor()
                        html_parser.feed(
                            body.decode(response.encoding or "utf-8", errors="replace")
                        )
                        title = " ".join(html_parser.title_parts).strip()
                        text = " ".join(" ".join(html_parser.parts).split())
                        if not text:
                            text = html_parser.description
                        return {
                            "title": title[:1000],
                            "excerpt": text[: self.excerpt_chars],
                            "access_level": "user_requested_public_html_extract",
                            "locator": "Public page excerpt",
                            "content_type": content_type,
                        }
                    if content_type == "text/plain":
                        text = body.decode(response.encoding or "utf-8", errors="replace")
                        return {
                            "title": "",
                            "excerpt": " ".join(text.split())[: self.excerpt_chars],
                            "access_level": "user_requested_public_text_extract",
                            "locator": "Public text excerpt",
                            "content_type": content_type,
                        }
                    if content_type == "application/pdf":
                        return self._extract_pdf(body)
                    raise ValueError(
                        "Only public HTML, plain text, and bounded PDFs are supported."
                    )
        raise ValueError("The source exceeded the redirect limit.")

    @staticmethod
    def _robots_url(value: str) -> str:
        parsed = urlsplit(value)
        return urlunsplit((parsed.scheme, parsed.netloc, "/robots.txt", "", ""))

    async def _assert_public_host(self, value: str) -> None:
        parsed = urlsplit(value)
        host = parsed.hostname
        if (
            not host
            or host.casefold() in {"localhost", "localhost.localdomain"}
            or host.endswith(".local")
        ):
            raise ValueError("Private and local source hosts are not allowed.")
        try:
            address = ipaddress.ip_address(host)
            if not address.is_global:
                raise ValueError("Private and reserved source IP addresses are not allowed.")
            return
        except ValueError as exc:
            if "not allowed" in str(exc):
                raise
        try:
            answers = await asyncio.get_running_loop().getaddrinfo(
                host,
                parsed.port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError:
            raise ValueError("The source host could not be safely resolved.") from None
        addresses = {str(answer[4][0]).split("%", 1)[0] for answer in answers}
        if not addresses:
            raise ValueError("The source host could not be safely resolved.")
        for raw_address in addresses:
            try:
                address = ipaddress.ip_address(raw_address)
            except ValueError:
                raise ValueError(
                    "The source host resolved to an invalid network address."
                ) from None
            if not address.is_global:
                raise ValueError(
                    "The source host resolves to a private or reserved network address."
                )

    async def _read_limited(self, response: httpx.Response, limit: int) -> bytes:
        content_encoding = response.headers.get("content-encoding", "identity").casefold()
        if content_encoding not in {"", "identity"}:
            raise ValueError("Compressed public documents are not supported for extraction.")
        raw_length = response.headers.get("content-length")
        if raw_length is not None:
            try:
                content_length = int(raw_length)
            except ValueError:
                raise ValueError("The public response has an invalid content length.") from None
            if content_length < 0 or content_length > limit:
                raise ValueError("The public document exceeds the configured retrieval limit.")

        content = bytearray()
        async for chunk in response.aiter_raw(chunk_size=64 * 1024):
            if len(content) + len(chunk) > limit:
                raise ValueError("The public document exceeds the configured retrieval limit.")
            content.extend(chunk)
        return bytes(content)

    def _extract_pdf(self, data: bytes) -> dict[str, str]:
        if len(data) > self.max_bytes:
            raise ValueError("The public PDF exceeds the configured retrieval limit.")
        try:
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(data), strict=True)
            if reader.is_encrypted:
                raise ValueError("Encrypted or access-controlled PDFs are not retrieved.")
            pages = reader.pages[: self.max_pdf_pages]
            text = "\n".join(page.extract_text() or "" for page in pages)
            if not text.strip():
                raise ValueError("The public PDF contains no extractable text.")
            metadata = reader.metadata
            raw_title = metadata.title if metadata else None
            return {
                "title": str(raw_title or "").strip()[:1000],
                "excerpt": " ".join(text.split())[: self.excerpt_chars],
                "access_level": "user_requested_public_pdf_extract",
                "locator": f"First {len(pages)} accessible page(s) (bounded text extraction)",
                "content_type": "application/pdf",
            }
        except ImportError:
            raise ValueError("PDF extraction is not installed in this deployment.") from None
        except ValueError:
            raise
        except Exception:
            raise ValueError("The public PDF could not be safely extracted.") from None


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
