from __future__ import annotations

import asyncio

import httpx
from app.visual import pixabay
from app.visual.footage import FootageSearch
from app.visual.free_sources import FreeArchiveSearch
from pydantic import SecretStr


def _transport(calls: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/videos/"):
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "id": 77,
                            "pageURL": "https://pixabay.com/videos/volcano-77/",
                            "tags": "volcano, lava, volcano",
                            "duration": 14,
                            "user": "geo",
                            "videos": {
                                "medium": {
                                    "url": "https://cdn.pixabay.com/video/77_medium.mp4",
                                    "thumbnail": "https://cdn.pixabay.com/video/77_medium.jpg",
                                }
                            },
                        },
                        {"id": 78, "pageURL": "https://evil.example/78", "tags": "x", "videos": {}},
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "hits": [
                    {
                        "id": 5,
                        "pageURL": "https://pixabay.com/photos/volcano-5/",
                        "tags": "volcano, eruption",
                        "largeImageURL": "https://pixabay.com/get/5_1280.jpg",
                        "imageWidth": 4000,
                        "imageHeight": 2600,
                        "user": "geo",
                    },
                    {
                        "id": 6,
                        "pageURL": "https://pixabay.com/photos/x-6/",
                        "tags": "hotlinked",
                        "largeImageURL": "https://elsewhere.example/6.jpg",
                    },
                ]
            },
        )

    return httpx.MockTransport(handler)


def test_pixabay_pictures_keep_licence_and_only_pixabay_files() -> None:
    pixabay._cache.clear()
    calls: list[httpx.Request] = []
    connector = pixabay.PixabayImagesConnector(api_key="k", transport=_transport(calls))
    found = asyncio.run(connector.search("volcano"))
    assert [c.external_id for c in found] == ["5"]
    picture = found[0]
    assert picture.license_name == "Pixabay Content License"
    assert picture.rights_status == "provider_terms_reviewed"
    assert picture.creator == "geo"
    assert calls[0].url.params["safesearch"] == "true"


def test_pixabay_searches_are_cached_for_a_day() -> None:
    pixabay._cache.clear()
    calls: list[httpx.Request] = []
    connector = pixabay.PixabayImagesConnector(api_key="k", transport=_transport(calls))
    asyncio.run(connector.search("Volcano"))
    asyncio.run(connector.search("volcano"))
    assert len(calls) == 1


def test_pixabay_film_uses_the_medium_rendition() -> None:
    pixabay._cache.clear()
    search = pixabay.PixabayVideoSearch(api_key="k", transport=_transport([]))
    clips = asyncio.run(search.search("volcano"))
    assert len(clips) == 1
    clip = clips[0]
    assert clip.video_url.endswith("77_medium.mp4")
    assert clip.title == "volcano, lava"
    assert clip.duration == 14.0
    assert clip.credit == "geo / Pixabay"


def test_pixabay_is_off_without_a_key() -> None:
    archive = FreeArchiveSearch(
        wikimedia=None,  # type: ignore[arg-type]
        smithsonian_api_key=SecretStr(""),
        pixabay_api_key=SecretStr(""),
    )
    assert "pixabay" not in [name for name, _ in archive.connectors]
    assert "pixabay" not in [s.name for s in FootageSearch(pixabay_api_key="").sources]
    with_key = FreeArchiveSearch(
        wikimedia=None,  # type: ignore[arg-type]
        smithsonian_api_key=SecretStr(""),
        pixabay_api_key=SecretStr("k"),
    )
    assert [name for name, _ in with_key.connectors][-1] == "pixabay"
    assert [s.name for s in FootageSearch(pixabay_api_key="k").sources][-1] == "pixabay"


def test_pixabay_pictures_pass_the_free_rights_filter() -> None:
    pixabay._cache.clear()
    connector = pixabay.PixabayImagesConnector(api_key="k", transport=_transport([]))
    archive = FreeArchiveSearch(
        wikimedia=None,  # type: ignore[arg-type]
        smithsonian_api_key=SecretStr(""),
        connectors=[("pixabay", connector)],
    )
    found, unavailable = asyncio.run(archive.search("volcano"))
    assert [c.provider for c in found] == ["pixabay"]
    assert unavailable == []


def test_a_failing_pixabay_does_not_stop_the_footage_search() -> None:
    search = pixabay.PixabayVideoSearch(api_key="")
    found, down = asyncio.run(FootageSearch([search]).search("volcano"))
    assert found == []
    assert down == ["pixabay"]
