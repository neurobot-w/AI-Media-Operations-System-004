import asyncio
import json

import httpx
from app.connectors.base import SearchRequest, SearchResult
from app.connectors.research import ExistingSearchResearchConnector
from app.connectors.search.tavily import TavilySearchProvider
from app.core import source_sites
from pydantic import SecretStr

PASTED = """SOURCES & FURTHER READING

1. The New Yorker — David Grann, The Old Man and the Gun (2003): https://www.newyorker.com/magazine/20...
2. San Francisco Chronicle — Last of Rub-a-Dub-Dub Fugitives (1999): https://www.sfgate.com/bayarea/articl...
5. BBC News — Zimmer frame bank robber jailed (2000): https://news.bbc.co.uk/2/hi/americas/...
12. National Archives — Former Alcatraz inmates list: https://www.archives.gov/san-francisc...
HistoryLink — Edith Macefield: https://www.historylink.org/file/11092
IMDb — The Old Man & the Gun: https://www.imdb.com/title/tt2837574/
"""


def test_a_cut_off_link_is_its_site() -> None:
    assert (
        source_sites.site_root("https://www.newyorker.com/magazine/20...")
        == "https://www.newyorker.com"
    )
    assert source_sites.site_root("news.bbc.co.uk/2/hi/americas/…") == "https://news.bbc.co.uk"
    assert source_sites.site_root("not a link") == ""
    assert source_sites.host_of("https://www.sfgate.com/x") == "sfgate.com"


def test_a_pasted_reading_list_gives_its_sites_without_imdb() -> None:
    assert source_sites.sites_in(PASTED) == [
        "https://www.newyorker.com",
        "https://www.sfgate.com",
        "https://news.bbc.co.uk",
        "https://www.archives.gov",
        "https://www.historylink.org",
    ]
    hosts = source_sites.preferred_hosts("https://example-archive.org/item/1...")
    assert "newyorker.com" in hosts and "example-archive.org" in hosts
    assert not any("imdb" in host for host in hosts)


def test_description_lines_name_each_site_once() -> None:
    lines = source_sites.source_lines(
        [
            "https://www.newyorker.com/magazine/2003/01/27/the-old-man-and-the-gun",
            "https://www.newyorker.com/other",
            "https://www.historylink.org/file/11092",
            "https://unknown-site.org/page",
        ]
    )
    assert lines == [
        "The New Yorker: https://www.newyorker.com",
        "HistoryLink: https://www.historylink.org",
        "unknown-site.org: https://unknown-site.org",
    ]


def test_tavily_asks_only_the_named_sites() -> None:
    sent: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            provider = TavilySearchProvider(api_key=SecretStr("test-key"), client=client)
            await provider.search(
                SearchRequest(query="old man and the gun", include_domains=["upi.com"])
            )

    asyncio.run(run())
    assert sent[0]["include_domains"] == ["upi.com"]


class _Search:
    configured = True

    def __init__(self) -> None:
        self.requests: list[SearchRequest] = []

    async def search(self, request: SearchRequest) -> list[SearchResult]:
        self.requests.append(request)
        url = "https://www.upi.com/a" if request.include_domains else "https://other.org/b"
        return [SearchResult(title="t", url=url, provider="tavily")]


def test_research_searches_our_sites_first_then_the_open_web() -> None:
    search = _Search()
    found = asyncio.run(
        ExistingSearchResearchConnector(search, ["upi.com"]).search("forrest tucker", max_results=8)
    )
    assert [r.include_domains for r in search.requests] == [["upi.com"], None]
    assert [d.url for d in found] == ["https://www.upi.com/a", "https://other.org/b"]
