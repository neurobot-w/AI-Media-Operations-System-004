"""Open-collection picture sources that need no key: The Met, the Art Institute of
Chicago and the Library of Congress.

Each connector returns ``ArchivalCandidate`` records with the licence the institution
itself states. Nothing is inferred: a Library of Congress item is only marked usable
when its own record says there are no known restrictions on publication.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.visual.connectors import ArchivalCandidate, ArchivalConnectorError

USER_AGENT = (
    "NeuroDocumentaryAI/0.2 (documentary picture research; "
    "+https://github.com/neurobot-w/AI-Media-Operations-System-004)"
)
CC0_URL = "https://creativecommons.org/publicdomain/zero/1.0/"


def _client(timeout_seconds: float, transport: Any | None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_seconds),
        follow_redirects=True,
        trust_env=False,
        transport=transport,
        headers={"User-Agent": USER_AGENT},
    )


class MetMuseumConnector:
    """The Metropolitan Museum of Art Open Access (CC0 images only)."""

    base = "https://collectionapi.metmuseum.org/public/collection"

    def __init__(self, *, timeout_seconds: float = 15, transport: Any | None = None) -> None:
        self._client = _client(timeout_seconds, transport)

    async def search(self, query: str, *, limit: int = 6) -> list[ArchivalCandidate]:
        try:
            response = await self._client.get(
                f"{self.base}/v1.1/search",
                params={"q": query, "hasImages": "true", "isPublicDomain": "true"},
            )
            response.raise_for_status()
            ids = list((response.json() or {}).get("objectIDs") or [])[:limit]
            records = await asyncio.gather(
                *(self._client.get(f"{self.base}/v1/objects/{i}") for i in ids),
                return_exceptions=True,
            )
        except (httpx.HTTPError, ValueError) as exc:
            raise ArchivalConnectorError("The Met collection search is unavailable.") from exc
        out: list[ArchivalCandidate] = []
        for record in records:
            if isinstance(record, BaseException) or record.status_code != 200:
                continue
            item = record.json()
            image = str(item.get("primaryImageSmall") or item.get("primaryImage") or "")
            if not item.get("isPublicDomain") or not image:
                continue
            creator = str(item.get("artistDisplayName") or "") or None
            title = str(item.get("title") or "Untitled")[:300]
            out.append(
                ArchivalCandidate(
                    provider="met_museum",
                    external_id=str(item.get("objectID")),
                    title=title,
                    creator=creator,
                    source_url=str(item.get("objectURL") or ""),
                    file_url=image,
                    license_name="CC0 1.0 (The Met Open Access)",
                    license_url=CC0_URL,
                    attribution_text=f"{title}. {creator or 'Unknown maker'}. "
                    "The Metropolitan Museum of Art, Open Access.",
                    rights_status="cc0",
                    media_type="image/jpeg",
                    metadata={
                        "date": item.get("objectDate"),
                        "medium": item.get("medium"),
                        "department": item.get("department"),
                        "classification": item.get("classification"),
                    },
                )
            )
        return out

    async def close(self) -> None:
        await self._client.aclose()


class ArtInstituteChicagoConnector:
    """Art Institute of Chicago public API (public-domain works, CC0 images)."""

    endpoint = "https://api.artic.edu/api/v1/artworks/search"

    def __init__(self, *, timeout_seconds: float = 15, transport: Any | None = None) -> None:
        self._client = _client(timeout_seconds, transport)

    async def search(self, query: str, *, limit: int = 6) -> list[ArchivalCandidate]:
        try:
            response = await self._client.get(
                self.endpoint,
                params={
                    "q": query,
                    "query[term][is_public_domain]": "true",
                    "fields": "id,title,artist_display,image_id,is_public_domain,date_display,"
                    "medium_display",
                    "limit": limit,
                },
            )
            response.raise_for_status()
            rows = (response.json() or {}).get("data") or []
        except (httpx.HTTPError, ValueError) as exc:
            raise ArchivalConnectorError("The Art Institute of Chicago is unavailable.") from exc
        out: list[ArchivalCandidate] = []
        for row in rows:
            if not row.get("is_public_domain") or not row.get("image_id"):
                continue
            title = str(row.get("title") or "Untitled")[:300]
            creator = " ".join(str(row.get("artist_display") or "").split()) or None
            out.append(
                ArchivalCandidate(
                    provider="art_institute_chicago",
                    external_id=str(row["id"]),
                    title=title,
                    creator=creator,
                    source_url=f"https://www.artic.edu/artworks/{row['id']}",
                    file_url=(
                        f"https://www.artic.edu/iiif/2/{row['image_id']}/full/1686,/0/default.jpg"
                    ),
                    license_name="CC0 1.0 (Art Institute of Chicago)",
                    license_url=CC0_URL,
                    attribution_text=f"{title}. {creator or 'Unknown maker'}. "
                    "The Art Institute of Chicago.",
                    rights_status="cc0",
                    media_type="image/jpeg",
                    metadata={
                        "date": row.get("date_display"),
                        "medium": row.get("medium_display"),
                    },
                )
            )
        return out

    async def close(self) -> None:
        await self._client.aclose()


class LibraryOfCongressConnector:
    """Library of Congress Prints & Photographs.

    The search result carries no rights statement, so each item's own record is read
    and only "No known restrictions" items are offered as usable; the rest are returned
    as ``rights_unverified`` so the rights gate can show why they were turned down.
    """

    endpoint = "https://www.loc.gov/pictures/search/"

    def __init__(self, *, timeout_seconds: float = 20, transport: Any | None = None) -> None:
        self._client = _client(timeout_seconds, transport)

    async def search(self, query: str, *, limit: int = 6) -> list[ArchivalCandidate]:
        try:
            response = await self._client.get(
                self.endpoint, params={"q": query, "fo": "json", "c": min(limit, 8)}
            )
            response.raise_for_status()
            rows = [
                r
                for r in (response.json() or {}).get("results") or []
                if (r.get("image") or {}).get("full") and (r.get("links") or {}).get("item")
            ][:limit]
            details = await asyncio.gather(
                *(self._client.get(r["links"]["item"], params={"fo": "json"}) for r in rows),
                return_exceptions=True,
            )
        except (httpx.HTTPError, ValueError) as exc:
            raise ArchivalConnectorError("The Library of Congress is unavailable.") from exc
        out: list[ArchivalCandidate] = []
        for row, detail in zip(rows, details, strict=True):
            rights = ""
            if not isinstance(detail, BaseException) and detail.status_code == 200:
                try:
                    rights = str((detail.json().get("item") or {}).get("rights_information") or "")
                except ValueError:
                    rights = ""
            clear = rights.lower().startswith("no known restrictions")
            title = str(row.get("title") or "Untitled")[:300]
            creator = str(row.get("creator") or "") or None
            image = str(row["image"]["full"])
            if image.startswith("//"):
                image = f"https:{image}"
            if "notdigitized" in image or "/static/images/" in image:
                continue  # a catalogue placeholder, not the picture
            out.append(
                ArchivalCandidate(
                    provider="library_of_congress",
                    external_id=str(row.get("pk") or row["links"]["item"]),
                    title=title,
                    creator=creator,
                    source_url=str(row["links"]["item"]),
                    file_url=image,
                    license_name=(
                        "No known restrictions on publication (Library of Congress)"
                        if clear
                        else "Rights not evaluated"
                    ),
                    license_url="https://www.loc.gov/rr/print/res/rights.html",
                    attribution_text=f"{title}. {creator or 'Unknown creator'}. Library of "
                    f"Congress, Prints & Photographs Division, {row.get('reproduction_number')}.",
                    rights_status="public_domain" if clear else "rights_unverified",
                    media_type="image/jpeg",
                    metadata={
                        "date": row.get("created_published_date"),
                        "subjects": (row.get("subjects") or [])[:8],
                        "rights_statement": rights[:300],
                    },
                )
            )
        return out

    async def close(self) -> None:
        await self._client.aclose()


def keyless_connectors(timeout_seconds: float = 15) -> list[tuple[str, Any]]:
    return [
        ("library_of_congress", LibraryOfCongressConnector(timeout_seconds=timeout_seconds)),
        ("met_museum", MetMuseumConnector(timeout_seconds=timeout_seconds)),
        ("art_institute_chicago", ArtInstituteChicagoConnector(timeout_seconds=timeout_seconds)),
    ]
