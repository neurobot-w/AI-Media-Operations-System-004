"""Free picture sources for the house style. No paid stock, no API bill.

Every source here publishes its own licence with each file. Only public-domain and
Creative Commons files that allow commercial reuse are returned, and the licence is kept
with the picture so it can be credited.
"""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import SecretStr

from app.visual.connectors import (
    ArchivalCandidate,
    ArchivalConnectorError,
    WikimediaCommonsVisualConnector,
    _https_url,
    _plain_text,
)

USER_AGENT = (
    "NeuroDocumentaryAI/0.2 (documentary picture research; "
    "+https://github.com/neurobot-w/AI-Media-Operations-System-004)"
)
# provider_terms_reviewed: a provider licence we reviewed that allows commercial reuse
# (Pixabay Content License).
FREE_RIGHTS = {"public_domain", "cc0", "cc_by", "cc_by_sa", "provider_terms_reviewed"}
SOURCE_LABELS = {
    "wikimedia_commons": "Wikimedia Commons",
    "smithsonian_open_access": "Smithsonian Open Access",
    "nasa_images": "NASA Image Library",
    "openverse": "Openverse (public domain and CC0)",
    "pixabay": "Pixabay",
    "library_of_congress": "Library of Congress",
    "met_museum": "The Met Open Access",
    "art_institute_chicago": "Art Institute of Chicago",
}


def _status(exc: BaseException) -> str:
    """What went wrong, with the HTTP status when there was one (429 means rate limited)."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


class SmithsonianOpenImagesConnector:
    """Smithsonian Open Access, limited to records the Smithsonian marks CC0 with a picture."""

    endpoint = "https://api.si.edu/openaccess/api/v1.0/search"

    def __init__(
        self, *, api_key: str, timeout_seconds: float = 15, transport: Any | None = None
    ) -> None:
        self._api_key = api_key
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
            trust_env=False,
            transport=transport,
            headers={"User-Agent": USER_AGENT},
        )

    async def search(self, query: str, *, limit: int = 6) -> list[ArchivalCandidate]:
        try:
            response = await self._client.get(
                self.endpoint,
                params={
                    "q": f"{query.strip()} AND online_media_type:Images",
                    "rows": min(limit, 10),
                    "api_key": self._api_key,
                },
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ArchivalConnectorError(
                f"Smithsonian Open Access did not answer ({_status(exc)})."
            ) from exc
        rows = (payload.get("response") or {}).get("rows") or []
        output: list[ArchivalCandidate] = []
        for row in rows[:limit]:
            content = row.get("content") if isinstance(row, dict) else None
            descriptive = (content or {}).get("descriptiveNonRepeating") or {}
            if (descriptive.get("metadata_usage") or {}).get("access") != "CC0":
                continue
            media = (descriptive.get("online_media") or {}).get("media") or []
            picture = next(
                (
                    m
                    for m in media
                    if isinstance(m, dict)
                    and m.get("type") == "Images"
                    and (m.get("usage") or {}).get("access", "CC0") == "CC0"
                ),
                None,
            )
            file_url = _https_url((picture or {}).get("content"), allowed_hosts={"ids.si.edu"})
            title = _plain_text(row.get("title"))
            if not (file_url and title):
                continue
            if "?" not in file_url:
                file_url = f"{file_url}?max=1600"
            elif "max=" not in file_url:
                file_url = f"{file_url}&max=1600"
            record = _https_url(descriptive.get("record_link")) or (
                f"https://www.si.edu/object/{str(row.get('url') or row.get('id') or '')[:300]}"
            )
            unit = _plain_text(descriptive.get("data_source")) or "Smithsonian Institution"
            output.append(
                ArchivalCandidate(
                    provider="smithsonian_open_access",
                    external_id=str(row.get("id") or "")[:500],
                    title=title,
                    creator=unit,
                    source_url=record,
                    file_url=file_url,
                    license_name="CC0 1.0",
                    license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                    attribution_text=f"{title} · {unit} · CC0",
                    rights_status="cc0",
                    media_type="image/jpeg",
                )
            )
        return output

    async def close(self) -> None:
        await self._client.aclose()


class NasaImagesConnector:
    """NASA's image library. NASA material is generally not copyrighted."""

    endpoint = "https://images-api.nasa.gov/search"

    def __init__(self, *, timeout_seconds: float = 15, transport: Any | None = None) -> None:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
            trust_env=False,
            transport=transport,
            headers={"User-Agent": USER_AGENT},
        )

    async def search(self, query: str, *, limit: int = 6) -> list[ArchivalCandidate]:
        try:
            response = await self._client.get(
                self.endpoint,
                params={"q": query.strip(), "media_type": "image", "page_size": min(limit, 10)},
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ArchivalConnectorError(
                f"The NASA image library did not answer ({_status(exc)})."
            ) from exc
        items = (payload.get("collection") or {}).get("items") or []
        output: list[ArchivalCandidate] = []
        for item in items[:limit]:
            data = (item.get("data") or [{}])[0] if isinstance(item, dict) else {}
            links = [
                link
                for link in (item.get("links") or [])
                if isinstance(link, dict) and link.get("render") == "image"
            ]
            links.sort(key=lambda link: int(link.get("width") or 0), reverse=True)
            # The largest "orig" file can be hundreds of megabytes; a 1-2k wide copy is enough.
            pick = next((link for link in links if int(link.get("width") or 0) <= 2400), None)
            file_url = _https_url(
                (pick or {}).get("href"), allowed_hosts={"images-assets.nasa.gov"}
            )
            nasa_id = str(data.get("nasa_id") or "")[:200]
            title = _plain_text(data.get("title"))
            if not (file_url and nasa_id and title):
                continue
            creator = _plain_text(data.get("photographer") or data.get("center")) or "NASA"
            output.append(
                ArchivalCandidate(
                    provider="nasa_images",
                    external_id=nasa_id,
                    title=title,
                    creator=creator,
                    source_url=f"https://images.nasa.gov/details/{nasa_id}",
                    file_url=file_url,
                    license_name="Public domain (NASA media usage guidelines)",
                    license_url="https://www.nasa.gov/nasa-brand-center/images-and-media/",
                    attribution_text=f"{title} · {creator} / NASA",
                    rights_status="public_domain",
                    width=int(pick.get("width") or 0) or None if pick else None,
                    height=int(pick.get("height") or 0) or None if pick else None,
                    media_type="image/jpeg",
                )
            )
        return output

    async def close(self) -> None:
        await self._client.aclose()


class OpenverseImagesConnector:
    """Openverse, limited to public-domain-mark and CC0 files."""

    endpoint = "https://api.openverse.org/v1/images/"
    token_endpoint = "https://api.openverse.org/v1/auth_tokens/token/"

    def __init__(
        self,
        *,
        timeout_seconds: float = 15,
        transport: Any | None = None,
        client_id: str = "",
        client_secret: str = "",
    ) -> None:
        # Anonymous calls share one small allowance per address, which a hosted service
        # exhausts at once (HTTP 429). A registered client gets its own allowance.
        self._client_id, self._client_secret = client_id.strip(), client_secret.strip()
        self._token, self._token_until = "", 0.0
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=True,
            trust_env=False,
            transport=transport,
            headers={"User-Agent": USER_AGENT},
        )

    async def _bearer(self) -> dict[str, str]:
        if not (self._client_id and self._client_secret):
            return {}
        import time

        if self._token and time.monotonic() < self._token_until:
            return {"Authorization": f"Bearer {self._token}"}
        response = await self._client.post(
            self.token_endpoint,
            data={
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
            },
        )
        response.raise_for_status()
        body = response.json()
        self._token = str(body.get("access_token") or "")
        lifetime = float(body.get("expires_in") or 3600)
        self._token_until = time.monotonic() + max(60.0, lifetime - 120)
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    async def search(self, query: str, *, limit: int = 6) -> list[ArchivalCandidate]:
        try:
            response = await self._client.get(
                self.endpoint,
                params={
                    "q": query.strip(),
                    "license": "cc0,pdm",
                    "page_size": min(limit, 10),
                    "mature": "false",
                },
                headers=await self._bearer(),
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ArchivalConnectorError(f"Openverse did not answer ({_status(exc)}).") from exc
        output: list[ArchivalCandidate] = []
        for row in (payload.get("results") or [])[:limit]:
            if not isinstance(row, dict):
                continue
            licence = str(row.get("license") or "").casefold()
            if licence not in {"cc0", "pdm"}:
                continue
            file_url = _https_url(row.get("url"))
            source_url = _https_url(row.get("foreign_landing_url"))
            title = _plain_text(row.get("title"))
            if not (file_url and source_url and title):
                continue
            creator = _plain_text(row.get("creator")) or None
            name = "CC0 1.0" if licence == "cc0" else "Public Domain Mark 1.0"
            output.append(
                ArchivalCandidate(
                    provider="openverse",
                    external_id=str(row.get("id") or "")[:500],
                    title=title,
                    creator=creator,
                    source_url=source_url,
                    file_url=file_url,
                    license_name=name,
                    license_url=_https_url(row.get("license_url")),
                    attribution_text=" · ".join(p for p in (title, creator, name) if p),
                    rights_status="cc0" if licence == "cc0" else "public_domain",
                    width=row.get("width") if isinstance(row.get("width"), int) else None,
                    height=row.get("height") if isinstance(row.get("height"), int) else None,
                    media_type=f"image/{row.get('filetype')}" if row.get("filetype") else None,
                    metadata={"origin": str(row.get("source") or "")[:80]},
                )
            )
        return output

    async def close(self) -> None:
        await self._client.aclose()


class FreeArchiveSearch:
    """Asks each free source in turn and returns the pictures that are safe to use."""

    def __init__(
        self,
        *,
        wikimedia: WikimediaCommonsVisualConnector,
        smithsonian_api_key: SecretStr,
        pixabay_api_key: SecretStr | None = None,
        timeout_seconds: float = 15,
        connectors: list[tuple[str, Any]] | None = None,
        openverse_client_id: str = "",
        openverse_client_secret: SecretStr | None = None,
    ) -> None:
        if connectors is not None:
            self.connectors = connectors
            return
        # Smithsonian's open-access search is free. Without a key of our own it runs on the
        # shared public key, which allows a small number of searches per hour.
        key = smithsonian_api_key.get_secret_value().strip() or "DEMO_KEY"
        self.connectors = [
            ("wikimedia_commons", wikimedia),
            (
                "smithsonian_open_access",
                SmithsonianOpenImagesConnector(api_key=key, timeout_seconds=timeout_seconds),
            ),
            ("nasa_images", NasaImagesConnector(timeout_seconds=timeout_seconds)),
            (
                "openverse",
                OpenverseImagesConnector(
                    timeout_seconds=timeout_seconds,
                    client_id=openverse_client_id,
                    client_secret=(
                        openverse_client_secret.get_secret_value()
                        if openverse_client_secret
                        else ""
                    ),
                ),
            ),
        ]
        from app.visual.museum_sources import keyless_connectors

        self.connectors += keyless_connectors(timeout_seconds)
        pixabay_key = pixabay_api_key.get_secret_value().strip() if pixabay_api_key else ""
        if pixabay_key:
            # Last: archive pictures read as documentary; stock photos fill the gaps.
            from app.visual.pixabay import PixabayImagesConnector

            self.connectors.append(
                (
                    "pixabay",
                    PixabayImagesConnector(api_key=pixabay_key, timeout_seconds=timeout_seconds),
                )
            )

    async def search(
        self, query: str, *, limit: int = 6, enough: int = 3
    ) -> tuple[list[ArchivalCandidate], list[str]]:
        found: list[ArchivalCandidate] = []
        unavailable: list[str] = []
        for name, connector in self.connectors:
            try:
                candidates = await connector.search(query, limit=limit)
            except (ArchivalConnectorError, ValueError, httpx.HTTPError):
                unavailable.append(SOURCE_LABELS.get(name, name))
                continue
            found.extend(
                c
                for c in candidates
                if c.rights_status in FREE_RIGHTS
                and c.file_url
                and (c.media_type or "image/").startswith("image/")
                and "svg" not in (c.media_type or "")
                and "tif" not in (c.media_type or "")
            )
            if len(found) >= enough:
                break
        return found, unavailable

    async def close(self) -> None:
        for name, connector in self.connectors:
            if name != "wikimedia_commons":
                await connector.close()
