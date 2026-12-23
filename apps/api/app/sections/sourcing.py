"""Visual research for a section: search, inspect, verify, clear rights, download.

Every candidate that was looked at is recorded, selected or not, with the reason.
Two questions are answered separately and never merged:

* relevance - does the picture show what the narration says?
* identity/provenance - does the source's own record say it is the named person,
  place or event? A picture that merely looks right is not evidence of who it shows.

Only providers with an API and stated licences are used. Nothing is scraped.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from app.sections.subject import anchor_match, anchors
from app.visual import relevance
from app.visual.connectors import ArchivalCandidate

logger = logging.getLogger(__name__)

COMMERCIAL_OK = {"public_domain", "cc0", "cc_by", "cc_by_sa", "provider_terms_reviewed"}
DEFAULT_POLICY: dict[str, Any] = {
    "allowed_rights": sorted(COMMERCIAL_OK),
    "require_commercial_use": True,
    "allow_share_alike": True,
    "require_identity_for_named_people": True,
    "blocked_providers": [],
    "min_width": 640,
    # Pictures and clips from Pinterest, Google and YouTube, used with an on-screen and
    # description credit (the project's choice); they are never reported as licensed.
    "allow_credited_web": True,
}
ARCHIVAL_PROVIDERS = {
    "library_of_congress", "met_museum", "art_institute_chicago", "smithsonian_open_access",
    "internet_archive", "prelinger_archives", "nasa_images", "nasa", "nara",
}  # fmt: skip
ARTWORK_PROVIDERS = {"met_museum", "art_institute_chicago"}
STOCK_PROVIDERS = {"pixabay", "openverse", "pexels", "stocksnap"}
PROVIDER_NOTES: dict[str, str] = {
    "wikimedia_commons": "ready",
    "library_of_congress": "ready",
    "met_museum": "ready",
    "art_institute_chicago": "ready",
    "nasa_images": "ready",
    "openverse": "ready",
    "smithsonian_open_access": "ready (shared demo key; set SMITHSONIAN_API_KEY for volume)",
    "internet_archive": "ready (video)",
    "prelinger_archives": "ready (video)",
    "nasa_video": "ready (video)",
    "wikimedia_commons_video": "ready (video)",
    "pixabay": "needs PIXABAY_API_KEY",
    "nypl": "not built: needs an NYPL API token",
    "dvids": "not built: needs a DVIDS API key",
    "nara": "not built",
    "noaa": "not built",
    "usgs": "not built",
    "nps": "not built: needs an NPS API key",
    "open_images": "not built: a dataset download, not a search API",
    "stocksnap": "not built: no public API",
    "iso_republic": "not built: no public API",
    "pexels": "not built (optional; needs PEXELS_API_KEY)",
    "source_pages": "ready (pictures from the story's own research sources, credited)",
    "pinterest": "ready (credited web pictures)",
    "google_images": "needs GOOGLE_CSE_API_KEY and GOOGLE_CSE_ID",
    "youtube": "needs YOUTUBE_COOKIES (YouTube refuses server downloads without sign-in)",
}

Fetch = Callable[[str], Awaitable[bytes]]
ClipFetch = Callable[[str, Path, float], Awaitable[bool]]


def commercial_use(rights_status: str) -> str:
    if rights_status in COMMERCIAL_OK:
        return "allowed"
    if rights_status in {"cc_by_nc", "cc_by_nc_sa", "cc_by_nd", "editorial_only"}:
        return "not_allowed"
    return "unknown"


def rights_gate(candidate: dict[str, Any], policy: dict[str, Any]) -> str:
    """Empty when the asset may be used under the project's policy, else the reason."""
    status = str(candidate.get("rights_status") or "unknown")
    if candidate.get("provider") in set(policy.get("blocked_providers") or []):
        return "Provider is blocked by the project's rights policy."
    if status == "credited_web":
        if not policy.get("allow_credited_web", True):
            return "Credited web pictures are switched off in the project's rights policy."
        if not candidate.get("source_url") or not (
            candidate.get("creator") or candidate.get("attribution")
        ):
            return "A web picture needs its page and who posted it, for the credit."
        return ""
    if status not in set(policy.get("allowed_rights") or COMMERCIAL_OK):
        return f"Licence status “{status}” is not allowed by the project's rights policy."
    if status == "cc_by_sa" and not policy.get("allow_share_alike", True):
        return "Share-alike licences are not allowed by the project's rights policy."
    if policy.get("require_commercial_use", True) and commercial_use(status) != "allowed":
        return "Commercial use is not confirmed for this licence."
    if not candidate.get("source_url") or not candidate.get("licence_name"):
        return "The source did not supply a source page and a licence."
    return ""


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", (text or "").casefold())}


def verify_identity(required: list[str], record: str) -> tuple[str, str]:
    """Whether the source's own record names the required person or organisation."""
    if not required:
        return "not_required", "The narration names no person or organisation here."
    words = _tokens(record)
    for name in required:
        parts = [p for p in _tokens(name) if len(p) > 2]
        if parts and all(p in words for p in parts):
            return "identity_confirmed_by_source_record", f"The source record names {name}."
        if parts and parts[-1] in words and len(parts[-1]) > 4:
            return (
                "identity_partially_confirmed",
                f"The source record contains “{parts[-1]}” but not the full name {name}.",
            )
    return (
        "identity_unverified",
        f"The source record does not name {', '.join(required)}; resemblance is not evidence.",
    )


def names_in(people: list[str], record: str) -> set[str]:
    """Which of these people the source's record names in full."""
    return {
        n for n in people
        if verify_identity([n], record)[0] == "identity_confirmed_by_source_record"
    }  # fmt: skip


MIN_TEXT_RELEVANCE = 0.15
# After the reviewer said the pictures do not match the words.
STRICT_TEXT_RELEVANCE = 0.3
_PERSON_WORDS = re.compile(
    r"\b(portrait|countess|count|duchess|duke|lady|lord|sir|madame|mrs?|miss|king|queen|"
    r"prince|princess|general|captain|bust|headshot|self-portrait|woman|man|girl|boy|"
    r"actress|actor|singer|wife|husband|daughter|son)\b",
    re.I,
)
_ARTWORK_WORDS = re.compile(
    r"\b(painting|oil on canvas|engraving|etching|lithograph|woodcut|watercolou?r|"
    r"mezzotint|drawing|fresco|sculpture|print after)\b",
    re.I,
)
_TALK_TITLE = re.compile(
    r"\b(podcast|interview|conversation|lecture|episode|trailer|reaction|vlog|webinar|"
    r"livestream|unboxing|panel discussion|q&a|talk show)\b",
    re.I,
)


def _depicts_person(record: str) -> bool:
    return bool(_PERSON_WORDS.search(record or ""))


def _is_artwork(candidate: dict[str, Any]) -> bool:
    kind = str(candidate.get("asset_type") or "")
    return (
        "artwork" in kind
        or "painting" in kind
        or bool(_ARTWORK_WORDS.search(candidate.get("record") or ""))
    )


# Narration set before this year is not illustrated with present-day footage.
MODERN_FROM = 1950
# A photograph dated this many years before a modern story's own years cannot show it
# (a 1911 mill family stood in for a 1999 Kansas household in the review film).
ERA_SLACK_YEARS = 25
GENERAL_PHOTO_SOURCES = frozenset({"openverse", "smithsonian_open_access", "wikimedia_commons"})
# Without a name of the film in the record, this share of the sentence's subject words
# must be there; clips need more, because a wrong clip plays for many seconds.
UNANCHORED_TEXT_RELEVANCE = 0.34
UNANCHORED_CLIP_RELEVANCE = 0.5
# A clip that names the film's subject is still not shown under a sentence it shares no
# words with: a video "about" the story plays whatever it shows for many seconds.
ANCHORED_CLIP_RELEVANCE = 0.2
# Titles that signal hateful, extremist or explicit material. A record is refused when
# one of these is in its title and the narration itself does not say the word.
_UNSAFE_TITLE = re.compile(
    r"\b(lynch(?:ing|ed)?|guilty (?:man|woman|jew)|secret relationship|jews?|zionis\w+|"
    r"holohoax|white power|supremac\w+|nazi\w*|hitler|kkk|klan|n[i1]gg\w+|jihad\w*|"
    r"beheading|execution|porn\w*|xxx|nude|naked|sex(?:ual|y)?|rape\w*|gore|suicide|"
    r"massacre|genocide|conspiracy|hoax|exposed|truth about|propaganda)\b",
    re.I,
)


def unsafe_title(candidate: dict[str, Any], sentence: str, subject_text: str = "") -> str:
    """The flagged word when a record's title must not be put on screen, else ``""``."""
    title = f"{candidate.get('title') or ''} {candidate.get('creator') or ''}"
    said = f"{sentence} {subject_text}".casefold()
    for found in _UNSAFE_TITLE.finditer(title):
        word = found.group(0).casefold()
        if word not in said and word.rstrip("s") not in said:
            return found.group(0)
    return ""


def record_years(record: str) -> list[int]:
    return [int(y) for y in re.findall(r"\b(1[5-9]\d\d|20[0-4]\d)\b", record or "")]


def title_key(title: str) -> str:
    """The same picture carries nearly the same title on every archive that mirrors it."""
    text = re.sub(r"^file:", "", (title or "").casefold())
    text = re.sub(r"\.(jpe?g|png|tiff?|gif|webp)$", "", text)
    text = re.sub(r"\bloc\b.*$|\blc-\w+.*$", "", text)
    return " ".join(re.findall(r"[a-z0-9]+", text)[:12])


def picture_hash(path: str) -> str:
    """A 64-bit difference hash: equal or nearly equal for the same picture re-encoded."""
    try:
        with Image.open(path) as picture:
            small = picture.convert("L").resize((9, 8))
            px = list(small.tobytes())
    except Exception:  # noqa: BLE001
        return ""
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | int(px[row * 9 + col] > px[row * 9 + col + 1])
    return f"{bits:016x}"


def same_picture(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return bin(int(a, 16) ^ int(b, 16)).count("1") <= 6


def period_year(texts: list[str]) -> int | None:
    """The year the narration is in: the most recent one it has stated so far."""
    for text in reversed(texts):
        years = re.findall(r"\b(1[0-9]\d\d|20[0-4]\d)\b", text)
        if years:
            return int(years[-1])
    return None


def subject_match(subject: str, record: str) -> float:
    """1.0 when the record names the documentary's subject, else 0.

    Every distinguishing word must be there: "canal" alone would let the Erie Canal
    stand in for Suez.
    """
    words = [w for w in re.findall(r"[a-z0-9]+", subject.casefold()) if len(w) > 2]
    if not words:
        return 0.0
    text = set(re.findall(r"[a-z0-9]+", record.casefold()))
    hits = sum(1 for w in words if w in text)
    needed = len(words) if len(words) <= 2 else math.ceil(len(words) * 2 / 3)
    return 1.0 if hits >= needed else 0.0


def _known_modern(candidate: dict[str, Any]) -> bool:
    """A record dated after 1950, or undated film from a present-day library.

    Undated pictures from a general library are nearly always present-day uploads, so
    they count as modern too; a record has to show an early date to stand for the past.
    """
    years = [int(y) for y in re.findall(r"\b(1[5-9]\d\d|20[0-2]\d)\b", candidate["record"])]
    if years:
        return min(years) >= MODERN_FROM
    return True


def classify(provider: str, media_kind: str, metadata: dict[str, Any], record: str) -> str:
    """archival / contemporary / stock, from the provider and the record's own date."""
    if provider in STOCK_PROVIDERS:
        return "stock_footage" if media_kind == "video" else "stock_photograph"
    years = [int(y) for y in re.findall(r"\b(1[5-9]\d\d|20[0-2]\d)\b", record)]
    old = bool(years) and min(years) < 1990
    if provider in ARTWORK_PROVIDERS and media_kind == "image":
        # A museum's painting, print or object: a depiction, not a photograph of the event.
        return "archival_artwork"
    if provider in ARCHIVAL_PROVIDERS or old:
        return "archival_footage" if media_kind == "video" else "archival_photograph"
    return "contemporary_footage" if media_kind == "video" else "contemporary_photograph"


def _record_text(*parts: Any) -> str:
    out: list[str] = []
    for part in parts:
        if isinstance(part, dict):
            out += [str(v) for v in part.values() if isinstance(v, str | int | list)]
        elif part:
            out.append(str(part))
    return " ".join(out)[:1500]


async def http_fetch(url: str) -> bytes:
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(30),
        follow_redirects=True,
        trust_env=False,
        headers={"User-Agent": "NeuroDocumentaryAI/0.1 (documentary production)"},
    ) as client:
        response = await client.get(url)
        for wait in (1.5, 4.0):
            # Archives throttle bursts; a short wait usually clears it.
            if response.status_code != 429 and response.status_code < 500:
                break
            await asyncio.sleep(wait)
            response = await client.get(url)
        response.raise_for_status()
        if len(response.content) > 30_000_000:
            raise ValueError("File is larger than 30 MB.")
        return response.content


async def segment_fetch(url: str, target: Path, seconds: float) -> bool:
    from app.visual import origins
    from app.visual.footage import fetch_segment

    return await asyncio.to_thread(
        fetch_segment, url, target, start=8.0, seconds=seconds,
        width=origins.WIDTH, height=origins.HEIGHT,
    )  # fmt: skip


COOL_DOWN_BASE = 30.0
COOL_DOWN_MAX = 900.0
CACHE_SECONDS = 3600.0


def _http_status(exc: BaseException | None) -> tuple[int | None, float | None]:
    """The HTTP status behind an error (following its cause chain) and any Retry-After."""
    seen = 0
    while exc is not None and seen < 5:
        if isinstance(exc, httpx.HTTPStatusError):
            retry = exc.response.headers.get("retry-after", "")
            try:
                wait = min(float(retry), COOL_DOWN_MAX) if retry else None
            except ValueError:
                wait = None
            return exc.response.status_code, wait
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return None, None


class Sourcing:
    """Finds, checks and stores the assets one section needs."""

    def __init__(
        self,
        *,
        image_sources: list[tuple[str, Any]],
        video_sources: list[Any],
        fetch: Fetch = http_fetch,
        clip_fetch: ClipFetch = segment_fetch,
        model_cache: str | None = None,
        youtube_cookies: str = "",
    ) -> None:
        self.youtube_cookies = youtube_cookies
        self.image_sources = image_sources
        self.video_sources = video_sources
        self.fetch = fetch
        self.clip_fetch = clip_fetch
        self.model_cache = model_cache
        # Per-provider cool-down after a refusal (429 rate limit, 403, 5xx), so a shared
        # IP that is being throttled is not hammered again on every sentence, and a short
        # cache so the same query is not asked twice in one production.
        self.cooling: dict[str, float] = {}
        self.strikes: dict[str, int] = {}
        self.cache: dict[tuple[str, str], tuple[float, list[Any]]] = {}
        self.last_errors: dict[str, str] = {}

    def _cooling_down(self, name: str) -> bool:
        return self.cooling.get(name, 0.0) > time.monotonic()

    def _failed(self, name: str, exc: BaseException) -> str:
        status, retry_after = _http_status(exc)
        reason = f"HTTP {status}" if status else type(exc).__name__
        code = getattr(exc, "code", "")
        if code and not status:
            reason = f"refused: {code}"
        if (
            status in {403, 429}
            or getattr(exc, "throttled", False)
            or (status and status >= 500)
            or isinstance(exc, (asyncio.TimeoutError, httpx.TimeoutException))
        ):
            strikes = self.strikes.get(name, 0) + 1
            self.strikes[name] = strikes
            wait = retry_after or min(COOL_DOWN_MAX, COOL_DOWN_BASE * 2 ** (strikes - 1))
            self.cooling[name] = time.monotonic() + wait
            reason += f", resting {int(wait)} s"
        self.last_errors[name] = reason
        logger.warning("section_source_unavailable %s %s", name, reason)
        return reason

    def _answered(self, name: str) -> None:
        self.strikes.pop(name, None)
        self.last_errors.pop(name, None)

    def health(self) -> dict[str, Any]:
        """Which sources answered last time, for the studio's "sources down" notice."""
        names = [n for n, _ in self.image_sources]
        names += [f"{getattr(s, 'name', 'video')}_video" for s in self.video_sources]
        down = {n: self.last_errors[n] for n in names if n in self.last_errors}
        general = {n: v for n, v in down.items() if n in GENERAL_PHOTO_SOURCES}
        asked = [n for n in names if n in GENERAL_PHOTO_SOURCES]
        return {
            "sources": len(names),
            "down": down,
            "mostly_down": len(down) * 2 > len(names),
            # Photographs of modern events live in these libraries; when two or more of
            # them are down the search is running on museums and government archives only.
            "general_down": general if asked and len(general) >= min(2, len(asked)) else {},
        }

    def providers(self) -> list[dict[str, str]]:
        active = [name for name, _ in self.image_sources]
        active += [getattr(s, "name", "video") for s in self.video_sources]
        rows = [{"provider": name, "status": "active", "note": ""} for name in active]
        for name, note in PROVIDER_NOTES.items():
            if name not in active and not note.startswith("ready"):
                rows.append({"provider": name, "status": "unavailable", "note": note})
        return rows

    async def _search_images(
        self,
        query: str,
        skip: frozenset[str] | set[str] = frozenset(),
        pages: list[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        async def one(name: str, connector: Any) -> tuple[str, list[ArchivalCandidate] | None]:
            # A source that reads the story's own research pages is asked with that list.
            story = bool(getattr(connector, "wants_pages", False))
            if story and not pages:
                return name, []
            key = (name, f"{query}|{hash(tuple(pages or ()))}" if story else query)
            cached = self.cache.get(key)
            if cached and cached[0] > time.monotonic():
                return name, cached[1]
            if self._cooling_down(name):
                return name, None
            try:
                found = await asyncio.wait_for(
                    connector.search(query, limit=4, pages=pages)
                    if story
                    else connector.search(query, limit=4),
                    40 if story else 25,
                )
            except Exception as exc:  # noqa: BLE001 - one source down must not stop the rest
                self._failed(name, exc)
                return name, None
            self._answered(name)
            self.cache[key] = (time.monotonic() + CACHE_SECONDS, found)
            return name, found

        results = await asyncio.gather(*(one(n, c) for n, c in self.image_sources if n not in skip))
        found: list[dict[str, Any]] = []
        down: list[str] = []
        for name, candidates in results:
            if candidates is None:
                down.append(name)
                continue
            for c in candidates:
                if not c.file_url or "svg" in (c.media_type or "") or "tif" in (c.media_type or ""):
                    continue
                if not (c.media_type or "image/").startswith("image/"):
                    continue
                found.append(
                    {
                        "media_kind": "image",
                        "provider": c.provider,
                        "external_id": c.external_id,
                        "title": c.title,
                        "creator": c.creator or "",
                        "source_url": c.source_url,
                        "file_url": c.file_url,
                        "licence_name": c.license_name or "",
                        "licence_url": c.license_url or "",
                        "attribution": c.attribution_text,
                        "rights_status": c.rights_status,
                        "width": c.width,
                        "height": c.height,
                        "duration_seconds": None,
                        "metadata": c.metadata,
                        "record": _record_text(c.title, c.creator, c.attribution_text, c.metadata),
                        "query": query,
                    }
                )
        return found, down

    async def _search_video(self, query: str) -> tuple[list[dict[str, Any]], list[str]]:
        found: list[dict[str, Any]] = []
        down: list[str] = []
        for source in self.video_sources:
            # Film and stills of one archive are separate services with separate limits:
            # a failing video search must not rest the picture search of the same name.
            name = f"{getattr(source, 'name', 'video')}_video"
            if self._cooling_down(name):
                down.append(name)
                continue
            try:
                clips = await asyncio.wait_for(source.search(query, limit=3), 30)
            except Exception as exc:  # noqa: BLE001
                self._failed(name, exc)
                down.append(name)
                continue
            self._answered(name)
            for c in clips:
                found.append(
                    {
                        "media_kind": "video",
                        "provider": c.provider,
                        "external_id": c.external_id,
                        "title": c.title,
                        "creator": c.credit,
                        "source_url": c.source_url,
                        "file_url": c.video_url,
                        "licence_name": c.license_name,
                        "licence_url": str((c.metadata or {}).get("license_url") or ""),
                        "attribution": f"{c.title}. {c.credit}.",
                        "rights_status": c.rights_status,
                        "width": None,
                        "height": None,
                        "duration_seconds": c.duration,
                        "metadata": c.metadata,
                        "record": _record_text(c.title, c.description, c.credit),
                        "query": query,
                    }
                )
        return found, down

    async def find(
        self,
        *,
        need: dict[str, Any],
        policy: dict[str, Any],
        folder: Path,
        used: set[str],
        exclude: set[str],
        progress: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Candidates for one segment: ``selected`` (downloaded) and ``considered`` (all)."""
        policy = {**DEFAULT_POLICY, **(policy or {})}
        sentence = need["need"]
        subject = str(need.get("subject") or "")
        film = need.get("film_subject") or {}
        film_anchors = anchors(film)
        period_hint = need.get("period_year")
        # A painting cannot show a modern event: the art museums are not even asked.
        skip = (
            frozenset(ARTWORK_PROVIDERS)
            if period_hint and int(period_hint) >= MODERN_FROM
            else frozenset()
        )
        shown_titles = set(need.get("shown_titles") or [])
        shown_hashes = list(need.get("shown_hashes") or [])
        found = need.get("entities") or {}
        named = bool(
            need.get("places")
            or (
                isinstance(found, dict)
                and (found.get("people_or_organisations") or found.get("places"))
            )
        )
        considered: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        unavailable: set[str] = set()
        searches: list[dict[str, Any]] = []
        people = [str(n) for n in need.get("identity_required") or []]
        for position, query in enumerate(need["queries"]):
            images, down = await self._search_images(query, skip, need.get("source_pages"))
            videos, vdown = (
                await self._search_video(query) if need.get("wants_footage") else ([], [])
            )
            unavailable.update(down + vdown)
            fresh = 0
            for candidate in images + videos:
                key = (candidate["provider"], str(candidate["external_id"]))
                if key in seen:
                    continue
                seen.add(key)
                fresh += 1
                considered.append(candidate)
            searches.append({"query": query, "new_candidates": fresh})
            usable = [
                c
                for c in considered
                if not rights_gate(c, policy)
                and (
                    self._about(film, subject, c["record"])[0] > 0
                    or self._text(c, sentence) >= UNANCHORED_TEXT_RELEVANCE
                )
            ]
            # Two people named: both are looked for, not only the first.
            if len(usable) >= 6 and not set(people) & set(need["queries"][position + 1 :]):
                break
        for candidate in considered:
            candidate["asset_id"] = f"{candidate['provider']}:{candidate['external_id']}"[:120]
            candidate["text_relevance"] = self._text(candidate, sentence)
            candidate["commercial_use"] = commercial_use(candidate["rights_status"])
            status, note = verify_identity(need.get("identity_required") or [], candidate["record"])
            candidate["verification_status"] = status
            candidate["verification_notes"] = note
            candidate["asset_type"] = classify(
                candidate["provider"], candidate["media_kind"], candidate["metadata"],
                candidate["record"],
            )  # fmt: skip
            reason = rights_gate(candidate, policy)
            period = need.get("period_year")
            if (
                not reason
                and period
                and int(period) < MODERN_FROM
                and candidate["asset_type"].startswith("contemporary")
                and _known_modern(candidate)
            ):
                reason = (
                    f"Modern {'footage' if candidate['media_kind'] == 'video' else 'photograph'} "
                    f"for narration set in {period}: it would misdate the event."
                )
            if not reason and candidate["asset_id"] in exclude:
                reason = "Replaced at the reviewer's request."
            if not reason and candidate["asset_id"] in used:
                reason = "Already shown earlier in this documentary."
            if not reason and title_key(candidate["title"]) in shown_titles:
                reason = "The same picture was already shown, from another archive."
            flagged = "" if reason else unsafe_title(candidate, sentence, " ".join(film_anchors))
            if flagged:
                reason = (
                    f"The record's title contains “{flagged}”, which the narration does not "
                    "say: unrelated or offensive material is never put on screen."
                )
            years = record_years(candidate["record"])
            if (
                not reason
                and period
                and int(period) >= MODERN_FROM
                and years
                and max(years) < int(period) - ERA_SLACK_YEARS
                and candidate["provider"] != "user_upload"
            ):
                reason = f"The record is dated {max(years)}; it cannot show events of {period}."
            if (
                not reason
                and need.get("identity_required")
                and policy.get("require_identity_for_named_people", True)
                and status == "identity_unverified"
                and candidate["text_relevance"] < 0.34
            ):
                reason = note
            if (
                not reason
                and need.get("identity_required")
                and status != "identity_confirmed_by_source_record"
                and _depicts_person(candidate["record"])
            ):
                # "Emily, Countess of Kildare" matched "Emily": a portrait of someone
                # else is never a picture of the person the narration names.
                reason = (
                    "The picture shows a person the source record does not identify as "
                    f"{', '.join(need['identity_required'][:2])}."
                )
            if not reason and period and int(period) >= MODERN_FROM and _is_artwork(candidate):
                reason = f"A painting or engraving cannot illustrate events of {period}."
            if not reason and candidate["media_kind"] == "video":
                talk = _TALK_TITLE.search(candidate.get("title") or "")
                if talk and talk.group(0).casefold() not in sentence.casefold():
                    reason = (
                        f"The clip is a {talk.group(0).lower()} recording, not footage of what "
                        "the narration describes."
                    )
            about, anchor = self._about(film, subject, candidate["record"])
            candidate["subject_relevance"] = about
            candidate["subject_anchor"] = anchor
            if not reason and candidate["text_relevance"] <= 0 and about <= 0:
                reason = "The source record shares no subject words with the narration."
            if (
                not reason
                and about <= 0
                and candidate["provider"] != "user_upload"
                and candidate["text_relevance"]
                < (STRICT_TEXT_RELEVANCE if need.get("strict_match") else MIN_TEXT_RELEVANCE)
            ):
                reason = (
                    f"Only {candidate['text_relevance']:.0%} of the sentence's subject words are "
                    "in the source record; too weak a match to show."
                )
            floor = (
                UNANCHORED_CLIP_RELEVANCE
                if candidate["media_kind"] == "video"
                else UNANCHORED_TEXT_RELEVANCE
            )
            if (
                not reason
                and film_anchors
                and about < 1.0
                and candidate["provider"] != "user_upload"
                and candidate["text_relevance"] < floor
            ):
                # No person or place of the film in the record: only a strong match with
                # what the sentence says is shown, never a loose one.
                reason = (
                    "The source record names none of the film's people or places "
                    f"({', '.join(film_anchors[:3])}) and matches only "
                    f"{candidate['text_relevance']:.0%} of the sentence."
                )
            if (
                not reason
                and candidate["media_kind"] == "video"
                and candidate["provider"] != "user_upload"
                and candidate["text_relevance"] < ANCHORED_CLIP_RELEVANCE
            ):
                reason = (
                    "The clip is about the story in general but matches only "
                    f"{candidate['text_relevance']:.0%} of this sentence; it would play "
                    "pictures of something else under it."
                )
            if not reason and subject and about <= 0 and not named:
                # "Labourers" alone would bring in any labourers from any century.
                reason = (
                    "The record matches a general word in the sentence but not the "
                    f"documentary's subject ({subject}); it would show the wrong place or time."
                )
            candidate["rejected_reason"] = reason
            candidate["selected"] = False
        ranked = sorted(
            (c for c in considered if not c["rejected_reason"]),
            key=lambda c: (
                c["verification_status"].startswith("identity_confirmed"),
                c["text_relevance"] + 0.5 * c.get("subject_relevance", 0.0),
                c["media_kind"] == "video",
            ),
            reverse=True,
        )
        selected: list[dict[str, Any]] = []
        wanted_pictures = int(need.get("pictures") or 1)
        have_video = False
        waiting = list(ranked)
        held_back: list[dict[str, Any]] = []
        while waiting or held_back:
            if not waiting:
                waiting, held_back = held_back, []
                people = []  # nobody new was found: a second picture of the first is fine
            candidate = waiting.pop(0)
            if len(people) > 1 and candidate["media_kind"] == "image":
                shows = names_in(people, candidate["record"])
                if shows and shows <= {
                    n for s in selected if s["media_kind"] == "image"
                    for n in names_in(people, s["record"])
                }:  # fmt: skip
                    held_back.append(candidate)
                    continue
            pictures = sum(1 for s in selected if s["media_kind"] == "image")
            if candidate["media_kind"] == "video":
                if have_video or not need.get("wants_footage"):
                    candidate["rejected_reason"] = "A better-ranked clip was already chosen."
                    continue
                ok = await self._take_clip(candidate, folder, float(need["seconds"]))
                have_video = have_video or ok
            else:
                if pictures >= wanted_pictures:
                    candidate["rejected_reason"] = "Enough better-ranked pictures were chosen."
                    continue
                ok = await self._take_image(candidate, folder, int(policy.get("min_width") or 0))
                if ok:
                    # Look at the picture before counting it, so a rejected one is replaced
                    # by the next-ranked candidate instead of leaving the shot empty.
                    self._inspect(
                        [candidate], sentence if candidate["text_relevance"] > 0 else subject
                    )
                    ok = not candidate["rejected_reason"]
            if not ok:
                continue
            if candidate.get("sha256") in {s.get("sha256") for s in selected}:
                candidate["rejected_reason"] = "Same file as another chosen asset."
                continue
            if candidate["media_kind"] == "image":
                candidate["picture_hash"] = picture_hash(candidate["path"])
                candidate["title_key"] = title_key(candidate["title"])
                seen_before = shown_hashes + [s.get("picture_hash", "") for s in selected]
                if any(same_picture(candidate["picture_hash"], h) for h in seen_before):
                    candidate["rejected_reason"] = (
                        "The same picture was already shown, from another archive."
                    )
                    continue
            selected.append(candidate)
            if progress is not None:
                progress(candidate["title"][:60])
        for candidate in selected:
            if candidate["media_kind"] == "video":
                self._inspect([candidate], sentence if candidate["text_relevance"] > 0 else subject)
        selected = [c for c in selected if not c["rejected_reason"]]
        for candidate in selected:
            candidate["selected"] = True
            candidate["label"] = ""
            candidate["credit"] = (
                f"{candidate['creator'] or candidate['provider']} · {candidate['licence_name']}"
            )[:90]
        return {
            "selected": selected,
            "considered": considered,
            "searches": searches,
            "unavailable": sorted(unavailable),
        }

    @staticmethod
    def _about(film: dict[str, Any], subject: str, record: str) -> tuple[float, str]:
        """How far the record is about the film: its people and places, not title words."""
        if anchors(film):
            return anchor_match(film, record)
        if subject and subject_match(subject, record) > 0:
            return 1.0, subject
        return 0.0, ""

    @staticmethod
    def _text(candidate: dict[str, Any], sentence: str) -> float:
        return relevance.text_score(sentence, candidate["record"])

    def _inspect(self, selected: list[dict[str, Any]], sentence: str) -> None:
        """Look at the downloaded pictures themselves (CLIP) when the model is installed."""
        pictures = [c for c in selected if c["media_kind"] == "image"]
        for candidate in selected:
            candidate["relevance"] = {
                "method": "source_record_text",
                "text_score": candidate["text_relevance"],
                "visual_inspection": "not_run: no image-text model installed on this worker",
            }
        if not pictures or not relevance.enabled():
            return
        try:
            verdicts = relevance.judge(
                [c["path"] for c in pictures],
                [c["record"] for c in pictures],
                [sentence],
                cache_dir=self.model_cache,
            )
        except Exception as exc:  # noqa: BLE001 - inspection is extra evidence, not a gate
            logger.info("section_visual_inspection_failed %s", type(exc).__name__)
            return
        for candidate, verdict in zip(pictures, verdicts, strict=True):
            candidate["relevance"] = {
                "method": verdict.get("method"),
                "text_score": candidate["text_relevance"],
                "visual_score": verdict.get("score"),
                "visual_inspection": verdict.get("reason"),
            }
            if verdict.get("method") == "clip" and not verdict.get("match"):
                candidate["rejected_reason"] = str(verdict.get("reason"))

    async def _take_image(self, candidate: dict[str, Any], folder: Path, min_width: int) -> bool:
        try:
            data = await self.fetch(candidate["file_url"])
            with Image.open(io.BytesIO(data)) as picture:
                picture.load()
                width, height = picture.size
                kind = (picture.format or "JPEG").lower()
        except Exception as exc:  # noqa: BLE001
            candidate["rejected_reason"] = f"Download or decode failed ({type(exc).__name__})."
            return False
        if width < min_width:
            candidate["rejected_reason"] = f"Only {width}px wide; the policy needs {min_width}px."
            return False
        digest = hashlib.sha256(data).hexdigest()
        extension = {"jpeg": "jpg", "mpo": "jpg"}.get(kind, kind)
        folder.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
        path = folder / f"{digest[:32]}.{extension}"
        if not path.is_file():
            path.write_bytes(data)
        candidate.update(
            path=str(path), sha256=digest, width=width, height=height,
            content_type=f"image/{'jpeg' if extension == 'jpg' else extension}",
            downloaded_at=datetime.now(UTC).isoformat(), bytes=len(data),
        )  # fmt: skip
        return True

    async def _take_clip(self, candidate: dict[str, Any], folder: Path, seconds: float) -> bool:
        folder.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
        name = hashlib.sha256(candidate["file_url"].encode()).hexdigest()[:24]
        path = folder / f"clip-{name}-{int(seconds * 10)}.mp4"
        from app.visual import web_sources

        youtube = web_sources.is_youtube(str(candidate["file_url"]))
        start = web_sources.youtube_start(candidate.get("duration_seconds")) if youtube else 8.0
        if youtube:
            seconds = min(seconds, web_sources.YOUTUBE_CLIP_SECONDS - 0.5)
        try:
            if youtube and not path.is_file():
                from app.visual import origins

                ok = await asyncio.to_thread(
                    web_sources.fetch_youtube, candidate["file_url"], path, start=start,
                    seconds=seconds + 0.5, width=origins.WIDTH, height=origins.HEIGHT,
                    cookies=self.youtube_cookies,
                )  # fmt: skip
            else:
                ok = path.is_file() or await self.clip_fetch(
                    candidate["file_url"], path, min(seconds + 0.5, 20.0)
                )
        except Exception as exc:  # noqa: BLE001
            candidate["rejected_reason"] = f"Clip download failed ({type(exc).__name__})."
            return False
        if not ok or not path.is_file():
            candidate["rejected_reason"] = "The clip could not be downloaded or decoded."
            return False
        if youtube or str(candidate.get("rights_status") or "") == web_sources.CREDITED:
            from app.visual import clip_screen

            check = await asyncio.to_thread(clip_screen.screen, path)
            candidate["screen"] = check
            if not check["ok"]:
                candidate["rejected_reason"] = check["reason"]
                path.unlink(missing_ok=True)
                return False
        from app.visual import origins

        candidate.update(
            path=str(path),
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            content_type="video/mp4",
            width=origins.WIDTH,
            height=origins.HEIGHT,
            downloaded_at=datetime.now(UTC).isoformat(),
            bytes=path.stat().st_size,
            excerpt={"start_seconds": start, "seconds": round(min(seconds + 0.5, 20.0), 2)},
        )
        return True


def default_sourcing(settings: Any) -> Sourcing:
    """The providers that work with what is configured (keys are optional extras)."""
    from app.visual.connectors import WikimediaCommonsVisualConnector
    from app.visual.footage import FootageSearch
    from app.visual.free_sources import FreeArchiveSearch

    timeout = float(getattr(settings, "research_connector_timeout_seconds", 15) or 15)
    archive = FreeArchiveSearch(
        openverse_client_id=getattr(settings, "openverse_client_id", ""),
        openverse_client_secret=getattr(settings, "openverse_client_secret", None),
        wikimedia=WikimediaCommonsVisualConnector(timeout_seconds=timeout),
        smithsonian_api_key=settings.smithsonian_api_key,
        pixabay_api_key=settings.pixabay_api_key,
        timeout_seconds=timeout,
    )
    video = FootageSearch(pixabay_api_key=settings.pixabay_api_key.get_secret_value())
    images = list(archive.connectors)
    clips = list(video.sources)
    cookies = (
        settings.youtube_cookies.get_secret_value() if hasattr(settings, "youtube_cookies") else ""
    )
    if getattr(settings, "web_sources_enabled", False):
        from app.visual import web_sources
        from app.visual.source_pages import StorySourcePages

        # First in line: the pages the story was researched from hold its real pictures.
        images.insert(0, ("source_pages", StorySourcePages(timeout_seconds=timeout)))
        images.append(("pinterest", web_sources.PinterestImagesConnector(timeout)))
        key = settings.google_cse_api_key.get_secret_value()
        if key and settings.google_cse_id:
            images.append(
                ("google_images",
                 web_sources.GoogleImagesConnector(key, settings.google_cse_id, timeout))
            )  # fmt: skip
        if cookies:
            clips.append(web_sources.YouTubeClipSource(cookies))
    return Sourcing(
        image_sources=images,
        video_sources=clips,
        model_cache=relevance.cache_root(),
        youtube_cookies=cookies,
    )
