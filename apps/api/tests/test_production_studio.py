"""Production Studio: the upload package, the hand-off downstream, and added material.

Uses the same local stand-ins as the section tests (a tone for the narrator, generated
photographs for the archive); the film, the thumbnails and the caption files are real.
"""

from __future__ import annotations

import io
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from app.database.engine import Database
from app.models import VideoRenderJob
from app.sections import handoff, materials, storyboard
from app.sections.service import SectionError, SectionService
from app.services.publishing.orchestration import list_publishable_content
from app.shorts.transcript import build_transcript
from PIL import Image
from sqlalchemy import select

from tests.test_section_production import database, make_service, picture, work  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")

SCRIPT = (
    "Ferdinand de Lesseps raised the money in Paris and promised a canal within six years. "
    "Tens of thousands of labourers dug the channel by hand before the steam dredgers arrived. "
    "In 1869 the canal opened, and the map of world trade changed."
)


async def body(data: bytes) -> AsyncIterator[bytes]:
    yield data


def studio(database: Database, tmp_path: Path) -> SectionService:  # noqa: F811
    service = make_service(database, tmp_path)
    object.__setattr__(service.settings, "video_storage_root", str(tmp_path / "video"))
    return service


async def finish(service: SectionService, pid: str) -> dict:
    """Approve every section as it arrives until the film is compiled."""
    for _ in range(12):
        state = await service.get_production(pid)
        if state["status"] == "awaiting_final_approval":
            return state
        for section in state["sections"]:
            if section["status"] == "awaiting_human_review":
                await service.approve(section["id"], acknowledge_failures=True)
                break
        else:
            await work(service)
    raise AssertionError("the film was never compiled")


def test_caption_files_follow_the_spoken_words() -> None:
    script = [{"index": 0, "text": "The canal opened in 1869.", "chapter": "Opening"}]
    words = [
        {"word": w, "start": 1.0 + n * 0.4, "end": 1.3 + n * 0.4}
        for n, w in enumerate(["The", "canal", "opened", "in", "1869."])
    ]
    rows = handoff.sentences(script, [{"index": 0, "start": 1.0, "end": 3.0, "words": words}])
    cues = handoff.caption_cues(rows)
    assert " ".join(c["text"] for c in cues) == "The canal opened in 1869."
    assert cues[0]["start"] == 1.0 and cues[-1]["end"] == pytest.approx(2.9)
    assert "00:00:01,000 --> " in handoff.srt(cues)
    assert handoff.vtt(cues).startswith("WEBVTT\n\n00:00:01.000 --> ")
    assert handoff.chapters(rows) == [{"title": "Opening", "start_seconds": 1.0}]


def test_use_my_material_is_an_understood_instruction() -> None:
    directives = storyboard.interpret("Use my photos.", {})
    assert directives["use_materials"] is True and not directives["not_interpreted"]


def test_material_is_placed_by_what_it_shows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VISUAL_CLIP_CHECK", "false")
    sentences = [{"index": n, "text": t.strip()} for n, t in enumerate(SCRIPT.split(". "))]
    fits = materials.match(
        {"record": "Steam dredgers working in the channel, labourers on the bank", "frames": []},
        sentences,
    )
    assert fits["decision"] == "placed" and fits["sentence"] == 1
    assert "words only" in fits["method"]
    stray = materials.match({"record": "A bowl of ramen noodles", "frames": []}, sentences)
    assert stray["decision"] == "not_placed" and stray["sentence"] is None
    assert "not used" in stray["reason"]
    assert materials.kind_of("application/pdf", "notes.pdf") is None
    assert materials.kind_of("", "clip.MOV") == ("video", ".mov")


async def test_compiled_film_gets_a_package_and_reaches_the_next_studios(
    database: Database,  # noqa: F811
    tmp_path: Path,
) -> None:
    service = studio(database, tmp_path)
    production = await service.create_production(
        title="The Suez Canal", script_text=SCRIPT, creative_brief={"allow_3d": False}
    )
    pid = production["id"]
    state = await finish(service, pid)

    # Compiled: titles, thumbnails and caption files are offered before approval.
    package = state["package"]
    assert [t["format"] for t in package["thumbnails"]].count("long") == 3
    assert [t["format"] for t in package["thumbnails"]].count("short") == 3
    for thumbnail in package["thumbnails"]:
        with Image.open(service.path(thumbnail["key"])) as image:
            assert image.size == (thumbnail["width"], thumbnail["height"])
    assert package["captions"]["long"]["titles"]
    srt = service.path(package["caption_files"]["srt"]).read_text()
    assert package["caption_files"]["cues"] >= 3 and "-->" in srt
    assert service.path(package["caption_files"]["vtt"]).read_text().startswith("WEBVTT")
    assert not state["handed_off"] and state["video_project_id"] is None

    with pytest.raises(SectionError):
        await service.choose_package(pid, thumbnail_long="thumbnail-short-1.png")
    picked = await service.choose_package(
        pid, title="How the Suez Canal was dug", thumbnail_long="thumbnail-long-2.png"
    )
    assert picked["package"]["chosen"]["thumbnail_long"] == "thumbnail-long-2.png"

    # Approved: the film is a finished documentary for Short-Form and Publishing.
    done = await service.approve_final(pid, acknowledge_failures=True)
    assert done["handed_off"] and done["video_project_id"]
    video_root = Path(service.settings.video_storage_root)
    async with database.session_factory() as session:
        transcript = await build_transcript(session, done["video_project_id"])
        assert len(transcript.sentences) == 3
        assert "Lesseps" in transcript.sentences[0].text
        listed = [
            item
            for item in await list_publishable_content(session)
            if item.get("source_project_id") == done["video_project_id"]
        ]
        assert listed and listed[0]["approved"]
        job = (await session.scalars(select(VideoRenderJob))).one()
        assert job.status == "completed" and job.job_type == "final"
    master = video_root / done["video_project_id"] / "production-studio" / str(job.id)
    assert (master / "documentary.mp4").stat().st_size > 10_000
    assert (video_root / done["video_project_id"] / "presentation/thumbnail-long-1.png").is_file()

    # Reopening a section withdraws the film downstream until it is approved again.
    await service.request_revision(done["sections"][0]["id"], instructions="Slower pacing")
    state = await service.get_production(pid)
    assert not state["handed_off"]
    async with database.session_factory() as session:
        assert (await session.scalars(select(VideoRenderJob))).one().status == "superseded"


async def test_added_material_is_used_only_where_it_matches(
    database: Database,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VISUAL_CLIP_CHECK", "false")
    service = studio(database, tmp_path)
    production = await service.create_production(
        title="The Suez Canal", script_text=SCRIPT, creative_brief={"allow_3d": False}
    )
    pid = production["id"]

    with pytest.raises(SectionError, match="why you may use"):
        await service.add_material(
            pid, filename="dredger.jpg", content_type="image/jpeg", chunks=body(picture(1))
        )
    with pytest.raises(SectionError):
        await service.add_material(
            pid, filename="notes.pdf", content_type="application/pdf", chunks=body(b"%PDF"),
            rights_statement="Mine",
        )  # fmt: skip
    with pytest.raises(SectionError, match="could not be opened"):
        await service.add_material(
            pid, filename="broken.jpg", content_type="image/jpeg", chunks=body(b"not a picture"),
            rights_statement="Mine",
        )  # fmt: skip
    good = await service.add_material(
        pid, filename="IMG_0042.jpg", content_type="image/jpeg", chunks=body(picture(2)),
        note="Steam dredgers in the channel with labourers", credit="Family archive",
        rights_statement="I own this photograph.", section_index=0,
    )  # fmt: skip
    stray = await service.add_material(
        pid, filename="lunch.png", content_type="image/png", chunks=body(_png()),
        note="A bowl of ramen noodles", rights_statement="I took this.",
    )  # fmt: skip
    assert good["status"] == "analysing"

    # The worker understands both files before it renders anything.
    await work(service, 2)
    listed = {m["filename"]: m for m in await service.list_materials(pid)}
    placed = listed["IMG_0042.jpg"]
    assert placed["status"] == "ready" and placed["placement"]["decision"] == "placed"
    assert placed["placement"]["sentence"] == 1 and placed["width"] == 1600
    assert placed["understanding"]["missing"], "the missing image model must be reported"
    assert listed["lunch.png"]["placement"]["decision"] == "not_placed"

    await work(service)
    section = await service.get_section(production["sections"][0]["id"])
    assert section["status"] == "awaiting_human_review"
    shots = section["current"]["storyboard"]["shots"]
    mine = f"your_material:{good['id']}"
    showing = [s for s in shots if any(a["asset_id"] == mine for a in s["assets"])]
    assert showing, "the added picture was not used"
    said = {seg["sentence"] for seg in section["current"]["storyboard"]["segments"]}
    assert 1 in said
    for shot in showing:
        assert shot.get("sentence", 1) == 1
    everything = {a["asset_id"] for s in shots for a in s["assets"]}
    assert f"your_material:{stray['id']}" not in everything
    record = next(a for a in await service.assets(pid, True) if a["provider"] == "your_material")
    assert record["rights_status"] == "user_supplied"
    assert "I own this photograph." in record["verification_notes"]
    codes = {f["code"] for f in section["current"]["quality"]["findings"]}
    assert not codes & {"rights_incomplete", "rights_not_declared", "asset_not_stored"}

    # A file a rendered section shows is withdrawn, not destroyed; an unused one is deleted.
    assert (await service.delete_material(good["id"]))["status"] == "withdrawn"
    assert (await service.delete_material(stray["id"]))["status"] == "deleted"
    assert service.path(good["key"]).is_file() and not service.path(stray["key"]).exists()


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (640, 360), (200, 120, 40)).save(buffer, "PNG")
    return buffer.getvalue()


async def test_an_added_clip_is_heard_with_its_own_sound(
    database: Database,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    monkeypatch.setenv("VISUAL_CLIP_CHECK", "false")
    service = studio(database, tmp_path)
    production = await service.create_production(
        title="The Suez Canal", script_text=SCRIPT, creative_brief={"allow_3d": False},
        section_seconds=30.0,
    )  # fmt: skip
    pid = production["id"]
    clip = tmp_path / "dredger.mp4"
    subprocess.run(  # noqa: S603, ASYNC221
        [shutil.which("ffmpeg") or "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "testsrc=size=640x360:rate=30:duration=12", "-f", "lavfi", "-i",
         "sine=frequency=330:duration=12", "-shortest", "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )  # fmt: skip
    added = await service.add_material(
        pid, filename="dredger.mp4", content_type="video/mp4",
        chunks=body(clip.read_bytes()),  # noqa: ASYNC240
        note="Steam dredgers in the channel with labourers, play the real audio",
        rights_statement="I filmed this.", section_index=0,
    )  # fmt: skip
    await work(service, 1)
    placed = (await service.list_materials(pid))[0]
    assert placed["placement"]["decision"] == "placed", placed["placement"]
    assert placed["understanding"]["has_audio"] is True
    sentence = placed["placement"]["sentence"]

    await work(service)
    section = await service.get_section(production["sections"][0]["id"])
    assert section["status"] == "awaiting_human_review", section
    current = section["current"]
    shots = current["storyboard"]["shots"]
    heard = [s for s in shots if s.get("sound") == "clip"]
    assert len(heard) == 1, [s.get("sound") for s in shots]
    shot = heard[0]
    assert shot["transition_in"] == "cut" and shot["narration"] == ""
    assert any(a["asset_id"] == f"your_material:{added['id']}" for a in shot["assets"])
    # The narrator is silent for the whole clip: no sentence overlaps it.
    a, b = shot["start_seconds"], shot["end_seconds"]
    assert 11.0 <= b - a <= 14.5  # the 12 second clip is heard whole
    spoken = current["audio_cues"]["narration"]["sentences"]
    before = next(s for s in spoken if s["index"] == sentence)
    assert before["end"] <= a + 0.01
    for line in spoken:
        assert line["end"] <= a + 0.01 or line["start"] >= a + 8.0
    assert "clip_sound" in current["audio_cues"]["mix"]["stems"]
    # The clip is not also shown, silently, under its sentence.
    key = "your_material:"
    mine = [s for s in shots if any(x["asset_id"].startswith(key) for x in s["assets"])]
    assert mine == heard
