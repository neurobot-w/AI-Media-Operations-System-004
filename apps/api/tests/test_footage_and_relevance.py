"""Archive film in scene films, and the picture check that decides what goes where."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from app.visual import footage, origins, relevance
from app.visual.origins import FPS, OriginsRenderer, plan_beats
from app.visual.service import VisualProductionService
from PIL import Image

NARRATION = (
    "The island had been quiet for two centuries. "
    "Then the volcano tore itself apart in a column of ash. "
    'One officer wrote "the sky turned black as night across the whole strait". '
    "Ships forty miles away were covered in pumice."
)

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg missing")


def _clip(sentence: int, url: str = "https://example.org/clip.mp4") -> dict:
    return {
        "url": url,
        "start": 3.0,
        "sentence": sentence,
        "label": "Volcanic eruption 1980",
        "credit": "USGS / Internet Archive \u00b7 Public Domain Mark",
        "provider": "internet_archive",
        "external_id": "eruption1980",
        "source_url": "https://archive.org/details/eruption1980",
        "license_name": "Public Domain Mark 1.0",
        "rights_status": "public_domain",
        "title": "Volcanic eruption 1980",
        "reason": "Picture matches",
    }


def test_footage_lands_on_the_sentence_it_shows() -> None:
    beats = plan_beats(narration=NARRATION, title="Krakatoa", seconds=16, clips=[_clip(1)])
    film = [b for b in beats if b["kind"] == "footage"]
    assert len(film) == 1
    assert film[0]["url"] == "https://example.org/clip.mp4"
    assert film[0]["source"]["license_name"] == "Public Domain Mark 1.0"
    # It sits after the opening line and before the quoted document.
    kinds = [b["kind"] for b in beats]
    assert kinds.index("footage") >= 1
    assert sum(b["seconds"] for b in beats) == pytest.approx(16, abs=0.05)


def test_a_quoted_sentence_keeps_its_document() -> None:
    beats = plan_beats(narration=NARRATION, title="Krakatoa", seconds=16, clips=[_clip(2)])
    assert not [b for b in beats if b["kind"] == "footage"]
    assert any(b["kind"] in {"document", "quote"} for b in beats)


def _test_clip(path: Path) -> None:
    subprocess.run(  # noqa: S603
        [
            shutil.which("ffmpeg") or "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
            "-i", "testsrc=size=320x180:rate=30:duration=1", "-pix_fmt", "yuv420p", str(path),
        ],
        check=True,
    )  # fmt: skip


@needs_ffmpeg
def test_footage_beat_renders_real_frames_and_holds_the_last(tmp_path: Path) -> None:
    source = tmp_path / "src.mp4"
    _test_clip(source)
    local = tmp_path / "cut.mp4"
    assert footage.fetch_segment(
        str(source), local, start=0.2, seconds=0.6, width=origins.WIDTH, height=origins.HEIGHT
    )
    output = tmp_path / "scene.mp4"
    beat = _clip(0) | {"kind": "footage", "clip": str(local), "seconds": 1.5}
    result = OriginsRenderer().render_mp4(
        {"tag": "Eruption", "beats": [beat, {"kind": "statement", "text": "After", "seconds": 1}]},
        output_path=output,
    )
    assert result["frame_count"] == int(2.5 * FPS)
    assert b"ftyp" in output.read_bytes()[:64]
    # The clip is shorter than its beat: the reader holds its last frame, never blanks.
    reader = footage.ClipReader(str(local), 64, 36)
    first, late = reader.frame(0), reader.frame(200)
    reader.close()
    assert first is not None and late is not None and late.size == (64, 36)
    graded = footage.grade(first)
    assert graded.size == first.size


@needs_ffmpeg
def test_unreachable_film_becomes_a_statement(tmp_path: Path) -> None:
    beat = _clip(0) | {"kind": "footage", "seconds": 2, "url": str(tmp_path / "missing.mp4")}
    result = asyncio.run(VisualProductionService._fetch_footage(None, beat, tmp_path, 0))  # type: ignore[arg-type]
    assert result["kind"] == "statement"
    assert result["text"] == "Volcanic eruption 1980"
    assert "url" not in result


def test_without_the_picture_model_the_record_words_decide(monkeypatch) -> None:
    monkeypatch.setenv("VISUAL_CLIP_CHECK", "false")
    assert not relevance.enabled()
    verdicts = relevance.judge(
        [b"x", b"y"],
        ["Krakatoa volcano eruption ash column 1883", "Airliner landing at an airport"],
        ["Then the volcano tore itself apart in a column of ash."],
    )
    assert verdicts[0]["match"] and verdicts[0]["method"] == "record_words"
    assert not verdicts[1]["match"]
    assert "not checked" in verdicts[0]["reason"]


class _Down:
    name = "down_archive"

    async def search(self, query: str, limit: int = 4):
        raise httpx.ConnectError("busy")


class _Up:
    name = "up_archive"

    async def search(self, query: str, limit: int = 4):
        return [
            footage.ClipCandidate(
                provider="up_archive",
                external_id="a1",
                title=query,
                description="",
                video_url="https://example.org/a1.mp4",
                thumb_url="https://example.org/a1.jpg",
                source_url="https://example.org/a1",
                license_name="CC0",
                rights_status="public_domain",
                credit="Example",
            )
        ]


def test_a_busy_archive_does_not_stop_the_search() -> None:
    found, down = asyncio.run(footage.FootageSearch([_Down(), _Up()]).search("volcano"))
    assert [c.external_id for c in found] == ["a1"]
    assert down == ["down_archive"]


def test_internet_archive_keeps_only_public_domain_film(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "advancedsearch" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "response": {
                        "docs": [
                            {
                                "identifier": "free",
                                "title": "Volcano film",
                                "licenseurl": "http://creativecommons.org/publicdomain/mark/1.0/",
                            },
                            {
                                "identifier": "nc",
                                "title": "Volcano film NC",
                                "licenseurl": "http://creativecommons.org/licenses/by-nc/4.0/",
                            },
                        ]
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "metadata": {"title": "Volcano film", "runtime": "00:02:10"},
                "files": [
                    {"name": "volcano.mp4", "format": "h.264", "size": "9000000"},
                    {"name": "__ia_thumb.jpg", "format": "Item Tile"},
                ],
            },
        )

    real = httpx.AsyncClient

    def client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(footage.httpx, "AsyncClient", client)
    found = asyncio.run(footage.ArchiveOrgVideoSearch().search("volcano"))
    assert [c.external_id for c in found] == ["free"]
    assert found[0].video_url.endswith("/free/volcano.mp4")
    assert found[0].rights_status == "public_domain"


def test_grade_turns_colour_film_into_the_house_tone() -> None:
    frame = Image.new("RGB", (32, 18), (255, 0, 0))
    graded = footage.grade(frame)
    r, g, b = graded.getpixel((5, 5))
    assert abs(r - g) < 60 and abs(g - b) < 60
