"""Pictures and clips from the open web: Pinterest, Google Images and YouTube.

These are not licence-cleared archives. The project chose to use them with credit:
every asset keeps the page it came from and the person or channel who posted it, the
film shows that credit on screen while the asset is visible, and the package lists all
of them under "Sources and credits". Their rights status is ``credited_web`` so the
rights report never presents them as licensed.

YouTube clips are cut short (``YOUTUBE_CLIP_SECONDS``) and at most two are taken from
one video. No length is safe from a copyright claim; short, credited, transformed
excerpts are the least exposed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.visual.connectors import ArchivalCandidate
from app.visual.footage import ClipCandidate

logger = logging.getLogger(__name__)

CREDITED = "credited_web"
CREDITED_LICENCE = "Credited, rights not cleared"
YOUTUBE_CLIP_SECONDS = 5.0
YOUTUBE_CLIPS_PER_VIDEO = 2
PROVIDER_NAMES = {"pinterest": "Pinterest", "google_images": "Google Images",
                  "source_pages": "story sources",
                  "youtube": "YouTube"}
_BROWSER = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)


def _clean(value: Any, limit: int = 300) -> str:
    return " ".join(str(value or "").split())[:limit] if isinstance(value, str) else ""


def credit_line(asset: dict[str, Any]) -> str:
    """The short credit shown on screen and in the description: "Name / site"."""
    creator = _clean(asset.get("creator") or asset.get("credit"), 60)
    host = urlsplit(str(asset.get("source_url") or "")).netloc.removeprefix("www.")
    parts = [p for p in (creator, host) if p]
    return " / ".join(dict.fromkeys(parts))


class PinterestImagesConnector:
    """Pinterest pin search (keyless). Each pin credits its pinner and original site."""

    name = "pinterest"
    endpoint = "https://www.pinterest.com/resource/BaseSearchResource/get/"

    def __init__(self, timeout_seconds: float = 15.0) -> None:
        self.timeout = timeout_seconds

    async def search(self, query: str, *, limit: int = 4) -> list[ArchivalCandidate]:
        data = json.dumps(
            {"options": {"query": query, "scope": "pins", "page_size": 25}, "context": {}}
        )
        params = {"source_url": f"/search/pins/?q={quote(query)}", "data": data}
        headers = {
            "User-Agent": _BROWSER,
            "Accept": "application/json",
            "X-Pinterest-PWS-Handler": "www/search/[scope].js",
        }
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            response = await client.get(self.endpoint, params=params, headers=headers)
            response.raise_for_status()
            body = response.json()
        results = ((body.get("resource_response") or {}).get("data") or {}).get("results") or []
        return pinterest_candidates(results, limit=limit)


def pinterest_candidates(results: list[dict[str, Any]], *, limit: int) -> list[ArchivalCandidate]:
    found: list[ArchivalCandidate] = []
    for pin in results:
        if not isinstance(pin, dict):
            continue
        image = ((pin.get("images") or {}).get("orig")) or {}
        url = str(image.get("url") or "")
        title = _clean(pin.get("title")) or _clean(pin.get("grid_title")) or _clean(
            pin.get("description")
        )
        if not url or not title or (pin.get("videos") and not image):
            continue
        pinner = pin.get("pinner") or {}
        creator = _clean(pinner.get("full_name")) or _clean(pinner.get("username"))
        host = _clean(pin.get("domain"))
        if creator.casefold().startswith("pinterest preview") and host:
            creator = host
        link = str(pin.get("link") or "")
        page = link if link.startswith("http") else f"https://www.pinterest.com/pin/{pin.get('id')}/"
        found.append(
            ArchivalCandidate(
                provider="pinterest",
                external_id=str(pin.get("id") or url),
                title=title,
                creator=creator or host or "Pinterest",
                source_url=page,
                file_url=url,
                license_name=CREDITED_LICENCE,
                license_url=f"https://www.pinterest.com/pin/{pin.get('id')}/",
                attribution_text=f"{title}. Via {creator or 'Pinterest'}"
                + (f" ({host})" if host and host != "Uploaded by user" else "") + ".",
                rights_status=CREDITED,
                width=int(image.get("width") or 0) or None,
                height=int(image.get("height") or 0) or None,
                media_type="image/jpeg",
                metadata={"description": _clean(pin.get("description"), 600), "site": host},
            )
        )
        if len(found) >= limit:
            break
    return found


class GoogleImagesConnector:
    """Google image search through the Custom Search JSON API (needs a key and an engine)."""

    name = "google_images"
    endpoint = "https://www.googleapis.com/customsearch/v1"

    def __init__(self, api_key: str, engine_id: str, timeout_seconds: float = 15.0) -> None:
        self.api_key = api_key
        self.engine_id = engine_id
        self.timeout = timeout_seconds

    async def search(self, query: str, *, limit: int = 4) -> list[ArchivalCandidate]:
        params = {
            "key": self.api_key, "cx": self.engine_id, "q": query, "searchType": "image",
            "imgSize": "xlarge", "num": 10, "safe": "active",
        }  # fmt: skip
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            response = await client.get(self.endpoint, params=params)
            response.raise_for_status()
            items = response.json().get("items") or []
        found: list[ArchivalCandidate] = []
        for item in items:
            image = item.get("image") or {}
            page = str(image.get("contextLink") or "")
            url = str(item.get("link") or "")
            if not url or not page:
                continue
            host = urlsplit(page).netloc.removeprefix("www.")
            title = _clean(item.get("title")) or host
            found.append(
                ArchivalCandidate(
                    provider="google_images", external_id=url, title=title, creator=host,
                    source_url=page, file_url=url, license_name=CREDITED_LICENCE,
                    license_url=page, attribution_text=f"{title}. {host}.",
                    rights_status=CREDITED, width=int(image.get("width") or 0) or None,
                    height=int(image.get("height") or 0) or None,
                    media_type=str(item.get("mime") or "image/jpeg"), metadata={"site": host},
                )
            )  # fmt: skip
            if len(found) >= limit:
                break
        return found


def _yt_dlp() -> list[str]:
    import sys

    return [sys.executable, "-m", "yt_dlp", "--no-warnings", "--quiet"]


def is_youtube(url: str) -> bool:
    host = urlsplit(url).netloc.casefold()
    return host.endswith("youtube.com") or host.endswith("youtu.be")


class YouTubeClipSource:
    """YouTube search with yt-dlp. Downloading needs signed-in cookies (YOUTUBE_COOKIES):
    YouTube refuses server addresses without them."""

    name = "youtube"

    def __init__(self, cookies: str = "") -> None:
        self.cookies = cookies
        self.taken: dict[str, int] = {}

    async def search(self, query: str, *, limit: int = 3) -> list[ClipCandidate]:
        command = [*_yt_dlp(), "--flat-playlist", "-J", f"ytsearch8:{query}"]
        done = await asyncio.to_thread(
            subprocess.run, command, capture_output=True, text=True, timeout=40, check=False
        )
        if done.returncode != 0:
            raise RuntimeError(f"youtube search failed: {done.stderr[-200:]}")
        entries = (json.loads(done.stdout or "{}").get("entries")) or []
        return youtube_candidates(entries, limit=limit, taken=self.taken)


def youtube_candidates(
    entries: list[dict[str, Any]], *, limit: int, taken: dict[str, int] | None = None
) -> list[ClipCandidate]:
    from app.visual import clip_screen

    found: list[ClipCandidate] = []
    # Original material (broadcasters, archives) first; a creator's retelling is never
    # used, because its picture is the creator, not the story.
    entries = sorted(
        entries,
        key=lambda e: clip_screen.original_rank(
            title=str(e.get("title") or ""),
            channel=str(e.get("channel") or e.get("uploader") or ""),
        ),
    )
    for entry in entries:
        video_id = str(entry.get("id") or "")
        if clip_screen.commentary_reason(
            title=str(entry.get("title") or ""),
            channel=str(entry.get("channel") or entry.get("uploader") or ""),
            description=str(entry.get("description") or ""),
        ):
            continue
        duration = float(entry.get("duration") or 0)
        used = (taken or {}).get(video_id, 0)
        if not video_id or duration < 30 or used >= YOUTUBE_CLIPS_PER_VIDEO:
            continue
        channel = _clean(entry.get("channel") or entry.get("uploader"), 80) or "YouTube"
        title = _clean(entry.get("title"))
        url = f"https://www.youtube.com/watch?v={video_id}"
        found.append(
            ClipCandidate(
                provider="youtube", external_id=video_id, title=title,
                description=_clean(entry.get("description"), 600), video_url=url,
                thumb_url=str(((entry.get("thumbnails") or [{}])[-1]).get("url") or ""),
                source_url=url, license_name=CREDITED_LICENCE, rights_status=CREDITED,
                credit=channel, duration=duration,
                metadata={"channel": channel, "youtube_excerpt_seconds": YOUTUBE_CLIP_SECONDS},
            )
        )  # fmt: skip
        if len(found) >= limit:
            break
    return found


def youtube_start(duration: float | None) -> float:
    """Where to cut: a quarter in, past intros and titles, never in the last 10 s."""
    length = float(duration or 0)
    if length <= 0:
        return 20.0
    return round(max(0.0, min(max(length * 0.25, 15.0), length - 10.0)), 2)


def fetch_youtube(
    url: str, target: Path, *, start: float, seconds: float, width: int, height: int,
    cookies: str = "",
) -> bool:  # fmt: skip
    """Download ``seconds`` (at most YOUTUBE_CLIP_SECONDS) of a YouTube video at ``start``."""
    seconds = min(seconds, YOUTUBE_CLIP_SECONDS)
    with tempfile.TemporaryDirectory() as work:
        raw = Path(work) / "clip.%(ext)s"
        command = [
            *_yt_dlp(), "-f", "bv*[height<=1080][ext=mp4]/bv*[height<=1080]/b",
            "--download-sections", f"*{start:.2f}-{start + seconds:.2f}",
            "--force-keyframes-at-cuts", "-o", str(raw), url,
        ]  # fmt: skip
        if cookies:
            jar = Path(work) / "cookies.txt"
            jar.write_text(cookies)
            command[len(_yt_dlp()):len(_yt_dlp())] = ["--cookies", str(jar)]
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=240,  # noqa: S603
                                  check=False, env={**os.environ})  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            return False
        files = [p for p in Path(work).iterdir() if p.name.startswith("clip.")]
        if done.returncode != 0 or not files:
            logger.warning("youtube_clip_failed", extra={"reason": done.stderr[-300:]})
            return False
        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        scale = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},fps=30,format=yuv420p"
        )
        out = subprocess.run(  # noqa: S603
            [ffmpeg, "-y", "-loglevel", "error", "-i", str(files[0]), "-t", f"{seconds:.2f}",
             "-an", "-vf", scale, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
             str(target)],
            capture_output=True, timeout=120, check=False,
        )  # fmt: skip
        return out.returncode == 0 and target.is_file() and target.stat().st_size > 2000


_CREDIT_SAFE = re.compile(r"[^\w .,&'()/-]+")


def on_screen_credit(asset: dict[str, Any]) -> str:
    """Credit text drawn in the corner while a web asset is on screen."""
    if str(asset.get("rights_status") or "") != CREDITED:
        return ""
    line = _CREDIT_SAFE.sub("", credit_line(asset))
    return f"Source: {line}"[:70] if line else ""
