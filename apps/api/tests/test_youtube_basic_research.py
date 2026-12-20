"""Competitor Observatory falls back to keyless basic research when the YouTube API fails."""

from __future__ import annotations

import httpx
import pytest
from app.connectors.youtube.public_feed import (
    YouTubePublicResearch,
    parse_channel_page,
    parse_channel_totals,
    parse_feed,
    parse_search_channels,
)
from app.schemas.intelligence import CompetitorCreate

CHANNEL_ID = "UCHnyfMqiRRG1u-2MsSQLbXA"

PAGE = (
    '<html><head><link rel="canonical" href="https://www.youtube.com/channel/'
    + CHANNEL_ID
    + '"><meta property="og:title" content="Money &amp; Markets">'
    '<meta property="og:description" content="Plain investing explainers.">'
    '</head><body>"channelId":"UC1UmujXTizWokDHojdEOdow" '
    '"canonicalBaseUrl":"/@moneymarkets" "subscriberCountText":"397K subscribers",'
    '"viewCountText":"81,717,439 views","videoCountText":"169 videos"</body></html>'
)

FEED = f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
 <title>Money &amp; Markets</title>
 <entry>
  <yt:videoId>abc123def45</yt:videoId>
  <yt:channelId>{CHANNEL_ID}</yt:channelId>
  <title>Why index funds win</title>
  <published>2026-12-10T17:00:07+00:00</published>
  <media:group>
   <media:thumbnail url="https://i1.ytimg.com/vi/abc123def45/hqdefault.jpg"/>
   <media:description>A short history.</media:description>
   <media:community>
    <media:starRating count="1200" average="5.00" min="1" max="5"/>
    <media:statistics views="48000"/>
   </media:community>
  </media:group>
 </entry>
</feed>"""

RESULTS = (
    "<script>var ytInitialData = "
    '{"contents":[{"videoRenderer":{"videoId":"v1","title":{"runs":[{"text":"Budget tips"}]},'
    '"ownerText":{"runs":[{"text":"Rich BFF","navigationEndpoint":{"browseEndpoint":'
    '{"browseId":"UCgbXT2QuTj4SYxaWCs3vuAw","canonicalBaseUrl":"/@YourRichBFF"}}}]}}}]};'
    "</script>"
)


def _public() -> YouTubePublicResearch:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "feeds/videos.xml" in url:
            return httpx.Response(200, text=FEED)
        if "/results" in url:
            return httpx.Response(200, text=RESULTS)
        return httpx.Response(200, text=PAGE)

    return YouTubePublicResearch(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_public_pages_are_parsed_without_a_key() -> None:
    info = parse_channel_page(PAGE)
    # The channel's own id, not the first unrelated "channelId" on the page.
    assert info["channel_id"] == CHANNEL_ID
    assert info["title"] == "Money & Markets"
    assert info["handle"] == "@moneymarkets"
    title, videos = parse_feed(FEED)
    assert title == "Money & Markets"
    assert videos[0].view_count == 48000 and videos[0].like_count == 1200
    assert set(videos[0].metrics_available) == {"view_count", "like_count"}
    channels = parse_search_channels(RESULTS)
    assert channels[0]["channel_id"] == "UCgbXT2QuTj4SYxaWCs3vuAw"
    assert channels[0]["name"] == "Rich BFF"


@pytest.mark.asyncio
async def test_refresh_and_suggestions_use_basic_research_without_api(app) -> None:
    competitors = app.state.intelligence_service.competitors
    assert not competitors.youtube.configured
    competitors.public = _public()

    created = await competitors.create(
        CompetitorCreate(channel_url="https://www.youtube.com/@moneymarkets")
    )
    refreshed = await competitors.refresh(created.id)
    assert refreshed is not None
    assert refreshed.connector_status == "basic_research"
    assert refreshed.name == "Money & Markets"
    page = await competitors.videos(created.id)
    assert page is not None and page.items[0].view_count == 48000
    # The channel's own totals come from its public page, so the card is not empty.
    assert refreshed.public_subscriber_count == 397_000
    assert refreshed.public_view_count == 81_717_439
    # "View sample" works on videos saved by basic research.
    analysis = await competitors.analysis(created.id)
    assert analysis is not None and analysis.sample_size == 1

    suggestions = await competitors.suggest()
    assert suggestions.items and suggestions.items[0].name == "Rich BFF"
    assert suggestions.message and "Basic research" in suggestions.message


def test_channel_totals_are_read_from_the_public_page() -> None:
    assert parse_channel_totals(PAGE) == {
        "subscriber_count": 397_000,
        "view_count": 81_717_439,
        "video_count": 169,
    }
    assert parse_channel_totals("<html></html>")["subscriber_count"] is None


@pytest.mark.asyncio
async def test_a_rejected_api_key_is_named_as_such() -> None:
    from app.connectors.base import ConnectorError
    from app.connectors.youtube.data_api import YouTubeDataAPI
    from pydantic import SecretStr

    body = {
        "error": {
            "code": 400,
            "message": "API key not valid. Please pass a valid API key.",
            "errors": [{"reason": "badRequest"}],
            "details": [{"reason": "API_KEY_INVALID"}],
        }
    }
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(400, json=body))
    )
    api = YouTubeDataAPI(api_key=SecretStr("bad"), client=client)
    with pytest.raises(ConnectorError) as raised:
        await api.resolve_channel(CHANNEL_ID)
    assert raised.value.category == "authentication"
