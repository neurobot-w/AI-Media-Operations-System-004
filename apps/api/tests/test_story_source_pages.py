"""Pictures are taken from a story's own research pages, within each site's rules."""

from __future__ import annotations

import httpx
import pytest
from app.sections.sourcing import Sourcing, rights_gate
from app.visual.source_pages import StorySourcePages, parse_page, site_rule

ARTICLE = """<html><head><title>Edith Macefield</title>
<meta property="og:site_name" content="HistoryLink">
<meta property="og:title" content="Edith Macefield and her Ballard house">
<meta property="og:image" content="/media/lead.jpg">
</head><body>
<img src="/static/logo.png" alt="site logo">
<figure><img src="/media/house-2015.jpg" width="1200" height="800">
<figcaption>Macefield house, 1438 NW 46th Street, Seattle, June 2015</figcaption></figure>
<figure><img srcset="/media/edith-320.jpg 320w, /media/edith-1600.jpg 1600w">
<figcaption>Edith Macefield with her saxophone. Courtesy Barry Martin</figcaption></figure>
<figure><img src="/media/court.jpg">
<figcaption>Outside the courthouse (AP Photo/Elaine Thompson)</figcaption></figure>
<figure><img src="/media/tiny.jpg" width="120"><figcaption>Macefield thumbnail</figcaption></figure>
<figure><img src="/media/related.jpg" width="1200" height="800"></figure>
<figure><img src="/media/mall.jpg" width="1200" height="800">
<figcaption>A shopping mall at night</figcaption></figure>
</body></html>"""


def test_each_site_gets_its_own_rule() -> None:
    assert site_rule("https://www.archives.gov/san-francisco/alcatraz") == "public_domain"
    assert site_rule("https://www.secretservice.gov/investigations/counterfeit") == "public_domain"
    assert site_rule("https://www.historylink.org/file/11092") == "credited"
    assert site_rule("https://www.imdb.com/title/tt0362227/") == "never"
    assert site_rule("https://en.wikipedia.org/wiki/AlphaBay") == "never"  # Commons covers it
    assert site_rule("http://10.0.0.5/admin") == "never"
    assert site_rule("file:///etc/passwd") == "never"


def test_a_page_gives_its_captioned_pictures_but_not_logos_or_agency_photos() -> None:
    pictures = parse_page("https://www.historylink.org/file/11092", ARTICLE)
    urls = [picture.url for picture in pictures]
    assert "https://www.historylink.org/media/house-2015.jpg" in urls
    assert "https://www.historylink.org/media/edith-1600.jpg" in urls  # widest of the srcset
    assert not any("logo" in url or "court" in url or "tiny" in url for url in urls)
    assert not any("related" in url for url in urls)  # no caption of its own
    assert pictures[0].lead and pictures[0].publisher == "HistoryLink"


def _pages(robots: str = "User-agent: *\nAllow: /\n") -> StorySourcePages:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        return httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html"})

    return StorySourcePages(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_story_pages_are_searched_and_credited() -> None:
    source = _pages()
    page = "https://www.historylink.org/file/11092"
    found = await source.search("Edith Macefield saxophone", pages=[page])
    assert found and "saxophone" in found[0].title
    assert not any("mall" in c.file_url for c in found)  # its caption is about something else
    top = found[0]
    assert top.rights_status == "credited_web" and top.source_url == page
    assert top.creator == "HistoryLink"
    # The project's rights policy accepts it only because the page and publisher are kept.
    as_row = {
        "provider": top.provider, "rights_status": top.rights_status,
        "source_url": top.source_url, "creator": top.creator,
    }  # fmt: skip
    assert rights_gate(as_row, {}) == ""
    assert await source.search("unrelated volcano eruption", pages=[page]) == []

    federal = await source.search("Macefield house", pages=["https://www.archives.gov/x"])
    assert federal and federal[0].rights_status == "public_domain"


@pytest.mark.asyncio
async def test_a_site_that_refuses_crawlers_is_left_alone() -> None:
    source = _pages("User-agent: *\nDisallow: /\n")
    page = "https://www.example-news.com/story"
    assert await source.search("Edith Macefield house", pages=[page]) == []
    assert "robots.txt" in source.skipped[page]


@pytest.mark.asyncio
async def test_sourcing_asks_story_pages_only_when_the_film_has_sources() -> None:
    sourcing = Sourcing(image_sources=[("source_pages", _pages())], video_sources=[])
    none, _ = await sourcing._search_images("Edith Macefield house")  # noqa: SLF001
    assert none == []
    found, down = await sourcing._search_images(  # noqa: SLF001
        "Edith Macefield house", pages=["https://www.historylink.org/file/11092"]
    )
    assert not down and found and found[0]["provider"] == "source_pages"
