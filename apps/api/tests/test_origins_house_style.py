from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import httpx
import pytest
from app.core.youtube_craft import CHAPTER_ROLES, SCRIPT_RULES, SIGNATURE_LINE
from app.visual.free_sources import (
    FreeArchiveSearch,
    NasaImagesConnector,
    OpenverseImagesConnector,
    SmithsonianOpenImagesConnector,
)
from app.visual.origins import FPS, OriginsRenderer, beat_events, music_mood, plan_beats
from app.visual.providers import GeminiImageGenerationProvider, ImageProviderError
from PIL import Image
from pydantic import SecretStr

NARRATION = (
    "On August 18, 2008 someone registers a domain. In January 2009 Hal Finney receives "
    'the first payment. He says "Running bitcoin is the strangest thing I have done all '
    'year." Roughly $70 billion sits untouched.'
)


def test_plan_beats_reads_quotes_dates_and_figures_from_the_narration() -> None:
    beats = plan_beats(
        narration=NARRATION,
        title="Who is Satoshi",
        chapter_title="The crash",
        chapter_number=1,
        opens_chapter=True,
        seconds=30,
    )
    kinds = [beat["kind"] for beat in beats]
    assert kinds[0] == "chapter"
    # Beats follow the narration in order: the dates, the quote as a document, the sum.
    assert kinds.index("year") < kinds.index("document") < kinds.index("number")
    document = next(beat for beat in beats if beat["kind"] == "document")
    assert document["text"].startswith("Running bitcoin")
    year = next(beat for beat in beats if beat["kind"] == "year")
    assert (year["value"], year["label"]) == ("2008", "Someone registers a domain")
    number = next(beat for beat in beats if beat["kind"] == "number")
    assert (number["value"], number["label"]) == ("$70 billion", "sits untouched")
    assert sum(beat["seconds"] for beat in beats) == pytest.approx(30, abs=0.1)
    # Something new reaches the screen every few seconds, each with a planned transition.
    assert all(beat["seconds"] <= 5.6 for beat in beats)
    assert all(beat["transition"] for beat in beats)


def test_plan_beats_shows_real_sources_maps_and_sound_cues() -> None:
    beats = plan_beats(
        narration="The money moves from New York to London. Nobody sees it again.",
        title="The transfer",
        seconds=9,
        sources=[{"title": "Bank files for protection", "publisher": "The Ledger", "date": "2008"}],
    )
    kinds = [beat["kind"] for beat in beats]
    assert "map" in kinds
    assert [p["name"] for p in beats[kinds.index("map")]["places"]] == ["New York", "London"]
    card = next(beat for beat in beats if beat["kind"] == "evidence")
    assert card["headline"] == "Bank files for protection"
    assert {event["sfx"] for event in beat_events(card)} >= {"paper", "marker"}
    assert music_mood("But the money vanished and nobody was arrested.") == "tension"


def test_plan_beats_uses_pictures_and_never_returns_an_empty_scene() -> None:
    with_picture = plan_beats(
        narration="The file stays shut.", title="Cold case", images=["a/b.jpg"], seconds=8
    )
    assert any(
        beat["kind"] in {"photo", "parallax"} and beat["images"] == ["a/b.jpg"]
        for beat in with_picture
    )
    empty = plan_beats(narration="", title="Cold case", seconds=6)
    assert [beat["kind"] for beat in empty] == ["statement"]


def test_scene_film_renders_to_a_real_mp4(tmp_path: Path) -> None:
    still = tmp_path / "still.jpg"
    Image.new("RGB", (640, 480), (120, 80, 40)).save(still)
    output = tmp_path / "scene.mp4"
    result = OriginsRenderer().render_mp4(
        {
            "tag": "The search",
            "beats": [
                {"kind": "chapter", "number": 1, "text": "The crash", "seconds": 1},
                {"kind": "quote", "text": "All the trust that is required.", "seconds": 1},
                {"kind": "photo", "images": [str(still), "missing.jpg"], "seconds": 1},
                {"kind": "number", "value": "$70 billion", "label": "untouched", "seconds": 1},
                {"kind": "year", "value": "2026", "from": "2011", "seconds": 1},
                {
                    "kind": "timeline",
                    "events": [{"date": "2008", "label": "a"}, {"date": "2009", "label": "b"}],
                    "seconds": 1,
                },
                {"kind": "name", "text": "Hal Finney", "seconds": 1},
            ],
        },
        output_path=output,
    )
    assert result["style"] == "origins"
    assert result["frame_count"] == 7 * FPS
    assert {event["sfx"] for event in result["events"]} >= {"sub_drop", "keys", "ticker"}
    assert b"ftyp" in output.read_bytes()[:64]


def _json_transport(payload: dict, status: int = 200) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(status, json=payload))


@pytest.mark.asyncio
async def test_free_sources_keep_only_openly_licensed_pictures() -> None:
    nasa = NasaImagesConnector(
        transport=_json_transport(
            {
                "collection": {
                    "items": [
                        {
                            "data": [{"nasa_id": "as11", "title": "Apollo 11", "center": "JSC"}],
                            "links": [
                                {
                                    "href": "https://images-assets.nasa.gov/image/as11/as11~medium.jpg",
                                    "render": "image",
                                    "width": 975,
                                    "height": 1280,
                                }
                            ],
                        }
                    ]
                }
            }
        )
    )
    openverse = OpenverseImagesConnector(
        transport=_json_transport(
            {
                "results": [
                    {
                        "id": "1",
                        "title": "Ledger",
                        "url": "https://example.org/ledger.jpg",
                        "foreign_landing_url": "https://example.org/ledger",
                        "license": "cc0",
                        "filetype": "jpg",
                    },
                    {
                        "id": "2",
                        "title": "Not free",
                        "url": "https://example.org/x.jpg",
                        "foreign_landing_url": "https://example.org/x",
                        "license": "by-nc",
                    },
                ]
            }
        )
    )
    smithsonian = SmithsonianOpenImagesConnector(
        api_key="k",
        transport=_json_transport(
            {
                "response": {
                    "rows": [
                        {
                            "id": "a",
                            "title": "Gold coin",
                            "content": {
                                "descriptiveNonRepeating": {
                                    "metadata_usage": {"access": "CC0"},
                                    "data_source": "National Museum of American History",
                                    "online_media": {
                                        "media": [
                                            {
                                                "type": "Images",
                                                "content": "https://ids.si.edu/ids/deliveryService?id=NMAH-1",
                                                "usage": {"access": "CC0"},
                                            }
                                        ]
                                    },
                                }
                            },
                        },
                        {
                            "id": "b",
                            "title": "Restricted coin",
                            "content": {
                                "descriptiveNonRepeating": {
                                    "metadata_usage": {"access": "Usage conditions apply"}
                                }
                            },
                        },
                    ]
                }
            }
        ),
    )
    failing = OpenverseImagesConnector(transport=_json_transport({}, status=503))
    search = FreeArchiveSearch(
        wikimedia=None,  # type: ignore[arg-type]
        smithsonian_api_key=SecretStr(""),
        connectors=[
            ("openverse", failing),
            ("smithsonian_open_access", smithsonian),
            ("nasa_images", nasa),
            ("openverse", openverse),
        ],
    )
    found, unavailable = await search.search("coin", enough=10)
    assert [c.title for c in found] == ["Gold coin", "Apollo 11", "Ledger"]
    assert {c.rights_status for c in found} == {"cc0", "public_domain"}
    assert found[0].file_url.endswith("&max=1600")
    assert unavailable == ["Openverse (public domain and CC0)"]


@pytest.mark.asyncio
async def test_gemini_makes_the_picture_and_explains_a_free_tier_refusal() -> None:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 10, 10)).save(buffer, format="PNG")
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("x-goog-api-key")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "image/png",
                                        "data": base64.b64encode(buffer.getvalue()).decode(),
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    provider = GeminiImageGenerationProvider(
        api_key=SecretStr("test-key"),
        model="gemini-3.1-flash-image",
        transport=httpx.MockTransport(handler),
    )
    image = await provider.generate(prompt="a ledger", size="1280x720", quality="low")
    assert image.content == buffer.getvalue()
    assert image.provider == "gemini_images"
    assert str(seen["url"]).endswith("/models/gemini-3.1-flash-image:generateContent")
    assert seen["key"] == "test-key"
    assert seen["body"]["generationConfig"]["imageConfig"] == {"aspectRatio": "16:9"}  # type: ignore[index]

    refused = GeminiImageGenerationProvider(
        api_key=SecretStr("test-key"),
        model="gemini-3.1-flash-image",
        transport=httpx.MockTransport(lambda request: httpx.Response(429, json={})),
    )
    with pytest.raises(ImageProviderError, match="billing"):
        await refused.generate(prompt="a ledger", size="1280x720", quality="low")


def test_script_rules_carry_the_house_structure() -> None:
    assert "PRESENT tense" in SCRIPT_RULES
    assert SIGNATURE_LINE in CHAPTER_ROLES["opening"]
    assert "Here is what we know." in CHAPTER_ROLES["closing"]
