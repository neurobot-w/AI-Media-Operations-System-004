"""Social and market signals for discovery and scoring.

Everything here is measured from a public endpoint and returned with the raw
figures, so trend lists and opportunity scores can show where a number came
from. Nothing is estimated by a language model. A provider that fails or is
blocked simply contributes nothing: callers treat missing figures as unknown.

Every provider is free and needs no key: Google News, Bing News, Google Trends,
Bluesky, Mastodon, Hacker News, Lemmy, Wikipedia pageviews and public YouTube search
results. X (Twitter) and Reddit are not used: X has no free search and Reddit refuses
requests from cloud servers.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from statistics import median
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree

import httpx

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; MediaOpsResearch/1.0; +https://railway.com)"
_STOPWORDS = frozenset(
    """a an and are as at be but by for from has have how in into is it its of on or over that the
    their this to was what when where which who why will with you your new latest news says after
    amid could about just more most than they them these those not can now out up top best vs
    video explained guide untold story inside revealed shocking truth here""".split()  # noqa: SIM905
)
_TAG_RE = re.compile(r"<[^>]+>")
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'&+-]*")
_VIEWS_RE = re.compile(r"([\d.,]+)\s*([KMB]?)\s*views?", re.IGNORECASE)
_AGE_RE = re.compile(r"(\d+)\s+(second|minute|hour|day|week|month|year)s?\s+ago", re.IGNORECASE)
_AGE_DAYS = {
    "second": 0.0,
    "minute": 0.0,
    "hour": 1 / 24,
    "day": 1.0,
    "week": 7.0,
    "month": 30.0,
    "year": 365.0,
}


def keywords(text: str, *, limit: int = 5) -> list[str]:
    """The significant words of a title, in order, used as a search query."""
    seen: list[str] = []
    for word in _WORD_RE.findall(text or ""):
        lowered = word.lower().strip("'-")
        if len(lowered) < 3 or lowered in _STOPWORDS or lowered in seen:
            continue
        seen.append(lowered)
        if len(seen) >= limit:
            break
    return seen


def keyword_query(text: str, *, limit: int = 5) -> str:
    return " ".join(keywords(text, limit=limit))


def _overlap(words: list[str], text: str) -> float:
    if not words:
        return 0.0
    lowered = text.lower()
    return sum(1 for word in words if word.lower() in lowered) / len(words)


def _clean(text: str, limit: int = 240) -> str:
    stripped = " ".join(unescape(_TAG_RE.sub(" ", text or "")).split())
    return stripped[:limit]


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(slots=True)
class SocialPost:
    platform: str
    title: str
    url: str
    author: str
    published_at: datetime | None
    engagement: int
    metrics: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "title": self.title,
            "url": self.url,
            "author": self.author,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "engagement": self.engagement,
            "metrics": self.metrics,
        }


@dataclass(slots=True)
class TopicMeasurement:
    """Raw public figures for one topic. ``None`` means it could not be measured."""

    query: str
    news_articles_7d: int | None = None
    news_newest_age_days: float | None = None
    wikipedia_article: str | None = None
    wikipedia_daily_views_30d: float | None = None
    wikipedia_views_change_7d_pct: float | None = None
    youtube_results: int | None = None
    youtube_median_views: int | None = None
    youtube_top_views: int | None = None
    youtube_recent_uploads_30d: int | None = None
    youtube_titles: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "news_articles_7d": self.news_articles_7d,
            "news_newest_age_days": self.news_newest_age_days,
            "wikipedia_article": self.wikipedia_article,
            "wikipedia_daily_views_30d": self.wikipedia_daily_views_30d,
            "wikipedia_views_change_7d_pct": self.wikipedia_views_change_7d_pct,
            "youtube_results": self.youtube_results,
            "youtube_median_views": self.youtube_median_views,
            "youtube_top_views": self.youtube_top_views,
            "youtube_recent_uploads_30d": self.youtube_recent_uploads_30d,
            "measured_at": datetime.now(UTC).isoformat(),
        }


def parse_view_count(text: str) -> int | None:
    match = _VIEWS_RE.search(text or "")
    if not match:
        return None
    try:
        number = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    scale = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[match.group(2).upper()]
    return int(number * scale)


def parse_age_days(text: str) -> float | None:
    match = _AGE_RE.search(text or "")
    if not match:
        return None
    return int(match.group(1)) * _AGE_DAYS[match.group(2).lower()]


def parse_youtube_results(html: str) -> list[dict[str, Any]]:
    """Titles, view counts and ages from a public YouTube results page."""
    marker = html.find("ytInitialData")
    if marker < 0:
        return []
    start = html.find("{", marker)
    if start < 0:
        return []
    try:
        data, _ = json.JSONDecoder().raw_decode(html[start:])
    except ValueError:
        return []
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            renderer = node.get("videoRenderer")
            if isinstance(renderer, dict):
                runs = (renderer.get("title") or {}).get("runs") or [{}]
                views = parse_view_count(
                    str((renderer.get("viewCountText") or {}).get("simpleText") or "")
                )
                found.append(
                    {
                        "video_id": renderer.get("videoId"),
                        "title": str(runs[0].get("text") or ""),
                        "views": views,
                        "age_days": parse_age_days(
                            str((renderer.get("publishedTimeText") or {}).get("simpleText") or "")
                        ),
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


# Sources whose own order already says what matters; their titles are not re-filtered.
_RANKED_BY_SOURCE = frozenset({"google_news", "bing_news", "google_trends"})


class SocialSignalCollector:
    """Fetches trending posts and public demand figures. Never raises."""

    def __init__(
        self,
        *,
        x_bearer_token: str = "",
        timeout_seconds: float = 8.0,
        enabled: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
        cache_ttl_seconds: int = 900,
    ) -> None:
        self.x_bearer_token = x_bearer_token.strip()
        self.timeout_seconds = timeout_seconds
        self.enabled = enabled
        self._transport = transport
        self._cache_ttl = cache_ttl_seconds
        self._cache: dict[str, tuple[float, Any]] = {}

    @property
    def x_configured(self) -> bool:
        # Kept for callers that still ask; X is no longer searched (no free API).
        return False

    def platforms(self) -> list[dict[str, Any]]:
        names = [
            ("google_news", "Google News", True),
            ("bing_news", "Bing News", True),
            ("google_trends", "Google Trends", True),
            ("youtube", "YouTube", True),
            ("wikipedia", "Wikipedia", True),
            ("bluesky", "Bluesky", True),
            ("mastodon", "Mastodon", True),
            ("hackernews", "Hacker News", True),
            ("lemmy", "Lemmy", True),
        ]
        return [
            {"platform": key, "label": label, "configured": bool(ok and self.enabled)}
            for key, label, ok in names
        ]

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout_seconds,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.8"},
            follow_redirects=True,
            transport=self._transport,
        )

    async def _get(
        self, client: httpx.AsyncClient, url: str, *, headers: dict[str, str] | None = None
    ) -> httpx.Response | None:
        try:
            response = await client.get(url, headers=headers)
        except (httpx.HTTPError, OSError) as exc:
            logger.info(
                "social_signal_request_failed", extra={"exception_type": type(exc).__name__}
            )
            return None
        if response.status_code != 200:
            logger.info("social_signal_bad_status", extra={"status_code": response.status_code})
            return None
        return response

    # ---- trending posts -------------------------------------------------

    async def trending(self, query: str, *, per_platform: int = 5) -> list[SocialPost]:
        """Most-engaged recent posts about ``query`` on every available platform."""
        query = " ".join(query.split())[:120]
        if not self.enabled or not query:
            return []
        cache_key = f"trending:{query.lower()}:{per_platform}"
        cached = self._cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < self._cache_ttl:
            return list(cached[1])
        async with self._client() as client:
            groups = await asyncio.gather(
                self._google_news(client, query),
                self._bluesky(client, query),
                self._mastodon(client, query),
                self._hackernews(client, query),
                self._lemmy(client, query),
                self._bing_news(client, query),
                self._google_trends(client, query),
                self._youtube(client, query),
                self._wikipedia(client, query),
                return_exceptions=True,
            )
        posts: list[SocialPost] = []
        for group in groups:
            if isinstance(group, BaseException):
                logger.info(
                    "social_provider_failed", extra={"exception_type": type(group).__name__}
                )
                continue
            words = keywords(query, limit=4)
            relevant = [
                post
                for post in group
                if post.platform in _RANKED_BY_SOURCE or _overlap(words, post.title) >= 0.5
            ]
            ranked = sorted(relevant, key=lambda post: post.engagement, reverse=True)
            posts.extend(ranked[:per_platform])
        self._cache[cache_key] = (time.monotonic(), posts)
        return list(posts)

    async def _google_news(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        items = await self._news_items(client, query) or []
        posts = []
        for position, item in enumerate(items[:12]):
            posts.append(
                SocialPost(
                    platform="google_news",
                    title=item["title"],
                    url=item["url"],
                    author=item["publisher"],
                    published_at=item["published_at"],
                    # Google News orders by prominence; keep that order when ranking.
                    engagement=max(1, 12 - position),
                    metrics={"rank": position + 1, "articles_7d": len(items)},
                )
            )
        return posts

    async def _news_items(
        self, client: httpx.AsyncClient, query: str
    ) -> list[dict[str, Any]] | None:
        """This week's articles; ``None`` when the feed could not be read."""
        url = (
            "https://news.google.com/rss/search?q="
            f"{quote(query + ' when:7d')}&hl=en-US&gl=US&ceid=US:en"
        )
        response = await self._get(client, url)
        if response is None:
            return None
        try:
            root = ElementTree.fromstring(response.text)
        except ElementTree.ParseError:
            return None
        items: list[dict[str, Any]] = []
        for node in root.iter("item"):
            title = _clean(node.findtext("title") or "", 300)
            publisher = _clean(node.findtext("source") or "", 120)
            if publisher and title.endswith(f" - {publisher}"):
                title = title[: -len(publisher) - 3]
            published = None
            try:
                published = parsedate_to_datetime(node.findtext("pubDate") or "")
            except (TypeError, ValueError):
                published = None
            link = (node.findtext("link") or "").strip()
            if title and link:
                items.append(
                    {
                        "title": title,
                        "url": link,
                        "publisher": publisher or "Google News",
                        "published_at": published,
                    }
                )
        return items

    async def _bluesky(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        since = (datetime.now(UTC) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        url = (
            "https://api.bsky.app/xrpc/app.bsky.feed.searchPosts"
            f"?q={quote(query)}&sort=top&limit=25&lang=en&since={since}"
        )
        response = await self._get(client, url)
        if response is None:
            return []
        posts = []
        for item in response.json().get("posts", []):
            text = _clean(str((item.get("record") or {}).get("text") or ""))
            handle = str((item.get("author") or {}).get("handle") or "")
            rkey = str(item.get("uri") or "").rsplit("/", 1)[-1]
            if len(text) < 30 or not handle or not rkey:
                continue
            metrics = {
                "likes": int(item.get("likeCount") or 0),
                "reposts": int(item.get("repostCount") or 0),
                "replies": int(item.get("replyCount") or 0),
                "quotes": int(item.get("quoteCount") or 0),
            }
            posts.append(
                SocialPost(
                    platform="bluesky",
                    title=text,
                    url=f"https://bsky.app/profile/{handle}/post/{rkey}",
                    author=f"@{handle}",
                    published_at=_parse_iso(item.get("indexedAt")),
                    engagement=sum(metrics.values()),
                    metrics=metrics,
                )
            )
        return posts

    async def _mastodon(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        words = keywords(query, limit=3)
        if not words:
            return []
        tags = list(dict.fromkeys(["".join(words[:2]), words[0]]))
        posts: list[SocialPost] = []
        cutoff = datetime.now(UTC) - timedelta(days=7)
        for tag in tags:
            response = await self._get(
                client, f"https://mastodon.social/api/v1/timelines/tag/{quote(tag)}?limit=30"
            )
            if response is None:
                continue
            for item in response.json():
                text = _clean(str(item.get("content") or ""))
                published = _parse_iso(item.get("created_at"))
                if len(text) < 30 or (published and published < cutoff):
                    continue
                metrics = {
                    "favourites": int(item.get("favourites_count") or 0),
                    "boosts": int(item.get("reblogs_count") or 0),
                    "replies": int(item.get("replies_count") or 0),
                }
                posts.append(
                    SocialPost(
                        platform="mastodon",
                        title=text,
                        url=str(item.get("url") or item.get("uri") or ""),
                        author="@" + str((item.get("account") or {}).get("acct") or "unknown"),
                        published_at=published,
                        engagement=sum(metrics.values()),
                        metrics={**metrics, "hashtag": tag},
                    )
                )
            if posts:
                break
        return [post for post in posts if post.url]

    async def _hackernews(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        since = int((datetime.now(UTC) - timedelta(days=14)).timestamp())
        url = (
            "https://hn.algolia.com/api/v1/search"
            f"?query={quote(query)}&tags=story&hitsPerPage=20"
            f"&numericFilters={quote(f'created_at_i>{since}')}"
        )
        response = await self._get(client, url)
        if response is None:
            return []
        posts = []
        for hit in response.json().get("hits", []):
            title = _clean(str(hit.get("title") or ""))
            if not title:
                continue
            metrics = {
                "points": int(hit.get("points") or 0),
                "comments": int(hit.get("num_comments") or 0),
            }
            posts.append(
                SocialPost(
                    platform="hackernews",
                    title=title,
                    url=f"https://news.ycombinator.com/item?id={hit.get('objectID')}",
                    author=str(hit.get("author") or "unknown"),
                    published_at=_parse_iso(hit.get("created_at")),
                    engagement=sum(metrics.values()),
                    metrics=metrics,
                )
            )
        return posts

    async def _lemmy(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        url = (
            f"https://lemmy.world/api/v3/search?q={quote(query)}&type_=Posts&sort=TopWeek&limit=20"
        )
        response = await self._get(client, url)
        if response is None:
            return []
        posts = []
        for item in response.json().get("posts", []):
            post = item.get("post") or {}
            counts = item.get("counts") or {}
            title = _clean(str(post.get("name") or ""))
            link = str(post.get("ap_id") or "")
            if not title or not link:
                continue
            metrics = {
                "score": int(counts.get("score") or 0),
                "comments": int(counts.get("comments") or 0),
            }
            posts.append(
                SocialPost(
                    platform="lemmy",
                    title=title,
                    url=link,
                    author=str((item.get("community") or {}).get("name") or "lemmy"),
                    published_at=_parse_iso(post.get("published")),
                    engagement=max(0, metrics["score"]) + metrics["comments"],
                    metrics=metrics,
                )
            )
        return posts

    async def _bing_news(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        """Bing News RSS: free, keyless, ordered by Bing's own prominence."""
        response = await self._get(
            client, f"https://www.bing.com/news/search?q={quote(query)}&format=rss&setlang=en-US"
        )
        if response is None:
            return []
        try:
            root = ElementTree.fromstring(response.text)
        except ElementTree.ParseError:
            return []
        cutoff = datetime.now(UTC) - timedelta(days=7)
        posts: list[SocialPost] = []
        for position, node in enumerate(list(root.iter("item"))[:15]):
            title = _clean(node.findtext("title") or "", 300)
            link = (node.findtext("link") or "").strip()
            published = None
            try:
                published = parsedate_to_datetime(node.findtext("pubDate") or "")
            except (TypeError, ValueError):
                published = None
            if not title or not link or (published and published < cutoff):
                continue
            source = ""
            for child in node:
                if child.tag.endswith("Source"):
                    source = _clean(child.text or "", 120)
            posts.append(
                SocialPost(
                    platform="bing_news",
                    title=title,
                    url=link,
                    author=source or "Bing News",
                    published_at=published,
                    engagement=max(1, 15 - position),
                    metrics={"rank": position + 1},
                )
            )
        return posts

    async def _google_trends(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        """Today's rising Google searches (free RSS) that touch the topic.

        Each trending search comes with the news stories behind it; a search counts when
        its words or its stories' headlines share the topic's words.
        """
        response = await self._get(client, "https://trends.google.com/trending/rss?geo=US")
        if response is None:
            return []
        try:
            root = ElementTree.fromstring(response.text)
        except ElementTree.ParseError:
            return []
        ns = "{https://trends.google.com/trending/rss}"
        words = keywords(query, limit=4)
        posts: list[SocialPost] = []
        for node in root.iter("item"):
            title = _clean(node.findtext("title") or "", 200)
            stories = [
                (
                    _clean(item.findtext(f"{ns}news_item_title") or "", 300),
                    (item.findtext(f"{ns}news_item_url") or "").strip(),
                    _clean(item.findtext(f"{ns}news_item_source") or "", 120),
                )
                for item in node.iter(f"{ns}news_item")
            ]
            text = " ".join([title, *(story[0] for story in stories)])
            if not title or not words or _overlap(words, text) < 0.5:
                continue
            traffic = re.sub(r"[^\d]", "", node.findtext(f"{ns}approx_traffic") or "")
            published = None
            try:
                published = parsedate_to_datetime(node.findtext("pubDate") or "")
            except (TypeError, ValueError):
                published = None
            headline, url, source = next(
                (story for story in stories if story[1]),
                ("", f"https://trends.google.com/trends/explore?q={quote(title)}&geo=US", ""),
            )
            posts.append(
                SocialPost(
                    platform="google_trends",
                    title=f"{title}: {headline}" if headline else title,
                    url=url,
                    author=source or "Google Trends",
                    published_at=published,
                    engagement=int(traffic or 0),
                    metrics={"searches": int(traffic or 0)},
                )
            )
        return posts

    async def _youtube(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        """Public YouTube results from the last month, ranked by their view counts."""
        response = await self._get(
            client,
            f"https://www.youtube.com/results?search_query={quote(query)}&sp=EgIIBA%253D%253D"
            "&hl=en&gl=US",
            headers={"Cookie": "CONSENT=YES+1; SOCS=CAI"},
        )
        if response is None:
            return []
        posts: list[SocialPost] = []
        for video in parse_youtube_results(response.text)[:20]:
            if not video.get("video_id") or video.get("views") is None:
                continue
            age = video.get("age_days")
            if age is not None and age > 31:
                continue
            published = datetime.now(UTC) - timedelta(days=float(age)) if age is not None else None
            posts.append(
                SocialPost(
                    platform="youtube",
                    title=_clean(str(video["title"]), 300),
                    url=f"https://www.youtube.com/watch?v={video['video_id']}",
                    author="YouTube",
                    published_at=published,
                    engagement=int(video["views"]),
                    metrics={"views": int(video["views"])},
                )
            )
        return posts

    async def _wikipedia(self, client: httpx.AsyncClient, query: str) -> list[SocialPost]:
        """Wikipedia articles on the topic, ranked by how often people read them this week."""
        response = await self._get(
            client,
            "https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=5"
            f"&srsearch={quote(query)}",
        )
        if response is None:
            return []
        hits = (response.json().get("query") or {}).get("search") or []
        end = datetime.now(UTC) - timedelta(days=1)
        start = end - timedelta(days=6)
        posts: list[SocialPost] = []
        for hit in hits[:5]:
            title = str(hit.get("title") or "")
            if not title or _overlap(query.split(), title) == 0:
                continue
            views = await self._get(
                client,
                "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/"
                f"all-access/user/{quote(title.replace(' ', '_'), safe='')}/daily/"
                f"{start:%Y%m%d}/{end:%Y%m%d}",
            )
            total = (
                sum(int(item.get("views") or 0) for item in views.json().get("items", []))
                if views is not None
                else 0
            )
            posts.append(
                SocialPost(
                    platform="wikipedia",
                    title=title,
                    url=f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}",
                    author="Wikipedia",
                    published_at=None,
                    engagement=total,
                    metrics={"views_7d": total},
                )
            )
        return posts

    # ---- demand figures -------------------------------------------------

    async def measure(self, topic: str) -> TopicMeasurement:
        """Public demand and supply figures for one topic."""
        query = keyword_query(topic, limit=5)
        measurement = TopicMeasurement(query=query)
        if not self.enabled or not query:
            return measurement
        cached = self._cache.get(f"measure:{query}")
        if cached and time.monotonic() - cached[0] < self._cache_ttl:
            return cached[1]  # type: ignore[no-any-return]
        async with self._client() as client:
            await asyncio.gather(
                self._measure_news(client, query, measurement),
                self._measure_wikipedia(client, query, measurement),
                self._measure_youtube(client, query, measurement),
                return_exceptions=True,
            )
        self._cache[f"measure:{query}"] = (time.monotonic(), measurement)
        return measurement

    async def _measure_news(
        self, client: httpx.AsyncClient, query: str, out: TopicMeasurement
    ) -> None:
        items = await self._news_items(client, query)
        if not items and len(query.split()) > 3:
            shorter = await self._news_items(client, " ".join(query.split()[:3]))
            items = shorter if shorter is not None else items
        if items is None:
            return  # unreadable feed is "unknown", never "zero articles"
        words = query.split()
        relevant = [item for item in items if _overlap(words, item["title"]) >= 0.4]
        out.news_articles_7d = len(relevant)
        dates = [item["published_at"] for item in relevant if item["published_at"]]
        if dates:
            newest = max(dates)
            out.news_newest_age_days = round(
                max(0.0, (datetime.now(UTC) - newest).total_seconds() / 86400), 2
            )

    async def _measure_wikipedia(
        self, client: httpx.AsyncClient, query: str, out: TopicMeasurement
    ) -> None:
        response = await self._get(
            client,
            "https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=1"
            f"&srsearch={quote(query)}",
        )
        if response is None:
            return
        hits = (response.json().get("query") or {}).get("search") or []
        if not hits:
            return
        title = str(hits[0].get("title") or "")
        # An article that shares no word with the topic is a different subject.
        if not title or _overlap(query.split(), title) == 0:
            return
        end = datetime.now(UTC) - timedelta(days=1)
        start = end - timedelta(days=29)
        views = await self._get(
            client,
            "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/"
            f"all-access/user/{quote(title.replace(' ', '_'), safe='')}/daily/"
            f"{start:%Y%m%d}/{end:%Y%m%d}",
        )
        if views is None:
            return
        series = [int(item.get("views") or 0) for item in views.json().get("items", [])]
        if not series:
            return
        out.wikipedia_article = title
        out.wikipedia_daily_views_30d = round(sum(series) / len(series), 1)
        if len(series) >= 14:
            recent = sum(series[-7:]) / 7
            earlier = sum(series[:-7]) / len(series[:-7])
            if earlier > 0:
                out.wikipedia_views_change_7d_pct = round((recent - earlier) / earlier * 100, 1)

    async def _measure_youtube(
        self, client: httpx.AsyncClient, query: str, out: TopicMeasurement
    ) -> None:
        response = await self._get(
            client,
            f"https://www.youtube.com/results?search_query={quote(query)}&hl=en&gl=US",
            headers={"Cookie": "CONSENT=YES+1; SOCS=CAI"},
        )
        if response is None:
            return
        videos = parse_youtube_results(response.text)
        if not videos:
            return
        words = query.split()
        relevant = [
            video
            for video in videos[:20]
            if video["views"] is not None and _overlap(words, video["title"]) >= 0.4
        ]
        out.youtube_results = len(relevant)
        out.youtube_titles = [video["title"] for video in relevant][:20]
        if relevant:
            counts = [int(video["views"]) for video in relevant]
            out.youtube_median_views = int(median(counts))
            out.youtube_top_views = max(counts)
        out.youtube_recent_uploads_30d = sum(
            1 for video in relevant if video["age_days"] is not None and video["age_days"] <= 30
        )


# ---- figures -> 0-100 dimension values ---------------------------------------


def _clamp(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 2)


def demand_value(
    measurement: TopicMeasurement, social_engagement: int, social_posts: int
) -> tuple[float, str, int] | None:
    """Audience demand from view counts, pageviews and social interactions."""
    parts: list[float] = []
    notes: list[str] = []
    if measurement.youtube_median_views is not None and measurement.youtube_results:
        parts.append(_clamp(20 * math.log10(max(measurement.youtube_median_views, 1)) - 20))
        notes.append(
            f"{measurement.youtube_results} matching YouTube videos have a median of "
            f"{measurement.youtube_median_views:,} views (top: {measurement.youtube_top_views:,})"
        )
    if measurement.wikipedia_daily_views_30d is not None:
        parts.append(_clamp(20 * math.log10(max(measurement.wikipedia_daily_views_30d, 1)) + 10))
        notes.append(
            f'Wikipedia\'s "{measurement.wikipedia_article}" averaged '
            f"{measurement.wikipedia_daily_views_30d:,.0f} views a day over 30 days"
        )
    if social_posts:
        parts.append(_clamp(25 * math.log10(1 + social_engagement)))
        notes.append(
            f"{social_posts} social post(s) on this topic drew {social_engagement:,} interactions"
        )
    if not parts:
        return None
    return round(sum(parts) / len(parts), 2), "; ".join(notes) + ".", len(parts)


def competition_value(measurement: TopicMeasurement) -> tuple[float, str, int] | None:
    """Room for a new video: fewer matching and fewer recent uploads means more room."""
    if measurement.youtube_results is None:
        return None
    recent = measurement.youtube_recent_uploads_30d or 0
    matching = measurement.youtube_results
    value = _clamp(100 - 9 * recent - 2 * matching)
    return (
        value,
        (
            f'Of the top 20 YouTube results for "{measurement.query}", {matching} match this '
            f"topic and {recent} of those were uploaded in the last 30 days."
        ),
        matching,
    )


def timeliness_value(measurement: TopicMeasurement) -> tuple[float, str, int] | None:
    """Timeliness from this week's news volume and the pageview trend."""
    if measurement.news_articles_7d is None:
        return None
    count = measurement.news_articles_7d
    value = 25 + 32 * math.log10(1 + count)
    notes = [f"{count} news article(s) on this topic in the last 7 days"]
    if measurement.news_newest_age_days is not None:
        notes.append(f"newest is {measurement.news_newest_age_days:.1f} day(s) old")
        if measurement.news_newest_age_days <= 1:
            value += 5
    change = measurement.wikipedia_views_change_7d_pct
    if change is not None:
        notes.append(f"Wikipedia pageviews are {change:+.0f}% this week against the prior weeks")
        value += max(-8.0, min(12.0, change / 5))
    return _clamp(value), "; ".join(notes) + ".", count
