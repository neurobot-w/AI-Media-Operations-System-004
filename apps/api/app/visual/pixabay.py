"""Pixabay photos and stock film, under the Pixabay Content License.

Pixabay's licence allows commercial use, including monetised video, with no attribution
required; we still keep the creator and page link with every file. The API needs a free
key (PIXABAY_API_KEY). Without one these sources stay off.

Pixabay's API rules, which this module follows:

* results are cached for 24 hours, so the same search never asks twice in a day;
* image URLs are not hotlinked: the autopilot downloads a picture before using it;
* videos may be fetched directly; the worker cuts the seconds it needs.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.visual.connectors import ArchivalCandidate, ArchivalConnectorError, _https_url
from app.visual.footage import ClipCandidate

USER_AGENT = "NeuroDocumentaryAI/0.1 (visual autopilot; pixabay)"
LICENSE_NAME = "Pixabay Content License"
LICENSE_URL = "https://pixabay.com/service/license-summary/"
# Pixabay's licence is not Creative Commons. It allows commercial reuse, so the asset is
# recorded as reviewed provider terms rather than as public domain.
RIGHTS_STATUS = "provider_terms_reviewed"
CACHE_SECONDS = 24 * 3600
_ALLOWED_HOSTS = {"pixabay.com", "cdn.pixabay.com"}

_cache: dict[tuple[str, str, int], tuple[float, list[dict[str, Any]]]] = {}


def _tags(value: Any) -> str:
    words = [w.strip() for w in str(value or "").split(",") if w.strip()]
    return ", ".join(dict.fromkeys(words))[:200]


class _PixabayClient:
    image_endpoint = "https://pixabay.com/api/"
    video_endpoint = "https://pixabay.com/api/videos/"

    def __init__(
        self, *, api_key: str, timeout_seconds: float = 12, transport: Any | None = None
    ) -> None:
        self._api_key = api_key.strip()
        self._timeout = timeout_seconds
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    async def _hits(self, kind: str, query: str, limit: int) -> list[dict[str, Any]]:
        if not self._api_key:
            raise ArchivalConnectorError("Pixabay has no API key.")
        query = " ".join(query.split())[:100]
        key = (kind, query.casefold(), limit)
        cached = _cache.get(key)
        if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
        params: dict[str, Any] = {
            "key": self._api_key,
            "q": query,
            "safesearch": "true",
            "per_page": max(3, min(limit, 20)),
        }
        if kind == "image":
            params |= {"image_type": "photo", "orientation": "horizontal", "min_width": 1280}
        endpoint = self.image_endpoint if kind == "image" else self.video_endpoint
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=True,
                trust_env=False,
                transport=self._transport,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                response = await client.get(endpoint, params=params)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            # The error never includes the URL, which carries the key.
            raise ArchivalConnectorError("Pixabay did not answer.") from None
        hits = [h for h in (payload.get("hits") or []) if isinstance(h, dict)][:limit]
        _cache[key] = (time.monotonic(), hits)
        return hits


class PixabayImagesConnector(_PixabayClient):
    """Pixabay photos, landscape and at least 1280 px wide."""

    async def search(self, query: str, *, limit: int = 6) -> list[ArchivalCandidate]:
        output: list[ArchivalCandidate] = []
        for hit in await self._hits("image", query, limit):
            file_url = _https_url(
                hit.get("largeImageURL") or hit.get("webformatURL"), allowed_hosts=_ALLOWED_HOSTS
            )
            page = _https_url(hit.get("pageURL"), allowed_hosts=_ALLOWED_HOSTS)
            title = _tags(hit.get("tags"))
            if not (file_url and page and title and hit.get("id")):
                continue
            creator = str(hit.get("user") or "").strip()[:80] or None
            output.append(
                ArchivalCandidate(
                    provider="pixabay",
                    external_id=str(hit["id"]),
                    title=title,
                    creator=creator,
                    source_url=page,
                    file_url=file_url,
                    license_name=LICENSE_NAME,
                    license_url=LICENSE_URL,
                    attribution_text=" · ".join(p for p in (title, creator, "Pixabay") if p),
                    rights_status=RIGHTS_STATUS,
                    width=hit.get("imageWidth") if isinstance(hit.get("imageWidth"), int) else None,
                    height=(
                        hit.get("imageHeight") if isinstance(hit.get("imageHeight"), int) else None
                    ),
                    media_type="image/jpeg",
                    metadata={"origin": "pixabay"},
                )
            )
        return output

    async def close(self) -> None:
        return None


class PixabayVideoSearch(_PixabayClient):
    """Pixabay stock film. The medium rendition (about 1280 px) is enough for a scene."""

    name = "pixabay"

    async def search(self, query: str, limit: int = 4) -> list[ClipCandidate]:
        output: list[ClipCandidate] = []
        for hit in await self._hits("video", query, limit):
            renditions = hit.get("videos") if isinstance(hit.get("videos"), dict) else {}
            pick = next(
                (
                    renditions[size]
                    for size in ("medium", "small", "large")
                    if isinstance(renditions.get(size), dict) and renditions[size].get("url")
                ),
                None,
            )
            if pick is None:
                continue
            video = _https_url(pick.get("url"), allowed_hosts=_ALLOWED_HOSTS)
            thumb = _https_url(pick.get("thumbnail"), allowed_hosts=_ALLOWED_HOSTS) or ""
            page = _https_url(hit.get("pageURL"), allowed_hosts=_ALLOWED_HOSTS)
            title = _tags(hit.get("tags"))
            if not (video and page and title and hit.get("id")):
                continue
            creator = str(hit.get("user") or "").strip()[:80] or "Pixabay"
            duration = hit.get("duration")
            output.append(
                ClipCandidate(
                    provider=self.name,
                    external_id=f"pixabay:{hit['id']}",
                    title=title,
                    description=title,
                    video_url=video,
                    thumb_url=thumb,
                    source_url=page,
                    license_name=LICENSE_NAME,
                    rights_status=RIGHTS_STATUS,
                    credit=f"{creator} / Pixabay",
                    duration=float(duration) if isinstance(duration, int | float) else None,
                    metadata={"license_url": LICENSE_URL},
                )
            )
        return output
