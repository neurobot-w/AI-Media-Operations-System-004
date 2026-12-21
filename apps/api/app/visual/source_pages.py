"""Pictures from the pages a story was researched from.

Every film has a dossier of sources: the articles, court records and archive pages its
claims come from. Those pages often carry the only real pictures of the story (the
mugshot, the house, the hotel room). This reads them directly, with no API and no key.

What it will and will not take:

* ``robots.txt`` is obeyed. A site that tells crawlers to stay out is skipped.
* US federal sites (archives.gov, secretservice.gov, ...) publish government works,
  which are in the public domain.
* Everything else is a publisher's page. Its pictures are **not** licence-cleared; they
  are taken as ``credited_web`` exactly like Pinterest and Google Images, with the page
  and the publisher kept for the on-screen credit.
* Agency pictures (Getty, AP, Reuters, AFP, Shutterstock, Alamy) are left alone: those
  are the ones that bring copyright claims. Sites that only show licensed stills
  (IMDb, TheTVDB) and stock libraries are never read.
* Wikipedia is skipped here; the Wikimedia Commons source already returns the same
  pictures with their real licences.

It never downloads video. A page's embedded YouTube clips are left to the YouTube source.
"""

from __future__ import annotations

import asyncio
import hashlib
import html as html_lib
import ipaddress
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.visual.connectors import ArchivalCandidate
from app.visual.free_sources import USER_AGENT
from app.visual.web_sources import CREDITED, CREDITED_LICENCE

logger = logging.getLogger(__name__)

PROVIDER = "source_pages"
MAX_PAGES = 12
MAX_PAGE_BYTES = 3_000_000
PAGE_CACHE_SECONDS = 6 * 3600

# Works of the US federal government are in the public domain (17 U.S.C. § 105).
US_FEDERAL = (
    "archives.gov", "secretservice.gov", "loc.gov", "nasa.gov", "justice.gov", "fbi.gov",
    "uscourts.gov", "supremecourt.gov", "bop.gov", "usmarshals.gov", "state.gov",
    "defense.gov", "whitehouse.gov", "noaa.gov", "usgs.gov", "nps.gov", "cdc.gov",
    "faa.gov", "ntsb.gov", "treasury.gov", "dea.gov", "atf.gov", "congress.gov",
)  # fmt: skip
# Never read: licensed stills, stock libraries, and pages covered by a better source.
NEVER = (
    "imdb.com", "thetvdb.com", "themoviedb.org", "gettyimages.com", "shutterstock.com",
    "alamy.com", "istockphoto.com", "apimages.com", "wikipedia.org", "wikimedia.org",
    "youtube.com", "youtu.be", "facebook.com", "instagram.com", "x.com", "twitter.com",
    "tiktok.com", "pinterest.com",
)  # fmt: skip
_AGENCY = re.compile(
    r"\b(getty|associated press|ap photo|\(ap\)|reuters|afp|shutterstock|alamy|"
    r"epa|zuma|imago|bloomberg|nurphoto|wireimage|picture alliance)\b",
    re.IGNORECASE,
)
_JUNK = re.compile(
    r"(logo|icon|sprite|avatar|favicon|placeholder|spacer|pixel|tracking|badge|banner-ad|"
    r"/ads?/|share|social|newsletter|promo|author|byline|headshot|profile|default)",
    re.IGNORECASE,
)
_STOP = frozenset(
    {
        "the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "with", "from",
        "by", "is", "was", "were", "be", "been", "this", "that", "it", "its", "as", "his",
        "her", "their", "he", "she", "they", "photo", "image", "picture", "file", "courtesy",
    }
)  # fmt: skip
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’-]{2,}")
_META = re.compile(
    r'<meta[^>]+(?:property|name)=["\']([^"\']+)["\'][^>]*content=["\']([^"\']*)["\']'
    r'|<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_FIGURE = re.compile(r"<figure\b[^>]*>(.*?)</figure>", re.IGNORECASE | re.DOTALL)
_IMG = re.compile(r"<img\b([^>]*)>", re.IGNORECASE)
_CAPTION = re.compile(r"<figcaption\b[^>]*>(.*?)</figcaption>", re.IGNORECASE | re.DOTALL)
_ATTR = re.compile(r'([a-zA-Z_:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def _under(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in domains)


def site_rule(url: str) -> str:
    """How pictures from this page may be used: ``public_domain``, ``credited`` or ``never``."""
    parts = urlsplit(url)
    host = _host(url)
    if parts.scheme not in {"http", "https"} or not host or "." not in host:
        return "never"
    try:
        ipaddress.ip_address(host)
        return "never"  # an address, not a published site
    except ValueError:
        pass
    if host.endswith((".internal", ".local", ".localhost")) or _under(host, NEVER):
        return "never"
    if _under(host, US_FEDERAL):
        return "public_domain"
    return "credited"


def _text(fragment: str, limit: int = 400) -> str:
    plain = re.sub(r"<[^>]*>", " ", fragment or "")
    return " ".join(html_lib.unescape(plain).split())[:limit]


def _attrs(tag: str) -> dict[str, str]:
    return {m.group(1).lower(): (m.group(2) or m.group(3) or "") for m in _ATTR.finditer(tag)}


def _largest(srcset: str) -> str:
    """The widest picture a ``srcset`` offers."""
    best, best_width = "", -1.0
    for part in srcset.split(","):
        bits = part.strip().split()
        if not bits:
            continue
        size = bits[1] if len(bits) > 1 else "0w"
        try:
            width = float(size.rstrip("wx")) * (1000 if size.endswith("x") else 1)
        except ValueError:
            width = 0.0
        if width > best_width:
            best, best_width = bits[0], width
    return best


@dataclass
class PagePicture:
    url: str
    caption: str
    page_url: str
    page_title: str
    publisher: str
    width: int | None = None
    height: int | None = None
    lead: bool = False  # the page's own share picture

    @property
    def record(self) -> str:
        return f"{self.caption} {self.page_title}"


def parse_page(page_url: str, page: str) -> list[PagePicture]:
    """The story pictures on one page: its lead picture and its captioned figures."""
    meta: dict[str, str] = {}
    for found in _META.finditer(page):
        key = (found.group(1) or found.group(4) or "").lower()
        meta.setdefault(key, html_lib.unescape(found.group(2) or found.group(3) or ""))
    title_tag = _TITLE.search(page)
    title = _text(meta.get("og:title") or (title_tag.group(1) if title_tag else ""), 200)
    publisher = _text(meta.get("og:site_name") or "", 80) or _host(page_url)
    pictures: list[PagePicture] = []
    seen: set[str] = set()

    def add(src: str, caption: str, *, lead: bool, width: Any = None, height: Any = None) -> None:
        src = html_lib.unescape(src or "").strip()
        if not src or src.startswith("data:"):
            return
        url = urljoin(page_url, src)
        key = url.split("?")[0]
        if urlsplit(url).scheme not in {"http", "https"} or key in seen:
            return
        if re.search(r"\.(svg|gif)(\?|$)", url, re.IGNORECASE) or _JUNK.search(key):
            return
        if _AGENCY.search(caption):
            return  # an agency picture: the publisher licensed it, we have not

        def number(value: Any) -> int | None:
            return int(value) if str(value or "").isdigit() else None

        w, h = number(width), number(height)
        if w is not None and w < 500:
            return
        seen.add(key)
        # Only the page's own lead picture may stand for the whole page; a figure without
        # a caption of its own (a related story, an author, an advert) says nothing.
        if not caption and not lead:
            return
        pictures.append(PagePicture(url, caption or title, page_url, title, publisher, w, h, lead))

    lead_alt = _text(meta.get("og:image:alt") or meta.get("twitter:image:alt") or "")
    add(
        meta.get("og:image") or meta.get("twitter:image") or "",
        lead_alt or _text(meta.get("og:description") or "", 300) or title,
        lead=True,
        width=meta.get("og:image:width"),
        height=meta.get("og:image:height"),
    )
    for figure in _FIGURE.finditer(page):
        block = figure.group(1)
        caption_match = _CAPTION.search(block)
        caption = _text(caption_match.group(1)) if caption_match else ""
        image = _IMG.search(block)
        if not image:
            continue
        attrs = _attrs(image.group(1))
        src = (
            _largest(attrs.get("srcset") or attrs.get("data-srcset") or "")
            or attrs.get("data-src")
            or attrs.get("src")
            or ""
        )
        add(
            src,
            caption or _text(attrs.get("alt") or ""),
            lead=False,
            width=attrs.get("width"),
            height=attrs.get("height"),
        )
    return pictures


def _terms(text: str) -> set[str]:
    return {w.lower().strip("'’-") for w in _WORD.findall(text or "")} - _STOP


def rank(pictures: list[PagePicture], query: str) -> list[tuple[float, PagePicture]]:
    """Pictures whose caption shares words with the query, best first."""
    wanted = _terms(query)
    scored: list[tuple[float, PagePicture]] = []
    for picture in pictures:
        caption, page = _terms(picture.caption), _terms(picture.page_title)
        own = len(wanted & caption)
        hits = own + 0.5 * len(wanted & (page - caption))
        # A figure is chosen for what its own caption says, the lead picture may lean on
        # the page title.
        if hits >= 1 and (own >= 1 or picture.lead):
            scored.append((hits + (0.25 if not picture.lead else 0.0), picture))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


def candidate(picture: PagePicture) -> ArchivalCandidate:
    free = site_rule(picture.page_url) == "public_domain"
    return ArchivalCandidate(
        provider=PROVIDER,
        external_id=hashlib.sha256(picture.url.encode()).hexdigest()[:32],
        title=picture.caption[:300] or picture.page_title,
        creator=picture.publisher,
        source_url=picture.page_url,
        file_url=picture.url,
        license_name="Public domain (US government work)" if free else CREDITED_LICENCE,
        license_url=picture.page_url,
        attribution_text=f"{picture.caption[:200] or picture.page_title}. {picture.publisher}.",
        rights_status="public_domain" if free else CREDITED,
        width=picture.width,
        height=picture.height,
        media_type="image/jpeg",
        metadata={
            "site": _host(picture.page_url),
            "page_title": picture.page_title,
            "from_story_sources": True,
        },
    )


@dataclass
class StorySourcePages:
    """Reads a story's own source pages for pictures. ``search`` needs the page list."""

    timeout_seconds: float = 15.0
    transport: Any | None = None
    name: str = PROVIDER
    wants_pages: bool = True
    _pages: dict[str, tuple[float, list[PagePicture]]] = field(default_factory=dict)
    _robots: dict[str, RobotFileParser | None] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout_seconds,
            transport=self.transport,
            follow_redirects=True,
            trust_env=False,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.8"},
        )

    async def _allowed(self, client: httpx.AsyncClient, url: str) -> bool:
        parts = urlsplit(url)
        root = f"{parts.scheme}://{parts.netloc}"
        if root not in self._robots:
            parser: RobotFileParser | None = RobotFileParser()
            try:
                response = await client.get(f"{root}/robots.txt")
                if response.status_code in {401, 403}:
                    parser = None  # the site refuses crawlers outright
                elif response.status_code >= 400:
                    parser.parse([])  # no robots file: nothing is disallowed
                else:
                    parser.parse(response.text.splitlines())
            except httpx.HTTPError:
                parser.parse([])
            self._robots[root] = parser
        rules = self._robots[root]
        return rules is not None and rules.can_fetch(USER_AGENT, url)

    async def _read(self, client: httpx.AsyncClient, url: str) -> list[PagePicture]:
        cached = self._pages.get(url)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        pictures: list[PagePicture] = []
        rule = site_rule(url)
        if rule == "never":
            self.skipped[url] = "site is not read for pictures"
        elif not await self._allowed(client, url):
            self.skipped[url] = "robots.txt asks crawlers to stay out"
        else:
            try:
                response = await client.get(url)
                kind = response.headers.get("content-type", "")
                if response.status_code >= 400:
                    self.skipped[url] = f"site answered {response.status_code}"
                elif "html" not in kind:
                    self.skipped[url] = "not a web page"
                else:
                    pictures = parse_page(str(response.url), response.text[:MAX_PAGE_BYTES])
                    self.skipped.pop(url, None)
            except httpx.HTTPError as exc:
                self.skipped[url] = f"could not be reached ({type(exc).__name__})"
        self._pages[url] = (time.monotonic() + PAGE_CACHE_SECONDS, pictures)
        return pictures

    async def pictures(self, pages: list[str]) -> list[PagePicture]:
        urls = list(dict.fromkeys(u.strip() for u in pages if u and u.strip()))[:MAX_PAGES]
        if not urls:
            return []
        async with self._client() as client:
            found = await asyncio.gather(*(self._read(client, url) for url in urls))
        return [picture for group in found for picture in group]

    async def search(
        self, query: str, *, limit: int = 4, pages: list[str] | None = None
    ) -> list[ArchivalCandidate]:
        ranked = rank(await self.pictures(list(pages or [])), query)
        return [candidate(picture) for _, picture in ranked[:limit]]
