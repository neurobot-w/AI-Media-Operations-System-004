"""Phase 7 video editing tests: timeline model, subtitles, API surface, QA gates.

The real end-to-end documentary render lives in test_video_render_integration.py.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import uuid
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.models.audio import (
    AudioAsset,
    AudioMixSession,
    AudioNarration,
    AudioProject,
    AudioTimelineEntry,
)
from app.models.storytelling import (
    NarrationBlock,
    ScriptChapter,
    ScriptProject,
    ScriptScene,
    ScriptVersion,
)
from app.models.video import (
    VideoQcFinding,
    VideoRenderJob,
    VideoRenderProfile,
    VideoTransitionPreset,
)
from app.models.visual import VisualAsset, VisualProject
from app.video.processing import FFmpegVideoProcessor
from app.video.storage import safe_filename, video_object_key
from app.video.subtitles import (
    build_srt,
    build_vtt,
    segments_from_narration_span,
    segments_from_word_alignments,
    validate_segments,
)
from app.video.timeline import (
    ClipSpec,
    SubtitleSegmentSpec,
    TimelineDocument,
    TrackSpec,
    compile_timeline,
    rebase_range,
)
from app.video.workflow import VideoEditingService
from apps.api.tests.test_storytelling import seed_ready_research_input
from sqlalchemy import select

# ------------------------------------------------------------------ helpers


def _ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _make_wav(path: Path, *, seconds: float, frequency: float = 440.0) -> None:
    import math
    import struct

    rate = 48_000
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for index in range(int(rate * seconds)):
            sample = int(12_000 * math.sin(2 * math.pi * frequency * index / rate))
            frames += struct.pack("<h", sample)
        handle.writeframes(bytes(frames))


def _make_video(path: Path, *, source: str, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"{source}=size=640x360:rate=30:duration={seconds}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def _make_png(path: Path, *, color: str = "0x1b3a5c") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:size=640x360",
            "-frames:v",
            "1",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def _probe_video_streams(path: Path) -> dict[str, Any]:
    assert path.is_file(), f"missing render output: {path}"
    settings = get_settings()
    ffprobe = FFmpegVideoProcessor(settings).ffprobe_executable
    assert ffprobe, "ffprobe unavailable"
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    return json.loads(probe.stdout)


SCENE_TEXTS = [
    "On 28 June 1914, a single documented decision changed an already fragile crisis.",
    "Across the Indian Ocean, institutions recorded the same event in different ways.",
    "This account distinguishes what the record shows from what remains uncertain.",
]


async def seed_video_fixture(app: Any, *, scene_count: int = 3) -> dict[str, uuid.UUID]:
    """Approved Phase 4 script + Phase 5 visual assets + Phase 6 audio, with real files."""
    proposal_id, dossier_id, _ = await seed_ready_research_input(app)
    settings = get_settings()
    now = datetime.now(UTC)
    ids: dict[str, uuid.UUID] = {}
    script_project_id = uuid.uuid4()
    script_version_id = uuid.uuid4()
    chapter_id = uuid.uuid4()

    visual_project_id = uuid.uuid4()
    audio_project_id = uuid.uuid4()

    async with app.state.database.session_factory() as session:
        session.add(
            ScriptProject(
                id=script_project_id,
                proposal_id=proposal_id,
                research_dossier_id=dossier_id,
                title="Video editing test documentary",
                status="approved",
                progress=1.0,
                config={"allow_model_processing": False},
                research_cutoff_at=now,
                active_version_id=script_version_id,
                version_number=1,
                integrity_status="PASS",
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        session.add(
            ScriptVersion(
                id=script_version_id,
                project_id=script_project_id,
                version_number=1,
                status="approved",
                title="Video editing test documentary",
                central_question="What does the record show?",
                narrative_approach="Evidence-led documentary narration.",
                intended_runtime_minutes=1,
                word_count=40,
                estimated_runtime_minutes=0.5,
                narrative_brief={},
                architecture={},
                retention_blueprint={},
                integrity_report={"status": "PASS"},
                content_hash="e" * 64,
                created_at=now,
                approved_at=now,
            )
        )
        await session.flush()
        session.add(
            ScriptChapter(
                id=chapter_id,
                version_id=script_version_id,
                chapter_key="chapter-01",
                order_index=0,
                title="The record",
                purpose="Show the bounded record.",
                opening_question="What can this document tell us?",
                ending="Keep the limits visible.",
                estimated_duration_seconds=9,
                word_allocation=60,
                scene_ids=[],
            )
        )
        await session.flush()

        scene_ids: list[uuid.UUID] = []
        block_ids: list[uuid.UUID] = []
        for index in range(scene_count):
            block_id = uuid.uuid4()
            scene_id = uuid.uuid4()
            session.add(
                NarrationBlock(
                    id=block_id,
                    chapter_id=chapter_id,
                    block_key=f"block-{index + 1:02d}",
                    order_index=index,
                    text=SCENE_TEXTS[index % len(SCENE_TEXTS)],
                    delivery_notes="Measured and clear.",
                    scene_ids=[str(scene_id)],
                    word_count=len(SCENE_TEXTS[index % len(SCENE_TEXTS)].split()),
                )
            )
            await session.flush()
            session.add(
                ScriptScene(
                    id=scene_id,
                    version_id=script_version_id,
                    chapter_id=chapter_id,
                    scene_key=f"scene-{index + 1:02d}",
                    order_index=index,
                    title=f"Scene {index + 1}",
                    purpose="Show the record without adding unsupported detail.",
                    narration_block_ids=[str(block_id)],
                    visual_intention="A dated document with visible evidence.",
                    visual_category="archival_document",
                    estimated_duration_seconds=3,
                    claim_ids=[],
                    factual_constraints=["Do not overstate the source."],
                    animation_opportunities=[],
                    transition="",
                )
            )
            await session.flush()
            scene_ids.append(scene_id)
            block_ids.append(block_id)
        chapter = await session.get(ScriptChapter, chapter_id)
        if chapter is not None:
            chapter.scene_ids = [str(sid) for sid in scene_ids]

        # Phase 5: completed visual project + one media file per scene
        session.add(
            VisualProject(
                id=visual_project_id,
                script_project_id=script_project_id,
                script_version_id=script_version_id,
                title="Video editing test visuals",
                status="approved",
                active_style_version_id=None,
                config={},
                error_summary={},
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        visual_asset_ids: list[uuid.UUID] = []
        for index, scene_id in enumerate(scene_ids):
            asset_id = uuid.uuid4()
            if index < scene_count - 1:
                filename = f"scene-{index + 1:02d}.mp4"
                key = f"video-test/{script_project_id}/{filename}"
                _make_video(
                    Path(settings.visual_storage_root) / key,
                    source="testsrc2" if index % 2 == 0 else "smptebars",
                    seconds=4.0,
                )
                asset_type = "scene_clip"
                duration: float | None = 4.0
            else:
                filename = f"scene-{index + 1:02d}.png"
                key = f"video-test/{script_project_id}/{filename}"
                _make_png(Path(settings.visual_storage_root) / key)
                asset_type = "still_image"
                duration = None
            session.add(
                VisualAsset(
                    id=asset_id,
                    visual_project_id=visual_project_id,
                    script_scene_id=scene_id,
                    asset_key=f"scene-{index + 1:02d}",
                    title=f"Scene {index + 1} media",
                    asset_type=asset_type,
                    production_method="generated",
                    source_type="original",
                    status="ready",
                    rights_status="licensed",
                    qa_status="passed",
                    approval_status="approved",
                    storage_key=key,
                    content_type="video/mp4" if asset_type == "scene_clip" else "image/png",
                    file_sha256="a" * 64,
                    file_size_bytes=1024,
                    width=640,
                    height=360,
                    duration_seconds=duration,
                    asset_metadata={},
                    created_at=now,
                    updated_at=now,
                )
            )
            visual_asset_ids.append(asset_id)

        # Phase 6: approved audio project with real narration/music assets
        session.add(
            AudioProject(
                id=audio_project_id,
                script_project_id=script_project_id,
                script_version_id=script_version_id,
                visual_project_id=visual_project_id,
                title="Video editing test audio",
                status="approved",
                owner_id=None,
                active_style_version_id=None,
                selected_voice_profile_id=None,
                master_asset_id=None,
                settings={"confirm_unknown_cost": True},
                project_metadata={},
                mix_metadata={},
                timeline_version=1,
                max_project_cost_usd=5.0,
                last_error=None,
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()

        narration_asset_ids: list[uuid.UUID] = []
        for index in range(scene_count):
            asset_id = uuid.uuid4()
            key = f"video-test/{audio_project_id}/narration-{index + 1:02d}.wav"
            _make_wav(
                Path(settings.audio_storage_root) / key, seconds=3.5, frequency=330 + index * 40
            )
            session.add(
                AudioAsset(
                    id=asset_id,
                    audio_project_id=audio_project_id,
                    job_id=None,
                    asset_type="narration",
                    source="generated",
                    provider="mock",
                    model_id="mock-tts",
                    voice_id=None,
                    content_type="audio/wav",
                    storage_key=key,
                    sha256="b" * 64,
                    size_bytes=336_000,
                    duration_seconds=3.5,
                    sample_rate=48_000,
                    channel_count=1,
                    bit_depth=16,
                    rights_status="licensed",
                    provenance={"mock": True},
                    status="approved",
                    metadata_json={},
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            narration_asset_ids.append(asset_id)
            session.add(
                AudioNarration(
                    id=uuid.uuid4(),
                    audio_project_id=audio_project_id,
                    source_narration_block_id=block_ids[index],
                    chapter_id=chapter_id,
                    chapter_number=1,
                    block_number=index,
                    scene_id=scene_ids[index],
                    text=SCENE_TEXTS[index % len(SCENE_TEXTS)],
                    delivery_notes="",
                    prepared_text=SCENE_TEXTS[index % len(SCENE_TEXTS)],
                    source_asset_ids=[str(asset_id)],
                    sequence_order=index,
                    status="approved",
                    generated_asset_id=asset_id,
                    approved_asset_id=asset_id,
                    duration_seconds=3.5,
                    alignment_data=[],
                    preparation_metadata={},
                    generation_metadata={},
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()

        music_asset_id = uuid.uuid4()
        music_key = f"video-test/{audio_project_id}/music-bed.wav"
        _make_wav(Path(settings.audio_storage_root) / music_key, seconds=12.0, frequency=220.0)
        session.add(
            AudioAsset(
                id=music_asset_id,
                audio_project_id=audio_project_id,
                job_id=None,
                asset_type="music",
                source="generated",
                provider="mock",
                model_id=None,
                voice_id=None,
                content_type="audio/wav",
                storage_key=music_key,
                sha256="c" * 64,
                size_bytes=1_152_000,
                duration_seconds=12.0,
                sample_rate=48_000,
                channel_count=1,
                bit_depth=16,
                rights_status="public_domain",
                provenance={"mock": True},
                status="approved",
                metadata_json={},
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()

        # timeline placements (seconds): narrations back to back, music underneath
        for index in range(scene_count):
            start = round(index * 3.1, 2)
            session.add(
                AudioTimelineEntry(
                    id=uuid.uuid4(),
                    audio_project_id=audio_project_id,
                    audio_asset_id=narration_asset_ids[index],
                    narration_id=None,
                    cue_id=None,
                    track_type="narration",
                    start_seconds=start,
                    end_seconds=round(start + 2.8, 2),
                    gain_db=0.0,
                    pan=0.0,
                    fade_in_seconds=0.05,
                    fade_out_seconds=0.05,
                    position=index,
                    status="active",
                    metadata_json={},
                    created_at=now,
                    updated_at=now,
                )
            )
        # narrations need narration_id links: fetch back the narration rows
        from sqlalchemy import select as sa_select

        narration_rows = list(
            await session.scalars(
                sa_select(AudioNarration).where(AudioNarration.audio_project_id == audio_project_id)
            )
        )
        narration_rows.sort(key=lambda row: row.sequence_order)
        entries = list(
            await session.scalars(
                sa_select(AudioTimelineEntry).where(
                    AudioTimelineEntry.audio_project_id == audio_project_id,
                    AudioTimelineEntry.track_type == "narration",
                )
            )
        )
        entries.sort(key=lambda row: row.position)
        for entry, narration in zip(entries, narration_rows, strict=False):
            entry.narration_id = narration.id
        session.add(
            AudioTimelineEntry(
                id=uuid.uuid4(),
                audio_project_id=audio_project_id,
                audio_asset_id=music_asset_id,
                narration_id=None,
                cue_id=None,
                track_type="music",
                start_seconds=0.0,
                end_seconds=9.5,
                gain_db=-14.0,
                pan=0.0,
                fade_in_seconds=0.4,
                fade_out_seconds=1.2,
                position=0,
                status="active",
                metadata_json={},
                created_at=now,
                updated_at=now,
            )
        )
        # builtin render profiles + transition presets (normally seeded by migration)
        session.add_all(
            [
                VideoRenderProfile(
                    id=uuid.UUID("f7a10000-0000-4000-8000-000000000001"),
                    key="youtube_1080p",
                    name="YouTube 1080p (final delivery)",
                    scope="final",
                    width=1920,
                    height=1080,
                    fps_num=30,
                    fps_den=1,
                    video_codec="libx264",
                    audio_codec="aac",
                    container="mp4",
                    pixel_format="yuv420p",
                    video_bitrate_kbps=None,
                    crf=20,
                    preset="medium",
                    profile_settings={"audio_bitrate_kbps": 192, "burn_subtitles": False},
                    is_default=True,
                    builtin=True,
                    created_at=now,
                ),
                VideoRenderProfile(
                    id=uuid.UUID("f7a10000-0000-4000-8000-000000000002"),
                    key="proxy_preview",
                    name="Proxy preview 540p",
                    scope="proxy",
                    width=960,
                    height=540,
                    fps_num=30,
                    fps_den=1,
                    video_codec="libx264",
                    audio_codec="aac",
                    container="mp4",
                    pixel_format="yuv420p",
                    video_bitrate_kbps=None,
                    crf=28,
                    preset="veryfast",
                    profile_settings={"audio_bitrate_kbps": 128, "burn_subtitles": False},
                    is_default=True,
                    builtin=True,
                    created_at=now,
                ),
                VideoRenderProfile(
                    id=uuid.UUID("f7a10000-0000-4000-8000-000000000003"),
                    key="review_1080p",
                    name="Review 1080p",
                    scope="review",
                    width=1920,
                    height=1080,
                    fps_num=30,
                    fps_den=1,
                    video_codec="libx264",
                    audio_codec="aac",
                    container="mp4",
                    pixel_format="yuv420p",
                    video_bitrate_kbps=None,
                    crf=22,
                    preset="medium",
                    profile_settings={"audio_bitrate_kbps": 192, "burn_subtitles": True},
                    is_default=True,
                    builtin=True,
                    created_at=now,
                ),
                VideoTransitionPreset(
                    id=uuid.UUID("f7a20000-0000-4000-8000-000000000001"),
                    key="cut",
                    name="Cut",
                    kind="cut",
                    default_duration_frames=0,
                    parameters={},
                    builtin=True,
                    created_at=now,
                ),
                VideoTransitionPreset(
                    id=uuid.UUID("f7a20000-0000-4000-8000-000000000002"),
                    key="dissolve",
                    name="Dissolve",
                    kind="dissolve",
                    default_duration_frames=30,
                    parameters={},
                    builtin=True,
                    created_at=now,
                ),
                VideoTransitionPreset(
                    id=uuid.UUID("f7a20000-0000-4000-8000-000000000003"),
                    key="fade_to_black",
                    name="Fade to black",
                    kind="fade_to_black",
                    default_duration_frames=15,
                    parameters={},
                    builtin=True,
                    created_at=now,
                ),
                VideoTransitionPreset(
                    id=uuid.UUID("f7a20000-0000-4000-8000-000000000004"),
                    key="fade_from_black",
                    name="Fade from black",
                    kind="fade_from_black",
                    default_duration_frames=15,
                    parameters={},
                    builtin=True,
                    created_at=now,
                ),
                VideoTransitionPreset(
                    id=uuid.UUID("f7a20000-0000-4000-8000-000000000005"),
                    key="wipe_left",
                    name="Wipe left",
                    kind="wipe_left",
                    default_duration_frames=24,
                    parameters={},
                    builtin=True,
                    created_at=now,
                ),
            ]
        )

        session.add(
            AudioMixSession(
                id=uuid.uuid4(),
                audio_project_id=audio_project_id,
                job_id=None,
                output_asset_id=music_asset_id,
                status="completed",
                config={},
                report={"mock": True},
                stem_asset_ids=[],
                created_at=now,
                completed_at=now,
            )
        )
        await session.commit()

    ids.update(
        {
            "script_project_id": script_project_id,
            "script_version_id": script_version_id,
            "chapter_id": chapter_id,
            "visual_project_id": visual_project_id,
            "audio_project_id": audio_project_id,
            "scene_ids": scene_ids,  # type: ignore[dict-item]
            "visual_asset_ids": visual_asset_ids,  # type: ignore[dict-item]
            "narration_asset_ids": narration_asset_ids,  # type: ignore[dict-item]
            "music_asset_id": music_asset_id,
        }
    )
    return ids


def build_documentary_timeline(
    ids: dict[str, uuid.UUID],
    *,
    fps: int = 30,
    width: int = 1920,
    height: int = 1080,
) -> TimelineDocument:
    """3-scene documentary timeline:2 moving clips + 1 animated still, audio, graphics."""
    scene_ids = ids["scene_ids"]  # type: ignore[assignment]
    narration_ids = ids["narration_asset_ids"]  # type: ignore[assignment]

    doc = TimelineDocument(fps_num=fps, fps_den=1, width=width, height=height)
    main = TrackSpec(track_key="main", kind="video", label="Main", order_index=0)
    main.clips = [
        ClipSpec(
            id=str(uuid.uuid4()),
            track_key="main",
            kind="video",
            source_kind="video",
            source_uri=f"asset://{ids['visual_asset_ids'][0]}",  # type: ignore[index]
            source_asset_id=str(ids["visual_asset_ids"][0]),  # type: ignore[index]
            label="Scene 1",
            start_frame=0,
            end_frame=90,
            source_in_frame=0,
            source_out_frame=90,
            scene_id=str(scene_ids[0]),
            chapter_id=str(ids["chapter_id"]),
            transition_out={"kind": "dissolve", "duration_frames": 15},
        ),
        ClipSpec(
            id=str(uuid.uuid4()),
            track_key="main",
            kind="video",
            source_kind="video",
            source_uri=f"asset://{ids['visual_asset_ids'][1]}",  # type: ignore[index]
            source_asset_id=str(ids["visual_asset_ids"][1]),  # type: ignore[index]
            label="Scene 2",
            start_frame=75,
            end_frame=165,
            source_in_frame=0,
            source_out_frame=90,
            scene_id=str(scene_ids[1]),
            chapter_id=str(ids["chapter_id"]),
            transition_out={"kind": "fade_to_black", "duration_frames": 10},
        ),
        ClipSpec(
            id=str(uuid.uuid4()),
            track_key="main",
            kind="video",
            source_kind="image",
            source_uri=f"asset://{ids['visual_asset_ids'][2]}",  # type: ignore[index]
            source_asset_id=str(ids["visual_asset_ids"][2]),  # type: ignore[index]
            label="Scene 3",
            start_frame=155,
            end_frame=245,
            source_in_frame=0,
            source_out_frame=90,
            scene_id=str(scene_ids[2]),
            chapter_id=str(ids["chapter_id"]),
            transform={"motion": "zoom_in", "intensity": 1.0},
        ),
    ]
    narration_track = TrackSpec(
        track_key="narration", kind="narration", label="Narration", order_index=1
    )
    narration_spans = [(0, 84), (93, 177), (186, 240)]
    narration_track.clips = [
        ClipSpec(
            id=str(uuid.uuid4()),
            track_key="narration",
            kind="narration",
            source_kind="audio_asset",
            source_uri=f"asset://{narration_ids[index]}",  # type: ignore[index]
            source_asset_id=str(narration_ids[index]),  # type: ignore[index]
            label=f"VO {index + 1}",
            start_frame=start,
            end_frame=end,
            source_in_frame=0,
            source_out_frame=end - start,
            audio_fade_in_ms=40,
            audio_fade_out_ms=40,
            narration_id=str(narration_ids[index]),  # type: ignore[index]
        )
        for index, (start, end) in enumerate(narration_spans)
    ]
    music_track = TrackSpec(track_key="music", kind="music", label="Music", order_index=2)
    music_track.clips = [
        ClipSpec(
            id=str(uuid.uuid4()),
            track_key="music",
            kind="music",
            source_kind="audio_asset",
            source_uri=f"asset://{ids['music_asset_id']}",
            source_asset_id=str(ids["music_asset_id"]),
            label="Bed",
            start_frame=0,
            end_frame=245,
            source_in_frame=0,
            source_out_frame=245,
            audio_gain_db=-14.0,
            audio_fade_in_ms=300,
            audio_fade_out_ms=800,
        )
    ]
    graphics = TrackSpec(track_key="gfx", kind="graphics", label="Graphics", order_index=3)
    graphics.clips = [
        ClipSpec(
            id=str(uuid.uuid4()),
            track_key="gfx",
            kind="graphics",
            source_kind="text",
            source_uri="",
            source_asset_id=None,
            label="Title",
            start_frame=6,
            end_frame=78,
            source_in_frame=0,
            source_out_frame=72,
            metadata={
                "text": "THE BOUNDED RECORD",
                "position": "bottom_center",
                "font_scale": 0.055,
                "source": str(ids["script_version_id"]),
            },
        ),
        ClipSpec(
            id=str(uuid.uuid4()),
            track_key="gfx",
            kind="graphics",
            source_kind="image",
            source_uri=f"asset://{ids['visual_asset_ids'][2]}",  # type: ignore[index]
            source_asset_id=str(ids["visual_asset_ids"][2]),  # type: ignore[index]
            label="Corner mark",
            start_frame=30,
            end_frame=120,
            source_in_frame=0,
            source_out_frame=90,
            transform={"position": "top_right", "margin_x": 40, "margin_y": 40},
        ),
    ]
    doc.tracks = [main, narration_track, music_track, graphics]
    doc.chapters = [
        {"id": "ch1", "title": "Opening", "start_frame": 0},
        {"id": "ch2", "title": "The account", "start_frame": 75},
        {"id": "ch3", "title": "What remains", "start_frame": 155},
    ]
    doc.subtitles = [
        SubtitleSegmentSpec(
            id="sub-1",
            start_frame=4,
            end_frame=80,
            text="On 28 June 1914, a documented decision changed a fragile crisis.",
            source="alignment",
        ),
        SubtitleSegmentSpec(
            id="sub-2",
            start_frame=95,
            end_frame=172,
            text="Institutions across the Indian Ocean recorded the same event differently.",
            source="alignment",
        ),
        SubtitleSegmentSpec(
            id="sub-3",
            start_frame=188,
            end_frame=242,
            text="This account keeps the record's limits visible.",
            source="alignment",
        ),
    ]
    return doc


# ------------------------------------------------------------------- unit tests


def test_timeline_compile_flags_structural_errors() -> None:
    doc = TimelineDocument(fps_num=30, fps_den=1, width=640, height=360)
    main = TrackSpec(track_key="main", kind="video", label="Main", order_index=0)
    main.clips = [
        ClipSpec(
            id="a",
            track_key="main",
            kind="video",
            source_kind="video",
            source_uri="file://a.mp4",
            source_asset_id=None,
            label="A",
            start_frame=0,
            end_frame=100,
            source_in_frame=0,
            source_out_frame=100,
        ),
        ClipSpec(
            id="b",
            track_key="main",
            kind="video",
            source_kind="video",
            source_uri="file://b.mp4",
            source_asset_id=None,
            label="B",
            start_frame=80,
            end_frame=180,
            source_in_frame=0,
            source_out_frame=100,
        ),
    ]
    doc.tracks = [main]
    plan = compile_timeline(doc)
    assert not plan.renderable
    codes = {f.code for f in plan.findings}
    assert "video_track_overlap" in codes
    assert "missing_narration_track" in codes


def test_timeline_compile_accepts_frame_exact_dissolve() -> None:
    doc = TimelineDocument(fps_num=30, fps_den=1, width=640, height=360)
    main = TrackSpec(track_key="main", kind="video", label="Main", order_index=0)
    main.clips = [
        ClipSpec(
            id="a",
            track_key="main",
            kind="video",
            source_kind="video",
            source_uri="file://a.mp4",
            source_asset_id=None,
            label="A",
            start_frame=0,
            end_frame=90,
            source_in_frame=0,
            source_out_frame=90,
            transition_out={"kind": "dissolve", "duration_frames": 15},
        ),
        ClipSpec(
            id="b",
            track_key="main",
            kind="video",
            source_kind="video",
            source_uri="file://b.mp4",
            source_asset_id=None,
            label="B",
            start_frame=75,
            end_frame=165,
            source_in_frame=0,
            source_out_frame=90,
        ),
    ]
    narration = TrackSpec(track_key="narr", kind="narration", label="VO", order_index=1)
    narration.clips = [
        ClipSpec(
            id="n",
            track_key="narr",
            kind="narration",
            source_kind="audio_asset",
            source_uri="asset://x",
            source_asset_id="x",
            label="VO",
            start_frame=0,
            end_frame=165,
            source_in_frame=0,
            source_out_frame=165,
        )
    ]
    doc.tracks = [main, narration]
    plan = compile_timeline(doc)
    assert plan.renderable, [f.to_dict() for f in plan.findings]
    assert plan.duration_frames == 165
    assert plan.video_boundaries[0]["kind"] == "dissolve"
    assert plan.video_boundaries[0]["overlap_frames"] == 15


def test_rebase_range_shifts_positions_and_trims_sources() -> None:
    doc = TimelineDocument(fps_num=30, fps_den=1, width=640, height=360)
    main = TrackSpec(track_key="main", kind="video", label="Main", order_index=0)
    main.clips = [
        ClipSpec(
            id="a",
            track_key="main",
            kind="video",
            source_kind="video",
            source_uri="file://a.mp4",
            source_asset_id=None,
            label="A",
            start_frame=0,
            end_frame=120,
            source_in_frame=0,
            source_out_frame=120,
        )
    ]
    doc.tracks = [main]
    doc.subtitles = [SubtitleSegmentSpec(id="s", start_frame=30, end_frame=60, text="hello")]
    scoped = rebase_range(doc, 30, 90)
    clip = scoped.tracks[0].clips[0]
    assert clip.start_frame == 0
    assert clip.end_frame == 60
    assert clip.source_in_frame == 30
    assert clip.source_out_frame == 90
    assert scoped.subtitles[0].start_frame == 0
    assert scoped.subtitles[0].end_frame == 30


def test_subtitle_generation_from_word_alignments_and_span() -> None:
    words = [
        {"word": "On", "start": 0.0, "end": 0.2},
        {"word": "28", "start": 0.2, "end": 0.5},
        {"word": "June", "start": 0.5, "end": 0.9},
        {"word": "1914.", "start": 0.9, "end": 1.4},
    ]
    aligned = segments_from_word_alignments(
        word_alignments=words,
        narration_start_seconds=2.0,
        narration_text="On 28 June 1914.",
        narration_id="n1",
        fps_num=30,
        fps_den=1,
        max_chars=84,
    )
    assert aligned and aligned[0].start_frame == 60  # 2.0s * 30
    assert aligned[0].source == "alignment"
    assert "1914" in aligned[0].text

    span = segments_from_narration_span(
        narration_id="n2",
        narration_text="First sentence here. Second sentence follows!",
        start_seconds=0.0,
        end_seconds=6.0,
        fps_num=30,
        fps_den=1,
    )
    assert len(span) >= 2
    assert span[0].start_frame == 0
    assert span[-1].end_frame == 180
    assert span[0].metadata["estimated_timing"] is True


def test_subtitle_srt_and_vtt_export_format() -> None:
    segments = [
        SubtitleSegmentSpec(id="a", start_frame=0, end_frame=45, text="Hello world"),
        SubtitleSegmentSpec(id="b", start_frame=45, end_frame=90, text="Second line"),
    ]
    srt = build_srt(segments, fps_num=30, fps_den=1)
    assert "00:00:00,000 --> 00:00:01,500" in srt
    assert "Hello world" in srt
    vtt = build_vtt(segments, fps_num=30, fps_den=1)
    assert vtt.startswith("WEBVTT")
    assert "00:00:01.500 --> 00:00:03.000" in vtt


def test_subtitle_validation_reports_overlap_and_speed() -> None:
    settings = get_settings()
    segments = [
        SubtitleSegmentSpec(id="a", start_frame=0, end_frame=30, text="x" * 90),
        SubtitleSegmentSpec(id="b", start_frame=20, end_frame=60, text="overlap"),
    ]
    result = validate_segments(segments, fps_num=30, fps_den=1, settings=settings)
    codes = {issue.code for issue in result.issues}
    assert "overlap" in codes
    assert not result.ok


def test_storage_keys_and_filenames_are_traversal_safe() -> None:
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("..\\..\\windows\\system32\\cmd.exe") == "cmd.exe"
    assert safe_filename("my file?.mp4") == "my_file_.mp4"
    key = video_object_key("proj-1", "renders", "out.mp4", job_id="job-1")
    assert key == "video/proj-1/renders/job-1/out.mp4"
    assert ".." not in key


def test_progress_parser_and_chapter_metadata() -> None:

    buffer = b"out_time_us=4500000\nprogress=continue\n"
    value = FFmpegVideoProcessor._progress_from_stdout(buffer, 9.0)
    assert abs(value - 0.5) < 0.01
    chapters = [
        {"title": "Opening", "start_frame": 0},
        {"title": "Act Two", "start_frame": 90},
        {"title": "Finale", "start_frame": 240},
    ]
    ffmeta = FFmpegVideoProcessor._chapters_ffmetadata(chapters, fps=30.0)
    assert "START=0" in ffmeta
    assert "START=3000" in ffmeta
    assert "title=Act Two" in ffmeta
    text = FFmpegVideoProcessor.youtube_chapters_text(chapters, fps=30.0)
    assert text.splitlines()[1] == "00:00:03 Act Two"


# ------------------------------------------------------------------ API tests


async def test_video_status_reports_capabilities(client: Any, admin_headers: dict) -> None:
    response = await client.get("/api/v1/video/status", headers=admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] in {"ok", "degraded"}
    assert "ffmpeg" in body["capabilities"]


async def test_project_creation_readiness_and_snapshot(
    client: Any, admin_headers: dict, app: Any
) -> None:
    ids = await seed_video_fixture(app)
    payload = {
        "title": "Video test film",
        "script_id": str(ids["script_project_id"]),
        "visual_project_id": str(ids["visual_project_id"]),
        "audio_project_id": str(ids["audio_project_id"]),
        "target_duration_seconds": 12,
    }
    created = await client.post("/api/v1/video/projects", json=payload, headers=admin_headers)
    assert created.status_code == 201, created.text
    project_id = created.json()["id"]

    readiness = await client.get(
        f"/api/v1/video/projects/{project_id}/readiness", headers=admin_headers
    )
    assert readiness.status_code == 200
    report = readiness.json()
    check_ids = {check["id"]: check for check in report["checks"]}
    assert check_ids["script"]["status"] == "passed"
    assert check_ids["visual_project"]["status"] == "passed"
    assert check_ids["audio_project"]["status"] == "passed"
    assert check_ids["ffmpeg"]["status"] == "passed"
    # no timeline saved with valid content yet -> timeline check is blocking-failed
    assert report["status"] == "blocked"
    assert "timeline" in report["critical_gaps"]

    snapshot = await client.get(
        f"/api/v1/video/projects/{project_id}/snapshot", headers=admin_headers
    )
    assert snapshot.status_code == 200
    body = snapshot.json()
    assert body["project"]["title"] == "Video test film"
    assert body["scenes"]["total"] == 3
    assert all(scene["has_media"] for scene in body["scenes"]["items"])
    # no filesystem paths leak into API payloads
    text = json.dumps(body)
    assert "/home/" not in text
    assert ".data/" not in text


async def test_timeline_versions_are_immutable_and_restorable(
    client: Any, admin_headers: dict, app: Any
) -> None:
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Immutable timeline film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    doc = build_documentary_timeline(ids).to_dict()

    first = await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "assembly"},
        headers=admin_headers,
    )
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["renderable"] is True
    first_version_id = first_body["version"]["id"]

    # structural rejection: missing tracks
    bad = await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": {"fps_num": 30}, "note": "broken"},
        headers=admin_headers,
    )
    assert bad.status_code in {400, 422}
    error = bad.json().get("error")
    if isinstance(error, dict) and "code" in error:
        assert error["code"] in {
            "invalid_timeline_document",
            "video_workflow_error",
            "validation_error",
        }

    # second edit creates a new version
    doc["tracks"][0]["clips"][0]["label"] = "Scene 1 renamed"
    second = await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "rename"},
        headers=admin_headers,
    )
    assert second.status_code == 200
    second_version_id = second.json()["version"]["id"]
    assert second_version_id != first_version_id

    # original version unchanged (immutability)
    v1 = await client.get(
        f"/api/v1/video/projects/{project_id}/timeline/versions/{first_version_id}",
        headers=admin_headers,
    )
    assert v1.status_code == 200
    assert v1.json()["document"]["tracks"][0]["clips"][0]["label"] == "Scene 1"

    # restore creates ANOTHER version pointing at old content
    restored = await client.post(
        f"/api/v1/video/projects/{project_id}/timeline/versions/{first_version_id}/restore",
        headers=admin_headers,
    )
    assert restored.status_code == 200
    assert restored.json()["version"]["id"] not in {
        first_version_id,
        second_version_id,
    }
    assert restored.json()["document"]["tracks"][0]["clips"][0]["label"] == "Scene 1"

    versions = await client.get(
        f"/api/v1/video/projects/{project_id}/timeline/versions", headers=admin_headers
    )
    assert versions.status_code == 200
    # initial assembly + two edits + restore
    assert versions.json()["total"] == 4
    revisions = versions.json()["revisions"]
    assert any(r["kind"] == "restore" for r in revisions)

    # DB rows mirror the document (tracks/clips/subtitles)
    from app.models.video import VideoTimelineTrack
    from sqlalchemy import select as sa_select

    async with app.state.database.session_factory() as session:
        version_uuid = uuid.UUID(first_version_id)
        track_rows = list(
            await session.scalars(
                sa_select(VideoTimelineTrack).where(
                    VideoTimelineTrack.timeline_version_id == version_uuid
                )
            )
        )
        assert len(track_rows) == 4


async def test_clip_mutations_create_new_versions(
    client: Any, admin_headers: dict, app: Any
) -> None:
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Clip editing film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    doc = build_documentary_timeline(ids).to_dict()
    await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "base"},
        headers=admin_headers,
    )

    added = await client.post(
        f"/api/v1/video/projects/{project_id}/clips",
        json={
            "track_key": "broll",
            "track_kind": "b_roll",
            "track_label": "B-Roll",
            "clip": {
                "id": str(uuid.uuid4()),
                "source_kind": "image",
                "source_uri": f"asset://{ids['visual_asset_ids'][2]}",  # type: ignore[index]
                "source_asset_id": str(ids["visual_asset_ids"][2]),  # type: ignore[index]
                "label": "B-roll insert",
                "start_frame": 40,
                "end_frame": 70,
                "source_in_frame": 0,
                "source_out_frame": 30,
            },
        },
        headers=admin_headers,
    )
    assert added.status_code == 201, added.text
    clip_id = added.json()["clip"]["id"]

    patched = await client.patch(
        f"/api/v1/video/projects/{project_id}/clips/{uuid.UUID(clip_id)}",
        json={"clip": {"label": "B-roll renamed"}},
        headers=admin_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["clip"]["label"] == "B-roll renamed"

    removed = await client.delete(
        f"/api/v1/video/projects/{project_id}/clips/{uuid.UUID(clip_id)}",
        headers=admin_headers,
    )
    assert removed.status_code == 200

    clips = await client.get(f"/api/v1/video/projects/{project_id}/clips", headers=admin_headers)
    assert all(item["id"] != clip_id for item in clips.json()["items"])

    versions = await client.get(
        f"/api/v1/video/projects/{project_id}/timeline/versions", headers=admin_headers
    )
    # initial assembly + timeline PUT + add + patch + delete
    assert versions.json()["total"] == 5


async def test_subtitles_generate_from_narration_placement_and_export(
    client: Any, admin_headers: dict, app: Any
) -> None:
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Subtitle film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    doc = build_documentary_timeline(ids).to_dict()
    doc["subtitles"] = []
    await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "no subs yet"},
        headers=admin_headers,
    )

    generated = await client.post(
        f"/api/v1/video/projects/{project_id}/subtitles/generate", headers=admin_headers
    )
    assert generated.status_code == 200, generated.text
    body = generated.json()
    # Captions are short phrases, so three narration blocks make more than three.
    assert len(body["segments"]) > 3
    assert all(len(seg["text"].split()) <= 6 for seg in body["segments"])
    assert body["sources"]["narration_span"] == len(body["segments"])  # no word alignment
    assert all(seg["start_frame"] >= 0 for seg in body["segments"])

    export = await client.get(
        f"/api/v1/video/projects/{project_id}/subtitles/export", headers=admin_headers
    )
    assert export.status_code == 200
    assert "WEBVTT" in export.json()["vtt"]
    assert "-->" in export.json()["srt"]
    assert export.json()["segment_count"] == len(body["segments"])

    segment_id = body["segments"][0]["id"]
    patched = await client.patch(
        f"/api/v1/video/projects/{project_id}/subtitles/segments/{segment_id}",
        json={"segment": {"text": "Edited subtitle text."}},
        headers=admin_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["segment"]["text"] == "Edited subtitle text."


async def test_analysis_runs_eight_agents_and_persists_findings(
    client: Any, admin_headers: dict, app: Any
) -> None:
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Agent film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    doc = build_documentary_timeline(ids).to_dict()
    await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "assembly"},
        headers=admin_headers,
    )

    analysis = await client.post(
        f"/api/v1/video/projects/{project_id}/analysis", headers=admin_headers
    )
    assert analysis.status_code == 200, analysis.text
    body = analysis.json()
    assert body["status"] in {"passed", "blocked", "failed"}
    agents = body["agents"]
    assert len(agents) == 8
    assert "editorial_assembly_director" in agents
    assert "final_video_qa" in agents
    assert isinstance(body["findings"], list)
    assert body["summary"]["agents_run"]

    async with app.state.database.session_factory() as session:
        from sqlalchemy import select as sa_select

        rows = list(
            await session.scalars(
                sa_select(VideoQcFinding).where(VideoQcFinding.finding_type == "agent")
            )
        )
        # agent warnings/criticals persisted (info-only findings are not rows)
        assert all(row.finding_type == "agent" for row in rows)


async def test_render_queue_cancel_retry_and_gating(
    client: Any, admin_headers: dict, app: Any
) -> None:
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Queue film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]

    # final render blocked by readiness (no valid timeline yet)
    early = await client.post(
        f"/api/v1/video/projects/{project_id}/renders",
        json={"scope": "final"},
        headers=admin_headers,
    )
    assert early.status_code == 409
    assert early.json()["error"]["code"] in {
        "readiness_blocked",
        "timeline_not_renderable",
    }

    doc = build_documentary_timeline(ids).to_dict()
    await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "assembly"},
        headers=admin_headers,
    )

    enqueued = await client.post(
        f"/api/v1/video/projects/{project_id}/renders",
        json={"scope": "final", "profile_key": "youtube_1080p"},
        headers=admin_headers,
    )
    assert enqueued.status_code == 202, enqueued.text
    job = enqueued.json()["job"]
    assert job["status"] == "queued"
    assert job["scope"] == "final"

    # duplicate active final render deduplicates
    duplicate = await client.post(
        f"/api/v1/video/projects/{project_id}/renders",
        json={"scope": "final", "profile_key": "youtube_1080p"},
        headers=admin_headers,
    )
    assert duplicate.status_code == 202
    assert duplicate.json()["job"]["id"] == job["id"]

    # cancel
    cancelled = await client.post(
        f"/api/v1/video/projects/{project_id}/renders/{job['id']}/cancel",
        headers=admin_headers,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["job"]["cancel_requested"] is True

    # retry requires the job to be finished; simulate failure then retry
    async with app.state.database.session_factory() as session:
        row = await session.get(VideoRenderJob, uuid.UUID(job["id"]))
        assert row is not None
        row.status = "failed"
        row.cancel_requested = False
        row.error_code = "render_failed"
        await session.commit()

    retried = await client.post(
        f"/api/v1/video/projects/{project_id}/renders/{job['id']}/retry",
        headers=admin_headers,
    )
    assert retried.status_code == 202, retried.text
    assert retried.json()["job"]["id"] != job["id"]
    assert retried.json()["superseded_job_id"] == job["id"]


async def test_worker_claims_and_executes_real_render_with_qa(
    client: Any, admin_headers: dict, app: Any, tmp_path: Path
) -> None:
    """Worker claims a queued final render, executes FFmpeg, validates and stores it."""
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Worker render film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    doc = build_documentary_timeline(ids).to_dict()
    await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "assembly"},
        headers=admin_headers,
    )
    enqueued = await client.post(
        f"/api/v1/video/projects/{project_id}/renders",
        json={"scope": "final", "profile_key": "youtube_1080p"},
        headers=admin_headers,
    )
    job_id = enqueued.json()["job"]["id"]

    settings = get_settings()
    async with app.state.database.session_factory() as session:
        service = VideoEditingService(session, settings=settings)
        try:
            claim = await service.claim_next_render_job("test-worker")
            assert claim is not None
            assert claim["job_id"] == job_id
            # duplicate claim while running returns nothing
            assert await service.claim_next_render_job("test-worker-2") is None
            result = await service.execute_render_job(uuid.UUID(job_id))
        finally:
            await service.close()
    assert result["status"] == "completed", result

    render = await client.get(
        f"/api/v1/video/projects/{project_id}/renders/{job_id}", headers=admin_headers
    )
    assert render.status_code == 200
    body = render.json()
    assert body["job"]["status"] == "completed"
    assert body["job"]["progress"] == 1.0
    outputs = body["outputs"]
    master = next(o for o in outputs if o["output_kind"] == "master")
    assert master["sha256"]
    assert master["validation"]["ok"] is True
    assert any(o["output_kind"] == "proxy" for o in outputs)

    # ffprobe the stored master from local storage (sync helper for ASYNC rules)
    settings = get_settings()
    master_path = Path(settings.video_storage_root) / master["storage_key"]
    info = await asyncio.to_thread(_probe_video_streams, master_path)
    video_stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert video_stream["codec_name"] == "h264"
    assert video_stream["width"] == 1920 and video_stream["height"] == 1080

    quality = await client.get(
        f"/api/v1/video/projects/{project_id}/quality", headers=admin_headers
    )
    assert quality.status_code == 200
    qbody = quality.json()
    assert qbody["latest"] is not None
    assert qbody["latest"]["status"] in {"passed", "failed"}

    # delivery package
    packages = await client.get(
        f"/api/v1/video/projects/{project_id}/deliverables", headers=admin_headers
    )
    assert packages.status_code == 200
    assert packages.json()["total"] == 1
    package_id = packages.json()["items"][0]["id"]
    manifest_file = await client.get(
        f"/api/v1/video/projects/{project_id}/deliverables/{package_id}/files/manifest.json",
        headers=admin_headers,
    )
    assert manifest_file.status_code == 200
    manifest = json.loads(manifest_file.content)
    assert manifest["files"]
    srt_file = await client.get(
        f"/api/v1/video/projects/{project_id}/deliverables/{package_id}/files/subtitles.srt",
        headers=admin_headers,
    )
    assert srt_file.status_code == 200
    assert "-->" in srt_file.content.decode("utf-8")

    # project moved to review after final QA
    project = await client.get(f"/api/v1/video/projects/{project_id}", headers=admin_headers)
    assert project.json()["status"] in {"review", "changes_requested"}


async def test_render_cancellation_mid_flight_marks_job_cancelled(
    client: Any, admin_headers: dict, app: Any
) -> None:
    """A cancellation event raised inside execution stops the render honestly."""
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Cancel render film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    doc = build_documentary_timeline(ids).to_dict()
    await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": doc, "note": "assembly"},
        headers=admin_headers,
    )
    enqueued = await client.post(
        f"/api/v1/video/projects/{project_id}/renders",
        json={"scope": "final", "profile_key": "youtube_1080p"},
        headers=admin_headers,
    )
    job_id = enqueued.json()["job"]["id"]

    import threading

    cancel_event = threading.Event()
    cancel_event.set()  # pre-set: cancellation must win over rendering

    settings = get_settings()
    async with app.state.database.session_factory() as session:
        service = VideoEditingService(session, settings=settings)
        try:
            claim = await service.claim_next_render_job("cancel-worker")
            assert claim is not None
            result = await service.execute_render_job(
                uuid.UUID(job_id), cancellation_event=cancel_event
            )
        finally:
            await service.close()

    assert result["status"] in {"cancelled", "failed"}
    render = await client.get(
        f"/api/v1/video/projects/{project_id}/renders/{job_id}", headers=admin_headers
    )
    body = render.json()
    assert body["job"]["status"] in {"cancelled", "failed"}
    assert body["job"]["progress"] < 1.0
    # no delivery package was created for an aborted render
    packages = await client.get(
        f"/api/v1/video/projects/{project_id}/deliverables", headers=admin_headers
    )
    assert packages.json()["total"] == 0


async def test_human_approval_requires_explicit_note_and_qa(
    client: Any, admin_headers: dict, app: Any
) -> None:
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Approval film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]

    # cannot approve without any completed render
    no_render = await client.post(
        f"/api/v1/video/projects/{project_id}/approvals",
        json={"decision": "approved", "note": "looks good"},
        headers=admin_headers,
    )
    assert no_render.status_code == 409
    assert no_render.json()["error"]["code"] == "no_final_render"

    # changes_requested is allowed any time with a note
    changes = await client.post(
        f"/api/v1/video/projects/{project_id}/approvals",
        json={"decision": "changes_requested", "note": "tighten scene 2 pacing"},
        headers=admin_headers,
    )
    assert changes.status_code == 201
    assert changes.json()["project_status"] == "changes_requested"


async def test_quality_findings_can_be_recorded_and_resolved(
    client: Any, admin_headers: dict, app: Any
) -> None:
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Findings film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    finding = await client.post(
        f"/api/v1/video/projects/{project_id}/quality/findings",
        json={
            "severity": "warning",
            "category": "visual",
            "code": "manual_note",
            "message": "Scene 2 title card needs one more beat.",
            "start_frame": 75,
            "end_frame": 165,
        },
        headers=admin_headers,
    )
    assert finding.status_code == 201, finding.text
    finding_id = finding.json()["finding"]["id"]

    updated = await client.patch(
        f"/api/v1/video/projects/{project_id}/quality/findings/{finding_id}",
        json={"status": "resolved", "resolution_note": "Added the beat."},
        headers=admin_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["finding"]["status"] == "resolved"

    quality = await client.get(
        f"/api/v1/video/projects/{project_id}/quality", headers=admin_headers
    )
    assert any(item["id"] == finding_id for item in quality.json()["findings"])


async def test_admin_guard_applies_to_video_routes(client: Any) -> None:
    response = await client.get("/api/v1/video/status")
    assert response.status_code == 401


async def test_produce_survives_audio_shorter_than_its_recorded_length(
    client: Any, admin_headers: dict, app: Any
) -> None:
    """A music bed or effect whose file is shorter than its recorded duration used to stop
    the whole render with "Source media too short"; now the bed loops and the render ends."""
    from app.video.autopilot import auto_produce

    ids = await seed_video_fixture(app)
    settings = get_settings()
    async with app.state.database.session_factory() as session:
        music = (
            await session.scalars(
                select(AudioAsset).where(
                    AudioAsset.audio_project_id == ids["audio_project_id"],
                    AudioAsset.asset_type == "music",
                )
            )
        ).first()
        assert music is not None
        # the file holds 4 s, while the timeline asks for 9.5 s of it
        await asyncio.to_thread(
            _make_wav, Path(settings.audio_storage_root) / music.storage_key, seconds=4.0
        )
        await session.commit()
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Short music bed",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = uuid.UUID(created.json()["id"])
    async with app.state.database.session_factory() as session:
        service = VideoEditingService(session, settings=settings)
        try:
            produced = await auto_produce(service, project_id)
        finally:
            await service.close()
    assert produced["render_scope"] == "final"
    async with app.state.database.session_factory() as session:
        service = VideoEditingService(session, settings=settings)
        try:
            claim = await service.claim_next_render_job("test-worker")
            assert claim is not None
            result = await service.execute_render_job(uuid.UUID(claim["job_id"]))
        finally:
            await service.close()
    assert result["status"] == "completed", result
    detail = await client.get(
        f"/api/v1/video/projects/{project_id}/renders/{claim['job_id']}", headers=admin_headers
    )
    master = next(o for o in detail.json()["outputs"] if o["output_kind"] == "master")
    assert any("loops" in note for note in master["validation"].get("fitted_sources", []))


async def test_render_holds_the_last_picture_when_captions_outlast_it(
    client: Any, admin_headers: dict, app: Any
) -> None:
    """A timeline whose captions end after the last shot still renders at full length."""
    ids = await seed_video_fixture(app)
    created = await client.post(
        "/api/v1/video/projects",
        json={
            "title": "Short picture film",
            "script_id": str(ids["script_project_id"]),
            "visual_project_id": str(ids["visual_project_id"]),
            "audio_project_id": str(ids["audio_project_id"]),
        },
        headers=admin_headers,
    )
    project_id = created.json()["id"]
    timeline = build_documentary_timeline(ids)
    picture_end = max(
        clip.end_frame for track in timeline.tracks if track.kind == "video" for clip in track.clips
    )
    # The voice carries on for three seconds after the last shot ends.
    timeline.subtitles.append(
        SubtitleSegmentSpec(
            id="sub-late",
            start_frame=picture_end + 10,
            end_frame=picture_end + 90,
            text="The narrator is still speaking here.",
            source="alignment",
        )
    )
    assert timeline.duration_frames == picture_end + 90
    await client.put(
        f"/api/v1/video/projects/{project_id}/timeline",
        json={"document": timeline.to_dict(), "note": "assembly"},
        headers=admin_headers,
    )
    enqueued = await client.post(
        f"/api/v1/video/projects/{project_id}/renders",
        json={"scope": "final", "profile_key": "youtube_1080p"},
        headers=admin_headers,
    )
    job_id = enqueued.json()["job"]["id"]
    async with app.state.database.session_factory() as session:
        service = VideoEditingService(session, settings=get_settings())
        try:
            assert await service.claim_next_render_job("test-worker") is not None
            result = await service.execute_render_job(uuid.UUID(job_id))
        finally:
            await service.close()
    # Before the fix this failed with "Video duration ... differs from expected ...".
    assert result["status"] == "completed", result
