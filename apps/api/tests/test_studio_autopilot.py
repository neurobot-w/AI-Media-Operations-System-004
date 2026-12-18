from __future__ import annotations

import math
import struct
import subprocess
import uuid
import wave
from pathlib import Path
from typing import Any

import pytest
from app.audio.autopilot import layout_timeline
from app.audio.workflow import AudioProductionService
from app.models import AudioNarration, AudioTimelineEntry, HouseVoice
from app.storytelling.agents import _as_sentence, _is_planning_note
from apps.api.tests.test_audio_production import seed_approved_audio_script
from httpx import AsyncClient
from sqlalchemy import select


def _tone_wav(seconds: float, *, rate: int = 48_000) -> bytes:
    path = Path("/tmp") / f"autopilot-{uuid.uuid4()}.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        frames = b"".join(
            struct.pack("<h", int(6000 * math.sin(2 * math.pi * 220 * i / rate)))
            for i in range(int(seconds * rate))
        )
        audio.writeframes(frames)
    data = path.read_bytes()
    path.unlink()
    return data


def test_planning_notes_are_never_narrated() -> None:
    assert _is_planning_note("Analysis of viewer positioning in the true-crime genre")
    assert _is_planning_note("Examine how audiences engage with interactive mysteries.")
    assert _is_planning_note("Transitioning to the next chapter on evidence.")
    assert _is_planning_note("Key points: the case, the files")
    assert not _is_planning_note("In 1994 the case file was sealed by the county court.")
    assert _as_sentence("the file was sealed") == "The file was sealed."


@pytest.mark.asyncio
async def test_house_voice_requires_consent_then_records_takes_and_autoconfigures(
    client: AsyncClient, admin_headers: dict[str, str], app: Any
) -> None:
    empty = await client.get("/api/v1/audio/house-voice", headers=admin_headers)
    assert empty.status_code == 200, empty.text
    assert empty.json()["voice"] is None

    sample = _tone_wav(6.0)
    refused = await client.post(
        "/api/v1/audio/house-voice",
        headers={
            **admin_headers,
            "Content-Type": "audio/wav",
            "X-Audio-Filename": "sample.wav",
            "X-Voice-Consent": "false",
        },
        content=sample,
    )
    assert refused.status_code in {400, 422}, refused.text

    saved = await client.post(
        "/api/v1/audio/house-voice",
        headers={
            **admin_headers,
            "Content-Type": "audio/wav",
            "X-Audio-Filename": "sample.wav",
            "X-Voice-Name": "Host",
            "X-Voice-Consent": "true",
            "X-Voice-Clone": "true",
        },
        content=sample,
    )
    assert saved.status_code in {200, 201}, saved.text
    voice = saved.json()["voice"]
    assert voice["name"] == "Host"
    assert voice["has_sample"] is True
    # No ElevenLabs key in tests: the voice is stored and cloning waits for a key.
    assert voice["cloned"] is False
    assert voice["clone_status"] == "needs_provider_key"

    source = await seed_approved_audio_script(app)
    created = await client.post(
        "/api/v1/audio/projects",
        headers=admin_headers,
        json={"script_project_id": str(source["script_project_id"])},
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]

    configured = await client.post(
        f"/api/v1/audio/projects/{project_id}/autopilot", headers=admin_headers
    )
    assert configured.status_code == 200, configured.text
    body = configured.json()
    assert body["narration_blocks"] == 1
    assert "Host" in body["narrator"] or "your" in body["narrator"].casefold()

    take = await client.post(
        f"/api/v1/audio/projects/{project_id}/narrations/record?enhance=false",
        headers={**admin_headers, "Content-Type": "audio/wav", "X-Audio-Filename": "take.wav"},
        content=_tone_wav(3.0),
    )
    assert take.status_code in {200, 201}, take.text
    assert take.json()["full_take"] is True

    async with app.state.database.session_factory() as session:
        narration = await session.scalar(
            select(AudioNarration).where(AudioNarration.audio_project_id == uuid.UUID(project_id))
        )
        assert narration is not None
        assert narration.status == "completed"
        assert narration.generated_asset_id is not None
        stored = await session.scalar(select(HouseVoice))
        assert stored is not None and stored.consent_attested_at is not None

    approved = await client.post(
        f"/api/v1/audio/projects/{project_id}/approve-all",
        headers=admin_headers,
        json={"note": "", "mix": False},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["approved_narrations"] == 1
    assert approved.json()["timeline"]["narration_entries"] == 1


@pytest.mark.asyncio
async def test_timeline_layout_places_narration_end_to_end(app: Any) -> None:
    source = await seed_approved_audio_script(app)
    async with app.state.database.session_factory() as session:
        service = AudioProductionService(session, settings=app.state.settings)
        project = await service.create_project(source["script_project_id"])
        narration = await session.scalar(
            select(AudioNarration).where(AudioNarration.audio_project_id == project.id)
        )
        assert narration is not None
        # Duplicate the block so there are two takes to place.
        from app.models import NarrationBlock

        block = NarrationBlock(
            id=uuid.uuid4(),
            chapter_id=source["chapter_id"],
            block_key="block-02",
            order_index=1,
            text="A second documented line.",
            delivery_notes="",
            scene_ids=[str(source["scene_id"])],
            word_count=4,
        )
        session.add(block)
        await session.flush()
        second = AudioNarration(
            **{
                column.name: getattr(narration, column.name)
                for column in AudioNarration.__table__.columns
                if column.name
                not in {"id", "sequence_order", "block_number", "source_narration_block_id"}
            },
            id=uuid.uuid4(),
            source_narration_block_id=block.id,
            sequence_order=narration.sequence_order + 1,
            block_number=narration.block_number + 1,
        )
        session.add(second)
        await session.commit()
        from app.models import AudioAsset

        for index, item in enumerate((narration, second)):
            asset = AudioAsset(
                id=uuid.uuid4(),
                audio_project_id=project.id,
                asset_type="narration",
                status="approved",
                storage_key=f"test/{index}.wav",
                sha256=f"{index}" * 64,
                size_bytes=1000,
                content_type="audio/wav",
                duration_seconds=4.0,
                rights_status="licensed",
                metadata_json={},
            )
            session.add(asset)
            await session.flush()
            item.approved_asset_id = asset.id
            item.generated_asset_id = asset.id
            item.status = "approved"
            # Approval used to stack every take at 0 s; the layout must fix that.
            session.add(
                AudioTimelineEntry(
                    audio_project_id=project.id,
                    audio_asset_id=asset.id,
                    narration_id=item.id,
                    track_type="narration",
                    start_seconds=0.0,
                )
            )
        await session.commit()
        layout = await layout_timeline(service, project.id)
        assert layout["narration_entries"] == 2
        entries = list(
            await session.scalars(
                select(AudioTimelineEntry)
                .where(
                    AudioTimelineEntry.audio_project_id == project.id,
                    AudioTimelineEntry.track_type == "narration",
                    AudioTimelineEntry.status == "active",
                )
                .order_by(AudioTimelineEntry.start_seconds)
            )
        )
        assert [round(float(e.start_seconds), 2) for e in entries] == [0.0, 4.35]


def test_house_voice_migration_is_head() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    script = ScriptDirectory.from_config(config)
    heads = script.get_heads()
    # One line of migrations, and the house-voice migration is part of it.
    assert len(heads) == 1
    assert script.get_revision("b5d2f8a1c937") is not None


@pytest.mark.asyncio
async def test_video_autopilot_assembles_a_renderable_first_cut(
    client: AsyncClient, admin_headers: dict[str, str], app: Any
) -> None:
    from apps.api.tests.test_video_editing import seed_video_fixture

    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={"title": "Autopilot cut", "script_id": str(ids["script_project_id"])},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]
    assembled = await client.post(
        f"/api/v1/video/projects/{project_id}/autopilot", headers=admin_headers
    )
    assert assembled.status_code == 200, assembled.text
    result = assembled.json()
    assert result["scene_clips"] >= 3
    assert result["duration_seconds"] > 0
    assert result["audio_source"] in {"programme_mix", "approved_takes"}
    timeline = await client.get(
        f"/api/v1/video/projects/{project_id}/timeline", headers=admin_headers
    )
    assert timeline.status_code == 200, timeline.text
    tracks = timeline.json()["document"]["tracks"]
    main = next(track for track in tracks if track["track_key"] == "v-main")
    clips = sorted(main["clips"], key=lambda clip: clip["start_frame"])
    for previous, current in zip(clips, clips[1:], strict=False):
        # Clips butt together, or overlap by exactly the declared dissolve.
        overlap = int((previous.get("transition_out") or {}).get("duration_frames") or 0)
        assert current["start_frame"] in {previous["end_frame"], previous["end_frame"] - overlap}
    assert clips[0]["transition_in"]["kind"] == "fade_from_black"
    assert clips[-1]["transition_out"]["kind"] == "fade_to_black"
    # The picture starts on frame one and lasts until the narrator has finished.
    assert clips[0]["start_frame"] == 0
    spoken = [
        clip["end_frame"]
        for track in tracks
        if track["kind"] == "narration"
        for clip in track["clips"]
    ]
    assert spoken and clips[-1]["end_frame"] >= max(spoken)


@pytest.mark.asyncio
async def test_audio_narration_follows_chapter_order_not_chapter_ids(app: Any) -> None:
    from app.models import NarrationBlock, ScriptChapter

    source = await seed_approved_audio_script(app)
    later_chapter = uuid.UUID(int=1)  # sorts before any random UUID
    async with app.state.database.session_factory() as session:
        session.add(
            ScriptChapter(
                id=later_chapter,
                version_id=source["script_version_id"],
                chapter_key="chapter-02",
                order_index=1,
                title="Second chapter",
                purpose="",
                opening_question="",
                ending="",
                estimated_duration_seconds=10,
                word_allocation=10,
                scene_ids=[],
            )
        )
        await session.flush()
        session.add(
            NarrationBlock(
                id=uuid.uuid4(),
                chapter_id=later_chapter,
                block_key="block-01",
                order_index=0,
                text="This line belongs to the second chapter.",
                delivery_notes="",
                scene_ids=[],
                word_count=7,
            )
        )
        await session.commit()
        service = AudioProductionService(session, settings=app.state.settings)
        project = await service.create_project(source["script_project_id"])
        rows = list(
            await session.scalars(
                select(AudioNarration)
                .where(AudioNarration.audio_project_id == project.id)
                .order_by(AudioNarration.sequence_order)
            )
        )
        assert [row.chapter_number for row in rows] == [1, 2]


def test_programme_mix_runs_through_real_ffmpeg(tmp_path: Path) -> None:
    import shutil

    from app.audio.processing import FFmpegAudioProcessor
    from app.core.config import get_settings

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    voice, music, sfx = tmp_path / "v.wav", tmp_path / "m.wav", tmp_path / "s.wav"
    voice.write_bytes(_tone_wav(3.0))
    music.write_bytes(_tone_wav(3.0))
    sfx.write_bytes(_tone_wav(1.0))
    processor = FFmpegAudioProcessor(get_settings())
    result = processor.mix_project(
        entries=[
            {"audio_asset_id": "v", "track_type": "narration", "start_seconds": 0},
            {"audio_asset_id": "m", "track_type": "music", "gain_db": -20},
            {"audio_asset_id": "s", "track_type": "sound_effects", "start_seconds": 1},
        ],
        asset_paths={"v": voice, "m": music, "s": sfx},
        output_directory=tmp_path / "out",
        config={"sample_rate": 48_000, "bit_depth": 16},
    )
    assert {"master", "stem-narration", "stem-music", "stem-sound_effects"} <= set(
        result["outputs"]
    )


@pytest.mark.asyncio
async def test_browser_recording_without_header_duration_saves_and_is_castable(
    client: AsyncClient, admin_headers: dict[str, str], app: Any, tmp_path: Path
) -> None:
    webm = tmp_path / "rec.webm"
    subprocess.run(  # noqa: ASYNC221 - tiny fixture build
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=8",
            "-c:a",
            "libopus",
            "-f",
            "webm",
            "-live",
            "1",
            str(webm),
        ],
        check=True,
    )
    saved = await client.post(
        "/api/v1/audio/house-voice",
        headers={
            **admin_headers,
            "Content-Type": "audio/webm",
            "X-Audio-Filename": "voice-sample.webm",
            "X-Voice-Consent": "true",
            "X-Voice-Clone": "false",
        },
        content=webm.read_bytes(),
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["voice"]["sample_duration_seconds"] >= 7

    listed = await client.get("/api/v1/audio/providers/self_recorded/voices", headers=admin_headers)
    assert listed.status_code == 200, listed.text
    voices = listed.json()["voices"]
    assert len(voices) == 1 and voices[0]["voice_id"].startswith("house:")
