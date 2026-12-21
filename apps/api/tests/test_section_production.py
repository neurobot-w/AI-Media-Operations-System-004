"""Section-by-section production: one section at a time, approved by a person.

The narration engine and the archives are replaced by local fakes (a tone sized to
the sentence, generated photographs); everything downstream is the real thing — the
storyboard, the renderer, ffmpeg, the stems, the checks and, when Blender is
installed, a real Blender render.
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
import threading
import wave
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import pytest_asyncio
from app.core.config import Settings
from app.database.engine import Database
from app.models import Base, ProductionSection, WorkerHeartbeat
from app.sections import quality, storyboard
from app.sections.service import SectionError, SectionService, overall
from app.sections.sourcing import Sourcing, rights_gate, verify_identity
from app.sections.worker import SectionWorker
from app.visual import blender3d
from app.visual.connectors import ArchivalCandidate
from PIL import Image, ImageDraw

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")

# A subject unrelated to either reference film.
SCRIPT = (
    "In 1859 the first workers broke ground at Port Said, on the northern shore of Egypt. "
    "The Suez Canal would link the Mediterranean Sea to the Red Sea across 193 kilometres "
    "of desert. Ships sailing from London to Mumbai no longer had to round the Cape of Good "
    "Hope. Ferdinand de Lesseps raised the money in Paris and promised a canal within six "
    "years. It took ten. Tens of thousands of labourers dug the channel by hand before the "
    "steam dredgers arrived. In 1869 the canal opened, and the map of world trade changed. "
    "Within a decade most of the traffic through the canal was British. In 1956 Egypt took "
    "the canal back, and the crisis that followed redrew the politics of the region."
)


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    """A file database: the worker's heartbeat uses a second connection while it works."""
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'sections.db'}")
    async with db.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield db
    await db.dispose()


async def tone(text: str, voice: dict[str, Any]) -> bytes:
    """A stand-in narrator: a soft tone as long as the sentence would take to say."""
    seconds = max(len(text.split()) / 2.6, 0.8)
    t = np.arange(int(seconds * 24000)) / 24000
    wave_ = 0.2 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes((wave_ * 32767).astype(np.int16).tobytes())
    return buffer.getvalue()


def picture(seed: int) -> bytes:
    rng = np.random.default_rng(seed)
    base = rng.integers(40, 200, size=(90, 160, 3), dtype=np.uint8)
    image = Image.fromarray(base).resize((1600, 900), Image.Resampling.BICUBIC)
    ImageDraw.Draw(image).ellipse((500, 250, 1100, 700), outline=(250, 240, 200), width=14)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return buffer.getvalue()


class FakeArchive:
    """Returns records that name what was searched for, with mixed rights."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    async def search(self, query: str, *, limit: int = 4) -> list[ArchivalCandidate]:
        self.queries.append(query)
        slug = "-".join(query.lower().split())[:60]
        return [
            ArchivalCandidate(
                provider="test_archive",
                external_id=f"{slug}-pd",
                title=f"{query} — archive photograph, c. 1865",
                creator="Unknown photographer",
                source_url=f"https://archive.test/item/{slug}",
                file_url=f"https://archive.test/file/{slug}-pd.jpg",
                license_name="Public domain",
                license_url="https://creativecommons.org/publicdomain/mark/1.0/",
                attribution_text=f"{query}. Test Archive. Public domain.",
                rights_status="public_domain",
                width=1600,
                height=900,
                media_type="image/jpeg",
            ),
            ArchivalCandidate(
                provider="test_archive",
                external_id=f"{slug}-nc",
                title=f"{query} — press photograph",
                creator="Agency",
                source_url=f"https://archive.test/item/{slug}-nc",
                file_url=f"https://archive.test/file/{slug}-nc.jpg",
                license_name="CC BY-NC 4.0",
                license_url="https://creativecommons.org/licenses/by-nc/4.0/",
                attribution_text="Agency. CC BY-NC.",
                rights_status="cc_by_nc",
                width=1600,
                height=900,
                media_type="image/jpeg",
            ),
        ]


async def fake_fetch(url: str) -> bytes:
    return picture(abs(hash(url)) % 10_000)


def make_service(database: Database, tmp_path: Path, **extra: Any) -> SectionService:
    settings = Settings(
        environment="test",
        database_url="sqlite+aiosqlite:///:memory:",
        sections_storage_root=str(tmp_path / "sections"),
        sections_blender_samples=4,
        sections_blender_scale=0.25,
        sections_blender_frame_step=6,
    )
    sourcing = Sourcing(
        image_sources=[("test_archive", FakeArchive())], video_sources=[], fetch=fake_fetch
    )
    return SectionService(database, settings, synth=tone, sourcing=sourcing, align=False, **extra)


async def work(service: SectionService, times: int = 1) -> SectionWorker:
    worker = SectionWorker(service, worker_id="test-worker")
    worker.beat_seconds = 0.2
    for _ in range(times):
        assert await worker.run_once()
    return worker


def frame_count(path: Path) -> int:
    out = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
         "stream=nb_read_frames", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return int(out.stdout.strip())


def test_progress_is_weighted_and_monotonic() -> None:
    values = [
        overall(stage, f)
        for stage in (
            "researching", "sourcing_assets", "generating_assets", "generating_narration",
            "designing_audio", "composing", "rendering_preview", "automated_quality_check",
        )
        for f in (0.0, 0.5, 1.0)
    ]  # fmt: skip
    assert values == sorted(values)
    assert values[0] == 0.0 and values[-1] == pytest.approx(1.0)


def test_rights_gate_and_identity_are_separate_decisions() -> None:
    policy = {"require_commercial_use": True, "allowed_rights": ["public_domain", "cc_by"]}
    assert rights_gate({"rights_status": "cc_by_nc", "provider": "x"}, policy)
    good = {
        "rights_status": "public_domain", "provider": "x", "source_url": "https://a.test/1",
        "licence_name": "Public domain", "width": 1600,
    }  # fmt: skip
    assert not rights_gate(good, policy)
    assert rights_gate({**good, "source_url": "", "licence_name": ""}, policy)
    status, _ = verify_identity(["Ferdinand de Lesseps"], "Portrait of Ferdinand de Lesseps, 1869")
    assert status == "identity_confirmed_by_source_record"
    status, _ = verify_identity(["Ferdinand de Lesseps"], "A man in a top hat")
    assert status == "identity_unverified"


def test_revision_instructions_become_directives() -> None:
    directives = storyboard.interpret("No music here, replace the pictures and no 3D please", {})
    assert directives["music"] == "none"
    assert directives["replace_assets"] is True
    assert directives["allow_3d"] is False
    odd = storyboard.interpret("Make it feel more like autumn", {})
    assert odd["not_interpreted"]


@pytest.mark.asyncio
async def test_section_is_frame_accurate_and_waits_for_a_person(
    database: Database, tmp_path: Path
) -> None:
    service = make_service(database, tmp_path)
    production = await service.create_production(
        title="The Suez Canal", script_text=SCRIPT, creative_brief={"allow_3d": False}
    )
    assert production["section_frames"] == 600
    assert [s["status"] for s in production["sections"]] == ["planned"]
    first = production["sections"][0]

    await work(service)
    section = await service.get_section(first["id"])
    assert section["status"] == "awaiting_human_review"
    assert section["progress"] == 1.0
    current = section["current"]
    board = current["storyboard"]
    assert board["frames"] == 600 and board["fps"] == 30
    assert frame_count(service.path(current["stems"]["picture"])) == 600
    assert frame_count(service.path(current["preview_key"])) == 600

    # The storyboard tiles the section with no gap or overlap, and every shot is complete.
    cursor = 0
    for shot in board["shots"]:
        assert shot["start_frame"] == cursor
        cursor = shot["end_frame"]
        for field in (
            "script_context", "narration", "word_alignment", "visual_concept",
            "asset_requirement", "search_plan", "composition", "camera", "motion_graphics",
            "lighting", "colour_grade", "sound_effects", "voiceover", "transition_in",
            "transition_out", "evidence", "rights",
        ):  # fmt: skip
            assert field in shot, field
    assert cursor == 600

    # Four separate stems, each exactly the section long.
    for name in ("narration", "music", "sfx", "ambience", "mix"):
        with wave.open(str(service.path(current["stems"][name]))) as handle:
            assert handle.getnframes() == 20 * handle.getframerate()

    # Rights: the non-commercial picture was considered and refused, with a reason.
    assets = await service.assets(first["id"] and production["id"])
    chosen = [a for a in assets if a["selected"]]
    refused = [a for a in assets if a["rights_status"] == "cc_by_nc"]
    # Graphics we render ourselves are owned and have no source page.
    sourced = [a for a in chosen if a["rights_status"] != "owned"]
    assert sourced and all(a["sha256"] and a["licence_name"] for a in chosen)
    assert all(a["source_url"] for a in sourced)
    assert all(a["commercial_use"] == "allowed" for a in chosen)
    assert refused and all(not a["selected"] and a["rejected_reason"] for a in refused)

    # Nothing past the first section exists until a person approves it.
    assert len((await service.get_production(production["id"]))["sections"]) == 1
    worker = SectionWorker(service, worker_id="idle")
    assert await worker.run_once() is False


@pytest.mark.asyncio
async def test_revision_then_approval_then_continuity_then_final(
    database: Database, tmp_path: Path
) -> None:
    service = make_service(database, tmp_path)
    production = await service.create_production(
        title="The Suez Canal", script_text=SCRIPT, creative_brief={"allow_3d": False}
    )
    pid = production["id"]
    first = production["sections"][0]["id"]
    await work(service)

    # Test D — a person asks for a change: a new version, the old one kept to compare.
    with pytest.raises(SectionError):
        await service.request_revision(first, instructions="")
    await service.request_revision(
        first, instructions="No music in this section. Replace the pictures."
    )
    assert (await service.get_section(first))["status"] == "revision_requested"
    await work(service)
    section = await service.get_section(first)
    assert section["current_version"] == 2 and len(section["versions"]) == 2
    compared = await service.compare(first, 1, 2)
    assert compared["assets_removed"] and compared["assets_added"]
    assert not set(compared["a"]["assets"]) & set(compared["b"]["assets"])
    two = await service.get_version(first, 2)
    assert two["audio_cues"]["music"] == [] or all(
        c.get("silent") or c.get("mood") == "none" for c in two["audio_cues"]["music"]
    )
    assert service.path((await service.get_version(first, 1))["preview_key"]).is_file()

    # Approve: the section locks and only then does section two exist.
    approved = await service.approve(first, note="Good.", acknowledge_failures=True)
    assert approved["locked"] and approved["approved_version"] == 2
    sections = (await service.get_production(pid))["sections"]
    assert [s["status"] for s in sections] == ["approved", "planned"]

    # Test E — section two opens from section one's saved state.
    await work(service)
    second = await service.get_section(sections[1]["id"])
    assert second["status"] == "awaiting_human_review"
    carried = second["current"]["continuity_in"]
    assert carried["section"] == 1 and carried["final_frames"]
    assert service.path(carried["final_frames"][-1]).is_file()
    used_before = set(carried["used_assets"])
    shown_now = {
        a["asset_id"] for shot in second["current"]["storyboard"]["shots"] for a in shot["assets"]
    }
    assert not used_before & shown_now, "a picture from section one was shown again"
    assert second["start_frame"] == 600

    # Test F — approve to the end; the film is assembled, then waits for a person.
    for _ in range(12):
        state = await service.get_production(pid)
        waiting = [s for s in state["sections"] if s["status"] == "awaiting_human_review"]
        if waiting:
            await service.approve(waiting[0]["id"], acknowledge_failures=True)
        if (await service.get_production(pid))["status"] == "assembling":
            break
        await work(service)
    state = await service.get_production(pid)
    assert state["status"] == "assembling"
    assert state["sections"][-1]["is_last"]
    await work(service)
    state = await service.get_production(pid)
    assert state["status"] == "awaiting_final_approval" and not state["deliverable"]
    final = service.path(state["final_key"])
    total = sum(s["frames"] for s in state["sections"])
    assert frame_count(final) == total
    measured = state["final_report"]["measurements"]
    assert measured["sections"] == len(state["sections"])
    assert abs(measured["seconds"] - total / 30) < 0.05
    assert measured["loudness"]["integrated_lufs"] is not None

    exported = await service.artifacts(pid)
    for name in (
        "section_storyboards.json", "section_assets.json", "section_audio_cues.json",
        "section_continuity.json", "section_quality_report.json", "asset_rights_manifest.json",
    ):  # fmt: skip
        assert json.loads((service.path(exported["folder"]) / name).read_text())

    # Cleaning up removes the superseded version but never an approved one.
    swept = await service.cleanup(pid)
    assert swept["versions_removed"] == 1
    assert not service.version_folder(pid, 0, 1).exists()
    assert service.version_folder(pid, 0, 2).is_dir()

    done = await service.approve_final(pid, acknowledge_failures=True)
    assert done["status"] == "approved" and done["deliverable"]

    # Reopening an approved section withdraws the film and flags what follows it.
    await service.request_revision(first, instructions="Slower pacing")
    state = await service.get_production(pid)
    assert state["status"] == "in_production" and not state["deliverable"]
    assert all(s["continuity_stale"] for s in state["sections"][1:])


@pytest.mark.asyncio
async def test_crashed_worker_is_recovered_and_attempts_are_bounded(
    database: Database, tmp_path: Path
) -> None:
    service = make_service(database, tmp_path)
    production = await service.create_production(title="Suez", script_text=SCRIPT)
    section_id = production["sections"][0]["id"]

    claimed = await service.claim("worker-that-dies")
    assert claimed is not None and claimed.attempt_count == 1
    assert await service.claim("second-worker") is None, "a leased section was claimed twice"

    async with database.session_factory() as session:
        row = await session.get(ProductionSection, claimed.id)
        assert row is not None
        row.lease_until = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
    again = await service.claim("second-worker")
    assert again is not None and again.attempt_count == 2 and again.locked_by == "second-worker"

    await service.fail(
        again.id, status="render_failed", category="render_failed", message="boom", retryable=True
    )
    failed = await service.get_section(section_id)
    assert failed["status"] == "render_failed" and failed["next_attempt_at"]
    assert await service.claim("second-worker") is None, "retried before the backoff elapsed"

    retried = await service.retry(section_id)
    assert retried["status"] == "planned" and retried["attempt_count"] == 0
    cancelled = await service.cancel(section_id)
    assert cancelled["status"] == "cancelled"
    assert await service.claim("second-worker") is None


@pytest.mark.asyncio
async def test_a_second_start_returns_the_same_production(
    database: Database, tmp_path: Path
) -> None:
    service = make_service(database, tmp_path)
    first = await service.create_production(title="Suez", script_text=SCRIPT)
    again = await service.create_production(title="Suez", script_text=SCRIPT)
    assert again["id"] == first["id"]
    other = await service.create_production(title="Suez", script_text=SCRIPT + " One more.")
    assert other["id"] != first["id"]
    assert first["story"]["genre_label"]


def test_black_frames_and_template_narration_cannot_be_acknowledged() -> None:
    findings = [
        {"code": "black_frames", "severity": "fail"},
        {"code": "loudness", "severity": "fail"},
        {"code": "spoken_template_text", "severity": "fail"},
        {"code": "frozen_picture", "severity": "warn"},
    ]
    assert quality.blocking(findings) == ["black_frames", "spoken_template_text"]


@pytest.mark.asyncio
async def test_diagnostics_say_when_no_worker_is_running(
    database: Database, tmp_path: Path
) -> None:
    service = make_service(database, tmp_path)
    await service.create_production(title="Suez", script_text=SCRIPT)
    report = await service.diagnostics()
    assert report["worker"]["online"] is False
    assert report["queue"]["waiting_for_worker"] is True
    await service.worker_beat("w1")
    report = await service.diagnostics()
    assert report["worker"]["online"] is True and report["queue"]["waiting_for_worker"] is False
    async with database.session_factory() as session:
        assert (await session.get(WorkerHeartbeat, "w1")).kind == "sections"  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_missing_blender_is_reported_not_hidden(
    database: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(blender3d, "find_blender", lambda: None)
    service = make_service(database, tmp_path)
    production = await service.create_production(title="The Suez Canal", script_text=SCRIPT)
    await work(service)
    section = await service.get_section(production["sections"][0]["id"])
    findings = section["current"]["quality"]["findings"]
    planned = any(s.get("three_d_requested") for s in section["current"]["storyboard"]["shots"])
    assert planned, "the storyboard should ask for a globe for a route across continents"
    assert any(f["code"] == "blender_missing" for f in findings)


@pytest.mark.asyncio
@pytest.mark.skipif(blender3d.find_blender() is None, reason="Blender is not installed")
async def test_real_blender_shot_is_rendered_into_the_section(
    database: Database, tmp_path: Path
) -> None:
    service = make_service(database, tmp_path)
    production = await service.create_production(title="The Suez Canal", script_text=SCRIPT)
    await work(service)
    section = await service.get_section(production["sections"][0]["id"])
    assert section["status"] == "awaiting_human_review", section["error_message"]
    made = [a for a in section["current"]["assets"] if a["asset_type"] == "3d_generated"]
    assert len(made) == 1
    record = made[0]["render"]
    assert record["engine"] and record["blender"].startswith("Blender")
    assert record["preview_measurements"] and record["production_measurements"]
    assert made[0]["verification_status"] == "generated_illustration_not_evidence"
    assert service.path(made[0]["storage_key"]).stat().st_size > 20_000
    assert any(
        made[0]["asset_id"] in {a["asset_id"] for a in shot["assets"]}
        for shot in section["current"]["storyboard"]["shots"]
    )
    assert frame_count(service.path(section["current"]["stems"]["picture"])) == 600


@pytest.mark.asyncio
async def test_cancel_stops_a_running_section(database: Database, tmp_path: Path) -> None:
    started = threading.Event()

    async def slow(text: str, voice: dict[str, Any]) -> bytes:
        started.set()
        await asyncio.sleep(0.6)
        return await tone(text, voice)

    service = make_service(database, tmp_path)
    service._synth = slow
    production = await service.create_production(
        title="Suez", script_text=SCRIPT, creative_brief={"allow_3d": False}
    )
    section_id = production["sections"][0]["id"]
    worker = SectionWorker(service, worker_id="w")
    worker.beat_seconds = 0.1
    task = asyncio.create_task(worker.run_once())
    while not started.is_set():  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    await service.cancel(section_id)
    await task
    assert (await service.get_section(section_id))["status"] == "cancelled"


def test_pictures_must_match_the_subject_and_the_period() -> None:
    """Defects seen in a live run: a carrier for 1859, English farmhands for Suez."""
    import asyncio

    from app.sections.sourcing import classify, period_year

    assert period_year(["In 1859 work began.", "It took ten years."]) == 1859
    assert classify("art_institute_chicago", "image", {}, "Labourers 1781") == "archival_artwork"

    class Archive:
        async def search(self, query: str, *, limit: int = 4) -> list[ArchivalCandidate]:
            def row(key: str, title: str) -> ArchivalCandidate:
                return ArchivalCandidate(
                    provider="test_archive", external_id=key, title=title, creator="",
                    source_url=f"https://archive.test/{key}",
                    file_url=f"https://archive.test/{key}.jpg", license_name="Public domain",
                    license_url="", attribution_text=title, rights_status="public_domain",
                    width=1600, height=900, media_type="image/jpeg",
                )  # fmt: skip

            return [
                row("farm", "Labourers loading a cart, England, 1781"),
                row("bridge", "Suez Canal Bridge 2008"),
                row("dig", "Suez Canal excavation works, 1862"),
                row("erie", "Map and profile of the Erie Canal, 1834"),
            ]

    async def fetch(url: str) -> tuple[bytes, str]:
        return picture(3), "image/jpeg"

    async def run(folder: Path) -> dict[str, Any]:
        sourcing = Sourcing(
            image_sources=[("test_archive", Archive())], video_sources=[], fetch=fetch
        )
        return await sourcing.find(
            need={
                "need": "Tens of thousands of labourers dug the channel by hand.",
                "subject": "Suez Canal", "entities": {"people_or_organisations": [], "places": []},
                "places": [], "identity_required": [], "queries": ["labourers channel"],
                "seconds": 5.0, "pictures": 1, "period_year": 1859,
            },
            policy={}, folder=folder, used=set(), exclude=set(),
        )  # fmt: skip

    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        found = asyncio.run(run(Path(folder)))
    reasons = {c["external_id"]: c["rejected_reason"] or "" for c in found["considered"]}
    assert "documentary's subject" in reasons["farm"]
    assert "misdate" in reasons["bridge"]
    assert reasons["erie"]
    assert not reasons["dig"].startswith(("The record", "Modern"))


def test_a_clip_about_the_story_is_not_played_under_a_sentence_it_does_not_match() -> None:
    from app.sections.sourcing import Sourcing
    from app.visual.footage import ClipCandidate

    class Footage:
        name = "test_footage"

        async def search(self, query: str, *, limit: int = 3) -> list[ClipCandidate]:
            return [
                ClipCandidate(
                    provider="test_footage", external_id="fest", description="",
                    title="Sauti Sol live at Sol Fest, the album of the year night",
                    video_url="https://archive.test/fest.mp4", thumb_url="",
                    source_url="https://archive.test/fest", license_name="Public domain",
                    rights_status="public_domain", credit="Test archive", duration=20.0,
                )  # fmt: skip
            ]

    async def fetch(url: str) -> tuple[bytes, str]:
        return b"", "video/mp4"

    async def run(folder: Path) -> dict[str, Any]:
        sourcing = Sourcing(image_sources=[], video_sources=[Footage()], fetch=fetch)
        return await sourcing.find(
            need={
                "need": "Spotify Wrapped named Midnight Train the most streamed album of the year.",
                "subject": "Sauti Sol",
                "entities": {"people_or_organisations": ["Sauti Sol"], "places": []},
                "places": [], "identity_required": [],
                "queries": ["Spotify Wrapped Midnight Train"],
                "seconds": 5.0, "pictures": 1, "period_year": 2026, "wants_footage": True,
            },
            policy={}, folder=folder, used=set(), exclude=set(),
        )  # fmt: skip

    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        found = asyncio.run(run(Path(folder)))
    reasons = {c["external_id"]: c["rejected_reason"] or "" for c in found["considered"]}
    assert "about the story in general" in reasons["fest"], reasons
    assert not any(c["external_id"] == "fest" for c in found.get("selected") or [])
