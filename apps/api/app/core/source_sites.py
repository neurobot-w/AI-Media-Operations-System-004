"""The websites our stories are researched from, as sites rather than single articles.

A reading list pasted from a video description cuts every link short
("https://www.newyorker.com/magazine/20..."). Only the site matters for the next
story: the research searches it first and the pictures found on its pages are
credited to it. ``site_root`` turns any of those links into the site
("https://www.newyorker.com"), and ``sites_in`` reads a whole pasted list.

Every site used in a film is named under "Sources" in its YouTube description, with
the site's address, so the publisher is credited. Credit is not a licence: a press
photograph shown with credit can still draw a copyright claim (see
``app.visual.source_pages`` for which sites' pictures are taken at all).
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

# The sites from the reading lists you gave us (December 2026), by site. IMDb and
# TheTVDB were on them too; they are left out because their pictures are licensed stills.
PREFERRED_SITES = (
    "https://www.newyorker.com",
    "https://www.sfgate.com",
    "https://www.upi.com",
    "https://news.bbc.co.uk",
    "https://www.bbc.com",
    "https://www.law.cornell.edu",
    "https://law.resource.org",
    "https://www.courtlistener.com",
    "https://digicoll.lib.berkeley.edu",
    "https://www.archives.gov",
    "https://www.boston.com",
    "https://www.nbcnewyork.com",
    "https://www.yahoo.com",
    "https://manhattanda.org",
    "https://web.archive.org",
    "https://www.casemine.com",
    "https://hcr.ny.gov",
    "https://therealdeal.com",
    "https://www.historylink.org",
    "https://www.npr.org",
    "https://www.seattletimes.com",
    "https://99percentinvisible.org",
    "https://archive.kuow.org",
    "https://www.mentalfloss.com",
    "https://www.myballard.com",
    "https://blue.kingcounty.com",
    "https://amp.insurancejournal.com",
    "https://heistpodcast.libsyn.com",
    "https://www.motorpasion.com",
)

# Publisher names for the description, where the address alone is unclear.
SITE_NAMES = {
    "newyorker.com": "The New Yorker",
    "sfgate.com": "San Francisco Chronicle (SFGate)",
    "upi.com": "UPI",
    "news.bbc.co.uk": "BBC News",
    "bbc.com": "BBC",
    "law.cornell.edu": "Cornell Law School LII",
    "law.resource.org": "Public.Resource.Org",
    "courtlistener.com": "CourtListener",
    "digicoll.lib.berkeley.edu": "UC Berkeley Library",
    "archives.gov": "U.S. National Archives",
    "boston.com": "Boston.com",
    "nbcnewyork.com": "NBC New York",
    "manhattanda.org": "Manhattan District Attorney's Office",
    "web.archive.org": "Internet Archive Wayback Machine",
    "casemine.com": "CaseMine",
    "hcr.ny.gov": "New York State Homes and Community Renewal",
    "therealdeal.com": "The Real Deal",
    "historylink.org": "HistoryLink",
    "npr.org": "NPR",
    "seattletimes.com": "The Seattle Times",
    "99percentinvisible.org": "99% Invisible",
    "archive.kuow.org": "KUOW",
    "mentalfloss.com": "Mental Floss",
    "myballard.com": "My Ballard",
    "blue.kingcounty.com": "King County Assessor",
    "insurancejournal.com": "Insurance Journal",
    "heistpodcast.libsyn.com": "Heist Podcast",
    "motorpasion.com": "Motorpasión",
    "nytimes.com": "The New York Times",
    "apnews.com": "The Associated Press",
    "wikipedia.org": "Wikipedia",
}

_URL = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s)\]>\"']*)?", re.I)
_NEVER = ("imdb.com", "thetvdb.com")


def site_root(url: str) -> str:
    """The site a link belongs to: "https://www.newyorker.com/magazine/20..." gives
    "https://www.newyorker.com". Works on cut-off links and on bare host names."""
    text = str(url or "").strip().rstrip(".,;:…")
    if not text:
        return ""
    if "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text.replace("…", "").replace("...", ""))
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or "." not in host:
        return ""
    scheme = parts.scheme if parts.scheme in {"http", "https"} else "https"
    return f"{scheme}://{host}"


def host_of(url: str) -> str:
    """The host without its "www." ("newyorker.com")."""
    root = site_root(url)
    host = root.split("://", 1)[-1]
    return host[4:] if host.startswith("www.") else host


def site_name(url: str) -> str:
    """The publisher's name for a link, or its address when we do not know the name."""
    host = host_of(url)
    for known, name in SITE_NAMES.items():
        if host == known or host.endswith("." + known):
            return name
    return host


def sites_in(text: str) -> list[str]:
    """Every site named in a pasted reading list, in order, once each."""
    roots = []
    for match in _URL.finditer(str(text or "")):
        candidate = match.group(0)
        if "@" in candidate or candidate.lower().startswith(("e.g", "i.e")):
            continue
        root = site_root(candidate)
        if root and not any(host_of(root).endswith(bad) for bad in _NEVER):
            roots.append(root)
    return list(dict.fromkeys(roots))


def preferred_sites(extra: str = "") -> list[str]:
    """Our standing list plus any sites added in settings (``STORY_SOURCE_SITES``)."""
    return list(dict.fromkeys([*PREFERRED_SITES, *sites_in(extra)]))


def preferred_hosts(extra: str = "") -> list[str]:
    """Host names for a search engine's domain filter ("newyorker.com", ...)."""
    return list(dict.fromkeys(host_of(site) for site in preferred_sites(extra)))


def source_lines(urls: list[str], limit: int = 30) -> list[str]:
    """One line per site for a description: "The New Yorker: https://www.newyorker.com"."""
    seen: dict[str, str] = {}
    for url in urls:
        root = site_root(url)
        if root and not any(host_of(root).endswith(bad) for bad in _NEVER):
            seen.setdefault(host_of(root), f"{site_name(root)}: {root}")
    return list(seen.values())[:limit]
