"""Basic competitor research without an API key.

Used when the YouTube Data API is not configured, out of quota or failing. It reads
the channel's public page (for the channel id and name) and its public RSS feed (the
latest ~15 uploads with view and like counts). Subscriber counts are not available
here and stay unknown rather than guessed.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any
from urllib.parse import quote_plus

import httpx

from app.connectors.base import ChannelMetadata, ConnectorError, VideoMetadata

PROVIDER = "youtube_public_feed"
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124"
_CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{20,30}")
_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}


def _error(category: str, message: str) -> ConnectorError:
    return ConnectorError(PROVIDER, category, retryable=True, safe_message=message)


def channel_page_url(identifier: str) -> str:
    candidate = identifier.strip().rstrip("/")
    if candidate.startswith("@"):
        return f"https://www.youtube.com/{candidate}"
    if _CHANNEL_ID.fullmatch(candidate):
        return f"https://www.youtube.com/channel/{candidate}"
    if "://" not in candidate:
        candidate = f"https://{candidate}"
    return candidate


def parse_channel_page(page: str) -> dict[str, str | None]:
    channel_id = None
    canonical = re.search(
        r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[^"]+)"', page
    )
    if canonical:
        channel_id = canonical.group(1)
    else:
        external = re.search(r'"externalId":"(UC[A-Za-z0-9_-]+)"', page)
        channel_id = external.group(1) if external else None
    title = re.search(r'<meta property="og:title" content="([^"]*)"', page)
    description = re.search(r'<meta property="og:description" content="([^"]*)"', page)
    image = re.search(r'<meta property="og:image" content="([^"]*)"', page)
    handle = re.search(r'"canonicalBaseUrl":"/(@[^"]+)"', page)
    return {
        "channel_id": channel_id,
        "title": html_lib.unescape(title.group(1)) if title else None,
        "description": html_lib.unescape(description.group(1)) if description else None,
        "thumbnail_url": html_lib.unescape(image.group(1)) if image else None,
        "handle": handle.group(1) if handle else None,
    }


_SCALE = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}


def _count(text: str | None) -> int | None:
    """ "397K subscribers" -> 397000; "81,717,439 views" -> 81717439."""
    match = re.match(r"\s*([\d.,]+)\s*([KMB]?)", text or "", re.IGNORECASE)
    if not match:
        return None
    digits, scale = match.group(1), match.group(2).upper()
    try:
        number = float(digits.replace(",", ""))
    except ValueError:
        return None
    return int(round(number * _SCALE[scale]))


def parse_channel_totals(page: str) -> dict[str, int | None]:
    """The channel's own public totals, as YouTube prints them on its About page.

    Subscribers are rounded by YouTube itself (397K); views and videos are exact.
    """

    def first(key: str) -> int | None:
        found = re.search(rf'"{key}":"([^"]+)"', page)
        return _count(found.group(1)) if found else None

    return {
        "subscriber_count": first("subscriberCountText"),
        "view_count": first("viewCountText"),
        "video_count": first("videoCountText"),
    }


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


def parse_feed(xml_text: str) -> tuple[str | None, list[VideoMetadata]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise _error("invalid_response", "The channel's public feed could not be read.") from exc
    title_node = root.find("atom:title", _NS)
    channel_title = title_node.text if title_node is not None else None
    videos: list[VideoMetadata] = []
    for entry in root.findall("atom:entry", _NS):
        video_id = entry.findtext("yt:videoId", default="", namespaces=_NS)
        channel_id = entry.findtext("yt:channelId", default="", namespaces=_NS)
        if not video_id:
            continue
        group = entry.find("media:group", _NS)
        thumbnail = group.find("media:thumbnail", _NS) if group is not None else None
        stats = group.find("media:community/media:statistics", _NS) if group is not None else None
        rating = group.find("media:community/media:starRating", _NS) if group is not None else None
        views = _int(stats.get("views")) if stats is not None else None
        likes = _int(rating.get("count")) if rating is not None else None
        published_raw = entry.findtext("atom:published", default="", namespaces=_NS)
        try:
            published = datetime.fromisoformat(published_raw) if published_raw else None
        except ValueError:
            published = None
        metrics = [
            name
            for name, value in (("view_count", views), ("like_count", likes))
            if value is not None
        ]
        videos.append(
            VideoMetadata(
                video_id=video_id,
                channel_id=channel_id,
                title=entry.findtext("atom:title", default="", namespaces=_NS),
                description=(
                    group.findtext("media:description", default="", namespaces=_NS)
                    if group is not None
                    else ""
                ),
                published_at=published,
                view_count=views,
                like_count=likes,
                thumbnail_url=thumbnail.get("url") if thumbnail is not None else None,
                video_url=f"https://www.youtube.com/watch?v={video_id}",
                metrics_available=metrics,
                metadata={"provider": PROVIDER},
            )
        )
    return channel_title, videos


def parse_search_channels(page: str) -> list[dict[str, Any]]:
    """Channels behind the videos on a public YouTube results page."""
    marker = page.find("ytInitialData")
    start = page.find("{", marker) if marker >= 0 else -1
    if start < 0:
        return []
    try:
        data, _ = json.JSONDecoder().raw_decode(page[start:])
    except ValueError:
        return []
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            renderer = node.get("videoRenderer")
            if isinstance(renderer, dict):
                runs = (renderer.get("ownerText") or {}).get("runs") or []
                owner = runs[0] if runs else {}
                browse = ((owner.get("navigationEndpoint") or {}).get("browseEndpoint")) or {}
                title_runs = (renderer.get("title") or {}).get("runs") or [{}]
                if browse.get("browseId"):
                    found.append(
                        {
                            "channel_id": browse["browseId"],
                            "name": str(owner.get("text") or ""),
                            "handle": str(browse.get("canonicalBaseUrl") or "").lstrip("/") or None,
                            "title": str(title_runs[0].get("text") or ""),
                        }
                    )
                return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return found


class YouTubePublicResearch:
    """Keyless channel lookups. Raises ConnectorError so callers can report a clear reason."""

    name = PROVIDER

    def __init__(
        self, *, timeout_seconds: float = 15, client: httpx.AsyncClient | None = None
    ) -> None:
        self._client = client
        self.timeout_seconds = timeout_seconds

    async def _get(self, url: str) -> str:
        headers = {"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.8"}
        try:
            if self._client is not None:
                response = await self._client.get(url, headers=headers, follow_redirects=True)
            else:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.get(url, headers=headers, follow_redirects=True)
        except httpx.HTTPError as exc:
            raise _error("network", "YouTube could not be reached for basic research.") from exc
        if response.status_code == 404:
            raise _error("channel_not_found", "That channel was not found on YouTube.")
        if response.status_code >= 400:
            raise _error(
                "http_error", f"YouTube answered {response.status_code} to basic research."
            )
        return response.text

    async def resolve_channel(self, identifier: str) -> ChannelMetadata:
        candidate = identifier.strip()
        info: dict[str, str | None] = {}
        if _CHANNEL_ID.fullmatch(candidate):
            channel_id: str | None = candidate
        else:
            match = re.search(r"/channel/(UC[A-Za-z0-9_-]{20,30})", candidate)
            channel_id = match.group(1) if match else None
        page = ""
        if channel_id:
            # The id is known; the About page still gives the name and the public totals.
            try:
                page = await self._get(f"https://www.youtube.com/channel/{channel_id}/about")
            except ConnectorError:
                page = ""
        else:
            about = channel_page_url(candidate).rstrip("/")
            page = await self._get(about if about.endswith("/about") else f"{about}/about")
        if page:
            info = parse_channel_page(page)
            channel_id = channel_id or info.get("channel_id")
        if not channel_id:
            raise _error(
                "channel_not_found", "The channel id could not be read from its YouTube page."
            )
        totals = parse_channel_totals(page) if page else {}
        return ChannelMetadata(
            channel_id=channel_id,
            channel_url=f"https://www.youtube.com/channel/{channel_id}",
            title=info.get("title") or channel_id,
            description=info.get("description"),
            handle=info.get("handle"),
            thumbnail_url=info.get("thumbnail_url") or None,
            subscriber_count=totals.get("subscriber_count"),
            view_count=totals.get("view_count"),
            video_count=totals.get("video_count"),
            metadata={"provider": PROVIDER},
        )

    async def latest_videos(self, channel_id: str) -> tuple[str | None, list[VideoMetadata]]:
        feed = await self._get(f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}")
        return parse_feed(feed)

    async def search_channels(self, query: str) -> list[dict[str, Any]]:
        page = await self._get(f"https://www.youtube.com/results?search_query={quote_plus(query)}")
        return parse_search_channels(page)
