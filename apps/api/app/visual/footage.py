"""Real moving footage from free, keyless archives, cut into a scene as a "footage" beat.

Sources, each with its licence kept beside the clip:

* NASA Image and Video Library (public domain under NASA's media guidelines).
* Internet Archive films marked CC0 or Public Domain Mark by their uploader.
* Wikimedia Commons video files under public-domain or CC licences.
* Pixabay stock film under the Pixabay Content License, when PIXABAY_API_KEY is set
  (``app/visual/pixabay.py``).

The autopilot picks clips (search plus a relevance check against the sentence). The
visual worker fetches only the few seconds it needs, straight from the archive with
FFmpeg range requests, and the renderer plays them frame by frame inside the house look.
"""

from __future__ import annotations

import contextlib
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image, ImageEnhance, ImageOps

USER_AGENT = (
    "NeuroDocumentaryAI/0.2 (documentary picture research; "
    "+https://github.com/neurobot-w/AI-Media-Operations-System-004)"
)
CLIP_SECONDS = 6.0
_FREE_LICENCES = ("publicdomain/zero", "publicdomain/mark")
_COMMONS_FREE = ("public domain", "cc0", "cc by", "cc-by", "pd-")


@dataclass
class ClipCandidate:
    provider: str
    external_id: str
    title: str
    description: str
    video_url: str
    thumb_url: str
    source_url: str
    license_name: str
    rights_status: str
    credit: str
    duration: float | None = None
    score: float | None = None
    reason: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        follow_redirects=True,
        trust_env=False,
        headers={"User-Agent": USER_AGENT},
    )


def _https(url: str) -> str:
    return re.sub(r"^http://", "https://", url.strip())


def _plain(value: Any, limit: int = 400) -> str:
    if isinstance(value, list):
        value = " ".join(str(v) for v in value)
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


class NasaVideoSearch:
    name = "nasa_images"
    endpoint = "https://images-api.nasa.gov/search"

    def __init__(self, timeout: float = 12) -> None:
        self.timeout = timeout

    async def search(self, query: str, limit: int = 4) -> list[ClipCandidate]:
        async with _client(self.timeout) as client:
            response = await client.get(
                self.endpoint,
                params={"q": query, "media_type": "video", "page_size": max(limit, 4)},
            )
            response.raise_for_status()
            items = (response.json().get("collection") or {}).get("items") or []
            output: list[ClipCandidate] = []
            for item in items[:limit]:
                data = (item.get("data") or [{}])[0]
                nasa_id = str(data.get("nasa_id") or "")
                manifest = str(item.get("href") or "")
                if not nasa_id or not manifest:
                    continue
                try:
                    files = (await client.get(manifest)).json()
                except (httpx.HTTPError, ValueError):
                    continue
                files = [_https(str(f)) for f in files if isinstance(f, str)]
                video = next(
                    (f for tag in ("~small.mp4", "~mobile.mp4", "~medium.mp4") for f in files
                     if f.endswith(tag)),
                    "",
                )  # fmt: skip
                thumb = next((f for f in files if f.endswith("~thumb.jpg")), "") or next(
                    (f for f in files if f.endswith("~small.jpg")), ""
                )
                if not video:
                    continue
                title = _plain(data.get("title"), 200)
                output.append(
                    ClipCandidate(
                        provider=self.name,
                        external_id=nasa_id,
                        title=title,
                        description=_plain(data.get("description"), 600),
                        video_url=video,
                        thumb_url=thumb,
                        source_url=f"https://images.nasa.gov/details/{nasa_id}",
                        license_name="Public domain (NASA media usage guidelines)",
                        rights_status="public_domain",
                        credit=f"{_plain(data.get('center')) or 'NASA'} / NASA",
                        metadata={"keywords": data.get("keywords") or []},
                    )
                )
            return output


class ArchiveOrgVideoSearch:
    """Internet Archive films whose uploader marked them CC0 or Public Domain Mark."""

    name = "internet_archive"
    endpoint = "https://archive.org/advancedsearch.php"
    scope = ""
    free = _FREE_LICENCES

    def __init__(self, timeout: float = 12) -> None:
        self.timeout = timeout

    async def search(self, query: str, limit: int = 4) -> list[ClipCandidate]:
        words = " ".join(re.findall(r"[A-Za-z0-9]+", query))
        if not words:
            return []
        async with _client(self.timeout) as client:
            response = await client.get(
                self.endpoint,
                params={
                    "q": f"({words}) AND mediatype:movies AND licenseurl:(*publicdomain*)"
                    + self.scope,
                    "fl[]": ["identifier", "title", "description", "licenseurl", "creator"],
                    "rows": max(limit, 4),
                    "output": "json",
                },
            )
            response.raise_for_status()
            docs = (response.json().get("response") or {}).get("docs") or []
            output: list[ClipCandidate] = []
            for doc in docs[:limit]:
                identifier = str(doc.get("identifier") or "")
                licence = str(doc.get("licenseurl") or "")
                if not identifier or not any(tag in licence for tag in self.free):
                    continue
                try:
                    meta = (await client.get(f"https://archive.org/metadata/{identifier}")).json()
                except (httpx.HTTPError, ValueError):
                    continue
                files = [f for f in meta.get("files") or [] if isinstance(f, dict)]
                mp4s = [
                    f for f in files
                    if str(f.get("name", "")).lower().endswith(".mp4")
                    and int(f.get("size") or 0) < 400_000_000
                ]  # fmt: skip
                if not mp4s:
                    continue
                mp4s.sort(key=lambda f: int(f.get("size") or 0))
                pick = mp4s[0]
                length = pick.get("length")
                with contextlib.suppress(TypeError, ValueError):
                    length = float(length) if length is not None else None
                zero = "zero" in licence
                output.append(
                    ClipCandidate(
                        provider=self.name,
                        external_id=identifier,
                        title=_plain(doc.get("title"), 200),
                        description=_plain(doc.get("description"), 600),
                        video_url=f"https://archive.org/download/{identifier}/{pick['name']}",
                        thumb_url=f"https://archive.org/services/img/{identifier}",
                        source_url=f"https://archive.org/details/{identifier}",
                        license_name="CC0 1.0" if zero else "Public Domain Mark 1.0",
                        rights_status="cc0" if zero else "public_domain",
                        credit=f"{_plain(doc.get('creator'), 80) or identifier} / Internet Archive",
                        duration=length if isinstance(length, float) else None,
                        metadata={"license_url": licence},
                    )
                )
            return output


class PrelingerVideoSearch(ArchiveOrgVideoSearch):
    """The Prelinger Archives on the Internet Archive: industrial and educational film.

    Same licence rule as the general search: only items marked public domain or CC0.
    """

    name = "prelinger_archives"
    scope = " AND collection:prelinger"
    # The collection uses Creative Commons' older "Public Domain Dedication" deed.
    free = (*_FREE_LICENCES, "licenses/publicdomain")


class CommonsApiError(httpx.HTTPError):
    """An error Commons returned in the body of an answered request."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code
        # Throttling codes rest the source like an HTTP 429 would.
        self.throttled = code in {"ratelimited", "maxlag", "readonly", "internal_api_error"}


class CommonsVideoSearch:
    name = "wikimedia_commons"
    endpoint = "https://commons.wikimedia.org/w/api.php"

    def __init__(self, timeout: float = 12) -> None:
        self.timeout = timeout

    async def search(self, query: str, limit: int = 4) -> list[ClipCandidate]:
        async with _client(self.timeout) as client:
            response = await client.get(
                self.endpoint,
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrnamespace": 6,
                    "gsrsearch": f"{query} filetype:video",
                    "gsrlimit": max(limit, 4),
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime|extmetadata",
                    "iiurlwidth": 640,
                    "iiextmetadatafilter": "LicenseShortName|Artist|ImageDescription",
                },
            )
            response.raise_for_status()
            payload = response.json()
        if "error" in payload:
            # Commons reports throttling inside a 200 answer; say which error it was so
            # the search can rest this source instead of logging a bare "HTTPError".
            code = str(payload["error"].get("code") or "commons error")
            raise CommonsApiError(f"Wikimedia Commons video search refused: {code}", code)
        output: list[ClipCandidate] = []
        for page in ((payload.get("query") or {}).get("pages") or {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            licence = _plain((meta.get("LicenseShortName") or {}).get("value"), 80)
            if not info.get("url") or not str(info.get("mime", "")).startswith("video/"):
                continue
            if not any(tag in licence.casefold() for tag in _COMMONS_FREE):
                continue
            if "nc" in licence.casefold().split("-") or "nd" in licence.casefold().split("-"):
                continue
            title = re.sub(r"^File:|\.\w{3,4}$", "", str(page.get("title") or "")).strip()
            public = "public domain" in licence.casefold() or "cc0" in licence.casefold()
            artist = _plain((meta.get("Artist") or {}).get("value"), 80)
            rights = (
                "public_domain" if public else "cc_by_sa" if "sa" in licence.casefold() else "cc_by"
            )
            output.append(
                ClipCandidate(
                    provider=self.name,
                    external_id=str(page.get("pageid") or title),
                    title=title[:200],
                    description=_plain((meta.get("ImageDescription") or {}).get("value"), 600),
                    video_url=_https(str(info["url"])),
                    thumb_url=_https(str(info.get("thumburl") or "")),
                    source_url=_https(str(info.get("descriptionurl") or "")),
                    license_name=licence,
                    rights_status=rights,
                    credit=f"{artist or 'Wikimedia Commons'} / Wikimedia Commons",
                )
            )
        return output[:limit]


class FootageSearch:
    """Asks every free video archive and keeps what answers."""

    def __init__(self, sources: list[Any] | None = None, *, pixabay_api_key: str = "") -> None:
        self.sources = sources if sources is not None else [
            NasaVideoSearch(), ArchiveOrgVideoSearch(), PrelingerVideoSearch(), CommonsVideoSearch()
        ]  # fmt: skip
        if sources is None and pixabay_api_key.strip():
            from app.visual.pixabay import PixabayVideoSearch

            self.sources.append(PixabayVideoSearch(api_key=pixabay_api_key))

    async def search(self, query: str, limit: int = 4) -> tuple[list[ClipCandidate], list[str]]:
        found: list[ClipCandidate] = []
        down: list[str] = []
        for source in self.sources:
            try:
                found.extend(await source.search(query, limit=limit))
            except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError):
                down.append(source.name)
        return found, down


# ------------------------------------------------------------------ worker side


def _ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def fetch_segment(
    url: str, target: Path, *, start: float, seconds: float, width: int, height: int
) -> bool:
    """Cut ``seconds`` of the clip at ``start`` into a silent local MP4 of the frame size.

    FFmpeg seeks with HTTP range requests, so only the needed part is downloaded.
    """
    scale = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},fps=30,format=yuv420p"
    )
    for offset in (start, 0.0):
        command = [
            _ffmpeg(), "-y", "-loglevel", "error", "-rw_timeout", "20000000",
            "-ss", f"{offset:.2f}", "-i", url, "-t", f"{seconds:.2f}", "-an",
            "-vf", scale, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", str(target),
        ]  # fmt: skip
        try:
            done = subprocess.run(command, capture_output=True, timeout=120, check=False)  # noqa: S603
        except (OSError, subprocess.SubprocessError):
            return False
        if done.returncode == 0 and target.is_file() and target.stat().st_size > 2000:
            return True
    return False


class ClipReader:
    """Decodes a local clip frame by frame, holding the last frame when it runs out."""

    def __init__(self, path: str, width: int, height: int) -> None:
        self.size = (width, height)
        self.last: Image.Image | None = None
        self.read = 0
        self.process: subprocess.Popen[bytes] | None = None
        with contextlib.suppress(OSError):
            self.process = subprocess.Popen(  # noqa: S603
                [
                    _ffmpeg(), "-loglevel", "error", "-i", path, "-an", "-vf",
                    f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},fps=30",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )  # fmt: skip

    def frame(self, index: int) -> Image.Image | None:
        size = self.size[0] * self.size[1] * 3
        while self.read <= index and self.process is not None and self.process.stdout:
            raw = self.process.stdout.read(size)
            if len(raw) < size:
                self.close()
                break
            self.last = Image.frombytes("RGB", self.size, raw)
            self.read += 1
        return self.last

    def close(self) -> None:
        if self.process is not None:
            with contextlib.suppress(Exception):
                self.process.kill()
                self.process.wait(timeout=5)
            self.process = None


# Mean saturation (0-1) of the lit pixels above which a picture counts as a colour one.
# Scanned prints, sepia and tinted archive film measure about 0.03-0.10; colour
# photographs and modern footage 0.18 and up.
COLOUR_THRESHOLD = 0.14


def colourfulness(image: Image.Image) -> float:
    """How much real colour a picture has: mean saturation of its lit pixels (0-1)."""
    small = image.convert("RGB").resize((96, 54))
    hsv = np.asarray(small.convert("HSV"), dtype=np.float32)
    lit = hsv[..., 2] > 40
    return float(hsv[..., 1][lit].mean() / 255.0) if lit.any() else 0.0


def is_colour(image: Image.Image) -> bool:
    return colourfulness(image) >= COLOUR_THRESHOLD


def colour_grade(image: Image.Image) -> Image.Image:
    """The colour treatment: true colour kept, contrast set, a cool shadow and warm
    highlight split, saturation held just under the source so skin stays natural."""
    image = ImageOps.autocontrast(image.convert("RGB"), cutoff=0.5)
    image = ImageEnhance.Contrast(image).enhance(1.08)
    image = ImageEnhance.Color(image).enhance(0.9)
    lut: list[int] = []
    for shift_shadow, shift_light in ((-6, 6), (0, 2), (8, -6)):  # R, G, B
        for v in range(256):
            w = v / 255.0
            lift = 9 * (1 - w)  # shadows sit just above black, like the stills
            lut.append(max(0, min(255, round(v + lift + shift_shadow * (1 - w) ** 2
                                             + shift_light * w**2))))  # fmt: skip
    return image.point(lut)


def grade(frame: Image.Image, colour: bool = False) -> Image.Image:
    """The house treatment for moving pictures: a colour grade for colour film, a graded
    duotone for black and white film (so tinted archive reads as one print)."""
    if colour:
        return colour_grade(frame)
    grey = ImageOps.autocontrast(frame.convert("L"), cutoff=1)
    grey = ImageEnhance.Contrast(grey).enhance(1.15)
    return ImageOps.colorize(grey, black=(9, 12, 20), white=(240, 236, 224), mid=(112, 122, 136))
