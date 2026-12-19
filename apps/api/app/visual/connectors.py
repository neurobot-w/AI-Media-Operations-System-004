from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from app.visual.agents import ArchivalAssetResearchAgent


@dataclass(frozen=True, slots=True)
class ArchivalCandidate:
    provider: str
    external_id: str
    title: str
    creator: str | None
    source_url: str
    file_url: str | None
    license_name: str | None
    license_url: str | None
    attribution_text: str
    rights_status: str
    width: int | None = None
    height: int | None = None
    media_type: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class ArchivalConnectorError(RuntimeError):
    pass


def _plain_text(value: object, limit: int = 1000) -> str:
    if not isinstance(value, str):
        return ""
    without_tags = re.sub(r"<[^>]*>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(without_tags)).strip()[:limit]


def _https_url(value: object, *, allowed_hosts: set[str] | None = None) -> str | None:
    if not isinstance(value, str) or len(value) > 2000:
        return None
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        return None
    if allowed_hosts is not None and parsed.hostname.lower() not in allowed_hosts:
        return None
    return value.strip()


class WikimediaCommonsVisualConnector:
    """Official Commons Action API search; file-level metadata is never inferred."""

    endpoint = "https://commons.wikimedia.org/w/api.php"

    def __init__(
        self, *, timeout_seconds: float = 15, transport: httpx.AsyncBaseTransport | None = None
    ):
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            headers={
                "User-Agent": (
                    "NeuroDocumentaryAI/0.1 (visual asset research; contact configured operator)"
                )
            },
        )

    async def search(self, query: str, *, limit: int = 8) -> list[ArchivalCandidate]:
        if not query.strip() or len(query) > 500:
            raise ValueError("Archival search query must contain 1–500 characters.")
        params: dict[str, str | int] = {
            "action": "query",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {query.strip()}",
            "gsrnamespace": 6,
            "gsrlimit": max(1, min(limit, 10)),
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": 1600,
            "format": "json",
            "formatversion": 2,
        }
        try:
            response = await self._client.get(self.endpoint, params=params)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            raise ArchivalConnectorError(
                "Wikimedia Commons search did not return usable metadata."
            ) from None
        query_data = payload.get("query", {}) if isinstance(payload, dict) else {}
        pages = query_data.get("pages", []) if isinstance(query_data, dict) else []
        if not isinstance(pages, list):
            return []
        output: list[ArchivalCandidate] = []
        for page in pages[: max(1, min(limit, 10))]:
            if not isinstance(page, dict):
                continue
            info_list = page.get("imageinfo", [])
            info = info_list[0] if isinstance(info_list, list) and info_list else {}
            if not isinstance(info, dict):
                continue
            ext = info.get("extmetadata", {})
            ext = ext if isinstance(ext, dict) else {}
            license_name = _plain_text((ext.get("LicenseShortName") or {}).get("value")) or None
            license_url = _https_url((ext.get("LicenseUrl") or {}).get("value"))
            artist = _plain_text((ext.get("Artist") or {}).get("value")) or None
            title = str(page.get("title", "Untitled Commons file"))[:1000]
            # The file page address arrives as imageinfo.descriptionurl; canonicalurl is only
            # present when the query also asks for prop=info.
            source_url = _https_url(
                page.get("canonicalurl") or info.get("descriptionurl"),
                allowed_hosts={"commons.wikimedia.org"},
            )
            file_url = _https_url(info.get("thumburl") or info.get("url"))
            if not source_url:
                continue
            rights_text = _plain_text((ext.get("UsageTerms") or {}).get("value"))
            rights = ArchivalAssetResearchAgent.classify_license(
                license_name, license_url, rights_text
            )
            attribution = " · ".join(
                part for part in (artist, title, license_name, source_url) if part
            )
            width, height = info.get("width"), info.get("height")
            output.append(
                ArchivalCandidate(
                    provider="wikimedia_commons",
                    external_id=str(page.get("pageid", ""))[:100],
                    title=title,
                    creator=artist,
                    source_url=source_url,
                    file_url=file_url,
                    license_name=license_name,
                    license_url=license_url,
                    attribution_text=attribution,
                    rights_status=rights,
                    width=width if isinstance(width, int) else None,
                    height=height if isinstance(height, int) else None,
                    media_type=str(info.get("mime", ""))[:120] or None,
                    metadata={
                        "description_url": source_url,
                        # When the picture was made and what it shows, in the uploader's
                        # words: the only evidence of its era the record carries.
                        "taken": _plain_text(
                            (ext.get("DateTimeOriginal") or {}).get("value")
                        )[:80],
                        "description": _plain_text(
                            (ext.get("ImageDescription") or {}).get("value")
                        )[:400],
                        "retrieved_license_text": rights_text,
                        "timestamp": str(info.get("timestamp", ""))[:80],
                        "modification_terms": _plain_text(
                            (ext.get("AttributionRequired") or {}).get("value")
                        )[:300],
                    },
                )
            )
        return output

    async def close(self) -> None:
        await self._client.aclose()


class SmithsonianOpenAccessVisualConnector:
    """Official Smithsonian Open Access search; item-level rights remain authoritative."""

    endpoint = "https://api.si.edu/openaccess/api/v1.0/search"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        enabled: bool,
        timeout_seconds: float = 15,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self.enabled = enabled
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            headers={"User-Agent": "NeuroDocumentaryAI/0.1 (visual asset research)"},
        )

    @property
    def configured(self) -> bool:
        return self.enabled and bool(self._api_key.get_secret_value().strip())

    async def search(self, query: str, *, limit: int = 8) -> list[ArchivalCandidate]:
        key = self._api_key.get_secret_value().strip()
        if not self.enabled:
            raise ArchivalConnectorError(
                "Smithsonian Open Access search is disabled by configuration."
            )
        if not key:
            raise ArchivalConnectorError("Smithsonian Open Access requires a separate API key.")
        if not query.strip() or len(query) > 500:
            raise ValueError("Archival search query must contain 1–500 characters.")
        try:
            response = await self._client.get(
                self.endpoint,
                params={"q": query.strip(), "rows": max(1, min(limit, 10)), "api_key": key},
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            raise ArchivalConnectorError(
                "Smithsonian Open Access search did not return usable metadata."
            ) from None
        response_data = payload.get("response", {}) if isinstance(payload, dict) else {}
        rows = response_data.get("rows", []) if isinstance(response_data, dict) else []
        if not isinstance(rows, list):
            return []
        output: list[ArchivalCandidate] = []
        for row in rows[: max(1, min(limit, 10))]:
            if not isinstance(row, dict):
                continue
            content = row.get("content", {})
            content = content if isinstance(content, dict) else {}
            descriptive = content.get("descriptiveNonRepeating", {})
            descriptive = descriptive if isinstance(descriptive, dict) else {}
            freetext = content.get("freetext", {})
            freetext = freetext if isinstance(freetext, dict) else {}
            title = _plain_text(freetext.get("title"))
            if not title:
                continue
            record_url = _https_url(
                descriptive.get("record_link"), allowed_hosts={"www.si.edu", "si.edu"}
            )
            if not record_url:
                record_url = (
                    f"https://www.si.edu/object/{str(row.get('id', '')).replace(':', '/')[:300]}"
                )
            online_media = descriptive.get("online_media", {})
            online_media = online_media if isinstance(online_media, dict) else {}
            media = online_media.get("media", [])
            media = media if isinstance(media, list) else []
            media_entry = media[0] if media and isinstance(media[0], dict) else {}
            file_url = _https_url(media_entry.get("content"), allowed_hosts={"ids.si.edu"})
            rights_text = " ".join(
                _plain_text(value)
                for key in ("usage", "rights", "usage_and_reproduction", "notes")
                for value in (freetext.get(key, []),)
                if value
            )[:1200]
            license_name = _plain_text(freetext.get("usage")) or None
            if not license_name and "cc0" in rights_text.casefold():
                license_name = "CC0"
            rights = ArchivalAssetResearchAgent.classify_license(license_name, None, rights_text)
            creator = _plain_text(freetext.get("name")) or None
            publisher = _plain_text(content.get("unitCode")) or "Smithsonian Institution"
            attribution = " · ".join(
                part for part in (creator, title, publisher, license_name, record_url) if part
            )
            output.append(
                ArchivalCandidate(
                    provider="smithsonian_open_access",
                    external_id=str(row.get("id", ""))[:500],
                    title=title[:1000],
                    creator=creator,
                    source_url=record_url,
                    file_url=file_url,
                    license_name=license_name,
                    license_url=None,
                    attribution_text=attribution,
                    rights_status=rights,
                    media_type=str(media_entry.get("mime_type", ""))[:120] or None,
                    metadata={
                        "unit_code": str(content.get("unitCode", ""))[:80],
                        "rights_text": rights_text,
                        "media_count": len(media),
                        "record_id": str(row.get("id", ""))[:500],
                    },
                )
            )
        return output

    async def close(self) -> None:
        await self._client.aclose()
